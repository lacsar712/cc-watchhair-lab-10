# -*- coding: utf-8 -*-
"""钟表游丝校准台 · 静置只读窗冻结门闩（watchhair-10 切口）。

核心不变量
----------
摆轮装校「完成落账」必须把 ``balance_fit.status='已完成'`` 与
``rest_window`` / ``rest_window_row``（静置序列冻窗）放进**同一个立即事务**：

* 窗空（没有任何可冻静置测读）=> 整笔回滚，完成态与只读窗皆不动，正式完成零增；
  完成意图沉 ``freeze_intent`` 旁路凭证（乙轨）。
* 一个摆轮只允许一窗：``rest_window.bal_id`` 唯一 + ``BEGIN IMMEDIATE`` 串行化
  写争用，并发双完成恰好一窗，第二个请求幂等认领 ``duplicate=True``。
* 下游等时性测只准读只读窗集合（``isochron_todo`` / ``eligible_balances`` /
  ``assert_bal_eligible``）；裸 ``balance_fit`` 里「完成在、窗空」的假绿行
  被 ``reconcile`` 挂红，不进入正式读集合；未冻序列沉 ``rest_archive`` 只读归档层。

禁止「完成有、窗无」。
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

import db
from db import audit, now_iso

COMPLETED = "已完成"
WINDOW_FROZEN = "已冻"

CODE_WINDOW_EMPTY = "freeze_window_empty"
CODE_WINDOWLESS_COMPLETED = "windowless_completed"
CODE_WINDOW_NOT_FROZEN = "window_not_frozen"
CODE_BAD_READINGS = "bad_readings"
CODE_NOT_FOUND = "balance_not_found"

_READING_KEYS = ("readings", "rest_readings", "rest_seq", "sequence", "静置序列")


class FreezeError(ValueError):
    """完成态与静置只读窗捆死校验失败；HTTP 层映射为 400。"""

    def __init__(self, message: str, *, code: str = "freeze_rejected",
                 lamp: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.lamp = lamp


# ---------------------------------------------------------------------------
# 读取/规范化
# ---------------------------------------------------------------------------

def _connect_tx() -> sqlite3.Connection:
    """显式事务连接（autocommit 模式 + 立即写锁 + 忙等）。"""
    conn = sqlite3.connect(db.DB_PATH, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    return conn


def _get_balance(bal_id: int) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM balance_fit WHERE id=?", (bal_id,)).fetchone()
    return dict(row) if row else None


def _coerce_readings(raw: Any) -> list[float]:
    """把多种入参形态归一成 float 序列；无法解析抛 FreezeError。"""
    if raw is None:
        return []
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return [float(raw)]
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace("，", ",").replace(";", ",").split(",")]
        raw = [p for p in parts if p]
    if isinstance(raw, (list, tuple)):
        out: list[float] = []
        for item in raw:
            if isinstance(item, dict):
                item = item.get("reading", item.get("value", item.get("v")))
            if item is None or item == "":
                continue
            try:
                val = float(item)
            except (TypeError, ValueError) as exc:
                raise FreezeError(f"静置测读值无法解析: {item!r}", code=CODE_BAD_READINGS) from exc
            if val != val or val in (float("inf"), float("-inf")):
                raise FreezeError("静置测读值必须为有限数", code=CODE_BAD_READINGS)
            out.append(val)
        return out
    raise FreezeError("静置序列格式不支持，应为数值列表或逗号分隔字符串", code=CODE_BAD_READINGS)


def _payload_readings(payload: dict[str, Any] | None) -> tuple[Any, bool]:
    """返回 (原始 readings, 是否显式提供了序列键)。"""
    data = payload or {}
    for key in _READING_KEYS:
        if key in data:
            return data.get(key), True
    return None, False


# ---------------------------------------------------------------------------
# 旁路凭证 / 归档（乙轨，独立事务留痕，不影响正式账回滚语义）
# ---------------------------------------------------------------------------

def _intent_no() -> str:
    return "VI-" + secrets.token_hex(8)


def _archive_no() -> str:
    return "AR-" + secrets.token_hex(8)


def record_intent(*, bal_id: int | None, bal_no: str | None,
                  hair_no: str | None = None, hair_batch: str | None = None,
                  kind: str, verdict: str, reason: str,
                  payload: dict[str, Any] | None = None, actor: str = "system") -> dict[str, Any]:
    """写一条完成意图旁路凭证（独立连接提交）。"""
    intent_no = _intent_no()
    ts = now_iso()
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO freeze_intent(intent_no, bal_id, bal_no, hair_no, hair_batch, "
            "kind, payload, verdict, reason, actor, created_at, resolved_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (intent_no, bal_id, bal_no, hair_no, hair_batch, kind,
             json.dumps(payload or {}, ensure_ascii=False), verdict, reason, actor, ts, None),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM freeze_intent WHERE id=?", (int(cur.lastrowid),)).fetchone()
    audit("freeze_intent", int(cur.lastrowid), "intent_" + verdict, reason, actor)
    return dict(row) if row else {"intent_no": intent_no}


def list_intents(bal_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    with db.connect() as conn:
        if bal_id is None:
            rows = conn.execute(
                "SELECT * FROM freeze_intent ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM freeze_intent WHERE bal_id=? ORDER BY id DESC LIMIT ?",
                (bal_id, limit),
            ).fetchall()
    return [dict(r) for r in rows]


def list_archive(limit: int = 200) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM rest_archive ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def sink_unfrozen_to_archive(bal_id: int | None = None, actor: str = "archive-sweep") -> int:
    """把『有暂存静置序列但从未冻窗』的序列快照沉入只读归档层。

    每个摆轮一条归档记录（payload 含全部未冻行），并把暂存行标记为『归档』。
    返回新建归档条数。
    """
    with db.connect() as conn:
        if bal_id is None:
            bals = conn.execute(
                "SELECT DISTINCT s.bal_id, s.bal_no FROM rest_sequence s "
                "WHERE s.status='暂存' AND NOT EXISTS ("
                "SELECT 1 FROM rest_window w WHERE w.bal_id=s.bal_id)"
            ).fetchall()
        else:
            bals = conn.execute(
                "SELECT DISTINCT bal_id, bal_no FROM rest_sequence "
                "WHERE bal_id=? AND status='暂存' AND NOT EXISTS ("
                "SELECT 1 FROM rest_window w WHERE w.bal_id=rest_sequence.bal_id)",
                (bal_id,),
            ).fetchall()
        moved = 0
        for b in bals:
            bid, bno = b["bal_id"], b["bal_no"]
            rows = conn.execute(
                "SELECT seq_no, reading, unit FROM rest_sequence "
                "WHERE bal_id=? AND status='暂存' ORDER BY seq_no, id", (bid,)
            ).fetchall()
            if not rows:
                continue
            payload = {"bal_id": bid, "bal_no": bno,
                       "sequence": [dict(r) for r in rows]}
            conn.execute(
                "INSERT INTO rest_archive(archive_no, bal_id, bal_no, kind, payload, "
                "reason, actor, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (_archive_no(), bid, bno, "unfrozen_sequence",
                 json.dumps(payload, ensure_ascii=False),
                 "未冻序列沉入只读归档层：完成未与只读窗捆死", actor, now_iso()),
            )
            conn.execute(
                "UPDATE rest_sequence SET status='归档' WHERE bal_id=? AND status='暂存'",
                (bid,),
            )
            moved += 1
        conn.commit()
    if moved:
        audit("rest_archive", 0, "sink_unfrozen", f"归档未冻序列 {moved} 组", actor)
    return moved


# ---------------------------------------------------------------------------
# 序列登记 / 窗读取 / 窗灯
# ---------------------------------------------------------------------------

def register_readings(bal_id: int, readings: Any, actor: str = "dispatcher") -> list[dict[str, Any]]:
    """在摆轮装校席登记/追加静置测读序列（暂存态，完成时冻窗）。"""
    bal = _get_balance(bal_id)
    if not bal:
        raise FreezeError(f"摆轮装校记录不存在: id={bal_id}", code=CODE_NOT_FOUND)
    values = _coerce_readings(readings)
    if not values:
        raise FreezeError("静置序列不能为空：请先登记至少一条测读值", code=CODE_WINDOW_EMPTY)
    ts = now_iso()
    out: list[dict[str, Any]] = []
    with db.connect() as conn:
        max_seq = conn.execute(
            "SELECT COALESCE(MAX(seq_no),0) AS m FROM rest_sequence WHERE bal_id=?", (bal_id,)
        ).fetchone()["m"]
        for i, val in enumerate(values, start=1):
            seq_no = int(max_seq) + i
            cur = conn.execute(
                "INSERT INTO rest_sequence(bal_id, bal_no, seq_no, reading, unit, status, "
                "actor, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (bal_id, bal["bal_no"], seq_no, val, "deg", "暂存", actor, ts),
            )
            row = conn.execute("SELECT * FROM rest_sequence WHERE id=?", (int(cur.lastrowid),)).fetchone()
            out.append(dict(row))
        conn.commit()
    audit("rest_sequence", bal_id, "register_rest", f"登记静置测读 {len(values)} 行", actor)
    return out


def window_of_balance(bal_id: int) -> dict[str, Any] | None:
    with db.connect() as conn:
        head = conn.execute("SELECT * FROM rest_window WHERE bal_id=?", (bal_id,)).fetchone()
        if not head:
            return None
        win = dict(head)
        rows = conn.execute(
            "SELECT * FROM rest_window_row WHERE window_id=? ORDER BY seq_no, id",
            (win["id"],),
        ).fetchall()
        win["rows"] = [dict(r) for r in rows]
    return win


def lamp_of_balance(bal_id: int) -> dict[str, Any]:
    """窗灯：完成态 × 只读窗账实对照。green=捆死；red=完成有窗无/倒挂；off=尚未到完成。"""
    bal = _get_balance(bal_id)
    if not bal:
        return {"bal_id": bal_id, "exists": False, "lamp": "missing", "ok": False,
                "completed": False, "has_window": False, "window_id": None,
                "window_no": None, "row_count": 0, "reason": "摆轮装校记录不存在"}
    with db.connect() as conn:
        head = conn.execute("SELECT * FROM rest_window WHERE bal_id=?", (bal_id,)).fetchone()
        row_count = 0
        if head:
            row_count = int(conn.execute(
                "SELECT COUNT(*) AS c FROM rest_window_row WHERE window_id=?", (head["id"],)
            ).fetchone()["c"])
    completed = str(bal.get("status") or "") == COMPLETED
    has_window = head is not None and row_count > 0
    base = {
        "bal_id": bal_id, "bal_no": bal.get("bal_no"), "hair_no": bal.get("hair_no"),
        "status": bal.get("status"), "exists": True, "completed": completed,
        "has_window": has_window,
        "window_id": head["id"] if head else None,
        "window_no": head["window_no"] if head else None,
        "row_count": row_count,
    }
    if completed and has_window:
        base.update(lamp="green", ok=True,
                    reason="完成态与静置只读窗同账落账，窗行齐全，下游可读")
    elif completed and not has_window:
        base.update(lamp="red", ok=False,
                    reason="完成态在而静置只读窗空：禁止完成有、窗无（假绿·装校链路）")
    elif (not completed) and head is not None:
        base.update(lamp="red", ok=False,
                    reason="静置只读窗已冻但完成态未落：账实倒挂，须核对完成口")
    elif (not completed) and head is None:
        base.update(lamp="off", ok=False,
                    reason="未完成且无只读窗：点完成须随附/已登记非空静置序列")
    else:  # head 存在但零行
        base.update(lamp="red", ok=False,
                    reason="只读窗头存在但窗行零行：空窗不得视为已冻")
    return base


def balance_lamps() -> list[dict[str, Any]]:
    with db.connect() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM balance_fit ORDER BY id").fetchall()]
    return [lamp_of_balance(i) for i in ids]


def windows_appendix(limit: int = 200) -> list[dict[str, Any]]:
    """只读窗附页：窗头 + 窗行 + 窗灯 + 摆轮当前状态。"""
    with db.connect() as conn:
        heads = conn.execute(
            "SELECT w.*, b.status AS balance_status FROM rest_window w "
            "LEFT JOIN balance_fit b ON b.id=w.bal_id ORDER BY w.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for h in heads:
            win = dict(h)
            rows = conn.execute(
                "SELECT * FROM rest_window_row WHERE window_id=? ORDER BY seq_no, id",
                (win["id"],),
            ).fetchall()
            win["rows"] = [dict(r) for r in rows]
            win["lamp"] = lamp_of_balance(win["bal_id"])
            out.append(win)
    return out


# ---------------------------------------------------------------------------
# 完成落账：完成态 + 只读窗 同一立即事务捆死（甲轨）
# ---------------------------------------------------------------------------

def complete_balance(bal_id: int, payload: dict[str, Any] | None = None,
                     actor: str = "system") -> dict[str, Any]:
    """摆轮装校点完成。成功返回 {item, window, lamp, duplicate}；缺窗抛 FreezeError。"""
    payload = payload or {}
    raw_readings, explicit = _payload_readings(payload)
    conn = _connect_tx()
    try:
        conn.execute("BEGIN IMMEDIATE")
        bal_row = conn.execute("SELECT * FROM balance_fit WHERE id=?", (bal_id,)).fetchone()
        if bal_row is None:
            conn.rollback()
            raise FreezeError(f"摆轮装校记录不存在: id={bal_id}", code=CODE_NOT_FOUND)
        bal = dict(bal_row)
        head = conn.execute("SELECT * FROM rest_window WHERE bal_id=?", (bal_id,)).fetchone()

        # 已完成：有窗 => 幂等双完成认领（双完成不双窗）；无窗 => 红账，拒绝冒充
        if str(bal.get("status") or "") == COMPLETED:
            if head is not None:
                n_rows = int(conn.execute(
                    "SELECT COUNT(*) AS c FROM rest_window_row WHERE window_id=?",
                    (head["id"],),
                ).fetchone()["c"])
                if n_rows > 0:
                    conn.commit()
                    window = window_of_balance(bal_id)
                    lamp = lamp_of_balance(bal_id)
                    audit("balance_fit", bal_id, "complete_idempotent",
                          f"重复完成认领：只读窗 {head['window_no']} 已存在，不重复开窗", actor)
                    return {"item": _get_balance(bal_id), "window": window,
                            "lamp": lamp, "duplicate": True}
            conn.rollback()
            reason = ("该摆轮已是『已完成』但静置只读窗为空（完成有、窗无）；"
                      "拒绝重复落账或自动补窗，请先按红账修复/联查")
            record_intent(bal_id=bal_id, bal_no=bal.get("bal_no"), hair_no=bal.get("hair_no"),
                          kind="windowless_completion_blocked", verdict="rejected_rollback",
                          reason=reason, payload={"payload": payload}, actor=actor)
            raise FreezeError(reason, code=CODE_WINDOWLESS_COMPLETED,
                              lamp=lamp_of_balance(bal_id))

        # 未完成：确定冻窗序列 —— 显式 readings 优先，否则取暂存序列
        seq_map: list[int] | None = None
        if explicit:
            values = _coerce_readings(raw_readings)
            if not values:
                staged = conn.execute(
                    "SELECT reading, seq_no FROM rest_sequence WHERE bal_id=? AND status='暂存' "
                    "ORDER BY seq_no, id", (bal_id,)
                ).fetchall()
                values = [float(r["reading"]) for r in staged]
                seq_map = [int(r["seq_no"]) for r in staged] if staged else None
        else:
            staged = conn.execute(
                "SELECT seq_no, reading FROM rest_sequence WHERE bal_id=? AND status='暂存' "
                "ORDER BY seq_no, id", (bal_id,)
            ).fetchall()
            values = [float(r["reading"]) for r in staged]
            seq_map = [int(r["seq_no"]) for r in staged] if staged else None

        if not values:
            conn.rollback()
            reason = ("静置序列为空：只读窗无行可冻，缺窗整笔回滚——"
                      "完成态与只读窗皆不动，正式完成零增")
            record_intent(bal_id=bal_id, bal_no=bal.get("bal_no"), hair_no=bal.get("hair_no"),
                          kind="complete_attempt", verdict="rejected_rollback", reason=reason,
                          payload={"payload": payload}, actor=actor)
            raise FreezeError(reason, code=CODE_WINDOW_EMPTY, lamp=lamp_of_balance(bal_id))

        ts = now_iso()
        window_no = f"RW-B{bal_id:06d}"
        hair_batch = str(payload.get("hair_batch") or bal.get("hair_no") or "")
        note_extra = str(payload.get("note") or payload.get("reason") or "").strip()
        old_note = str(bal.get("note") or "")
        new_note = (old_note + " | " if old_note else "") + f"完成冻窗 {window_no}（{len(values)} 行）"
        if note_extra:
            new_note += f" · {note_extra}"

        cur = conn.execute(
            "INSERT INTO rest_window(window_no, bal_id, bal_no, hair_no, hair_batch, "
            "seq_count, status, source, reason, actor, frozen_at, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (window_no, bal_id, bal["bal_no"], bal.get("hair_no"), hair_batch,
             len(values), WINDOW_FROZEN, "complete",
             "完成落账同事务冻结静置序列（只读窗）", actor, ts, ts),
        )
        window_id = int(cur.lastrowid)
        for idx, val in enumerate(values):
            seq_no = int(seq_map[idx]) if seq_map else idx + 1
            conn.execute(
                "INSERT INTO rest_window_row(window_id, window_no, bal_id, bal_no, "
                "seq_no, reading, unit, frozen_at) VALUES (?,?,?,?,?,?,?,?)",
                (window_id, window_no, bal_id, bal["bal_no"], seq_no, val, "deg", ts),
            )
        conn.execute(
            "UPDATE balance_fit SET status=?, note=?, updated_at=? WHERE id=?",
            (COMPLETED, new_note, ts, bal_id),
        )
        conn.execute(
            "UPDATE rest_sequence SET status='已冻', frozen_at=? "
            "WHERE bal_id=? AND status='暂存'",
            (ts, bal_id),
        )
        # 升正：该摆轮此前被拒的旁路意图转为 promoted
        conn.execute(
            "UPDATE freeze_intent SET verdict='promoted', resolved_at=? "
            "WHERE bal_id=? AND verdict='rejected_rollback'",
            (ts, bal_id),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        # 唯一约束兜底：并发下另一事务已开窗 => 按重复完成认领，绝不造双窗
        existing = window_of_balance(bal_id)
        if existing is not None:
            return {"item": _get_balance(bal_id), "window": existing,
                    "lamp": lamp_of_balance(bal_id), "duplicate": True}
        raise FreezeError(f"静置只读窗落账争用失败（唯一约束）: {exc}",
                          code="freeze_race_conflict") from exc
    finally:
        conn.close()

    audit("balance_fit", bal_id, "freeze_complete",
          f"完成态 {COMPLETED} 与只读窗 {window_no} 同账落账，窗行 {len(values)}", actor)
    audit("rest_window", window_id, "freeze", f"冻结静置序列 {len(values)} 行", actor)
    return {"item": _get_balance(bal_id), "window": window_of_balance(bal_id),
            "lamp": lamp_of_balance(bal_id), "duplicate": False}


# ---------------------------------------------------------------------------
# 下游读集合（乙轨分叉）：等时只准读只读窗集合
# ---------------------------------------------------------------------------

def _todo_items() -> list[dict[str, Any]]:
    with db.connect() as conn:
        heads = conn.execute(
            "SELECT w.* FROM rest_window w "
            "JOIN balance_fit b ON b.id=w.bal_id "
            "WHERE b.status=? AND w.seq_count>0 "
            "AND EXISTS (SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id) "
            "ORDER BY w.id",
            (COMPLETED,),
        ).fetchall()
        items: list[dict[str, Any]] = []
        for h in heads:
            rows = conn.execute(
                "SELECT seq_no, reading FROM rest_window_row WHERE window_id=? "
                "ORDER BY seq_no, id", (h["id"],),
            ).fetchall()
            items.append({
                "bal_id": h["bal_id"], "bal_no": h["bal_no"],
                "hair_no": h["hair_no"], "hair_batch": h["hair_batch"],
                "window_id": h["id"], "window_no": h["window_no"],
                "seq_count": int(h["seq_count"]),
                "readings": [float(r["reading"]) for r in rows],
                "seq_nos": [int(r["seq_no"]) for r in rows],
                "frozen_at": h["frozen_at"], "actor": h["actor"],
                "state": "待测",
            })
    return items


def eligible_balances() -> list[dict[str, Any]]:
    """正式下游读集合：完成且有非空只读窗的摆轮（等时/后续工序只认这个集合）。"""
    return _todo_items()


def isochron_todo() -> dict[str, Any]:
    """等时待办：items=只读窗集合；blocked=挂红的无窗完成/倒挂窗。"""
    items = _todo_items()
    blocked = [lamp for lamp in balance_lamps() if lamp.get("lamp") == "red"]
    return {"items": items, "blocked": blocked,
            "summary_zh": f"等时待办读静置只读窗集合：可测 {len(items)} 个；挂红拒入 {len(blocked)} 个"}


def assert_bal_eligible(bal_no: str) -> dict[str, Any]:
    """等时性测写口门闩：bal_no 必须存在已冻非空只读窗，否则拒入。"""
    bal_no = str(bal_no or "").strip()
    if not bal_no:
        raise FreezeError("bal_no不能为空", code=CODE_NOT_FOUND)
    with db.connect() as conn:
        head = conn.execute(
            "SELECT w.* FROM rest_window w WHERE w.bal_no=? AND w.seq_count>0 "
            "AND EXISTS (SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id) "
            "ORDER BY w.id DESC LIMIT 1",
            (bal_no,),
        ).fetchone()
    if head is None:
        lamp = next((l for l in balance_lamps() if l.get("bal_no") == bal_no), None)
        reason = ("等时性测拒入：摆轮 %s 没有已冻的静置只读窗——"
                  "无窗完成不得刷成可测等时（等时改读只读窗集合）" % bal_no)
        if lamp and lamp.get("lamp") == "red":
            reason = "等时性测拒入：" + str(lamp.get("reason"))
        raise FreezeError(reason, code=CODE_WINDOW_NOT_FROZEN, lamp=lamp)
    return dict(head)


# ---------------------------------------------------------------------------
# 账实联查
# ---------------------------------------------------------------------------

def reconcile() -> dict[str, Any]:
    with db.connect() as conn:
        completed_raw = int(conn.execute(
            "SELECT COUNT(*) AS c FROM balance_fit WHERE status=?", (COMPLETED,)
        ).fetchone()["c"])
        window_heads = int(conn.execute("SELECT COUNT(*) AS c FROM rest_window").fetchone()["c"])
        window_rows = int(conn.execute("SELECT COUNT(*) AS c FROM rest_window_row").fetchone()["c"])
        completed_bound = int(conn.execute(
            "SELECT COUNT(DISTINCT b.id) AS c FROM balance_fit b "
            "JOIN rest_window w ON w.bal_id=b.id "
            "WHERE b.status=? AND w.seq_count>0 "
            "AND EXISTS (SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id)",
            (COMPLETED,),
        ).fetchone()["c"])

        red_windowless = [dict(r) for r in conn.execute(
            "SELECT b.id AS bal_id, b.bal_no, b.hair_no, b.status "
            "FROM balance_fit b WHERE b.status=? AND NOT EXISTS ("
            "SELECT 1 FROM rest_window w WHERE w.bal_id=b.id AND w.seq_count>0 "
            "AND EXISTS (SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id)) "
            "ORDER BY b.id", (COMPLETED,),
        ).fetchall()]
        red_orphan = [dict(r) for r in conn.execute(
            "SELECT w.id AS window_id, w.window_no, w.bal_id, w.bal_no, b.status AS balance_status "
            "FROM rest_window w LEFT JOIN balance_fit b ON b.id=w.bal_id "
            "WHERE b.id IS NULL OR b.status<>?", (COMPLETED,),
        ).fetchall()]
        red_empty = [dict(r) for r in conn.execute(
            "SELECT w.id AS window_id, w.window_no, w.bal_id, w.bal_no, w.seq_count "
            "FROM rest_window w WHERE w.seq_count=0 OR NOT EXISTS ("
            "SELECT 1 FROM rest_window_row r WHERE r.window_id=w.id)",
        ).fetchall()]
        dup_bal = [dict(r) for r in conn.execute(
            "SELECT bal_id, COUNT(*) AS c FROM rest_window GROUP BY bal_id HAVING c>1"
        ).fetchall()]
        dup_no = [dict(r) for r in conn.execute(
            "SELECT window_no, COUNT(*) AS c FROM rest_window GROUP BY window_no HAVING c>1"
        ).fetchall()]
        intent_count = int(conn.execute("SELECT COUNT(*) AS c FROM freeze_intent").fetchone()["c"])
        archive_count = int(conn.execute("SELECT COUNT(*) AS c FROM rest_archive").fetchone()["c"])

    for r in red_windowless:
        r["reason"] = "完成态在而静置只读窗空：禁止完成有、窗无（假绿·装校链路）"
    duplicate_windows = [{"type": "bal_id", **r} for r in dup_bal] + \
                        [{"type": "window_no", **r} for r in dup_no]
    ok = not (red_windowless or red_orphan or red_empty or duplicate_windows)
    return {
        "ok": ok,
        "accounts": {
            "completed_raw": completed_raw,
            "completed_bound": completed_bound,
            "completed_unbound": completed_raw - completed_bound,
            "window_heads": window_heads,
            "window_rows": window_rows,
            "intent_count": intent_count,
            "archive_count": archive_count,
        },
        "red_windowless_completed": red_windowless,
        "red_orphan_window": red_orphan,
        "red_empty_window": red_empty,
        "duplicate_windows": duplicate_windows,
        "summary_zh": (
            f"账实联查：裸完成 {completed_raw} 条 / 绑窗正式完成 {completed_bound} 条；"
            f"只读窗 {window_heads} 个、窗行 {window_rows} 行；"
            + ("账实相符，无红账。" if ok else "发现红账，禁止下游按裸完成读入。")
        ),
    }


def detail(bal_id: int) -> dict[str, Any]:
    bal = _get_balance(bal_id)
    if not bal:
        raise FreezeError(f"摆轮装校记录不存在: id={bal_id}", code=CODE_NOT_FOUND)
    with db.connect() as conn:
        last = conn.execute(
            "SELECT * FROM freeze_intent WHERE bal_id=? ORDER BY id DESC LIMIT 1", (bal_id,)
        ).fetchone()
    return {
        "item": bal,
        "lamp": lamp_of_balance(bal_id),
        "window": window_of_balance(bal_id),
        "last_reject": dict(last) if last else None,
    }
