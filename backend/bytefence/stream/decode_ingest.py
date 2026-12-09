"""样本字节缓冲、解码预览与正式记录写入。"""

from backend.bytefence.clock import now_text
from backend.bytefence.codec.frame import (
    LEN_UNDERFLOW_REASON,
    DecodeReject,
    PARTIAL_REASONS,
    decode_container,
    decode_stream,
)
from backend.bytefence.codec.len_underflow import (
    CHANNEL_DRAFT,
    decide_len_policy,
    record_underflow_draft,
    official_count,
)
from backend.bytefence.db import one
from backend.bytefence.lookup import normalize_stream_id, require_session

# 同一条残包缓冲的硬上限：循环投喂不得让半包无限累积。
MAX_BUFFER_BYTES = 1_048_576
# 拒收事件表的滑动窗口上限：循环投喂下事件计数不无界膨胀。
MAX_REJECT_EVENTS = 5000


def _log_reject(conn, session_code: str, stream_id: str, reason: str, byte_len: int) -> None:
    conn.execute(
        """
        INSERT INTO ingest_rejects (session_code, stream_id, reason, rejected_at, byte_len)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session_code, stream_id, reason, now_text(), byte_len),
    )
    # 超出窗口后按最旧行滑出，保证拒收事件面也有界。
    excess = conn.execute(
        "SELECT COUNT(*) AS c FROM ingest_rejects WHERE session_code = ?",
        (session_code,),
    ).fetchone()
    excess = int(excess["c"] or 0) - MAX_REJECT_EVENTS
    if excess > 0:
        conn.execute(
            """
            DELETE FROM ingest_rejects WHERE id IN (
              SELECT id FROM ingest_rejects WHERE session_code = ? ORDER BY id ASC LIMIT ?
            )
            """,
            (session_code, excess),
        )


def _load_buffer(conn, session_code: str, stream_id: str) -> bytes:
    row = one(
        conn,
        "SELECT raw_bytes FROM ingest_buffer WHERE session_code = ? AND stream_id = ?",
        (session_code, stream_id),
    )
    if row is None:
        return b""
    return bytes(row["raw_bytes"])


def _save_buffer(conn, session_code: str, stream_id: str, data: bytes) -> None:
    if len(data) > MAX_BUFFER_BYTES:
        # 永不把超限残包写回库：内存看板据此保持恒在上限内。
        data = b""
    conn.execute(
        """
        INSERT INTO ingest_buffer (session_code, stream_id, raw_bytes, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(session_code, stream_id) DO UPDATE SET
          raw_bytes = excluded.raw_bytes,
          updated_at = excluded.updated_at
        """,
        (session_code, stream_id, data, now_text()),
    )


def _isolate(conn, session_code: str, reason: str, raw: bytes) -> int:
    preview = raw[:120].hex()
    conn.execute(
        """
        INSERT INTO isolated_drafts (session_code, reason, hex_preview, isolated_at, byte_len)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session_code, reason, preview, now_text(), len(raw)),
    )
    return conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]


