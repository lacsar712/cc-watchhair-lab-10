# -*- coding: utf-8 -*-
"""watchhair-10 · 乙轨（beta）：等时改读只读窗集合，无窗完成不得刷成可测等时。

对应工单：
- 失败测乙：isochrons 把无窗完成刷成可测等时（假绿落等时册）。
- 乙方案：完成意图沉旁路凭证双轨分流，正式零改；升正后等时改读只读窗集合；
  未冻序列沉入只读归档层；下游两套读集合分叉。
- 装校列表、只读窗附页、等时待办同拒。
"""
from __future__ import annotations

import pytest

from conftest import count_sql

READINGS_A = [2.01, 2.04, 2.00]


def _complete_good(freeze_svc, make_balance, bal_no, hair_no=None, readings=None):
    bal = make_balance(bal_no=bal_no, hair_no=hair_no or ("HAIR-" + bal_no))
    res = freeze_svc.complete_balance(bal["id"], {"readings": readings or READINGS_A}, actor="dispatcher")
    assert res["lamp"]["ok"] is True
    return bal, res


# ---------------------------------------------------------------------------
# 1) 等时待办只读只读窗集合
# ---------------------------------------------------------------------------

def test_isochron_todo_reads_only_frozen_window_set(make_balance, plant_windowless_completion):
    from services import freeze_svc

    good, res = _complete_good(freeze_svc, make_balance, "BAL-BETA-OK")
    red = plant_windowless_completion("BAL-BETA-RED", "HAIR-BETA-RED")
    plain = make_balance(bal_no="BAL-BETA-PLAIN")  # 未完成、无窗

    todo = freeze_svc.isochron_todo()
    todo_bals = {i["bal_no"] for i in todo["items"]}
    assert todo_bals == {"BAL-BETA-OK"}
    item = todo["items"][0]
    assert item["window_no"] == res["window"]["window_no"]
    assert item["readings"] == READINGS_A
    assert item["seq_count"] == 3

    blocked_bals = {b["bal_no"] for b in todo["blocked"]}
    assert "BAL-BETA-RED" in blocked_bals
    red_block = next(b for b in todo["blocked"] if b["bal_no"] == "BAL-BETA-RED")
    assert "只读窗空" in red_block["reason"] or "窗无" in red_block["reason"]

    # 未完成无窗的普通摆轮既不在待办也不算红账（只是尚未到工序）
    assert "BAL-BETA-PLAIN" not in todo_bals


def test_http_isochron_todo_endpoint(wh_http, make_balance, plant_windowless_completion):
    from services import freeze_svc
    token = wh_http["login"]()
    _complete_good(freeze_svc, make_balance, "BAL-BETA-HTTP-OK")
    plant_windowless_completion("BAL-BETA-HTTP-RED")

    st, data = wh_http["call"]("GET", "/api/freeze/todo", token=token)
    assert st == 200, data
    assert {i["bal_no"] for i in data["items"]} == {"BAL-BETA-HTTP-OK"}
    assert any(b["bal_no"] == "BAL-BETA-HTTP-RED" for b in data["blocked"])


# ---------------------------------------------------------------------------
# 2) 失败测乙：等时册把无窗完成刷成可测等时 —— 服务层与 HTTP 同拒
# ---------------------------------------------------------------------------

def test_isochrons_service_rejects_windowless_completion(plant_windowless_completion):
    from services import isochrons_svc, freeze_svc

    red = plant_windowless_completion("BAL-ISO-RED", "HAIR-ISO-RED")
    with pytest.raises(freeze_svc.FreezeError) as ei:
        isochrons_svc.create_item(
            {"iso_no": "ISO-RED-1", "bal_no": red["bal_no"],
             "delta_s": 0.37, "status": "待测", "note": "试图刷等时"},
            "isochron-clerk",
        )
    assert "只读窗" in str(ei.value)
    assert count_sql("isochron_test", "iso_no='ISO-RED-1'") == 0


def test_http_isochrons_create_rejects_windowless_completion(wh_http, plant_windowless_completion):
    token = wh_http["login"]()
    red = plant_windowless_completion("BAL-ISO-HTTP-RED")
    st, data = wh_http["call"](
        "POST", "/api/isochrons",
        {"iso_no": "ISO-HTTP-RED", "bal_no": red["bal_no"],
         "delta_s": 0.42, "status": "待测"},
        token=token,
    )
    assert st == 400, data
    assert "只读窗" in data["error"]
    assert count_sql("isochron_test", "iso_no='ISO-HTTP-RED'") == 0


def test_isochrons_accepts_bal_with_frozen_window(make_balance):
    from services import isochrons_svc, freeze_svc

    good, _ = _complete_good(freeze_svc, make_balance, "BAL-ISO-OK")
    iso = isochrons_svc.create_item(
        {"iso_no": "ISO-OK-1", "bal_no": good["bal_no"],
         "delta_s": 0.12, "status": "已完成", "note": "读只读窗序列"},
        "isochron-clerk",
    )
    assert iso["bal_no"] == "BAL-ISO-OK"
    assert count_sql("isochron_test", "bal_no=?", (good["bal_no"],)) == 1


