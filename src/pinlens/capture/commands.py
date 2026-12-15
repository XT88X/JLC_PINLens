"""``pinlens doctor`` 与 ``pinlens capture`` 的编排与输出。

两条命令的边界：

- ``doctor`` 只做环境与能力检查，不读工程内容、不写快照；
- ``capture`` 只读采集，输出 L2 快照、采集摘要与 JSONL 审计；
- 两者在客户端缺失、版本过低、返回契约不符时都以明确错误码失败，不静默降级；
- 远端沙箱无法运行嘉立创 EDA 客户端，真实采集必须由用户在本机 Windows 执行。
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .cli_client import LcedaClient, SessionInfo, command_plan, parse_sessions
from .collectors import RawCollection, collect, plan_lines
from .envelope import EnvelopeState
from .errors import CaptureError
from .normalize import build_payload, ensure_contract, finalize
from .readonly_guard import AuditLog, ReadonlyGuard, digest_text
from .redact import assert_no_leak, collect_identifiers, redact_payload
from .version_gate import (
    check_api_baseline,
    detect_version,
    ensure_minimum,
    record_baseline,
)

DEFAULT_CAPTURE_DIR = Path("out") / "capture"
REMOTE_NOTE = "远端沙箱不运行嘉立创 EDA 客户端；doctor / capture 必须在用户本机 Windows 执行。"


def build_client(args: Any, *, observer: Any = None) -> LcedaClient:
    return LcedaClient(
        executable=getattr(args, "lceda_exe", None),
        timeout=getattr(args, "timeout", None),
        observer=observer,
    )


def run_doctor(args: Any) -> int:
    print("JLC_PINLens doctor")
    print(f"运行环境：{REMOTE_NOTE}")
    client = build_client(args)
    executable = client.resolve_executable()
    print(f"客户端：已找到 {Path(executable).name}")

    sessions, session_env = _probe_sessions(client)
    version = detect_version(client, session_env)
    ensure_minimum(version.version)
    print(f"版本：{version.version}（来源：{version.source}）")
    _print_sessions(sessions)

    version_text = version.version or ""
    if args.record_baseline:
        path, baseline = record_baseline(
            client, baseline_dir=args.baseline_dir, version=version_text
        )
        print(f"已记录 API 基线：{path.as_posix()}（{len(baseline.apis)} 个接口，摘要 {baseline.digest}）")
    if args.check_api:
        diff, current = check_api_baseline(
            client=client, baseline_dir=args.baseline_dir, client_version=version_text
        )
        print(
            f"API 基线比对：通过（{len(current)} 个接口，基线 {diff.baseline_version}，"
            f"记录时间 {_baseline_recorded(args.baseline_dir, version_text)}）"
        )
    print("判定：通过")
    return 0


def run_capture(args: Any) -> int:
    out_dir = Path(args.out_dir)
    run_id = args.run_id or f"capture-{_timestamp()}"
    audit_path = Path(args.audit_dir or out_dir / "audit") / f"{run_id}.jsonl"

    if args.dry_run:
        _print_dry_run(args)
        return 0

    audit = AuditLog(audit_path, run_id=run_id, redaction=args.redaction)
    guard = ReadonlyGuard(
        audit=audit,
        project_file=args.project_file,
        allow_project_open=args.allow_project_open,
        project_uuid=args.project,
    )
    client = build_client(args, observer=guard.record_call)

    guard.start()
    session_env = client.session_list()
    sessions = parse_sessions(session_env)
    session_id = _select_session(sessions, args.session)
    _ensure_online(sessions)
    guard.record(
        "session_probe",
        count=len(sessions),
        online=sum(1 for session in sessions if session.is_online),
        unknown=sum(1 for session in sessions if session.mode == "UNKNOWN"),
        mode="ONLINE" if any(session.is_online for session in sessions) else "unverified",
        explicit_session=bool(session_id),
    )
    version = detect_version(client, session_env)
    ensure_minimum(version.version)
    print(f"客户端版本：{version.version}；会话：{len(sessions)} 个")

    raw = collect(
        client,
        project_uuid=args.project,
        guard=guard,
        sheet_tokens=tuple(args.sheet or ()),
        allow_project_open=args.allow_project_open,
        session=session_id,
    )
    hash_check = guard.finish()

    normalized = build_payload(raw, level=args.redaction)
    identifiers = collect_identifiers(normalized.payload)
    redacted = redact_payload(normalized.payload, args.redaction)
    if args.redaction == "L2":
        assert_no_leak(json.dumps(redacted, ensure_ascii=False, sort_keys=True), identifiers)
    payload = finalize(redacted)

    if args.redaction == "L2":
        ensure_contract(payload)
    else:
        print(
            f"注意：{args.redaction} 结果不是 L2，schema 只接受 L2；该文件禁止入库、禁止出网、禁止进入 review。"
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    fixture_id = str(payload["fixture"]["id"])
    snapshot_path = out_dir / f"{fixture_id}.snapshot.json"
    summary_path = out_dir / f"{fixture_id}.capture.json"
    notes = tuple(dict.fromkeys(raw.notes + normalized.notes))
    try:
        snapshot_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        summary_path.write_text(
            json.dumps(
                _summary(
                    run_id=run_id,
                    raw=raw,
                    snapshot_name=snapshot_path.name,
                    audit_name=audit_path.name,
                    hash_status=hash_check.status,
                    level=args.redaction,
                    notes=notes,
                    fixtures=payload,
                ),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    except OSError as error:
        raise CaptureError("E-501", f"快照写出失败：{error.strerror or error}") from error

    project = payload["project"]
    print(f"采集完成：{fixture_id}（{args.redaction}）")
    print(f"快照：{snapshot_path.as_posix()}")
    print(f"摘要：{summary_path.as_posix()}")
    print(f"审计：{audit_path.as_posix()}（{run_id}）")
    print(
        f"对象计数（仅本地显示，不写入入库文件）：图页 {len(project['sheets'])} / "
        f"器件 {len(project['components'])} / 网络 {len(project['nets'])}"
    )
    if hash_check.status == "unavailable":
        print(
            "只读校验：未提供 --project-file，前后哈希不可比；已记录 hash_check=unavailable，"
            "请人工确认工程未被修改。"
        )
    else:
        print(f"只读校验：工程文件哈希 {hash_check.status}")
    if normalized.notes or raw.notes:
        print("采集说明与缺口：")
        for note in dict.fromkeys(raw.notes + normalized.notes):
            print(f"  - {note}")
    return 0


def _print_dry_run(args: Any) -> None:
    print("JLC_PINLens capture（--dry-run：不执行任何客户端命令，不读取工程）")
    print(f"运行环境：{REMOTE_NOTE}")
    print(f"工程 UUID：{args.project}")
    print(f"图页：{'全部（由 sheet.list 决定）' if not args.sheet else ', '.join(args.sheet)}")
    print(f"脱敏级别：{args.redaction}")
    if args.allow_project_open:
        print("openProject：允许（显式 UUID + --allow-project-open）")
        print("  风险：打开工程可能丢失客户端未保存的变更，请先保存或改用工程副本。")
    else:
        print("openProject：拒绝（默认策略；不调用打开类接口）")
    if args.project_file:
        print("只读守卫：写入类调用一律拒绝；采集前后比对工程文件哈希")
    else:
        print("只读守卫：写入类调用一律拒绝；未提供 --project-file，前后哈希不可比")
    print("命令骨架：")
    for line in command_plan(args.lceda_exe):
        print(f"  {line}")
    print("采集步骤与接口候选模式（最终接口名由本机 doc api 清单解析）：")
    for line in plan_lines():
        print(line)
    print("不会写出快照与审计；去掉 --dry-run 后在本机执行。")


def _probe_sessions(client: LcedaClient) -> tuple[tuple[SessionInfo, ...], Any]:
    envelope = client.session_list()
    return parse_sessions(envelope), envelope


def _ensure_online(sessions: Sequence[SessionInfo]) -> None:
    if any(session.is_online for session in sessions):
        return
    if all(session.mode == "UNKNOWN" for session in sessions):
        print(
            "注意：未能从 session list 识别 ONLINE 状态，请人工确认客户端为 ONLINE 模式；"
            "审计记录 mode=unverified。"
        )
        return
    raise CaptureError(
        "E-104",
        "未识别到 ONLINE 模式会话，采集终止",
        hint="嘉立创 EDA 专业版需在 ONLINE 模式下运行；离线接口在 ONLINE 下不可用。",
    )


def _print_sessions(sessions: Sequence[SessionInfo]) -> None:
    online = sum(1 for session in sessions if session.is_online)
    unknown = sum(1 for session in sessions if session.mode == "UNKNOWN")
    if online:
        print(f"会话：{len(sessions)} 个（ONLINE {online} 个）")
    elif unknown == len(sessions):
        print(
            f"会话：{len(sessions)} 个（未能从 session list 识别 ONLINE 状态，"
            "请人工确认客户端处于 ONLINE 模式）"
        )
    else:
        raise CaptureError(
            "E-104",
            "会话存在但未识别到 ONLINE 模式",
            hint="嘉立创 EDA 专业版需在 ONLINE 模式下运行；离线接口在 ONLINE 下不可用，反之亦然。",
        )
    if unknown:
        print(f"提示：{unknown} 个会话状态未识别，不做猜测。")


def _select_session(sessions: Sequence[SessionInfo], requested: str | None) -> str | None:
    if requested:
        if all(session.id != requested for session in sessions):
            raise CaptureError(
                "E-104",
                "指定的 --session 不在 session list 返回中",
                hint="重新执行 doctor 查看会话数量，或省略 --session 使用当前活动会话。",
            )
        if any(session.mode == "OFFLINE" for session in sessions if session.id == requested):
            raise CaptureError("E-104", "指定会话为 OFFLINE，无法采集")
        return requested
    if len(sessions) > 1:
        raise CaptureError(
            "E-104",
            "存在多个客户端会话，请用 --session 指定",
            hint="多开客户端时无法确定工程所在会话；本工具不猜测。",
        )
    return None


def _summary(
    *,
    run_id: str,
    raw: RawCollection,
    snapshot_name: str,
    audit_name: str,
    hash_status: str,
    level: str,
    notes: Sequence[str],
    fixtures: Mapping[str, Any],
) -> dict[str, Any]:
    project = fixtures["project"]
    return {
        "run_id": run_id,
        "tool": "pinlens capture",
        "redaction_level": level,
        "snapshot": snapshot_name,
        "audit": audit_name,
        "hash_check": hash_status,
        "resolved_apis": dict(raw.resolved),
        "operations": [
            {
                "op": op.key,
                "api": op.api,
                "state": op.state,
                "subject_digest": digest_text(op.subject) if op.subject else "",
            }
            for op in raw.ops
        ],
        "empty_results": [
            op.key for op in raw.ops if op.state == EnvelopeState.EMPTY.value
        ],
        "notes": list(notes),
        "object_counts": {
            "sheets": len(project["sheets"]),
            "components": len(project["components"]),
            "nets": len(project["nets"]),
            "pins": sum(len(component["pins"]) for component in project["components"]),
        },
        "fixture_id": fixtures["fixture"]["id"],
    }


def _baseline_recorded(baseline_dir: str | Path, version: str) -> str:
    path = Path(baseline_dir) / f"{version}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "未知"
    return str(payload.get("recorded_at", "未知"))


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


__all__ = ["DEFAULT_CAPTURE_DIR", "build_client", "run_capture", "run_doctor"]
