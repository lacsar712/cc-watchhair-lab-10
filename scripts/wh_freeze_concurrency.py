#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""watchhair-10 · 静置只读窗并发双请求脚本（alpha/beta/race  live 验证）。

用法：
  # 自启一个临时 Tornado 服务（默认 /dev/shm 临时库，跑完默认销毁）
  python scripts/wh_freeze_concurrency.py

  # 打已在运行的服务（例如 docker compose 映射的 14309）
  python scripts/wh_freeze_concurrency.py --base-url http://127.0.0.1:14309 \
      --username dispatcher --password watchhair

脚本做四件事：
  1. 五页 + 静态资源可达性巡检（摆轮装校→等时性测→走时走字→游丝选配→出厂检定签）；
  2. 甲轨：空窗完成 HTTP 400、整笔回滚、拒因进装校详情、窗零行；
  3. 乙轨：裸 SQL 种入『完成在、窗空』半修夹具，等时待办同拒、等时写口 400；
  4. 争用：线程屏障同时发两个完成请求，断言恰好一窗、一组窗行、一个 duplicate；
     并做只读窗联查（API 账 vs SQLite 实），核对走字链路无完成痕。

退出码 0 = 全部核对通过；非 0 = 有红（输出中 [FAIL] 条目）。
仅用 Python 标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
FRONTEND = REPO / "frontend"

