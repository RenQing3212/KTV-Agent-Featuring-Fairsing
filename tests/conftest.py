"""测试公共夹具：每个测试用例使用独立的临时数据库。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """创建干净的临时库，导入完整曲库，但不写入演示演唱记录。"""
    monkeypatch.setenv("KTV_DB_PATH", str(tmp_path / "test.db"))

    from database.db import drop_all, init_db
    from database.init_data import bootstrap

    init_db()
    drop_all()
    bootstrap(demo=False)
    return tmp_path
