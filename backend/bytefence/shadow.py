"""隔离草稿台。"""

from backend.bytefence.vocab import reject_reason_label

# 切口 2 的展示口径：下溢样本只许显示隔离/裁定，绝不许显示“已接纳完整帧”。
DRAFT_STATUS_LABEL = {
    "quarantined": "隔离待裁定",
    "rejected": "已裁定拒收",
}
UNDERFLOW_REASON = "负长度或下溢长度"


def draft_display_state(reason: str, status: str) -> dict:
    if reason == UNDERFLOW_REASON:
        label = DRAFT_STATUS_LABEL.get(status, "隔离待裁定")
    else:
        # 其它畸形草稿不套用下溢裁定文案，但也绝不显示为已接纳。
        label = "隔离草稿"
    return {
        "status": status if status in DRAFT_STATUS_LABEL else "quarantined",
        "status_label": label,
        "accepted_frame": False,
        "frame_state": "draft",
    }


def list_drafts(conn, session_code: str | None = None, limit: int = 200) -> list[dict]:
    columns = [
        "id",
        "session_code",
        "reason",
        "hex_preview",
        "isolated_at",
        "byte_len",
        "status",
        "verdict",
        "cursor_before",
        "cursor_after",
        "advance_by",
        "official_before",
        "official_after",
        "adjudicated_at",
        "channel",
        "frame_state",
        "note",
        "repeat_count",
    ]
    select = ", ".join(columns)
    if session_code:
        rows = conn.execute(
            f"""
            SELECT {select}
            FROM isolated_drafts WHERE session_code = ?
            ORDER BY id DESC LIMIT ?
            """,
            (session_code, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""
            SELECT {select}
            FROM isolated_drafts ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["reason_label"] = reject_reason_label(item["reason"])
        display = draft_display_state(item["reason"], item.get("status"))
        item.update(display)
        # 显式布尔：下溢/拒收草稿永不为已接纳完整帧。
        item["accepted_frame"] = False
        item["official_grew"] = bool(
            (item.get("official_after") or 0) > (item.get("official_before") or 0)
        )
        out.append(item)
    return out


def draft_board(conn) -> dict:
    rows = conn.execute(
        """
        SELECT reason, COUNT(*) AS c FROM isolated_drafts GROUP BY reason ORDER BY c DESC
        """
    ).fetchall()
    reasons = [{"reason": r["reason"], "label": reject_reason_label(r["reason"]), "count": r["c"]} for r in rows]
    total = sum(r["count"] for r in reasons)

    status_rows = conn.execute(
        """
        SELECT status, COUNT(*) AS c FROM isolated_drafts GROUP BY status ORDER BY c DESC
        """
    ).fetchall()
    by_status = [
        {"status": r["status"], "label": DRAFT_STATUS_LABEL.get(r["status"], r["status"]), "count": int(r["c"] or 0)}
        for r in status_rows
    ]
    return {
        "total": total,
        "by_reason": reasons,
        "by_status": by_status,
        "accepted_frame_total": 0,
    }