def _write_records(conn, session_code: str, parsed, stream_id: str) -> list[int]:
    ids: list[int] = []
    for rec in parsed.records:
        conn.execute(
            """
            INSERT INTO official_records (
              session_code, record_id, title, body, payload_json, decoded_at, container_version, official
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                session_code,
                str(rec.get("record_id", f"auto-{stream_id}")),
                str(rec.get("title", "未命名记录")),
                str(rec.get("body", "")),
                __import__("json").dumps(rec, ensure_ascii=False),
                now_text(),
                parsed.version,
            ),
        )
        ids.append(conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])
    return ids


def append_chunk(conn, session_code: str, stream_id: str, chunk: bytes) -> dict:
    require_session(conn, session_code)
    stream_id = normalize_stream_id(stream_id)
    before_official = official_count(conn, session_code)
    merged = _load_buffer(conn, session_code, stream_id) + chunk
    oks, rejects, tail = decode_stream(merged)
    official_ids: list[int] = []
    isolate_ids: list[int] = []
    underflow_notes: list[dict] = []

    for reject in rejects:
        if reject.reason in PARTIAL_REASONS:
            continue
        if reject.reason == LEN_UNDERFLOW_REASON:
            # 主链路同样走唯一裁定：下溢不过游标、不写正式，只进隔离草稿。
            decision = decide_len_policy(
                underflow=True,
                reason=reject.reason,
                cursor_before=reject.cursor_before,
                cursor_after=reject.cursor_after,
                official_before=before_official,
                official_after=before_official,
            )
            _log_reject(conn, session_code, stream_id, reject.reason, reject.byte_len)
            draft_id = record_underflow_draft(
                conn,
                session_code,
                reason=reject.reason,
                raw=chunk,
                cursor_before=reject.cursor_before,
                cursor_after=reject.cursor_after,
                advance_by=reject.advance_by,
                official_before=before_official,
                channel=CHANNEL_DRAFT,
            )
            isolate_ids.append(draft_id)
            decision["draft_id"] = draft_id
            decision["cursor_advanced"] = False
            underflow_notes.append(decision)
            continue
        _log_reject(conn, session_code, stream_id, reject.reason, reject.byte_len)
        if reject.reason not in ("帧前噪声",):
            isolate_ids.append(_isolate(conn, session_code, reject.reason, chunk))
    for ok in oks:
        official_ids.extend(_write_records(conn, session_code, ok, stream_id))
    _save_buffer(conn, session_code, stream_id, tail)
    after_official = official_count(conn, session_code)
    return {
        "session_code": session_code,
        "stream_id": stream_id,
        "appended": len(chunk),
        "buffer_len": len(tail),
        "frames_ok": len(oks),
        "rejects": [{"reason": r.reason, "byte_len": r.byte_len} for r in rejects],
        "official_ids": official_ids,
        "isolated_ids": isolate_ids,
        "underflow": underflow_notes,
        "official_before": before_official,
        "official_after": after_official,
        "official_grew": after_official > before_official,
        "complete": len(tail) == 0 and len(oks) > 0 and not rejects,
    }


def preview_bytes(conn, session_code: str, raw: bytes) -> dict:
    require_session(conn, session_code)
    from backend.bytefence.codec.frame import preview_tree

    return preview_tree(raw)


def one_shot_ingest(conn, session_code: str, raw: bytes) -> dict:
    require_session(conn, session_code)
    before_official = official_count(conn, session_code)
    parsed = decode_container(raw)
    if isinstance(parsed, DecodeReject):
        if parsed.reason == LEN_UNDERFLOW_REASON:
            _log_reject(conn, session_code, "oneshot", parsed.reason, parsed.byte_len)
            decision = decide_len_policy(
                underflow=True,
                reason=parsed.reason,
                cursor_before=parsed.cursor_before,
                cursor_after=parsed.cursor_after,
                official_before=before_official,
                official_after=before_official,
            )
            draft_id = record_underflow_draft(
                conn,
                session_code,
                reason=parsed.reason,
                raw=raw,
                cursor_before=parsed.cursor_before,
                cursor_after=parsed.cursor_after,
                advance_by=parsed.advance_by,
                official_before=before_official,
                channel=CHANNEL_DRAFT,
            )
            decision.update(
                {
                    "ok": False,
                    "reason": parsed.reason,
                    "isolated_id": draft_id,
                    "official_ids": [],
                    "official_before": before_official,
                    "official_after": before_official,
                    "official_grew": False,
                    "status": "quarantined",
                    "frame_state": "draft",
                }
            )
            return decision
        _log_reject(conn, session_code, "oneshot", parsed.reason, parsed.byte_len)
        draft_id = _isolate(conn, session_code, parsed.reason, raw)
        return {
            "ok": False,
            "reason": parsed.reason,
            "isolated_id": draft_id,
            "official_ids": [],
        }
    ids = _write_records(conn, session_code, parsed, "oneshot")
    after = official_count(conn, session_code)
    return {
        "ok": True,
        "official_ids": ids,
        "records": parsed.records,
        "version": parsed.version,
        "official_before": before_official,
        "official_after": after,
    }


def buffer_state(conn, session_code: str | None = None) -> list[dict]:
    if session_code:
        rows = conn.execute(
            """
            SELECT session_code, stream_id, length(raw_bytes) AS buf_len, updated_at
            FROM ingest_buffer WHERE session_code = ? AND length(raw_bytes) > 0
            ORDER BY updated_at DESC
            """,
            (session_code,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT session_code, stream_id, length(raw_bytes) AS buf_len, updated_at
            FROM ingest_buffer WHERE length(raw_bytes) > 0
            ORDER BY updated_at DESC LIMIT 200
            """
        ).fetchall()
    return [dict(r) for r in rows]


# 拒收事件表的上限（滑动窗口，见 _log_reject）已在模块顶部定义。


def ingest_footprint(conn) -> dict:
    """循环投喂下的真实内存判据（库面计数，非静态估重）。

    - buffer_bytes：所有半包缓冲实占字节（应有界于 MAX_BUFFER_BYTES）；
    - draft_rows：隔离草稿行数（重复下溢样本只累加 repeat_count，行数不膨胀）；
    - official_rows：正式记录行数（下溢样本循环投喂时必须恒为零增）。
    """
    buf = conn.execute("SELECT COALESCE(SUM(length(raw_bytes)), 0) AS b FROM ingest_buffer").fetchone()
    draft = conn.execute(
        """
        SELECT COUNT(*) AS rows, COALESCE(SUM(repeat_count), 0) AS repeats
        FROM isolated_drafts WHERE reason = ?
        """,
        (LEN_UNDERFLOW_REASON,),
    ).fetchone()
    official = conn.execute("SELECT COUNT(*) AS c FROM official_records").fetchone()
    rejects = conn.execute("SELECT COUNT(*) AS c FROM ingest_rejects").fetchone()
    reject_total = int(rejects["c"] or 0)
    return {
        "reject_events": reject_total,
        "reject_events_capped": reject_total <= MAX_REJECT_EVENTS,
        "buffer_bytes": int(buf["b"] or 0),
        "buffer_limit_bytes": MAX_BUFFER_BYTES,
        "buffer_within_limit": int(buf["b"] or 0) <= MAX_BUFFER_BYTES,
        "underflow_draft_rows": int(draft["rows"] or 0),
        "underflow_repeat_total": int(draft["repeats"] or 0),
        "official_rows": int(official["c"] or 0),
        "bounded": int(buf["b"] or 0) <= MAX_BUFFER_BYTES,
    }
