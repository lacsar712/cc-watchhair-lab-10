#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""watchhair-10 · 只读窗联查核对账实（只读，不改库）。

两种模式：
  1) 直连 SQLite（默认找 WATCHHAIR_DATA/watchhair.sqlite3，或 --db 指定）：
       python scripts/wh_freeze_reconcile.py --db /dev/shm/wh-live/watchhair.sqlite3
  2) 打运行中的服务：
       python scripts/wh_freeze_reconcile.py --base-url http://127.0.0.1:14309 \
           --username dispatcher --password watchhair

核对口径（账 = freeze_svc.reconcile 的 API 账；实 = SQL 直查）：
  completed_raw    = balance_fit.status='已完成' 条数（裸完成，含假绿）
  completed_bound  = 已完成 且 JOIN 到非空只读窗的去重摆轮数（正式完成）
  window_heads     = rest_window 窗头数
  window_rows      = rest_window_row 窗行数
  red_*            = 完成有窗无 / 窗有完成无 / 空窗 / 重复窗
输出人读报告 + 可选 --json；账实不符或存在红账时退出码 1。
仅用 Python 标准库；直连模式以 mode=ro 打开，绝不写入。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_DB_CANDIDATES = [
    os.environ.get("WATCHHAIR_DB", ""),
    os.environ.get("WATCHHAIR_DATA", "") and str(Path(os.environ["WATCHHAIR_DATA"]) / "watchhair.sqlite3"),
    "/workspace/data/watchhair.sqlite3",
    "/data/watchhair.sqlite3",
]


def find_default_db() -> str:
    for cand in DEFAULT_DB_CANDIDATES:
        if cand and Path(cand).exists():
            return cand
    return ""


def sql_audit(db_path: str) -> dict:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        def one(sql: str, p: tuple = ()) -> int:
            return int(conn.execute(sql, p).fetchone()[0])

        accounts = {
            "completed_raw": one("SELECT COUNT(*) FROM balance_fit WHERE status='已完成'"),
            "window_heads": one("SELECT COUNT(*) FROM rest_window"),
            "window_rows": one("SELECT COUNT(*) FROM rest_window_row"),
            "completed_bound": one(
                "SELECT COUNT(DISTINCT b.id) FROM balance_fit b "
                "JOIN rest_window w ON w.bal_id=b.id "
                "WHERE b.status='已完成' AND w.seq_count>0 AND EXISTS("
                "SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id)"),
            "completed_unbound": one(
                "SELECT COUNT(*) FROM balance_fit b WHERE b.status='已完成' "
                "AND NOT EXISTS (SELECT 1 FROM rest_window w WHERE w.bal_id=b.id)"),
            "intent_count": one("SELECT COUNT(*) FROM freeze_intent"),
            "archive_count": one("SELECT COUNT(*) FROM rest_archive"),
            "dup_window_bal": one(
                "SELECT COUNT(*) FROM (SELECT bal_id FROM rest_window GROUP BY bal_id HAVING COUNT(*)>1)"),
            "dup_window_no": one(
                "SELECT COUNT(*) FROM (SELECT window_no FROM rest_window GROUP BY window_no HAVING COUNT(*)>1)"),
            "empty_windows": one(
                "SELECT COUNT(*) FROM rest_window w WHERE COALESCE(w.seq_count,0)=0 "
                "OR NOT EXISTS (SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id)"),
            "orphan_windows": one(
                "SELECT COUNT(*) FROM rest_window w LEFT JOIN balance_fit b ON b.id=w.bal_id "
                "WHERE b.id IS NULL OR b.status!='已完成'"),
        }
        red_windowless = [dict(r) for r in conn.execute(
            "SELECT b.id AS bal_id, b.bal_no, b.hair_no, b.status "
            "FROM balance_fit b WHERE b.status='已完成' "
            "AND NOT EXISTS (SELECT 1 FROM rest_window w WHERE w.bal_id=b.id) ORDER BY b.id")]
        windows = [dict(r) for r in conn.execute(
            "SELECT w.window_no, w.bal_id, b.bal_no, w.seq_count, w.status, w.frozen_at, "
            "(SELECT COUNT(*) FROM rest_window_row r WHERE r.window_id=w.id) AS row_n "
            "FROM rest_window w LEFT JOIN balance_fit b ON b.id=w.bal_id ORDER BY w.id")]
        return {"accounts": accounts, "red_windowless": red_windowless, "windows": windows}
    finally:
        conn.close()


