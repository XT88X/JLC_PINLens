"""测试替身：完全不调用真实嘉立创 EDA 客户端，也不读取任何真实工程。

会话结构按本机实测的 ``session list`` 输出构造：``sessionId`` / ``renderId`` /
``status`` / ``headless`` / ``origin`` / ``path`` / ``title``。sessionId 与标题
均为假值，不使用任何真实会话或工程名称。
"""

import json
from types import SimpleNamespace

from pinlens.capture.cli_client import ClientCommand, CommandResult
from pinlens.capture.envelope import parse_envelope

FAKE_SESSION_ID = "session-fake-0001"
FAKE_SESSION_ID_2 = "session-fake-0002"


def session_entry(
    session_id=FAKE_SESSION_ID,
    version="4.1.126",
    *,
    status="alive",
    title_prefix="demo-project",
    headless=False,
):
    return {
        "sessionId": session_id,
        "renderId": 2,
        "status": status,
        "headless": headless,
        "origin": "user",
        "path": None,
        "title": f"{title_prefix} | 嘉立创EDA(专业版) - V{version}",
    }


def envelope(value, *, ok=True):
    return parse_envelope(json.dumps({"ok": ok, "value": value}, ensure_ascii=False))


def envelope_text(value, *, ok=True):
    return json.dumps({"ok": ok, "value": value}, ensure_ascii=False)


class QueueRunner:
    """按队列返回预设 stdout / returncode，并记录 argv。"""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, argv, timeout):
        self.calls.append((tuple(argv), timeout))
        item = self.outputs.pop(0) if self.outputs else {"stdout": envelope_text([])}
        if isinstance(item, str):
            item = {"stdout": item}
        if isinstance(item, BaseException):
            raise item
        return SimpleNamespace(
            returncode=item.get("returncode", 0),
            stdout=item.get("stdout", ""),
            stderr=item.get("stderr", ""),
        )


class ScriptedClient:
    """命令级替身：session list、doc api、invoke 都按预设返回。"""

    name = "scripted"

    def __init__(self, *, version="4.1.126", sessions=None, apis=None, responses=None):
        self.version = version
        self.sessions = (
            sessions if sessions is not None else [session_entry(version=version)]
        )
        self.apis = apis or []
        self.responses = list(responses or [])
        self.invocations = []
        self.session_calls = 0
        self.doc_calls = 0
        self.observer = None
        self.on_invoke = None

    def build_client(self, args, *, observer=None):  # 便于 monkeypatch 注入
        self.observer = observer
        return self

    def resolve_executable(self):
        return "/opt/fake/lceda-pro"

    def session_list(self):
        self.session_calls += 1
        self._notify("lceda-pro session list")
        return envelope(self.sessions)

    def doc_api(self, name=None):
        self.doc_calls += 1
        self._notify("lceda-pro doc api")
        return envelope(self.apis)

    def invoke(self, script, *, session=None):
        assert session, "invoke 必须显式携带 session"
        self.invocations.append({"script": script, "session": session})
        if self.on_invoke is not None:
            self.on_invoke(script, session)
        self._notify("lceda-pro invoke --ext-uuid eda")
        if not self.responses:
            raise AssertionError("invoke 次数超出预期")
        item = self.responses.pop(0)
        if isinstance(item, dict) and set(item) == {"ok", "value"}:
            return parse_envelope(json.dumps(item, ensure_ascii=False))
        return envelope(item)

    def _notify(self, label):
        if self.observer is None:
            return
        result = CommandResult(
            command=ClientCommand(("lceda-pro",)), returncode=0, stdout="", stderr=""
        )
        self.observer(label, result)


SYNTHETIC_APIS = [
    "test.project.getInfo",
    "test.sch.sheet.list",
    "test.sch.component.list",
    "test.sch.pin.list",
    "test.sch.net.list",
]

SYNTHETIC_PROJECT = {"id": "PRJ-TEST-9001", "name": "测试采集工程"}

SYNTHETIC_SHEETS = [
    {"id": "sheet-token-a", "name": "主图页"},
]

SYNTHETIC_COMPONENTS = [
    {"id": "comp-token-u1", "ref": "U1", "kind": "ic", "attributes": {"mpn": "TEST-MPN-A"}},
    {"id": "comp-token-j1", "ref": "J1", "kind": "connector", "attributes": {"package": "HDR-4"}},
]

SYNTHETIC_PINS = {
    "comp-token-u1": [
        {"number": "1", "name": "VDD", "net": "N_VDD"},
        {"number": "2", "name": "GND", "net": "N_GND"},
        {"number": "3", "name": "TX", "functions": ["uart_tx"], "net": "N_TX"},
        {"number": "4", "name": "RX", "functions": ["uart_rx"]},
    ],
    "comp-token-j1": [
        {"number": "1", "name": "P1", "net": "N_TX"},
        {"number": "2", "name": "P2", "net": "N_GND"},
    ],
}

SYNTHETIC_NETS = [
    {"name": "N_VDD", "pins": [{"component": "U1", "pin": "1"}]},
    {"name": "N_GND", "pins": [{"component": "U1", "pin": "2"}, {"component": "J1", "pin": "2"}]},
    {"name": "N_TX", "pins": [{"component": "U1", "pin": "3"}, {"component": "J1", "pin": "1"}]},
]


def synthetic_responses():
    """collect 的 invoke 顺序：project.meta → sheet.list → component.list → pin.list ×2 → net.list。"""

    return [
        dict(SYNTHETIC_PROJECT),
        list(SYNTHETIC_SHEETS),
        list(SYNTHETIC_COMPONENTS),
        list(SYNTHETIC_PINS["comp-token-u1"]),
        list(SYNTHETIC_PINS["comp-token-j1"]),
        list(SYNTHETIC_NETS),
    ]


UNKNOWN_FLAG_RESPONSE = json.dumps(
    {
        "ok": False,
        "error": {"code": "UNKNOWN_FLAG", "message": "Unknown global flag: --version"},
    },
    ensure_ascii=False,
)
