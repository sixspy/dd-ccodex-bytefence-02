"""切口 2：负长度或下溢长度禁推进游标。

单一裁定：`length_underflows()` 判为真时，该长度不得用于推进游标。
- 甲路径：游标不推进，正式记录零增。
- 乙路径：样本进隔离草稿、状态 quarantined；裁定后状态定型为 rejected，
  正式册在裁定前后都只增“裁定前已存条数”这一基线，下溢样本永不升正式。
- 争用：同一会话/流的下溢样本在多路并发下也只能零增；写事务以
  BEGIN IMMEDIATE 串行化，后到者在同一把锁内重新读正式册基线。

`decide_len_policy()` 是甲/乙两条路径共用的唯一裁量函数，
保证不会出现“一套样本两套结局”。
"""

from __future__ import annotations

from backend.bytefence.clock import now_text
from backend.bytefence.codec.frame import (
    LEN_UNDERFLOW_REASON,
    DecodeOk,
    DecodeReject,
    body_from_text,
    decode_container,
)
from backend.bytefence.db import one
from backend.bytefence.lookup import require_session

CUT_NO = 2
TITLE = "负长度或下溢长度禁推进游标"
PATH = "/api/fence/codec/len-underflow/block"
ADJUDICATE_PATH = "/api/fence/codec/len-underflow/adjudicate"

DRAFT_STATUS_QUARANTINED = "quarantined"
DRAFT_STATUS_REJECTED = "rejected"
VERDICT_LEN_UNDERFLOW = "负长度或下溢长度：禁推进游标，禁升正式"

CHANNEL_OFFICIAL = "official"
CHANNEL_DRAFT = "draft"


def decide_len_policy(
    *,
    underflow: bool,
    reason: str,
    cursor_before: int | None,
    cursor_after: int | None,
    official_before: int,
    official_after: int,
) -> dict:
    """唯一裁定函数：甲/乙两路都只走这一条结论。"""
    cursor_advanced = (
        None if cursor_before is None or cursor_after is None else cursor_after > cursor_before
    )
    official_grew = official_after > official_before
    # 本函数只对拒收样本求值：任何拒收都不接纳为正式；
    # 下溢样本另有唯一裁定文案，绝不因线程/通道不同而改变结局。
    accepted = False
    verdict = VERDICT_LEN_UNDERFLOW if underflow else f"非下溢拒收：{reason}"
    return {
        "reason": reason,
        "underflow": underflow,
        "cursor_before": cursor_before,
        "cursor_after": cursor_after,
        "cursor_advanced": cursor_advanced,
        "advance_by": None,
        "official_before": official_before,
        "official_after": official_after,
        "official_grew": official_grew,
        "accepted": accepted,
        "verdict": verdict,
    }


def official_count(conn, session_code: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM official_records WHERE session_code = ? AND official = 1",
        (session_code,),
    ).fetchone()
    return int(row["c"] or 0)


def _parse_hex(hex_body: str) -> bytes:
    try:
        return body_from_text(hex_body or "", "hex")
    except ValueError:
        return b""


def _probe(raw: bytes) -> DecodeReject | DecodeOk:
    parsed = decode_container(raw, allow_trailing=True)
    if isinstance(parsed, DecodeReject):
        return parsed
    return parsed


