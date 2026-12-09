"""正式记录册查询。"""

from backend.bytefence.codec.frame import LEN_UNDERFLOW_REASON
from backend.bytefence.db import num


def underflow_leak_check(conn, session_code: str | None = None) -> dict:
    """正式册旁的下溢/脏记录探针。

    判据：正式册里不得出现任何 payload_json 声称负长度/下溢、
    或 record_id 明确标为下溢样。dirty=True 即假绿。
    """
    if session_code:
        rows = conn.execute(
            """
            SELECT id, session_code, record_id, payload_json
            FROM official_records WHERE session_code = ?
            """,
            (session_code,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, session_code, record_id, payload_json FROM official_records"
        ).fetchall()
    dirty_rows = []
    for row in rows:
        payload = row["payload_json"] or ""
        if LEN_UNDERFLOW_REASON in payload or "下溢" in payload or "NEG-LEN" in (row["record_id"] or ""):
            dirty_rows.append(
                {
                    "id": row["id"],
                    "session_code": row["session_code"],
                    "record_id": row["record_id"],
                    "reason": "正式册出现下溢/脏记录",
                }
            )
    # 同时核对：下溢草稿 official_after 不得大于 official_before。
    draft_grew = conn.execute(
        """
        SELECT COUNT(*) AS c FROM isolated_drafts
        WHERE reason = ? AND official_after > official_before
        """,
        (LEN_UNDERFLOW_REASON,),
    ).fetchone()
    official_cnt = conn.execute("SELECT COUNT(*) AS c FROM official_records").fetchone()
    return {
        "dirty": bool(dirty_rows) or int(draft_grew["c"] or 0) > 0,
        "dirty_records": dirty_rows,
        "official_total": int(official_cnt["c"] or 0),
        "draft_official_grew": int(draft_grew["c"] or 0),
        "checked_session": session_code,
    }


def list_records(conn, session_code: str | None = None, limit: int = 200) -> list[dict]:
    if session_code:
        rows = conn.execute(
            """
            SELECT id, session_code, record_id, title, body, decoded_at, container_version, official
            FROM official_records WHERE session_code = ?
            ORDER BY id DESC LIMIT ?
            """,
            (session_code, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, session_code, record_id, title, body, decoded_at, container_version, official
            FROM official_records ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["body_preview"] = (item["body"] or "")[:160]
        out.append(item)
    return out


def record_stats(conn) -> dict:
    row = conn.execute(
        """
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN official = 1 THEN 1 ELSE 0 END) AS official_cnt
        FROM official_records
        """
    ).fetchone()
    sessions = conn.execute("SELECT COUNT(*) AS c FROM decode_sessions WHERE status = 'open'").fetchone()
    return {
        "record_total": int(row["total"] or 0),
        "official_total": int(row["official_cnt"] or 0),
        "open_sessions": int(sessions["c"] or 0),
    }


def session_record_summary(conn, session_code: str) -> dict:
    row = conn.execute(
        """
        SELECT COUNT(*) AS c FROM official_records WHERE session_code = ?
        """,
        (session_code,),
    ).fetchone()
    reject_row = conn.execute(
        "SELECT COUNT(*) AS c FROM ingest_rejects WHERE session_code = ?",
        (session_code,),
    ).fetchone()
    draft_row = conn.execute(
        "SELECT COUNT(*) AS c FROM isolated_drafts WHERE session_code = ?",
        (session_code,),
    ).fetchone()
    return {
        "session_code": session_code,
        "official_count": int(row["c"] or 0),
        "reject_count": int(reject_row["c"] or 0),
        "isolated_count": int(draft_row["c"] or 0),
        "ratio_ok": num(
            (int(row["c"] or 0) / max(1, int(row["c"] or 0) + int(draft_row["c"] or 0))) * 100,
            1,
        ),
    }