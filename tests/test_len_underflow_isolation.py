"""失败测·隔离展示面（bytefence-02 / SMP-LEN-UF-02）。

当班口径（乙路径，选定不改口）：下溢意图进隔离草稿台，正式册裁定前零增；
裁定（对隔离字节重解码复核）仍须拒解，不得把下溢样升正式。
隔离台只许显示「拒写隔离」，绝不允许把下溢样显示成已接纳完整帧。
"""

SMP_LEN_UF_02 = (
    "42463032010001ffffffff"  # BF02 v1 + TLV(tag=0x0001, len=0xFFFFFFFF → 有符号 -1)
    "42463032010001000000557b227265636f72645f6964223a225245432d55462d444952545922"
    "2c227469746c65223a22e4b88be6baa2e5a4b9e5b8a6222c22626f6479223a22e8b49fe995bf"
    "e5baa6e5908ee8b5b0e7a781e6a0b7e69cac227d"
)
UNDERFLOW_REASON = "长度下溢（负长度）"
SESSION = "DEC-2508A"


def _feed(client, headers, stream_id="uf02-isolate"):
    response = client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={
            "session_code": SESSION,
            "stream_id": stream_id,
            "body": SMP_LEN_UF_02,
            "encoding": "hex",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _drafts(client, headers):
    return client.get(f"/api/fence/isolated?session_code={SESSION}", headers=headers).json()


def test_underflow_lands_in_quarantine_with_reason(authed):
    """投喂后隔离草稿台必须出现下溢草稿，拒因与主链路同源。"""
    client, headers = authed
    before = _drafts(client, headers)
    result = _feed(client, headers)
    assert result["isolated_ids"], "下溢样本必须落隔离草稿，不得无声消失"
    after = _drafts(client, headers)
    assert len(after) == len(before) + 1
    draft = after[0]
    assert draft["reason"] == UNDERFLOW_REASON
    assert draft["reason_label"], "隔离台必须给出可读标签，不得显示成已接纳完整帧"
    assert draft["hex_preview"].startswith("42463032010001ffffffff")
    assert draft["byte_len"] > 0


def test_quarantine_board_counts_underflow_reason(authed):
    """隔离看板按拒因聚合：下溢口径须单列一行。"""
    client, headers = authed
    _feed(client, headers, stream_id="uf02-board")
    board = client.get("/api/fence/isolated/board", headers=headers).json()
    reasons = {item["reason"]: item["count"] for item in board["by_reason"]}
    assert reasons.get(UNDERFLOW_REASON, 0) >= 1


def test_adjudication_never_promotes_underflow(authed):
    """裁定复核：把隔离草稿的字节重新解码，仍须拒解且正式册零增。"""
    client, headers = authed
    _feed(client, headers, stream_id="uf02-adjudicate")
    draft = _drafts(client, headers)[0]
    assert draft["reason"] == UNDERFLOW_REASON
    records_before = client.get(
        f"/api/fence/records?session_code={SESSION}", headers=headers
    ).json()

    # 裁定动作一：预览复核隔离字节 —— 仍须同源拒解。
    preview = client.post(
        "/api/fence/decode/preview",
        headers=headers,
        json={"session_code": SESSION, "body": draft["hex_preview"], "encoding": "hex"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["ok"] is False
    assert preview.json()["reason"] == UNDERFLOW_REASON

    # 裁定动作二：整包重投隔离字节 —— 不得升正式，仍落隔离。
    oneshot = client.post(
        "/api/fence/ingest/oneshot",
        headers=headers,
        json={"session_code": SESSION, "body": draft["hex_preview"], "encoding": "hex"},
    )
    assert oneshot.status_code == 200, oneshot.text
    assert oneshot.json()["ok"] is False
    assert oneshot.json()["reason"] == UNDERFLOW_REASON
    assert oneshot.json()["official_ids"] == []

    records_after = client.get(
        f"/api/fence/records?session_code={SESSION}", headers=headers
    ).json()
    assert len(records_after) == len(records_before), "裁定后下溢样不得升正式"


def test_three_surfaces_consistent_single_source(authed):
    """终态同源一致：游标面、正式册、隔离台三处读数必须讲同一个结局。"""
    client, headers = authed
    summary_before = client.get(
        f"/api/fence/sessions/{SESSION}/summary", headers=headers
    ).json()
    result = _feed(client, headers, stream_id="uf02-consistent")
    # 游标面：未推进（无帧解出、缓冲清零）。
    assert result["frames_ok"] == 0
    assert result["buffer_len"] == 0
    assert [r["reason"] for r in result["rejects"]] == [UNDERFLOW_REASON]
    # 正式册面：零增。
    summary_after = client.get(
        f"/api/fence/sessions/{SESSION}/summary", headers=headers
    ).json()
    assert summary_after["official_count"] == summary_before["official_count"]
    # 隔离台面：+1 且拒因同源。
    assert summary_after["isolated_count"] == summary_before["isolated_count"] + 1
    draft = _drafts(client, headers)[0]
    assert draft["reason"] == UNDERFLOW_REASON
