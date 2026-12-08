"""失败测·正式记录册面（bytefence-02 / SMP-LEN-UF-02）。

当班口径（乙路径，选定不改口）：下溢长度样本不得给正式册带来任何增量；
负长度声称区间里夹带的走私帧（REC-UF-DIRTY）永远不得出现在正式册。
"""

from backend.bytefence.codec.frame import encode_payload_record

SMP_LEN_UF_02 = (
    "42463032010001ffffffff"  # BF02 v1 + TLV(tag=0x0001, len=0xFFFFFFFF → 有符号 -1)
    "42463032010001000000557b227265636f72645f6964223a225245432d55462d444952545922"
    "2c227469746c65223a22e4b88be6baa2e5a4b9e5b8a6222c22626f6479223a22e8b49fe995bf"
    "e5baa6e5908ee8b5b0e7a781e6a0b7e69cac227d"
)
SMUGGLED_RECORD = "REC-UF-DIRTY"
SESSION = "DEC-2508A"


def _official_rows(client, headers):
    return client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()


def test_stream_ingest_underflow_zero_official_growth(authed):
    """流式投喂下溢样本：正式册计数零增，走私记录不得入册。"""
    client, headers = authed
    before = _official_rows(client, headers)
    response = client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={
            "session_code": SESSION,
            "stream_id": "uf02-official",
            "body": SMP_LEN_UF_02,
            "encoding": "hex",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["official_ids"] == []
    after = _official_rows(client, headers)
    assert len(after) == len(before), "下溢样本到达后正式册必须零增"
    assert all(r["record_id"] != SMUGGLED_RECORD for r in after)


def test_oneshot_underflow_never_lands_official(authed):
    """整包一次写入：下溢样本须拒写，拒因为下溢口径，正式册零增。"""
    client, headers = authed
    before = _official_rows(client, headers)
    response = client.post(
        "/api/fence/ingest/oneshot",
        headers=headers,
        json={"session_code": SESSION, "body": SMP_LEN_UF_02, "encoding": "hex"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["reason"] == "长度下溢（负长度）"
    assert body["official_ids"] == []
    after = _official_rows(client, headers)
    assert len(after) == len(before)


def test_preview_reports_underflow_without_writing(authed):
    """解码预览：同源拒因，且预览本身不落任何正式行。"""
    client, headers = authed
    before = _official_rows(client, headers)
    response = client.post(
        "/api/fence/decode/preview",
        headers=headers,
        json={"session_code": SESSION, "body": SMP_LEN_UF_02, "encoding": "hex"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["reason"] == "长度下溢（负长度）"
    after = _official_rows(client, headers)
    assert len(after) == len(before)


def test_repeated_underflow_feeds_keep_ledger_flat(authed):
    """连续投喂同一负长度样本：正式册计数始终不动。"""
    client, headers = authed
    before = _official_rows(client, headers)
    for round_no in range(3):
        response = client.post(
            "/api/fence/ingest/chunk",
            headers=headers,
            json={
                "session_code": SESSION,
                "stream_id": f"uf02-loop-{round_no}",
                "body": SMP_LEN_UF_02,
                "encoding": "hex",
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["frames_ok"] == 0
    after = _official_rows(client, headers)
    assert len(after) == len(before)
    assert all(r["record_id"] != SMUGGLED_RECORD for r in after)


def test_legit_frame_still_lands_after_underflow_rejected(authed):
    """对照组：下溢被拒后，同会话合法帧照常入册（拒写不误伤主链路）。"""
    client, headers = authed
    client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={
            "session_code": SESSION,
            "stream_id": "uf02-contrast",
            "body": SMP_LEN_UF_02,
            "encoding": "hex",
        },
    )
    good = encode_payload_record("REC-UF-GOOD", "对照合法帧", "下溢之后的正常记录")
    response = client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={
            "session_code": SESSION,
            "stream_id": "uf02-contrast",
            "body": good.hex(),
            "encoding": "hex",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["frames_ok"] == 1
    rows = _official_rows(client, headers)
    assert any(r["record_id"] == "REC-UF-GOOD" for r in rows)
    assert all(r["record_id"] != SMUGGLED_RECORD for r in rows)
