# -*- coding: utf-8 -*-
"""watchhair-10 · 甲轨（alpha）：缺窗整笔回滚，完成态与只读窗皆不动。

对应工单：
- 失败测甲：完成态在而只读窗空（旧半修假绿夹具必须挂红）。
- 甲方案：缺窗整笔回滚，完成态与只读窗皆不动；窗空则完成正式零增。
- 验收：完成条数不增；拒因在装校详情；只读窗零行；双完成不双窗。
"""
from __future__ import annotations

import pytest

from conftest import count_sql


READINGS = [1.20, 1.25, 1.18]


# ---------------------------------------------------------------------------
# 1) 正常路径：有静置序列才允许点完成，完成态与只读窗同账落账
# ---------------------------------------------------------------------------

def test_complete_with_readings_binds_status_and_window(make_balance):
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-OK-A", hair_no="HAIR-OK-A")
    result = freeze_svc.complete_balance(bal["id"], {"readings": READINGS}, actor="dispatcher")

    assert result["duplicate"] is False
    assert result["item"]["status"] == "已完成"
    assert result["lamp"]["ok"] is True
    assert result["lamp"]["lamp"] == "green"
    window = result["window"]
    assert window["bal_id"] == bal["id"]
    assert window["seq_count"] == 3
    assert [r["reading"] for r in window["rows"]] == READINGS

    assert count_sql("rest_window", "bal_id=?", (bal["id"],)) == 1
    assert count_sql("rest_window_row", "bal_id=?", (bal["id"],)) == 3
    # 完成条数（绑窗正式集合）= 1
    assert len(freeze_svc.eligible_balances()) == 1


def test_complete_with_staged_sequence_freezes_existing_rows(make_balance):
    """先在装校席登记静置序列，点完成时把暂存序列冻入只读窗。"""
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-STAGE-A")
    staged = freeze_svc.register_readings(bal["id"], [0.91, 0.93], actor="dispatcher")
    assert len(staged) == 2
    assert count_sql("rest_sequence", "bal_id=? AND status='暂存'", (bal["id"],)) == 2

    result = freeze_svc.complete_balance(bal["id"], {}, actor="dispatcher")
    assert result["item"]["status"] == "已完成"
    assert [r["reading"] for r in result["window"]["rows"]] == [0.91, 0.93]
    assert count_sql("rest_sequence", "bal_id=? AND status='已冻'", (bal["id"],)) == 2


# ---------------------------------------------------------------------------
# 2) 甲轨核心：空窗完成整笔回滚，完成条数零增，旁路留凭证
# ---------------------------------------------------------------------------

def test_empty_readings_complete_rolls_back_everything(make_balance):
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-EMPTY-A")
    before_completed = count_sql("balance_fit", "status='已完成'")
    before_total = count_sql("balance_fit")

    with pytest.raises(freeze_svc.FreezeError) as ei:
        freeze_svc.complete_balance(bal["id"], {"readings": []}, actor="dispatcher")
    assert "只读窗" in str(ei.value)
    assert ei.value.code == "freeze_window_empty"

    # 完成态不动
    fresh = freeze_svc._balance(bal["id"]) if hasattr(freeze_svc, "_balance") else None
    from services import balances_svc
    assert balances_svc.get_item(bal["id"])["status"] == "待校"
    # 只读窗零行 / 零窗头
    assert count_sql("rest_window", "bal_id=?", (bal["id"],)) == 0
    assert count_sql("rest_window_row", "bal_id=?", (bal["id"],)) == 0
    # 完成条数不增、总条数不增
    assert count_sql("balance_fit", "status='已完成'") == before_completed
    assert count_sql("balance_fit") == before_total

    # 完成意图沉入旁路凭证（乙轨分流），正式账零改
    intents = freeze_svc.list_intents(bal_id=bal["id"])
    assert len(intents) == 1
    assert intents[0]["verdict"] == "rejected_rollback"
    assert "只读窗" in (intents[0]["reason"] or "")


def test_missing_sequence_and_no_staging_also_rolls_back(make_balance):
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-NONE-A")
    with pytest.raises(freeze_svc.FreezeError):
        freeze_svc.complete_balance(bal["id"], None, actor="dispatcher")
    from services import balances_svc
    assert balances_svc.get_item(bal["id"])["status"] == "待校"
    assert count_sql("rest_window_row") == 0


# ---------------------------------------------------------------------------
# 3) 失败测甲：完成态在而只读窗空 —— 窗灯必须红，联查必须挂红
# ---------------------------------------------------------------------------

