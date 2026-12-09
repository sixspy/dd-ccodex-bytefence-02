"""切口 2（bytefence-02）全链路验收：游标面 / 正式册面 / 隔离展示面 + 内存上限。

主链路口径：负长度或下溢长度禁推进游标。
- 甲路径：下溢长度到达时游标不得推进，正式记录必须零增。
- 乙路径：下溢样本进隔离草稿，正式册裁定前零增，裁定后不得升正式。
- 争用：两路同下溢样本并发都不得推进成功。
- 内存：循环投喂下溢样本时缓冲与草稿行有界。
"""

import threading

from fastapi.testclient import TestClient

from backend.bytefence.app import create_app
from backend.bytefence.codec.frame import (
    LEN_UNDERFLOW_REASON,
    TAG_PAYLOAD,
    decode_container,
    encode_payload_record,
    parse_u32,
)

# SMP-LEN-UF-02：BF02 v1 + TLV(tag=0x0001, len=0xFFFFFFFF) + 尾随字节。
# 长度按有符号读作 -1，按 32 位游标加法下溢。
UF_HEX = "42463032010001ffffffffdeadbeefdeadbeefdeadbeefdeadbeef"
UF_RAW = bytes.fromhex(UF_HEX)


def _session_headers(client):
    token = client.post(
        "/api/fence/session/enter",
        json={"username": "fence01", "password": "fence01"},
    ).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _official_rows(client, headers, code="DEC-2508A"):
    return len(client.get(f"/api/fence/records?session_code={code}", headers=headers).json())


def test_underflow_hex_shape():
    """复现样本必须是 BF02 + tag 0x0001 + len 0xFFFFFFFF。"""
    assert UF_RAW[:4] == b"BF02"
    assert UF_RAW[4] == 1
    tag = int.from_bytes(UF_RAW[5:7], "big")
    raw_len = int.from_bytes(UF_RAW[7:11], "big")
    assert tag == TAG_PAYLOAD
    assert raw_len == 0xFFFFFFFF


def test_decode_container_does_not_advance_cursor():
    """游标面：解码器判下溢，游标推进前后一致。"""
    parsed = decode_container(UF_RAW, allow_trailing=True)
    assert not isinstance(parsed, dict)
    assert parsed.reason == LEN_UNDERFLOW_REASON
    assert parsed.underflow is True
    assert parsed.cursor_before == parsed.cursor_after
    assert parsed.advance_by == parse_u32(UF_RAW[7:11])
    # 值区起点 = 5 + 6 = 11；长度域的值未用于前进。
    assert parsed.cursor_before == 11


def test_jia_path_preview_never_writes_official(authed):
    """甲路径：official 模式只证明‘禁推进’，正式册零增。"""
    client, headers = authed
    before = _official_rows(client, headers)
    result = client.post(
        "/api/fence/codec/len-underflow/block",
        headers=headers,
        json={"session_code": "DEC-2508A", "hex_body": UF_HEX, "mode": "official"},
    ).json()
    assert result["underflow"] is True
    assert result["cursor_advanced"] is False
    assert result["wrote_official"] is False
    assert result["isolated_id"] is None
    assert result["official_before"] == before
    assert result["official_after"] == before
    assert _official_rows(client, headers) == before