CHECKS: list[tuple[str, bool, str]] = []
SKIPS: list[tuple[str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def skip(name: str, detail: str = "") -> None:
    """远端模式（--base-url）无法直连 SQLite 种夹具/对账时的显式跳过，不算失败。"""
    SKIPS.append((name, detail))
    print(f"[SKIP] {name}" + (f" — {detail}" if detail else ""))


class Client:
    def __init__(self, base_url: str, token: str | None = None):
        self.base = base_url.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, body: dict | None = None,
            token: str | None = None, raw: bool = False):
        url = self.base + path
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        tok = token or self.token
        if tok:
            headers["X-Watchhair-Token"] = tok
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw_bytes = resp.read()
                status = resp.status
        except urllib.error.HTTPError as e:
            raw_bytes = e.read()
            status = e.code
        text = raw_bytes.decode("utf-8", "replace")
        if raw:
            return status, text
        try:
            return status, json.loads(text)
        except Exception:
            return status, {"_raw": text}

    def login(self, username: str, password: str) -> str:
        st, data = self.call("POST", "/api/login", {"username": username, "password": password})
        assert st == 200 and data.get("token"), (st, data)
        self.token = data["token"]
        return self.token


def pick_data_dir(explicit: str | None, keep: bool) -> Path:
    if explicit:
        d = Path(explicit)
        d.mkdir(parents=True, exist_ok=True)
        return d
    shm = Path("/dev/shm")
    base = shm if shm.exists() and os.access(shm, os.W_OK) else Path(tempfile.gettempdir())
    d = base / f"wh-conc-{uuid.uuid4().hex[:10]}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def spawn_server(port: int, data_dir: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env["WATCHHAIR_DATA"] = str(data_dir)
    env["WATCHHAIR_PORT"] = str(port)
    env["LAB_FRONTEND"] = str(FRONTEND)
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.Popen(
        [sys.executable, "-m", "main"],
        cwd=str(BACKEND), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    deadline = time.time() + 45
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"服务进程提前退出:\n{out[-2000:]}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/login", timeout=3) as r:
                if r.status == 200:
                    return proc
        except Exception:
            time.sleep(0.4)
    proc.kill()
    raise TimeoutError("等待 Tornado 服务就绪超时")


def sql_connect(db_path: Path, ro: bool = False) -> sqlite3.Connection:
    if ro:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    else:
        conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    return conn


def sql_scalar(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> int:
    return int(conn.execute(sql, params).fetchone()[0])


def wait_port_free(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="", help="已运行服务地址；缺省则自启临时服务")
    ap.add_argument("--port", type=int, default=14321)
    ap.add_argument("--data", default="", help="WATCHHAIR_DATA 目录（自启模式）")
    ap.add_argument("--keep", action="store_true", help="保留临时库目录")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    args = ap.parse_args()

    started = time.time()
    proc = None
    data_dir: Path | None = None
    if args.base_url:
        base_url = args.base_url.rstrip("/")
    else:
        data_dir = pick_data_dir(args.data or None, args.keep)
        proc = spawn_server(args.port, data_dir)
        base_url = f"http://127.0.0.1:{args.port}"
        print(f"[setup] 自启服务 {base_url}  data={data_dir}")

    db_path = (data_dir / "watchhair.sqlite3") if data_dir else None
    try:
        cli = Client(base_url)
        cli.login(args.username, args.password)
        check("登录 dispatcher 并取得令牌", bool(cli.token))

        ts = uuid.uuid4().hex[:8]

        # ---- 0) 五页巡检（工单路线：摆轮装校→等时性测→走时走字→游丝选配→出厂检定签）----
        pages = [
            ("/balances.html", "摆轮装校"), ("/isochrons.html", "等时性测"),
            ("/rates.html", "走时走字"), ("/hairs.html", "游丝选配"),
            ("/certs.html", "出厂检定签"), ("/freeze.html", "静置只读窗"),
            ("/movements.html", "机芯入台"),
        ]
        for path, title in pages:
            st, text = cli.call("GET", path, raw=True)
            check(f"页面可达 {path}", st == 200 and title in text, f"status={st}")
        for asset in ["/static/js/pages/balances.js", "/static/js/pages/isochrons.js",
                      "/static/js/pages/freeze.js", "/static/css/watchhair.css"]:
            st, _ = cli.call("GET", asset, raw=True)
            check(f"静态资源 {asset}", st == 200, f"status={st}")

        # ---- 1) 甲轨：空窗完成整笔回滚 ----
        st, bal_a = cli.call("POST", "/api/balances", {
            "bal_no": f"CONC-ALPHA-{ts}", "hair_no": f"HAIR-ALPHA-{ts}",
            "amp_deg": 181.0, "status": "待校", "note": "concurrency-alpha"})
        check("甲-造摆轮A", st == 200 and bal_a.get("item"), f"status={st} {bal_a}")
        aid = bal_a["item"]["id"]

        st, err = cli.call("POST", f"/api/balances/{aid}/complete", {"readings": []})
        check("甲-空窗完成被拒 400", st == 400 and "只读窗" in str(err.get("error", "")),
              f"status={st} error={err.get('error')}")

        st, detail = cli.call("GET", f"/api/balances/{aid}/freeze")
        check("甲-拒因进装校详情",
              st == 200 and detail["item"]["status"] == "待校"
              and detail["lamp"]["lamp"] == "off"
              and detail.get("last_reject") and "只读窗" in detail["last_reject"]["reason"],
              f"status={st}")

        if db_path and db_path.exists():
            conn = sql_connect(db_path, ro=True)
            check("甲-SQL: A 窗头零行", sql_scalar(conn, "SELECT COUNT(*) FROM rest_window WHERE bal_id=?", (aid,)) == 0)
            check("甲-SQL: A 完成态未拨", sql_scalar(conn, "SELECT COUNT(*) FROM balance_fit WHERE id=? AND status='待校'", (aid,)) == 1)
            conn.close()

        # ---- 2) 乙轨：种入无窗完成半修夹具，等时链路同拒 ----
        st, bal_b = cli.call("POST", "/api/balances", {
            "bal_no": f"CONC-BETA-RED-{ts}", "hair_no": f"HAIR-BETA-{ts}",
            "amp_deg": 182.0, "status": "待校"})
        bid = bal_b["item"]["id"]
        if db_path and db_path.exists():
            conn = sql_connect(db_path)
            conn.execute("UPDATE balance_fit SET status='已完成', updated_at=? WHERE id=?",
                         (time.strftime("%Y-%m-%dT%H:%M:%S"), bid))
            conn.commit(); conn.close()
            print(f"[fixture] 裸 SQL 种入窗口less完成 B id={bid}（旧半修假绿）")
        else:
            # 打远端服务时无法直连库：用旧状态口尝试（新口已捆窗，会被拒），
            # 因此远端模式下乙轨夹具由调用方环境预置；这里跳过 SQL 种入但仍验读集合。
            print("[warn] 非自启模式且无本地 DB 路径，跳过裸 SQL 种入（请先用 pytest beta 复现）")

        st, todo = cli.call("GET", "/api/freeze/todo")
        todo_bals = {i["bal_no"] for i in todo.get("items", [])}
        blocked_bals = {b.get("bal_no") for b in todo.get("blocked", [])}
        check("乙-等时待办读窗集合(不含无窗B)", bal_b["item"]["bal_no"] not in todo_bals, str(sorted(todo_bals)))
        if db_path and db_path.exists():
            check("乙-无窗完成B进入 blocked 红账", bal_b["item"]["bal_no"] in blocked_bals, str(sorted(blocked_bals)))
        else:
            skip("乙-无窗完成B进入 blocked 红账",
                 "远端模式无法裸 SQL 种『完成在窗无』半修夹具（新完成口已强制捆窗）；"
                 "自启模式或在服务主机对库运行 wh_freeze_reconcile.py 可验")

        iso_no = f"ISO-CONC-{ts}"
        st, iso_err = cli.call("POST", "/api/isochrons", {
            "iso_no": iso_no, "bal_no": bal_b["item"]["bal_no"], "delta_s": 0.51, "status": "待测"})
        check("乙-等时写口拒无窗完成 400", st == 400 and "只读窗" in str(iso_err.get("error", "")),
              f"status={st} error={iso_err.get('error')}")
        if db_path and db_path.exists():
            conn = sql_connect(db_path, ro=True)
            check("乙-SQL: 被拒等时记录零行", sql_scalar(conn, "SELECT COUNT(*) FROM isochron_test WHERE iso_no=?", (iso_no,)) == 0)
            conn.close()
        else:
            skip("乙-SQL: 被拒等时记录零行", "远端模式无 DB 直连；HTTP 400 拒因已证")

        st, rec = cli.call("GET", "/api/freeze/reconcile")
        if db_path and db_path.exists():
            check("乙-联查挂红且识别 B", st == 200 and rec["ok"] is False
                  and any(r["bal_id"] == bid for r in rec["red_windowless_completed"]),
                  f"red={[r.get('bal_no') for r in rec.get('red_windowless_completed', [])]}")
        else:
            check("乙-联查 API 200 且账户口径完整", st == 200
                  and all(k in rec.get("accounts", {}) for k in
                          ("completed_raw", "completed_bound", "window_heads", "window_rows")),
                  f"ok={rec.get('ok')}")
            skip("乙-联查挂红且识别种入 B", "依赖裸 SQL 夹具，见自启模式完整运行")

        # ---- 3) 争用：同一摆轮并发双完成 ----
        st, bal_c = cli.call("POST", "/api/balances", {
            "bal_no": f"CONC-RACE-{ts}", "hair_no": f"HAIR-BATCH-{ts}",
            "amp_deg": 183.0, "status": "待校"})
        cid = bal_c["item"]["id"]
        readings = [1.77, 1.81, 1.79, 1.80]
        barrier = threading.Barrier(2, timeout=15)

        def dual_complete(_idx: int):
            barrier.wait()
            return cli.call("POST", f"/api/balances/{cid}/complete", {"readings": readings})

        wave_t0 = time.time()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(dual_complete, [0, 1]))
        wave_dt = time.time() - wave_t0
        statuses = sorted(s for s, _ in results)
        dups = sum(1 for _s, d in results if d.get("duplicate") is True)
        ok_bodies = all(s == 200 for s, _ in results)
        check("争用-双请求均 200", statuses == [200, 200], f"statuses={statuses} wave={wave_dt:.2f}s")
        check("争用-恰好一个 duplicate 认领", dups == 1, f"duplicates={dups} bodies={[d for _, d in results]}")

        if db_path and db_path.exists():
            conn = sql_connect(db_path, ro=True)
            heads = sql_scalar(conn, "SELECT COUNT(*) FROM rest_window WHERE bal_id=?", (cid,))
            rows = sql_scalar(conn, "SELECT COUNT(*) FROM rest_window_row WHERE bal_id=?", (cid,))
            done = sql_scalar(conn, "SELECT COUNT(*) FROM balance_fit WHERE id=? AND status='已完成'", (cid,))
            check("争用-SQL: 双完成不双窗(窗头=1)", heads == 1, f"heads={heads}")
            check("争用-SQL: 窗行=序列长度", rows == len(readings), f"rows={rows}")
            check("争用-SQL: 完成态恰好1条", done == 1, f"done={done}")
            conn.close()
        else:
            skip("争用-SQL 账实直查(窗头/窗行/完成态)", "远端模式；HTTP 双 200 + 恰 1 duplicate 已证竞态语义")

        # ---- 3b) 同游丝批：两条摆轮并发完成，各一窗、批账不串 ----
        ids_batch = []
        for tag in ("B1", "B2"):
            st, b = cli.call("POST", "/api/balances", {
                "bal_no": f"CONC-BATCH-{tag}-{ts}", "hair_no": f"HAIR-SAME-BATCH-{ts}",
                "amp_deg": 184.0, "status": "待校"})
            ids_batch.append(b["item"]["id"])
        barrier2 = threading.Barrier(2, timeout=15)

        def batch_worker(bid: int):
            barrier2.wait()
            return cli.call("POST", f"/api/balances/{bid}/complete", {"readings": [1.1, 1.2]})

        with ThreadPoolExecutor(max_workers=2) as pool:
            batch_results = list(pool.map(batch_worker, ids_batch))
        check("同游丝批-双摆轮并发均成功", all(s == 200 and d.get("duplicate") is False
                                          for s, d in batch_results),
              f"{[(s, d.get('duplicate')) for s, d in batch_results]}")
        if db_path and db_path.exists():
            conn = sql_connect(db_path, ro=True)
            n_win = sql_scalar(conn,
                "SELECT COUNT(*) FROM rest_window WHERE bal_id IN (?,?)", tuple(ids_batch))
            n_rows = sql_scalar(conn,
                "SELECT COUNT(*) FROM rest_window_row WHERE bal_id IN (?,?)", tuple(ids_batch))
            distinct_no = sql_scalar(conn,
                "SELECT COUNT(DISTINCT window_no) FROM rest_window WHERE bal_id IN (?,?)", tuple(ids_batch))
            check("同游丝批-SQL: 两摆轮各一窗", n_win == 2 and distinct_no == 2, f"windows={n_win} distinct_no={distinct_no}")
            check("同游丝批-SQL: 窗行各2", n_rows == 4, f"rows={n_rows}")
            conn.close()
        else:
            skip("同游丝批-SQL 两窗直查", "远端模式；HTTP 双 200 且均非 duplicate 已证各成一窗")

        # ---- 4) 只读窗联查：API 账 vs SQLite 实 ----
        st, rec = cli.call("GET", "/api/freeze/reconcile")
        check("联查-API 200", st == 200)
        if db_path and db_path.exists():
            conn = sql_connect(db_path, ro=True)
            sql_accounts = {
                "completed_raw": sql_scalar(conn, "SELECT COUNT(*) FROM balance_fit WHERE status='已完成'"),
                "window_heads": sql_scalar(conn, "SELECT COUNT(*) FROM rest_window"),
                "window_rows": sql_scalar(conn, "SELECT COUNT(*) FROM rest_window_row"),
                "completed_bound": sql_scalar(conn,
                    "SELECT COUNT(DISTINCT b.id) FROM balance_fit b JOIN rest_window w ON w.bal_id=b.id "
                    "WHERE b.status='已完成' AND w.seq_count>0 AND EXISTS("
                    "SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id)"),
                "dup": sql_scalar(conn, "SELECT COUNT(*) FROM (SELECT bal_id FROM rest_window GROUP BY bal_id HAVING COUNT(*)>1)"),
            }
            conn.close()
            api_a = rec["accounts"]
            check("联查-裸完成账实一致", api_a["completed_raw"] == sql_accounts["completed_raw"],
                  f"api={api_a['completed_raw']} sql={sql_accounts['completed_raw']}")
            check("联查-窗头账实一致", api_a["window_heads"] == sql_accounts["window_heads"],
                  f"api={api_a['window_heads']} sql={sql_accounts['window_heads']}")
            check("联查-窗行账实一致", api_a["window_rows"] == sql_accounts["window_rows"],
                  f"api={api_a['window_rows']} sql={sql_accounts['window_rows']}")
            check("联查-绑窗正式完成账实一致", api_a["completed_bound"] == sql_accounts["completed_bound"],
                  f"api={api_a['completed_bound']} sql={sql_accounts['completed_bound']}")
            check("联查-无重复窗", sql_accounts["dup"] == 0 and rec["duplicate_windows"] == [],
                  f"sql_dup={sql_accounts['dup']}")

            # ---- 5) 走字无完成痕：completion 不写 rate_run ----
            conn2 = sql_connect(db_path, ro=True)
            rate_traces = sql_scalar(conn2,
                "SELECT COUNT(*) FROM rate_run WHERE bal_no IN (?,?,?,?,?)",
                (f"CONC-ALPHA-{ts}", f"CONC-BETA-RED-{ts}", f"CONC-RACE-{ts}",
                 f"CONC-BATCH-B1-{ts}", f"CONC-BATCH-B2-{ts}"))
            conn2.close()
            check("走字-完成动作不落 rate_run 痕", rate_traces == 0, f"rate_traces={rate_traces}")
        else:
            st_w, wins = cli.call("GET", "/api/freeze/windows")
            check("联查-API 窗列表数=账户窗头", st_w == 200
                  and len(wins.get("items", [])) == rec["accounts"]["window_heads"],
                  f"api_list={len(wins.get('items', []))} acct={rec['accounts']['window_heads']}")
            skip("联查-API 账 vs SQLite 实 四项交叉", "远端模式无 DB 直连；可在主机运行 wh_freeze_reconcile.py --db")
            skip("走字-完成动作不落 rate_run 痕(SQL)", "远端模式无 DB 直连；五页走查脚本覆盖 rates 链路口径")

        elapsed = time.time() - started
        failed = [name for name, ok, _ in CHECKS if not ok]
        passed = sum(1 for _, ok, _ in CHECKS if ok)
        print(f"\n[耗时自检] 脚本总耗时 {elapsed:.2f}s；并发波次 {wave_dt:.2f}s（阈值 15s）→ "
              f"{'通过' if wave_dt < 15 else '偏慢'}")
        result = {
            "ok": not failed,
            "total": len(CHECKS), "passed": passed, "failed": failed,
            "skipped": [{"name": n, "detail": d} for n, d in SKIPS],
            "elapsed_s": round(elapsed, 2), "wave_s": round(wave_dt, 2),
            "base_url": base_url, "data_dir": str(data_dir) if data_dir else None,
            "db_path": str(db_path) if db_path else None,
        }
        out_json = Path("/tmp/wh-freeze-concurrency-result.json")
        out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[result] {passed}/{len(CHECKS)} checks passed，{len(SKIPS)} skipped"
              + (f"，FAIL: {failed}" if failed else "，无 FAIL") + f"；明细 {out_json}")
        return 0 if not failed else 1
    finally:
        wait_port_free(proc)
        if data_dir and not args.keep and not args.data:
            shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
