"""共享夹具：只使用 L2 合成快照，不读取 private/，不访问网络。"""

import copy
import json
from pathlib import Path

import pytest

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic-min" / "snapshot.json"


@pytest.fixture
def snapshot_path() -> Path:
    return FIXTURE_PATH


@pytest.fixture
def payload() -> dict:
    return copy.deepcopy(json.loads(FIXTURE_PATH.read_text(encoding="utf-8")))