def http_audit(base_url: str, username: str, password: str) -> dict:
    base = base_url.rstrip("/")

    def call(method: str, path: str, body: dict | None = None, token: str | None = None):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Watchhair-Token"] = token
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    st, login = call("POST", "/api/login", {"username": username, "password": password})
    if st != 200:
        raise RuntimeError(f"登录失败 {st}: {login}")
    token = login["token"]
    st, rec = call("GET", "/api/freeze/reconcile", token=token)
    if st != 200:
        raise RuntimeError(f"reconcile 失败 {st}: {rec}")
    st, wins = call("GET", "/api/freeze/windows", token=token)
    if st != 200:
        raise RuntimeError(f"windows 失败 {st}: {wins}")
    return {"reconcile": rec, "windows_api": wins.get("items", [])}


def print_report(audit: dict, source: str) -> bool:
    print("=" * 72)
    print(f"只读窗账实联查 · 数据源 {source}")
    print("=" * 72)
    if "accounts" in audit:
        a = audit["accounts"]
        print(f"  裸完成 completed_raw      = {a['completed_raw']}")
        print(f"  绑窗正式完成 bound        = {a['completed_bound']}")
        print(f"  完成未绑窗(红) unbound   = {a['completed_unbound']}")
        print(f"  窗头 window_heads         = {a['window_heads']}")
        print(f"  窗行 window_rows          = {a['window_rows']}")
        print(f"  空窗 empty                = {a['empty_windows']}")
        print(f"  倒挂窗 orphan             = {a['orphan_windows']}")
        print(f"  重复窗(bal/no)            = {a['dup_window_bal']}/{a['dup_window_no']}")
        print(f"  旁路凭证 / 归档           = {a['intent_count']} / {a['archive_count']}")
        reds = audit["red_windowless"]
        if reds:
            print("\n  [红账] 完成有、窗无（假绿·装校链路）：")
            for r in reds:
                print(f"    - bal_id={r['bal_id']} {r['bal_no']} hair={r['hair_no']} status={r['status']}")
        else:
            print("\n  [绿] 无『完成有、窗无』红账。")
        print("\n  只读窗清单：")
        for w in audit["windows"]:
            flag = "OK " if w["row_n"] == w["seq_count"] and w["row_n"] > 0 else "RED"
            print(f"    [{flag}] {w['window_no']} bal_id={w['bal_id']} {w['bal_no'] or '?'} "
                  f"seq_count={w['seq_count']} rows={w['row_n']} {w['status']} {w['frozen_at']}")
        clean = (a["completed_unbound"] == 0 and a["empty_windows"] == 0
                 and a["orphan_windows"] == 0 and a["dup_window_bal"] == 0
                 and a["dup_window_no"] == 0)
    else:
        rec = audit["reconcile"]
        a = rec.get("accounts", {})
        print(f"  reconcile.ok              = {rec.get('ok')}")
        print(f"  {rec.get('summary_zh', '')}")
        for k, v in a.items():
            print(f"  {k:24s}= {v}")
        for key, label in [("red_windowless_completed", "完成有窗无"),
                           ("red_orphan_window", "窗有完成无"),
                           ("red_empty_window", "空窗"),
                           ("duplicate_windows", "重复窗")]:
            items = rec.get(key) or []
            print(f"  {key}: {len(items)} 条")
            for it in items:
                print(f"      - {json.dumps(it, ensure_ascii=False)}")
        print("\n  只读窗清单（API）：")
        for w in audit["windows_api"]:
            lamp = (w.get("lamp") or {}).get("lamp", "?")
            print(f"    [{lamp:4s}] {w.get('window_no')} {w.get('bal_no')} "
                  f"seq={w.get('seq_count')} rows={len(w.get('rows') or [])}")
        clean = bool(rec.get("ok"))

    print("=" * 72)
    print("联查结论：" + ("账实相符，无红账 ✅" if clean else "存在红账/账实分叉 ❌（禁止交付）"))
    return clean


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="", help="SQLite 路径（直连只读模式）")
    ap.add_argument("--base-url", default="", help="运行中的服务地址")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    ap.add_argument("--json", action="store_true", help="额外输出原始 JSON")
    args = ap.parse_args()

    if args.base_url:
        audit = http_audit(args.base_url, args.username, args.password)
        source = args.base_url
        clean = print_report(audit, source)
        if args.json:
            print("\n" + json.dumps(audit, ensure_ascii=False, indent=2))
    else:
        db = args.db or find_default_db()
        if not db:
            print("[ERROR] 未找到 watchhair.sqlite3，请用 --db 指定或设置 WATCHHAIR_DATA", file=sys.stderr)
            return 2
        if not Path(db).exists():
            print(f"[ERROR] 数据库不存在: {db}", file=sys.stderr)
            return 2
        audit = sql_audit(db)
        clean = print_report(audit, db)
        if args.json:
            print("\n" + json.dumps(audit, ensure_ascii=False, indent=2, default=str))
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
