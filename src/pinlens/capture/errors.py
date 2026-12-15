"""采集阶段错误代码与退出码。

退出码与 K1 的 ``pinlens review`` 共用同一数值空间（0 通过、4 输入错误），
采集专用失败从 5 开始：

| 退出码 | 含义 |
|---|---|
| 5 | 客户端不可用：未安装、未启动、非 ONLINE、版本过低 |
| 6 | 只读守卫失败：写入类调用被拒、脱敏泄漏、工程哈希变化 |
| 7 | 采集契约失败：非 JSON、``ok=false``、``value`` 业务失败、空数组、结构不符 |
| 8 | API 基线失败：基线缺失或与当前客户端不一致 |
"""

from enum import Enum


class CaptureExit(int, Enum):
    OK = 0
    INPUT_ERROR = 4
    CLIENT_ERROR = 5
    GUARD_ERROR = 6
    CONTRACT_ERROR = 7
    BASELINE_ERROR = 8


CODE_EXIT: dict[str, CaptureExit] = {
    "E-101": CaptureExit.CLIENT_ERROR,
    "E-102": CaptureExit.CLIENT_ERROR,
    "E-103": CaptureExit.CLIENT_ERROR,
    "E-104": CaptureExit.CLIENT_ERROR,
    "E-105": CaptureExit.INPUT_ERROR,
    "E-106": CaptureExit.INPUT_ERROR,
    "E-201": CaptureExit.CONTRACT_ERROR,
    "E-202": CaptureExit.CONTRACT_ERROR,
    "E-203": CaptureExit.CONTRACT_ERROR,
    "E-204": CaptureExit.CONTRACT_ERROR,
    "E-205": CaptureExit.CONTRACT_ERROR,
    "E-301": CaptureExit.BASELINE_ERROR,
    "E-302": CaptureExit.BASELINE_ERROR,
    "E-303": CaptureExit.BASELINE_ERROR,
    "E-401": CaptureExit.GUARD_ERROR,
    "E-402": CaptureExit.GUARD_ERROR,
    "E-403": CaptureExit.GUARD_ERROR,
    "E-404": CaptureExit.GUARD_ERROR,
    "E-501": CaptureExit.CONTRACT_ERROR,
}


class CaptureError(Exception):
    """采集失败：``code`` 是稳定错误码，``hint`` 是给用户的可执行建议。"""

    def __init__(self, code: str, message: str, *, hint: str = "") -> None:
        self.code = code
        self.message = message
        self.hint = hint
        super().__init__(f"{code} {message}")

    @property
    def exit_code(self) -> CaptureExit:
        return CODE_EXIT.get(self.code, CaptureExit.CONTRACT_ERROR)

    def report(self) -> str:
        text = f"{self.code} {self.message}"
        if self.hint:
            text += f"\n处理建议：{self.hint}"
        return text
