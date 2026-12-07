# -*- coding: utf-8 -*-
"""watchhair-10 冻结切口 · 测试共享夹具。

纪律：先写复现（红），再改完成口（绿）。
每个用例使用独立临时库，并把 db 模块在导入期绑定的 DB_PATH 重指到临时目录，
保证三个 freeze 测试文件同进程联跑时库与用例一一对应。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture
def wh_db(tmp_path, monkeypatch):
    """独立 WATCHHAIR_DATA 临时库，建好 schema 与登录用户。

    本容器 /tmp(overlay) 上 sqlite 建库单次约 3s（沙箱文件层放大 fsync），
    而 /dev/shm(tmpfs) 为毫秒级；测试库用后即弃，故落在 /dev/shm。
    """
    import shutil
    import uuid
    data = Path("/dev/shm") / f"wh-pytest-{uuid.uuid4().hex[:12]}"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("WATCHHAIR_DATA", str(data))
    monkeypatch.setenv("LAB_FRONTEND", str(FRONTEND))

    import db
    db.DATA = data
    db.DB_PATH = data / "watchhair.sqlite3"
    db.ensure_db()

    from auth import ensure_users
    ensure_users()
    yield data
    shutil.rmtree(data, ignore_errors=True)


@pytest.fixture
def wh_http(wh_db):
    """通过框架无关的 http_core.handle 走完整路由/鉴权/JSON 层。"""
    import http_core

    def call(method, path, body=None, token=None):
        headers: dict[str, str] = {}
        cookies: dict[str, str] = {}
        if token:
            headers["X-Watchhair-Token"] = token
            cookies["watchhair_session"] = token
        st, raw, _ct, _setc, _delc, _redir = http_core.handle(
            method, path, body or {}, cookies, headers
        )
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = {"_raw": raw.decode("utf-8", "replace")}
        return st, data

    def login(username: str = "dispatcher", password: str = "watchhair") -> str:
        st, data = call("POST", "/api/login", {"username": username, "password": password})
        assert st == 200, data
        return data["token"]

    return {"call": call, "login": login}


@pytest.fixture
def make_balance(wh_db):
    """经摆轮装校席正式写口造一条摆轮记录。"""
    from services import balances_svc

    def _make(bal_no: str = "BAL-T1", hair_no: str = "HAIR-T1",
              amp_deg: float = 180.0, status: str = "待校",
              actor: str = "tester") -> dict:
        return balances_svc.create_item(
            {
                "bal_no": bal_no,
                "hair_no": hair_no,
                "amp_deg": amp_deg,
                "status": status,
                "note": "freeze-fixture",
            },
            actor,
        )

    return _make


@pytest.fixture
def plant_windowless_completion(wh_db):
    """旧半修/假绿夹具：只把完成态拨成『已完成』，静置只读窗零行。

    用裸 SQL 模拟修复前的完成口行为（或历史脏数据）——
    这正是工单要求先挂红的『完成态在而只读窗空』。
    """
    import db
    from services import balances_svc

    def _plant(bal_no: str = "BAL-RED-A", hair_no: str = "HAIR-RED-A") -> dict:
        item = balances_svc.create_item(
            {
                "bal_no": bal_no,
                "hair_no": hair_no,
                "amp_deg": 190.0,
                "status": "待校",
                "note": "legacy-half-fix",
            },
            "planter",
        )
        with db.connect() as conn:
            conn.execute(
                "UPDATE balance_fit SET status='已完成', updated_at=? WHERE id=?",
                (db.now_iso(), item["id"]),
            )
            conn.commit()
        return balances_svc.get_item(item["id"])

    return _plant


def count_sql(table: str, where: str = "", params: tuple = ()) -> int:
    """测试辅助：直接数表行（表名来自本模块受控常量，不接受外部拼接）。"""
    import db
    sql = f"SELECT COUNT(*) AS c FROM {table}"
    if where:
        sql += f" WHERE {where}"
    with db.connect() as conn:
        return int(conn.execute(sql, params).fetchone()["c"])