def test_windowless_completed_fixture_lamp_red(plant_windowless_completion):
    from services import freeze_svc

    bal = plant_windowless_completion("BAL-RED-A", "HAIR-RED-A")
    lamp = freeze_svc.lamp_of_balance(bal["id"])
    assert lamp["exists"] is True
    assert lamp["completed"] is True
    assert lamp["has_window"] is False
    assert lamp["ok"] is False
    assert lamp["lamp"] == "red"
    assert "完成有" in lamp["reason"] and "窗无" in lamp["reason"]

    rec = freeze_svc.reconcile()
    assert rec["ok"] is False
    red_ids = [r["bal_id"] for r in rec["red_windowless_completed"]]
    assert bal["id"] in red_ids
    # 原始完成态条数=1，但绑窗正式完成=0 —— 两套账分叉
    assert rec["accounts"]["completed_raw"] == 1
    assert rec["accounts"]["completed_bound"] == 0

    lamps = {l["bal_id"]: l for l in freeze_svc.balance_lamps()}
    assert lamps[bal["id"]]["lamp"] == "red"


def test_retrying_completion_on_red_fixture_is_rejected(plant_windowless_completion):
    """对『完成在、窗空』的脏记录再点完成，不得自动补窗冒充成功。"""
    from services import freeze_svc

    bal = plant_windowless_completion("BAL-RED-A2", "HAIR-RED-A2")
    with pytest.raises(freeze_svc.FreezeError) as ei:
        freeze_svc.complete_balance(bal["id"], {"readings": READINGS}, actor="dispatcher")
    assert ei.value.code == "windowless_completed"
    # 没有借重试造出第二窗/假绑定
    assert count_sql("rest_window", "bal_id=?", (bal["id"],)) == 0


# ---------------------------------------------------------------------------
# 4) HTTP 层：400 + 拒因在装校详情；只读账号不可写
# ---------------------------------------------------------------------------

def test_http_complete_empty_returns_400_and_reason_in_detail(wh_http, make_balance):
    token = wh_http["login"]()
    bal = make_balance(bal_no="BAL-HTTP-A")

    st, data = wh_http["call"](
        "POST", f"/api/balances/{bal['id']}/complete", {"readings": []}, token=token
    )
    assert st == 400, data
    assert "只读窗" in data["error"]
    assert data.get("code") == "freeze_window_empty"

    # 拒因可在装校详情（/api/balances/{id}/freeze）查到
    st, detail = wh_http["call"]("GET", f"/api/balances/{bal['id']}/freeze", token=token)
    assert st == 200, detail
    assert detail["item"]["status"] == "待校"
    assert detail["lamp"]["lamp"] == "off"
    assert detail["last_reject"] and "只读窗" in detail["last_reject"]["reason"]


def test_http_complete_success_and_detail_green(wh_http, make_balance):
    token = wh_http["login"]()
    bal = make_balance(bal_no="BAL-HTTP-OK")
    st, data = wh_http["call"](
        "POST", f"/api/balances/{bal['id']}/complete", {"readings": READINGS}, token=token
    )
    assert st == 200, data
    assert data["item"]["status"] == "已完成"
    assert data["lamp"]["ok"] is True

    st, detail = wh_http["call"]("GET", f"/api/balances/{bal['id']}/freeze", token=token)
    assert st == 200
    assert detail["lamp"]["lamp"] == "green"
    assert detail["window"]["seq_count"] == 3


def test_observer_cannot_complete(wh_http, make_balance):
    obs = wh_http["login"]("observer", "watchhair")
    bal = make_balance(bal_no="BAL-OBS-A")
    st, data = wh_http["call"](
        "POST", f"/api/balances/{bal['id']}/complete", {"readings": READINGS}, token=obs
    )
    assert st == 403, data
    assert count_sql("rest_window") == 0


def test_legacy_status_endpoint_completing_without_window_is_hardened(wh_http, make_balance):
    """旧完成口 POST /api/balances/{id}/status 拨『已完成』也必须捆窗。"""
    token = wh_http["login"]()
    bal = make_balance(bal_no="BAL-LEGACY-A")
    st, data = wh_http["call"](
        "POST", f"/api/balances/{bal['id']}/status", {"status": "已完成"}, token=token
    )
    assert st == 400, data
    assert "只读窗" in data["error"]
    from services import balances_svc
    assert balances_svc.get_item(bal["id"])["status"] == "待校"
    assert count_sql("rest_window", "bal_id=?", (bal["id"],)) == 0


# ---------------------------------------------------------------------------
# 5) 顺序双完成：幂等，不双窗
# ---------------------------------------------------------------------------

def test_sequential_double_complete_does_not_double_window(make_balance):
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-DBL-A")
    r1 = freeze_svc.complete_balance(bal["id"], {"readings": READINGS}, actor="d")
    r2 = freeze_svc.complete_balance(bal["id"], {"readings": READINGS}, actor="d")
    assert r1["duplicate"] is False
    assert r2["duplicate"] is True
    assert count_sql("rest_window", "bal_id=?", (bal["id"],)) == 1
    assert count_sql("rest_window_row", "bal_id=?", (bal["id"],)) == 3
    rec = freeze_svc.reconcile()
    assert rec["accounts"]["window_heads"] == 1
    assert rec["duplicate_windows"] == []