def record_underflow_draft(
    conn,
    session_code: str,
    *,
    reason: str,
    raw: bytes,
    cursor_before: int | None,
    cursor_after: int | None,
    advance_by: int | None,
    official_before: int,
    channel: str,
) -> int:
    """下溢样本进隔离草稿；status 恒为 quarantined，等裁定。

    分离保留：同一会话下同一样本字节重复投喂时，只累加 repeat_count，
    不再新增草稿行（避免循环投喂把草稿表撑爆）。
    """
    raw_hex = raw[:120].hex()
    found = one(
        conn,
        """
        SELECT id FROM isolated_drafts
        WHERE session_code = ? AND reason = ? AND hex_preview = ? AND status = ?
        ORDER BY id DESC LIMIT 1
        """,
        (session_code, reason, raw_hex, DRAFT_STATUS_QUARANTINED),
    )
    if found is not None:
        conn.execute(
            "UPDATE isolated_drafts SET repeat_count = repeat_count + 1 WHERE id = ?",
            (found["id"],),
        )
        return int(found["id"])
    conn.execute(
        """
        INSERT INTO isolated_drafts (
          session_code, reason, hex_preview, isolated_at, byte_len,
          status, verdict, cursor_before, cursor_after, advance_by,
          official_before, official_after, channel, frame_state, note
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_code,
            reason,
            raw_hex,
            now_text(),
            len(raw),
            DRAFT_STATUS_QUARANTINED,
            "",
            cursor_before,
            cursor_after,
            advance_by,
            official_before,
            official_before,
            channel,
            "draft",
            "下溢样本已隔离，待裁定；正式册不得因本样本增行",
        ),
    )
    row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
    return int(row["id"])


def adjudicate_len_underflow(
    conn,
    session_code: str,
    draft_id: int,
    *,
    operator: str,
    verdict: str = VERDICT_LEN_UNDERFLOW,
) -> dict:
    """裁定：只允许‘拒收’，严禁把下溢样升正式。"""
    require_session(conn, session_code)
    row = one(
        conn,
        """
        SELECT id, reason, cursor_before, cursor_after, advance_by, official_before,
               status, verdict
        FROM isolated_drafts WHERE id = ? AND session_code = ?
        """,
        (draft_id, session_code),
    )
    if row is None:
        raise ValueError(f"隔离草稿 {draft_id} 不存在")
    if row["reason"] != LEN_UNDERFLOW_REASON:
        raise ValueError("该草稿不是负长度/下溢样本，不走本裁定")
    if row["status"] == DRAFT_STATUS_REJECTED:
        # 重复裁定同一条：结论幂等，不重复写裁定行。
        official_after = official_count(conn, session_code)
        existing = one(
            conn,
            "SELECT adjudicated_at, verdict FROM underflow_adjudications WHERE draft_id = ? AND session_code = ?",
            (draft_id, session_code),
        )
        return {
            "ok": True,
            "draft_id": draft_id,
            "verdict": existing["verdict"] if existing else row["verdict"],
            "status": DRAFT_STATUS_REJECTED,
            "official_before": int(official_after),
            "official_after": int(official_after),
            "official_grew": False,
            "adjudicated_at": existing["adjudicated_at"] if existing else None,
            "idempotent": True,
        }
    official_before = official_count(conn, session_code)
    official_after = official_before  # 裁定不增正式行
    conn.execute(
        """
        UPDATE isolated_drafts
        SET status = ?, verdict = ?, official_after = ?, adjudicated_at = ?, note = ?
        WHERE id = ? AND session_code = ?
        """,
        (
            DRAFT_STATUS_REJECTED,
            verdict,
            official_after,
            now_text(),
            "裁定拒收；下溢样不得升正式记录",
            draft_id,
            session_code,
        ),
    )
    conn.execute(
        """
        INSERT INTO underflow_adjudications (
          session_code, draft_id, verdict, cursor_before, cursor_after, advance_by,
          official_before, official_after, adjudicated_at, operator
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_code,
            draft_id,
            verdict,
            row["cursor_before"],
            row["cursor_after"],
            row["advance_by"],
            official_before,
            official_after,
            now_text(),
            operator,
        ),
    )
    return {
        "ok": True,
        "draft_id": draft_id,
        "verdict": verdict,
        "status": DRAFT_STATUS_REJECTED,
        "official_before": official_before,
        "official_after": official_after,
        "official_grew": False,
        "idempotent": False,
    }


def _result(
    *,
    session_code: str,
    channel: str,
    raw: bytes,
    parsed,
    official_before: int,
    official_after: int,
    draft_id: int | None,
    extra: dict | None = None,
) -> dict:
    decision = decide_len_policy(
        underflow=bool(getattr(parsed, "underflow", False)),
        reason=parsed.reason,
        cursor_before=getattr(parsed, "cursor_before", None),
        cursor_after=getattr(parsed, "cursor_after", None),
        official_before=official_before,
        official_after=official_after,
    )
    decision["advance_by"] = getattr(parsed, "advance_by", None)
    decision.update(
        {
            "ok": False,
            "pending": False,
            "wrote_official": official_after > official_before,
            "official_ids": [],
            "isolated_id": draft_id,
            "session_code": session_code,
            "channel": channel,
            "byte_len": len(raw),
            "hex_preview": raw[:120].hex(),
        }
    )
    if extra:
        decision.update(extra)
    return decision