def test_yi_path_draft_then_adjudicate_never_promotes(authed):
    """乙路径：草稿隔离 -> 裁定前正式零增 -> 裁定后仍不升正式。"""
    client, headers = authed
    before = _official_rows(client, headers)
    result = client.post(
        "/api/fence/codec/len-underflow/block",
        headers=headers,
        json={"session_code": "DEC-2508A", "hex_body": UF_HEX},
    ).json()
    assert result["underflow"] is True
    assert result["isolated_id"] is not None
    assert result["cursor_advanced"] is False
    assert result["wrote_official"] is False
    assert _official_rows(client, headers) == before

    drafts = client.get("/api/fence/isolated?session_code=DEC-2508A", headers=headers).json()
    underflow = [d for d in drafts if d["reason"] == LEN_UNDERFLOW_REASON]
    assert underflow and underflow[0]["status"] == "quarantined"
    assert underflow[0]["accepted_frame"] is False

    board = client.get("/api/fence/underflow/board", headers=headers).json()
    assert board["official_grew"] == 0
    assert board["status_text"] == "隔离待裁定"
    assert all(item["status"] != "accepted" for item in board["by_status"])

    adjudication = client.post(
        "/api/fence/codec/len-underflow/adjudicate",
        headers=headers,
        json={"session_code": "DEC-2508A", "draft_id": result["isolated_id"]},
    ).json()
    assert adjudication["ok"] is True
    assert adjudication["status"] == "rejected"
    assert adjudication["official_before"] == before
    assert adjudication["official_after"] == before
    assert adjudication["official_grew"] is False
    assert _official_rows(client, headers) == before

    after_board = client.get("/api/fence/underflow/board", headers=headers).json()
    assert after_board["status_text"] == "已裁定拒收"
    assert after_board["official_grew"] == 0


def test_yi_isolation_never_shows_accepted_frame(authed):
    """隔离展示面：下溢草稿只显示隔离/拒收，绝不显示‘已接纳完整帧’。"""
    client, headers = authed
    client.post(
        "/api/fence/codec/len-underflow/block",
        headers=headers,
        json={"session_code": "DEC-2508A", "hex_body": UF_HEX},
    )
    drafts = client.get("/api/fence/isolated?session_code=DEC-2508A", headers=headers).json()
    for d in drafts:
        assert d["accepted_frame"] is False
    rendered = client.get("/api/fence/isolated/board", headers=headers).json()
    assert rendered["accepted_frame_total"] == 0
    uf = [d for d in drafts if d["reason"] == LEN_UNDERFLOW_REASON][0]
    assert uf["cursor_before"] is not None and uf["cursor_before"] == uf["cursor_after"]


def test_main_chain_chunk_ingest_underflow_zero_official(authed):
    """主链路投喂：下溢样本走同一裁定，正式册零增，草稿进入隔离。"""
    client, headers = authed
    before = _official_rows(client, headers)
    result = client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={
            "session_code": "DEC-2508A",
            "stream_id": "uf-main",
            "body": UF_HEX,
            "encoding": "hex",
        },
    ).json()
    assert result["frames_ok"] == 0
    assert result["official_grew"] is False
    assert result["isolated_ids"]
    assert any(r["reason"] == LEN_UNDERFLOW_REASON for r in result["rejects"])
    assert _official_rows(client, headers) == before
    # 残包缓冲被清空：下溢样本不再留在半包窗口里反复重解析。
    assert result["buffer_len"] == 0


def test_oneshot_underflow_zero_official(authed):
    """整包写入通道：下溢样本同样零增正式，进隔离草稿。"""
    client, headers = authed
    before = _official_rows(client, headers)
    result = client.post(
        "/api/fence/ingest/oneshot",
        headers=headers,
        json={"session_code": "DEC-2508A", "body": UF_HEX, "encoding": "hex"},
    ).json()
    assert result["ok"] is False
    assert result["official_grew"] is False
    assert result["official_ids"] == []
    assert _official_rows(client, headers) == before


def test_leak_check_clean(authed):
    """正式册旁的下溢脏行探针必须干净。"""
    client, headers = authed
    for _ in range(5):
        client.post(
            "/api/fence/codec/len-underflow/block",
            headers=headers,
            json={"session_code": "DEC-2508A", "hex_body": UF_HEX},
        )
    leak = client.get("/api/fence/records/leak-check", headers=headers).json()
    assert leak["dirty"] is False
    assert leak["dirty_records"] == []
    assert leak["draft_official_grew"] == 0


