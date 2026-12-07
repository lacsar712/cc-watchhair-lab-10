# -*- coding: utf-8 -*-
"""联读门闩 · 钟表游丝校准台。"""
from __future__ import annotations
from typing import Any
from db import connect
from services import freeze_svc


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "movements": conn.execute("SELECT * FROM movement_in ORDER BY id DESC LIMIT 8").fetchall(),
        "hairs": conn.execute("SELECT * FROM hairspring_pick ORDER BY id DESC LIMIT 8").fetchall(),
        "balances": conn.execute("SELECT * FROM balance_fit ORDER BY id DESC LIMIT 8").fetchall(),
        "isochrons": conn.execute("SELECT * FROM isochron_test ORDER BY id DESC LIMIT 8").fetchall(),
        "positions": conn.execute("SELECT * FROM position_test ORDER BY id DESC LIMIT 8").fetchall(),
        "temps": conn.execute("SELECT * FROM temp_comp ORDER BY id DESC LIMIT 8").fetchall(),
        "rates": conn.execute("SELECT * FROM rate_run ORDER BY id DESC LIMIT 8").fetchall(),
        "certs": conn.execute("SELECT * FROM final_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    # watchhair-10：静置只读窗冻结账联查（完成态 × 只读窗账实）
    freeze = {
        "title": "静置只读窗",
        "reconcile": freeze_svc.reconcile(),
        "todo": freeze_svc.isochron_todo(),
        "windows": freeze_svc.windows_appendix(limit=20),
    }
    checks.append({
        "title": "rest_window",
        "ok": bool(freeze["reconcile"]["ok"]),
        "detail": freeze["reconcile"]["summary_zh"] + (f" · 引用={ref}" if ref else ""),
    })
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "freeze": freeze,
        "readiness": {
            "summary_zh": "联读齐套概览：静置只读窗与完成态捆死对账（watchhair-10 冻结切口）",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    # 冻结红账：完成有、窗无 / 窗空 / 倒挂 / 双窗 —— 装校席与等时册同拒
    rec = snap["freeze"]["reconcile"]
    for r in rec["red_windowless_completed"]:
        items.append({"kind": "冻结红账", "ref": "rest_window",
                      "text": f"{r['bal_no']}（id={r['bal_id']}）{r['reason']}"})
    for r in rec["red_orphan_window"]:
        items.append({"kind": "冻结红账", "ref": "rest_window",
                      "text": f"窗 {r['window_no']} 账实倒挂：{r.get('balance_status')}"})
    for r in rec["red_empty_window"]:
        items.append({"kind": "冻结红账", "ref": "rest_window",
                      "text": f"窗 {r['window_no']} 窗行零行，不得视为已冻"})
    for d in rec["duplicate_windows"]:
        items.append({"kind": "冻结红账", "ref": "rest_window",
                      "text": f"重复只读窗：{d}"})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '钟表游丝校准台', "triage": t, "chain": '机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签', "rules": rules_bundle()}