def evaluate_len_underflow(
    conn,
    session_code: str,
    hex_body: str,
    *,
    operator: str,
    channel: str = CHANNEL_DRAFT,
) -> dict:
    """无副作用的裁定预览：读长度、判下溢、对比游标前后位置。

    甲路径（channel=official）只允许在 preview 里证明“禁推进、零增”，
    绝不落正式行。
    """
    require_session(conn, session_code)
    raw = _parse_hex(hex_body)
    parsed = _probe(raw)
    before = official_count(conn, session_code)
    if isinstance(parsed, DecodeOk):
        return {
            "ok": True,
            "pending": False,
            "reason": "",
            "underflow": False,
            "accepted": True,
            "verdict": "合法帧",
            "official_before": before,
            "official_after": before,
            "wrote_official": False,
            "isolated_id": None,
            "wire_official_ids": [],
            "session_code": session_code,
            "channel": channel,
            "byte_len": len(raw),
            "operator": operator,
            "detail": "合法帧；正式册增行只走整包/流式写入通道，本预览不写库",
        }
    return _result(
        session_code=session_code,
        channel=channel,
        raw=raw,
        parsed=parsed,
        official_before=before,
        official_after=before,
        draft_id=None,
        extra={"operator": operator, "detail": "只做裁定预览，不写正式册、不建隔离草稿"},
    )


def block_len_underflow(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
    """乙路径：下溢样本进隔离草稿，正式册在裁定前零增。"""
    require_session(conn, session_code)
    raw = _parse_hex(hex_body)
    parsed = _probe(raw)
    before = official_count(conn, session_code)
    if isinstance(parsed, DecodeOk):
        # 合法帧不归本刀：拒绝借道写正式。
        return {
            "ok": True,
            "pending": False,
            "reason": "",
            "underflow": False,
            "verdict": "合法帧，不走下溢隔离",
            "official_before": before,
            "official_after": before,
            "wrote_official": False,
            "isolated_id": None,
            "session_code": session_code,
            "operator": operator,
            "channel": CHANNEL_DRAFT,
            "detail": "合法帧不在下溢切口内写册",
        }
    if not parsed.underflow:
        return _result(
            session_code=session_code,
            channel=CHANNEL_DRAFT,
            raw=raw,
            parsed=parsed,
            official_before=before,
            official_after=before,
            draft_id=None,
            extra={"operator": operator, "detail": "非下溢拒收，交各切口处理；本刀不建草稿"},
        )
    draft_id = record_underflow_draft(
        conn,
        session_code,
        reason=parsed.reason,
        raw=raw,
        cursor_before=parsed.cursor_before,
        cursor_after=parsed.cursor_after,
        advance_by=parsed.advance_by,
        official_before=before,
        channel=CHANNEL_DRAFT,
    )
    after = official_count(conn, session_code)
    return _result(
        session_code=session_code,
        channel=CHANNEL_DRAFT,
        raw=raw,
        parsed=parsed,
        official_before=before,
        official_after=after,
        draft_id=draft_id,
        extra={
            "operator": operator,
            "detail": "下溢样本仅进隔离草稿；正式册零增，待裁定",
            "status": DRAFT_STATUS_QUARANTINED,
            "frame_state": "draft",
        },
    )


def underflow_board(conn) -> dict:
    """隔离草稿台的裁定面：下溢样本必须显示‘隔离待裁定/已拒收’，不得显示已接纳。"""
    rows = conn.execute(
        """
        SELECT status, COUNT(*) AS c, SUM(CASE WHEN official_after > official_before THEN 1 ELSE 0 END) AS grew
        FROM isolated_drafts
        WHERE reason = ?
        GROUP BY status
        """,
        (LEN_UNDERFLOW_REASON,),
    ).fetchall()
    by_status = [{"status": r["status"], "count": int(r["c"] or 0)} for r in rows]
    total = sum(item["count"] for item in by_status)
    grew = sum(int(r["grew"] or 0) for r in rows)
    if total == 0:
        status_text = "无下溢隔离样本"
    elif any(i["status"] == DRAFT_STATUS_QUARANTINED for i in by_status):
        status_text = "隔离待裁定"
    else:
        status_text = "已裁定拒收"
    return {
        "total": total,
        "by_status": by_status,
        "official_grew": grew,
        "status_text": status_text,
        "summary_note": "下溢样本只能显示隔离/拒收，禁止显示为已接纳完整帧",
    }