# ---------------------------------------------------------------------------
# 3) 两套读集合分叉：原始完成态含假绿，正式下游集合不含
# ---------------------------------------------------------------------------

def test_two_read_sets_diverge(make_balance, plant_windowless_completion):
    from services import balances_svc, freeze_svc

    _complete_good(freeze_svc, make_balance, "BAL-DIVERGE-OK")
    plant_windowless_completion("BAL-DIVERGE-RED")

    raw_by_status = balances_svc.summarize()["by_status"]
    assert raw_by_status.get("已完成") == 2  # 一个真绑窗 + 一个半修假绿

    formal = freeze_svc.eligible_balances()
    assert [b["bal_no"] for b in formal] == ["BAL-DIVERGE-OK"]

    rec = freeze_svc.reconcile()
    assert rec["accounts"]["completed_raw"] == 2
    assert rec["accounts"]["completed_bound"] == 1
    assert len(rec["red_windowless_completed"]) == 1


# ---------------------------------------------------------------------------
# 4) 乙轨旁路凭证 + 未冻序列归档 + 升正
# ---------------------------------------------------------------------------

def test_rejected_intent_then_promote_after_real_window(make_balance):
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-PROMOTE")
    # 第一次点完成：空窗被拒，意图沉旁路凭证
    with pytest.raises(freeze_svc.FreezeError):
        freeze_svc.complete_balance(bal["id"], {"readings": []}, actor="dispatcher")
    intents = freeze_svc.list_intents(bal_id=bal["id"])
    assert len(intents) == 1 and intents[0]["verdict"] == "rejected_rollback"

    # 升正：补齐静置序列并正式冻窗
    res = freeze_svc.complete_balance(bal["id"], {"readings": READINGS_A}, actor="dispatcher")
    assert res["lamp"]["ok"] is True

    promoted = freeze_svc.list_intents(bal_id=bal["id"])
    verdicts = {i["verdict"] for i in promoted}
    assert "promoted" in verdicts
    todo = freeze_svc.isochron_todo()
    assert any(i["bal_no"] == "BAL-PROMOTE" for i in todo["items"])


def test_unfrozen_staged_sequence_sinks_to_archive(make_balance):
    from services import freeze_svc

    bal = make_balance(bal_no="BAL-ARCHIVE")
    freeze_svc.register_readings(bal["id"], [3.1, 3.2], actor="clerk")
    assert count_sql("rest_archive") == 0

    moved = freeze_svc.sink_unfrozen_to_archive()
    assert moved >= 1
    archives = freeze_svc.list_archive()
    assert any(a["kind"] == "unfrozen_sequence" and a["bal_no"] == "BAL-ARCHIVE" for a in archives)
    # 归档层只读留痕；等时待办仍不认
    assert all(i["bal_no"] != "BAL-ARCHIVE" for i in freeze_svc.isochron_todo()["items"])


# ---------------------------------------------------------------------------
# 5) 只读窗附页与检定闸联读都必须带上冻结账
# ---------------------------------------------------------------------------

def test_windows_appendix_lists_rows_and_lamps(make_balance, plant_windowless_completion):
    from services import freeze_svc

    _complete_good(freeze_svc, make_balance, "BAL-APPENDIX-OK")
    plant_windowless_completion("BAL-APPENDIX-RED")

    appendix = freeze_svc.windows_appendix()
    ok_win = next(w for w in appendix if w["bal_no"] == "BAL-APPENDIX-OK")
    assert ok_win["seq_count"] == 3 and len(ok_win["rows"]) == 3
    assert ok_win["lamp"]["ok"] is True
    # 无窗假绿不出窗页，但出现在联查红账里
    assert all(w["bal_no"] != "BAL-APPENDIX-RED" for w in appendix)
    rec = freeze_svc.reconcile()
    assert any(r["bal_no"] == "BAL-APPENDIX-RED" for r in rec["red_windowless_completed"])


def test_hair_gate_snapshot_carries_freeze_block(make_balance, plant_windowless_completion):
    from services import freeze_svc
    from services import hair_gate

    _complete_good(freeze_svc, make_balance, "BAL-GATE-OK")
    plant_windowless_completion("BAL-GATE-RED")

    snap = hair_gate.snapshot(ref="beta")
    assert "freeze" in snap
    assert snap["freeze"]["reconcile"]["accounts"]["completed_bound"] == 1
    # 规则册在同一调用链上不得再因 f-string 变量崩溃
    board = hair_gate.board()
    assert board["title"]
    triage = hair_gate.triage()
    assert "count" in triage
    # 红账进入阻断队列（检定闸同拒）
    assert any(i["ref"] == "rest_window" or "只读窗" in i["text"] or "窗无" in i["text"]
               for i in triage["items"])