def test_loop_feed_memory_bounded(authed):
    """循环投喂：缓冲与草稿行有界，正式册零增，看板堆在上限内。"""
    client, headers = authed
    before = _official_rows(client, headers)
    for _ in range(50):
        client.post(
            "/api/fence/ingest/chunk",
            headers=headers,
            json={
                "session_code": "DEC-2508A",
                "stream_id": "loop-feed",
                "body": UF_HEX,
                "encoding": "hex",
            },
        )
    footprint = client.get("/api/fence/buffers/footprint", headers=headers).json()
    assert footprint["buffer_bytes"] <= footprint["buffer_limit_bytes"]
    assert footprint["bounded"] is True
    # 重复下溢样本只累加 repeat_count，草稿行不随循环次数膨胀。
    assert footprint["underflow_draft_rows"] <= 2
    assert footprint["underflow_repeat_total"] >= 50
    assert _official_rows(client, headers) == before

    live = client.get("/api/fence/perf/live", headers=headers).json()
    assert live["budget"]["heap_ok"] is True
    assert live["buffer_bytes"] <= 1_048_576


def test_three_faces_metrics_ok(authed):
    """终态三面同时达标才算真过：探针接口一次读全。"""
    client, headers = authed
    client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={"session_code": "DEC-2508A", "stream_id": "faces", "body": UF_HEX, "encoding": "hex"},
    )
    metrics = client.get("/api/fence/metrics/underflow", headers=headers).json()
    assert metrics["cursor"]["buffer_within_limit"] is True
    assert metrics["official"]["dirty"] is False
    assert metrics["isolation"]["official_grew"] == 0
    assert all(item["status"] != "accepted" for item in metrics["isolation"]["by_status"])
    assert metrics["memory"]["heap_ok"] is True
    assert metrics["three_faces_ok"] is True


def test_two_way_concurrency_never_both_advance(authed):
    """争用：多路同下溢样本并发，无一推进成功、无一双成正式。"""
    client, headers = authed
    app = create_app()
    before = _official_rows(client, headers)
    results = []
    lock = threading.Lock()

    def worker():
        with TestClient(app) as local:
            resp = local.post(
                "/api/fence/codec/len-underflow/block",
                headers=headers,
                json={"session_code": "DEC-2508A", "hex_body": UF_HEX},
            ).json()
        with lock:
            results.append(resp)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 10
    assert all(r["cursor_advanced"] is False for r in results)
    assert all(r["wrote_official"] is False for r in results)
    assert all(r["official_after"] == before for r in results)
    assert _official_rows(client, headers) == before

    footprint = client.get("/api/fence/buffers/footprint", headers=headers).json()
    # 并发去重：同一会话同一样本只留一行草稿，其余累加 repeat_count。
    assert footprint["underflow_draft_rows"] <= 2


def test_double_write_same_sample_once():
    """两路同下溢样本各自裁定都成功，但正式册增量恒为 0（无双成正式）。"""
    app = create_app()
    with TestClient(app) as client:
        headers = _session_headers(client)
        results = []

        def worker():
            r = client.post(
                "/api/fence/codec/len-underflow/block",
                headers=headers,
                json={"session_code": "DEC-2508A", "hex_body": UF_HEX},
            ).json()
            results.append(r)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert all(r["wrote_official"] is False for r in results)
        assert len({r["official_after"] for r in results}) == 1


def test_valid_frame_does_not_crash_underflow_cut(authed):
    """回归：合法帧走切口 2 不得崩（历史 bug：把 DecodeOk 误当拒收）。"""
    client, headers = authed
    valid = next(
        s["hex_preview"] for s in client.get("/api/fence/samples", headers=headers).json()
        if s["sample_code"] == "SMP-VALID-01"
    )
    before = _official_rows(client, headers)
    for mode in ("draft", "official"):
        r = client.post(
            "/api/fence/codec/len-underflow/block",
            headers=headers,
            json={"session_code": "DEC-2508A", "hex_body": valid, "mode": mode},
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["ok"] is True
        assert data["underflow"] is False
        assert data["wrote_official"] is False
        assert data["isolated_id"] is None
    assert _official_rows(client, headers) == before
