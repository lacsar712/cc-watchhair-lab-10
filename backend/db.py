# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("WATCHHAIR_DATA") or "/data")
DB_PATH = DATA / "watchhair.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS movement_in(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  move_no TEXT NOT NULL,
  caliber TEXT NOT NULL,
  qty REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS hairspring_pick(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  hair_no TEXT NOT NULL,
  move_no TEXT NOT NULL,
  spring_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS balance_fit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bal_no TEXT NOT NULL,
  hair_no TEXT NOT NULL,
  amp_deg REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS isochron_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iso_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  delta_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS position_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pos_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  pos_delta REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS temp_comp(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  temp_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  comp_ppm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS rate_run(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rate_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  spd_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS final_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL,
  rate_no TEXT NOT NULL,
  seal_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
-- watchhair-10 冻结切口：静置序列暂存（装校席登记，完成时冻入只读窗）
CREATE TABLE IF NOT EXISTS rest_sequence(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bal_id INTEGER NOT NULL,
  bal_no TEXT NOT NULL,
  seq_no INTEGER NOT NULL,
  reading REAL NOT NULL,
  unit TEXT NOT NULL DEFAULT 'deg',
  status TEXT NOT NULL DEFAULT '暂存',
  actor TEXT,
  created_at TEXT,
  frozen_at TEXT,
  UNIQUE(bal_id, seq_no)
);
-- 静置只读窗·窗头：一个摆轮完成对应一窗，bal_id 唯一 => 双完成不双窗
CREATE TABLE IF NOT EXISTS rest_window(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  window_no TEXT UNIQUE NOT NULL,
  bal_id INTEGER UNIQUE NOT NULL,
  bal_no TEXT NOT NULL,
  hair_no TEXT,
  hair_batch TEXT,
  seq_count INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT '已冻',
  source TEXT NOT NULL DEFAULT 'complete',
  reason TEXT,
  actor TEXT,
  frozen_at TEXT,
  created_at TEXT
);
-- 静置只读窗·窗内行：冻结后的静置测读序列，只读
CREATE TABLE IF NOT EXISTS rest_window_row(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  window_id INTEGER NOT NULL,
  window_no TEXT NOT NULL,
  bal_id INTEGER NOT NULL,
  bal_no TEXT NOT NULL,
  seq_no INTEGER NOT NULL,
  reading REAL NOT NULL,
  unit TEXT NOT NULL DEFAULT 'deg',
  frozen_at TEXT,
  UNIQUE(window_id, seq_no)
);
-- 完成意图旁路凭证（乙轨）：缺窗/异常完成意图沉此，正式账零改；升正后转 promoted
CREATE TABLE IF NOT EXISTS freeze_intent(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intent_no TEXT UNIQUE NOT NULL,
  bal_id INTEGER,
  bal_no TEXT,
  hair_no TEXT,
  hair_batch TEXT,
  kind TEXT NOT NULL,
  payload TEXT,
  verdict TEXT NOT NULL,
  reason TEXT,
  actor TEXT,
  created_at TEXT,
  resolved_at TEXT
);
-- 只读归档层：未冻序列 / 无窗完成快照沉入此处，下游读集合不包含
CREATE TABLE IF NOT EXISTS rest_archive(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  archive_no TEXT UNIQUE NOT NULL,
  bal_id INTEGER,
  bal_no TEXT,
  kind TEXT NOT NULL,
  payload TEXT,
  reason TEXT,
  actor TEXT,
  created_at TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()
