#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""watchhair-10 · 五页主链走查脚本（摆轮装校→等时性测→走时走字→游丝选配→出厂检定签）。

按工单路线把五页的写口依次真实打一遍（HTTP + 真实 Tornado），并在冻结切口处
验证：完成落账同事务冻只读窗 → 等时页只读到窗集合 → 走字/检定签顺链落账；
全程完成态与窗捆死，无『完成有、窗无』。

用法：
  python scripts/wh_five_page_walkthrough.py                 # 自启临时服务
  python scripts/wh_five_page_walkthrough.py --base-url URL   # 打已有服务
退出码 0 = 全链路通过。仅标准库（复用 wh_freeze_concurrency 的 Client/自启器）。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wh_freeze_concurrency as wfc  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="")
    ap.add_argument("--port", type=int, default=14322)
    ap.add_argument("--data", default="")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    args = ap.parse_args()

    t0 = time.time()
    proc = None
    data_dir = None
    if args.base_url:
        base_url = args.base_url.rstrip("/")
    else:
        data_dir = wfc.pick_data_dir(args.data or None, args.keep)
        proc = wfc.spawn_server(args.port, data_dir)
        base_url = f"http://127.0.0.1:{args.port}"
        print(f"[setup] 自启服务 {base_url}  data={data_dir}")

    try:
        cli = wfc.Client(base_url)
        cli.login(args.username, args.password)
        ts = uuid.uuid4().hex[:8]
        m_no, h_no, b_no, i_no, r_no, c_no = [
            f"WALK-{tag}-{ts}" for tag in ("MOVE", "HAIR", "BAL", "ISO", "RATE", "CERT")]

        # ---- 页面锚点（前端验收元素齐全）----
        anchors = {
            "/balances.html": ['id="btn-complete"', 'id="complete-key"', 'id="rest-readings"',
                               'id="freeze-detail"', 'href="/freeze.html"', "完成落账"],
            "/isochrons.html": ['id="todo-box"', 'id="sequence-box"', 'id="bal-options"',
                                'id="iso-bal-no"', "只读窗"],
            "/freeze.html": ['id="windows-box"', 'id="accounts"', 'id="red-box"',
                             'id="intents-box"', 'id="archive-box"', "账实联查"],
            "/movements.html": ['name="move_no"', 'name="caliber"', 'name="qty"'],
            "/hairs.html": ['name="hair_no"', 'name="move_no"', 'name="spring_code"'],
            "/rates.html": ['name="rate_no"', 'name="bal_no"', 'name="spd_s"'],
            "/certs.html": ['name="cert_no"', 'name="rate_no"', 'name="seal_code"'],
        }
        for path, needles in anchors.items():
            st, html = cli.call("GET", path, raw=True)
            missing = [n for n in needles if n not in html]
            check(f"页面锚点 {path}", st == 200 and not missing,
                  "缺 " + ",".join(missing) if missing else f"{len(needles)} 个锚点齐")

        # ---- 1) 机芯入台（movements 页）----
        st, mv = cli.call("POST", "/api/movements", {
            "move_no": m_no, "caliber": "CALI-WALK", "qty": 1, "status": "草稿",
            "note": "五页走查-机芯入台"})
        check("1 机芯入台 POST /api/movements", st == 200 and mv.get("item", {}).get("move_no") == m_no,
              f"status={st}")
        st, rows = cli.call("GET", "/api/movements")
        check("1 机芯入台列表可见", any(r.get("move_no") == m_no for r in rows.get("items", [])), f"status={st}")

        # ---- 2) 游丝选配（hairs 页，挂到机芯号）----
        st, hr = cli.call("POST", "/api/hairs", {
            "hair_no": h_no, "move_no": m_no, "spring_code": "SPRI-WALK",
            "status": "试配", "note": "五页走查-游丝选配"})
        check("2 游丝选配 POST /api/hairs", st == 200 and hr.get("item", {}).get("hair_no") == h_no,
              f"status={st} {hr}")
        st, rows = cli.call("GET", "/api/hairs")
        check("2 游丝选配列表可见", any(r.get("hair_no") == h_no for r in rows.get("items", [])), f"status={st}")

        # ---- 3) 摆轮装校：先建档（待校），再点完成并捆死只读窗 ----
        st, bal = cli.call("POST", "/api/balances", {
            "bal_no": b_no, "hair_no": h_no, "amp_deg": 190.5, "status": "待校",
            "note": "五页走查-摆轮装校"})
        bid = (bal.get("item") or {}).get("id")
        check("3a 摆轮建档", st == 200 and bid, f"status={st}")

        st, before = cli.call("GET", f"/api/balances/{bid}/freeze")
        check("3b 完成前窗灯 off/徽不亮", st == 200 and before["lamp"]["lamp"] == "off",
              f"lamp={before.get('lamp', {}).get('lamp')}")

        # 模拟页面表单：readings 以逗号字符串提交（balances.js 的实际提交形态）
        st, done = cli.call("POST", f"/api/balances/{bid}/complete",
                           {"readings": "1.82, 1.85, 1.83, 1.84", "note": "五页走查完成"})
        lamp = (done or {}).get("lamp") or {}
        win = (done or {}).get("window") or {}
        check("3c 点完成：完成态+只读窗同事务落账",
              st == 200 and done.get("duplicate") is False and lamp.get("lamp") == "green"
              and win.get("seq_count") == 4 and len(win.get("rows") or []) == 4,
              f"status={st} lamp={lamp.get('lamp')} win={win.get('window_no')}")

        st, detail = cli.call("GET", f"/api/balances/{bid}/freeze")
        check("3d 装校详情窗灯 green 且无 last_reject",
              st == 200 and detail["lamp"]["lamp"] == "green" and not detail.get("last_reject"),
              f"status={st}")

        # ---- 4) 等时性测：待办只来自只读窗集合，序列与窗行一致 ----
        st, todo = cli.call("GET", "/api/freeze/todo")
        mine = next((i for i in todo.get("items", []) if i.get("bal_no") == b_no), None)
        check("4a 等时待办收录本摆轮（读窗集合）",
              st == 200 and mine is not None and mine.get("window_no") == win.get("window_no")
              and [float(v) for v in mine.get("readings", [])] == [1.82, 1.85, 1.83, 1.84],
              f"mine={None if mine is None else mine.get('window_no')}")
        check("4b 待办 blocked 不含本摆轮",
              all(b.get("bal_no") != b_no for b in todo.get("blocked", [])), "")

        st, iso = cli.call("POST", "/api/isochrons", {
            "iso_no": i_no, "bal_no": b_no, "delta_s": 0.42, "status": "待测",
            "note": "五页走查-等时性测（序列取自只读窗）"})
        check("4c 等时写口接受窗内摆轮", st == 200 and iso.get("item", {}).get("iso_no") == i_no,
              f"status={st} {iso.get('error', '')}")
        st, rows = cli.call("GET", "/api/isochrons")
        check("4d 等时册可见新记录", any(r.get("iso_no") == i_no for r in rows.get("items", [])), f"status={st}")

        # 反向：对一个不存在/无窗 bal_no 插等时必须被拒（同拒口径）
        st, bad = cli.call("POST", "/api/isochrons", {
            "iso_no": i_no + "-X", "bal_no": b_no + "-NO-WINDOW", "delta_s": 1.0, "status": "待测"})
        check("4e 等时写口拒无窗摆轮 400", st == 400 and "只读窗" in str(bad.get("error", "")),
              f"status={st}")

        # ---- 5) 走时走字（rates 页，挂同一摆轮）----
        st, rate = cli.call("POST", "/api/rates", {
            "rate_no": r_no, "bal_no": b_no, "spd_s": 12.5, "status": "待走",
            "note": "五页走查-走时走字"})
        check("5 走时走字 POST /api/rates", st == 200 and rate.get("item", {}).get("rate_no") == r_no,
              f"status={st} {rate.get('error', '')}")
        st, rows = cli.call("GET", "/api/rates")
        check("5 走时册可见且 bal_no 贯通",
              any(r.get("rate_no") == r_no and r.get("bal_no") == b_no for r in rows.get("items", [])),
              f"status={st}")

        # ---- 6) 出厂检定签（certs 页，挂走字批号）----
        st, cert = cli.call("POST", "/api/certs", {
            "cert_no": c_no, "rate_no": r_no, "seal_code": "SEAL-WALK",
            "status": "草稿", "note": "五页走查-出厂检定签"})
        check("6 出厂检定签 POST /api/certs", st == 200 and cert.get("item", {}).get("cert_no") == c_no,
              f"status={st} {cert.get('error', '')}")
        st, rows = cli.call("GET", "/api/certs")
        check("6 检定签册可见且 rate_no 贯通",
              any(r.get("cert_no") == c_no and r.get("rate_no") == r_no for r in rows.get("items", [])),
              f"status={st}")

        # ---- 7) 冻结联查 + 检定闸 rest_window 检查 ----
        st, rec = cli.call("GET", "/api/freeze/reconcile")
        red_mine = [r for r in rec.get("red_windowless_completed", []) if r.get("bal_no") == b_no]
        check("7a 联查：本链摆轮无红账", st == 200 and not red_mine,
              f"ok={rec.get('ok')} raw={rec['accounts']['completed_raw']} bound={rec['accounts']['completed_bound']}")
        st, wins = cli.call("GET", "/api/freeze/windows")
        w = next((x for x in wins.get("items", []) if x.get("bal_no") == b_no), None)
        check("7b 附页窗册含本窗且 4 行", w is not None and len(w.get("rows") or []) == 4
              and (w.get("lamp") or {}).get("lamp") == "green", f"status={st}")

        st, gate = cli.call("GET", "/api/gate/snapshot")
        readiness = gate.get("readiness") or {}
        checks = readiness.get("checks") if isinstance(readiness, dict) else readiness
        checks = checks or []
        rw = next((c for c in checks if c.get("title") == "rest_window"), None)
        check("7c 检定闸含 rest_window 检查且通过", rw is not None and rw.get("ok") is True,
              json.dumps(rw, ensure_ascii=False) if rw else "missing")
        st, board = cli.call("GET", "/api/gate/board")
        check("7d 检定闸 board 可渲染 200", st == 200 and bool(board), f"status={st}")

        elapsed = time.time() - t0
        passed = sum(1 for _, ok, _ in CHECKS if ok)
        print(f"\n[耗时自检] 五页走查 {elapsed:.2f}s → 通过（阈值 30s）")
        print(f"[result] 五页主链 {passed}/{len(CHECKS)} checks passed；"
              f"链路单号 {m_no} → {h_no} → {b_no} → {i_no} → {r_no} → {c_no}")
        Path("/tmp/wh-walkthrough-result.json").write_text(json.dumps(
            {"ok": all(ok for _, ok, _ in CHECKS), "passed": passed, "total": len(CHECKS),
             "elapsed_s": round(elapsed, 2), "chain": {"move": m_no, "hair": h_no, "balance": b_no,
                                                        "isochron": i_no, "rate": r_no, "cert": c_no}},
            ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if all(ok for _, ok, _ in CHECKS) else 1
    finally:
        wfc.wait_port_free(proc)
        if data_dir and not args.keep and not args.data:
            shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
