# -*- coding: utf-8 -*-
"""watchhair-10 · 争用轨（race）：同游丝批双完成并发。

对应工单：
- 争用失败测：同游丝批双完成（并发双请求）。
- 验收：双完成不双窗；完成条数不增；并发下恰好一个窗头、一组窗行。
- 并发双请求脚本见 scripts/wh_freeze_concurrency.py（真 HTTP + 线程屏障）。
"""
from __future__ import annotations

import threading

import pytest

from conftest import count_sql

READINGS = [1.77, 1.81, 1.79, 1.80]


def _run_concurrent(targets, worker):
    """targets: 传给每个 worker 的参数列表；返回 (results, errors)。"""
    barrier = threading.Barrier(len(targets), timeout=15)
    results: list = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _wrap(arg):
        barrier.wait()
        try:
            out = worker(arg)
            with lock:
                results.append(out)
        except BaseException as exc:  # noqa: BLE001 - 测试要收集所有线程异常
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=_wrap, args=(t,), daemon=True) for t in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "并发线程超时未结束"
    return results, errors


# ---------------------------------------------------------------------------
# 1) 同一摆轮：服务层并发双完成 —— 一个窗，另一个幂等认领
# ---------------------------------------------------------------------------

def test_concurrent_double_complete_same_balance_one_window(make_balance):
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-RACE-ONE", hair_no="HAIR-RACE-BATCH-1")
    bid = bal["id"]

    def worker(_):
        return freeze_svc.complete_balance(
            bid, {"readings": READINGS}, actor="race-dispatcher"
        )

    results, errors = _run_concurrent([0, 1], worker)
    assert errors == [], [repr(e) for e in errors]
    assert len(results) == 2
    assert sum(1 for r in results if r["duplicate"]) == 1
    assert all(r["item"]["status"] == "已完成" for r in results)

    assert count_sql("rest_window", "bal_id=?", (bid,)) == 1
    assert count_sql("rest_window_row", "bal_id=?", (bid,)) == len(READINGS)
    assert count_sql("balance_fit", "id=? AND status='已完成'", (bid,)) == 1

    rec = freeze_svc.reconcile()
    assert rec["accounts"]["window_heads"] == 1
    assert rec["duplicate_windows"] == []
    lamps = {l["bal_id"]: l for l in freeze_svc.balance_lamps()}
    assert lamps[bid]["lamp"] == "green"


# ---------------------------------------------------------------------------
# 2) 同一摆轮：经 http_core 并发双请求（路由/鉴权/JSON 全链路 + sqlite 锁）
# ---------------------------------------------------------------------------

def test_concurrent_http_double_complete_single_window(wh_http, make_balance):
    token = wh_http["login"]()
    bal = make_balance(bal_no="BAL-RACE-HTTP", hair_no="HAIR-RACE-BATCH-HTTP")
    path = f"/api/balances/{bal['id']}/complete"
    body = {"readings": READINGS}

    def worker(_):
        return wh_http["call"]("POST", path, body, token=token)

    results, errors = _run_concurrent([0, 1], worker)
    assert errors == [], [repr(e) for e in errors]
    statuses = sorted(st for st, _data in results)
    assert statuses == [200, 200], results
    dups = sum(1 for _st, data in results if data.get("duplicate") is True)
    assert dups == 1, results

    assert count_sql("rest_window", "bal_id=?", (bal["id"],)) == 1
    assert count_sql("rest_window_row", "bal_id=?", (bal["id"],)) == len(READINGS)
    st, rec = wh_http["call"]("GET", "/api/freeze/reconcile", token=token)
    assert st == 200 and rec["ok"] is True


# ---------------------------------------------------------------------------
# 3) 同游丝批：两条摆轮记录共享 hair_no 并发完成 —— 各一窗，批账不串
# ---------------------------------------------------------------------------

def test_same_hair_batch_two_balances_each_one_window(make_balance):
    from services import freeze_svc

    b1 = make_balance(bal_no="BAL-RACE-B1", hair_no="HAIR-BATCH-SAME")
    b2 = make_balance(bal_no="BAL-RACE-B2", hair_no="HAIR-BATCH-SAME")

    def worker(bal):
        return freeze_svc.complete_balance(
            bal["id"], {"readings": READINGS}, actor="race-batch"
        )

    results, errors = _run_concurrent([b1, b2], worker)
    assert errors == [], [repr(e) for e in errors]
    assert len(results) == 2
    assert all(r["duplicate"] is False for r in results)

    assert count_sql("rest_window") == 2
    assert count_sql("rest_window_row") == 2 * len(READINGS)
    # 窗号互不相同，且都挂在同一游丝批下
    with __import__("db").connect() as conn:
        wins = conn.execute(
            "SELECT window_no, bal_id, hair_no FROM rest_window ORDER BY bal_id"
        ).fetchall()
    assert [w["hair_no"] for w in wins] == ["HAIR-BATCH-SAME", "HAIR-BATCH-SAME"]
    assert len({w["window_no"] for w in wins}) == 2
    assert {w["bal_id"] for w in wins} == {b1["id"], b2["id"]}

    rec = freeze_svc.reconcile()
    assert rec["accounts"]["completed_bound"] == 2
    assert rec["red_windowless_completed"] == []


# ---------------------------------------------------------------------------
# 4) 并发冲击下唯一约束兜底：直接制造同 bal_id 双窗写入必被拒（不允许双窗落库）
# ---------------------------------------------------------------------------

def test_unique_constraint_forbids_duplicate_window(make_balance):
    import sqlite3
    import db
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-RACE-UNIQ")
    freeze_svc.complete_balance(bal["id"], {"readings": [1.0, 2.0]}, actor="d")
    wno = freeze_svc.window_of_balance(bal["id"])["window_no"]
    with pytest.raises(sqlite3.IntegrityError):
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO rest_window(window_no, bal_id, bal_no, hair_no, seq_count, "
                "status, source, actor, frozen_at, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("RW-FORGE-DUP", bal["id"], bal["bal_no"], bal["hair_no"], 0,
                 "已冻", "forge", "t", db.now_iso(), db.now_iso()),
            )
            conn.commit()
    # 原窗不受影响
    assert count_sql("rest_window", "bal_id=?", (bal["id"],)) == 1
    assert wno
