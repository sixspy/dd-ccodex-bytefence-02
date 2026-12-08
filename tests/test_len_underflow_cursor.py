"""失败测·游标面（bytefence-02 / SMP-LEN-UF-02）。

当班口径（乙路径，选定不改口）：负长度或下溢长度到达时解码游标禁推进，
不得跳下一魔数续解；下溢样本进隔离草稿，正式册零增，裁定不升正式。
本文件只钉游标面：游标停在下溢 TLV 头（偏移 5），推进前后位置可对。
"""

from backend.bytefence.codec.frame import (
    HEADER_LEN,
    DecodeReject,
    decode_container,
    decode_stream,
)

# 夹具 SMP-LEN-UF-02：BF02 v1 + TLV(tag=0x0001, len=0xFFFFFFFF 读作有符号为负)
# + 夹带的走私合法帧（REC-UF-DIRTY）。下溢点在偏移 5（TLV 头起始）。
SMP_LEN_UF_02 = bytes.fromhex(
    "42463032010001ffffffff"
    "42463032010001000000557b227265636f72645f6964223a225245432d55462d444952545922"
    "2c227469746c65223a22e4b88be6baa2e5a4b9e5b8a6222c22626f6479223a22e8b49fe995bf"
    "e5baa6e5908ee8b5b0e7a781e6a0b7e69cac227d"
)
UNDERFLOW_REASON = "长度下溢（负长度）"
UNDERFLOW_OFFSET = HEADER_LEN  # 游标须停在 TLV 头起始处，即偏移 5


def test_codec_cursor_pinned_at_underflow_header():
    """整包解码：游标停在下溢 TLV 头，不得推进到值区或更后。"""
    parsed = decode_container(SMP_LEN_UF_02)
    assert isinstance(parsed, DecodeReject)
    assert parsed.reason == UNDERFLOW_REASON
    # 推进前后位置可对：下溢前游标在偏移 5，拒解后仍报偏移 5，未前进。
    assert parsed.at_offset == UNDERFLOW_OFFSET


def test_stream_cursor_never_jumps_past_underflow():
    """流式解码：不得跳过负长度头去续解夹带帧，污染尾必须清空。"""
    oks, rejects, tail = decode_stream(SMP_LEN_UF_02)
    assert oks == [], "负长度后夹带的走私帧不得解码成功"
    assert len(rejects) == 1
    assert rejects[0].reason == UNDERFLOW_REASON
    assert rejects[0].at_offset == UNDERFLOW_OFFSET
    assert tail == b"", "污染段不得留在缓冲里等下一包"


def test_stream_underflow_header_alone_is_not_held_as_partial():
    """只到 11 字节下溢头：不得当半包挂起（那不是等数据，是负长度）。"""
    oks, rejects, tail = decode_stream(SMP_LEN_UF_02[:11])
    assert oks == []
    assert len(rejects) == 1
    assert rejects[0].reason == UNDERFLOW_REASON
    assert tail == b""


def test_ingest_api_cursor_surface(authed):
    """HTTP 主链路：投喂后 frames_ok 为零、缓冲清零、拒因同源。"""
    client, headers = authed
    before = client.get("/api/fence/buffers?session_code=DEC-2508A", headers=headers).json()
    response = client.post(
        "/api/fence/ingest/chunk",
        headers=headers,
        json={
            "session_code": "DEC-2508A",
            "stream_id": "uf02-cursor",
            "body": SMP_LEN_UF_02.hex(),
            "encoding": "hex",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["frames_ok"] == 0, "游标不得推进：下溢后任何帧都不得解出"
    assert body["official_ids"] == []
    assert [r["reason"] for r in body["rejects"]] == [UNDERFLOW_REASON]
    assert body["buffer_len"] == 0, "污染段不得挂在缓冲里"
    after = client.get("/api/fence/buffers?session_code=DEC-2508A", headers=headers).json()
    assert len(after) == len(before), "会话缓冲不得因下溢样本新增残留"
