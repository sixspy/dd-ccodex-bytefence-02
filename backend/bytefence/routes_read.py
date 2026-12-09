"""读接口与样本投喂主链路。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.bytefence.auth import enter, leave, user_dep
from backend.bytefence.codec.frame import body_from_text, preview_tree
from backend.bytefence.codec.len_underflow import underflow_board
from backend.bytefence.cut_registry import all_cuts
from backend.bytefence.db import session, write_session
from backend.bytefence.lookup import Missing
from backend.bytefence.perf.snapshot import latest_snapshot, live_snapshot
from backend.bytefence.records import underflow_leak_check, list_records, record_stats, session_record_summary
from backend.bytefence.samples import list_decode_sessions, list_samples
from backend.bytefence.shadow import draft_board, list_drafts
from backend.bytefence.stream.decode_ingest import (
    buffer_state,
    ingest_footprint,
    one_shot_ingest,
    preview_bytes,
    append_chunk,
)
from backend.bytefence.vocab import session_badge, session_phase_rail

router = APIRouter(prefix="/api/fence", tags=["编解码读"])


class LoginIn(BaseModel):
    username: str
    password: str


class IngestIn(BaseModel):
    session_code: str
    stream_id: str = Field(min_length=1, default="default")
    body: str = ""
    encoding: str = "hex"


class PreviewIn(BaseModel):
    session_code: str
    body: str = ""
    encoding: str = "hex"


def _read(fn, *args, **kwargs):
    try:
        with session() as conn:
            return fn(conn, *args, **kwargs)
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _write(fn, *args, **kwargs):
    try:
        with write_session() as conn:
            return fn(conn, *args, **kwargs)
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/health")
def health():
    return {"ok": True, "service": "畸形字节流对抗编解码台"}


@router.post("/session/enter")
def session_enter(body: LoginIn):
    with session() as conn:
        found = enter(conn, body.username, body.password)
    if found is None:
        raise HTTPException(status_code=401, detail="工号或口令不对")
    return found


@router.post("/session/leave")
def session_leave(user: dict = Depends(user_dep)):
    with session() as conn:
        leave(conn, user["token"])
    return {"ok": True}


@router.get("/cuts")
def cuts(_user: dict = Depends(user_dep)):
    return {"cuts": all_cuts()}


@router.get("/samples")
def samples(_user: dict = Depends(user_dep)):
    return _read(list_samples)


@router.get("/sessions")
def decode_sessions(open_only: bool = False, _user: dict = Depends(user_dep)):
    rows = _read(list_decode_sessions, open_only)
    for row in rows:
        row["badge"] = session_badge(row.get("status", "open"))
        row["phase_rail"] = session_phase_rail(row.get("status", "open"))
    return rows


@router.get("/sessions/{session_code}/summary")
def session_summary(session_code: str, _user: dict = Depends(user_dep)):
    return _read(session_record_summary, session_code)


@router.get("/records")
def records(session_code: str | None = None, _user: dict = Depends(user_dep)):
    return _read(list_records, session_code)


@router.get("/records/stats")
def records_stats(_user: dict = Depends(user_dep)):
    return _read(record_stats)


@router.get("/records/leak-check")
def records_leak_check(session_code: str | None = None, _user: dict = Depends(user_dep)):
    """正式记录册旁的下溢泄漏探针：必须为 dirty=False。"""
    return _read(underflow_leak_check, session_code)


@router.get("/underflow/board")
def underflow_draft_board(_user: dict = Depends(user_dep)):
    return _read(underflow_board)


@router.get("/isolated")
def isolated(session_code: str | None = None, _user: dict = Depends(user_dep)):
    return _read(list_drafts, session_code)


@router.get("/isolated/board")
def isolated_board(_user: dict = Depends(user_dep)):
    return _read(draft_board)


@router.get("/buffers")
def buffers(session_code: str | None = None, _user: dict = Depends(user_dep)):
    rows = _read(buffer_state, session_code)
    for row in rows:
        row["limit_bytes"] = 1_048_576
    return rows


@router.get("/buffers/footprint")
def buffers_footprint(_user: dict = Depends(user_dep)):
    """循环投喂下的实际库面占用：半包字节 + 草稿行膨胀 + 拒收计数。"""
    return _read(ingest_footprint)


@router.post("/ingest/chunk")
def ingest_chunk(body: IngestIn, user: dict = Depends(user_dep)):
    try:
        chunk = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _ingest(conn):
        result = append_chunk(conn, body.session_code, body.stream_id, chunk)
        result["operator"] = user["display_name"]
        return result

    return _write(_ingest)


@router.post("/ingest/oneshot")
def ingest_oneshot(body: PreviewIn, user: dict = Depends(user_dep)):
    try:
        raw = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _one(conn):
        result = one_shot_ingest(conn, body.session_code, raw)
        result["operator"] = user["display_name"]
        return result

    return _write(_one)


@router.post("/decode/preview")
def decode_preview(body: PreviewIn, user: dict = Depends(user_dep)):
    try:
        raw = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _preview(conn):
        tree = preview_bytes(conn, body.session_code, raw)
        tree["operator"] = user["display_name"]
        if raw:
            tree["raw_len"] = len(raw)
        return tree

    return _read(_preview)


@router.post("/decode/preview-raw")
def decode_preview_raw(body: PreviewIn, _user: dict = Depends(user_dep)):
    try:
        raw = body_from_text(body.body, body.encoding)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return preview_tree(raw)


@router.get("/perf/snapshot")
def perf_snapshot(_user: dict = Depends(user_dep)):
    return _read(latest_snapshot)


@router.get("/perf/live")
def perf_live(_user: dict = Depends(user_dep)):
    """按当前库面实测的即时快照：循环投喂后堆与尖峰随真值走。"""
    return _read(live_snapshot)


@router.get("/metrics/underflow")
def metrics_underflow(_user: dict = Depends(user_dep)):
    """终端探测用的单接口汇总：游标面 / 正式册面 / 隔离展示面 同时可读。"""
    def _metrics(conn):
        footprint = ingest_footprint(conn)
        leak = underflow_leak_check(conn)
        board = underflow_board(conn)
        live = live_snapshot(conn)
        return {
            "cursor": {
                "draft_rows": footprint["underflow_draft_rows"],
                "repeat_total": footprint["underflow_repeat_total"],
                "buffer_bytes": footprint["buffer_bytes"],
                "buffer_within_limit": footprint["buffer_within_limit"],
                "bounded": footprint["bounded"],
            },
            "official": {
                "official_rows": footprint["official_rows"],
                "official_grew_from_drafts": leak["draft_official_grew"],
                "dirty": leak["dirty"],
                "dirty_records": leak["dirty_records"],
            },
            "isolation": {
                "total": board["total"],
                "by_status": board["by_status"],
                "status_text": board["status_text"],
                "official_grew": board["official_grew"],
            },
            "memory": {
                "buffer_bytes": live["buffer_bytes"],
                "draft_rows": live["draft_rows"],
                "decode_heap_kb": live["decode_heap_kb"],
                "peak_heap_kb": live["peak_heap_kb"],
                "heap_ok": live["budget"]["heap_ok"],
                "peak_ok": live["budget"]["peak_ok"],
                "official_rows": live["official_rows"],
            },
            "three_faces_ok": bool(
                not leak["dirty"]
                and footprint["bounded"]
                and board["official_grew"] == 0
                and all(item["status"] != "accepted" for item in board["by_status"])
            ),
        }

    return _read(_metrics)