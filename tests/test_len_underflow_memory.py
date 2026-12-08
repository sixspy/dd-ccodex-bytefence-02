"""循环压测·内存目标（bytefence-02 / SMP-LEN-UF-02）。

多目标之二：循环投喂下溢样本时内存占用不得越出当班上限。
当班上限取看板同源阈值 heap_limit_kb = 8192 KB；缓冲必须每轮清零，
正式册零增，隔离草稿每轮 +1（有界行，不在进程内堆积）。
"""

import gc

SMP_LEN_UF_02 = (
    "42463032010001ffffffff"
    "42463032010001000000557b227265636f72645f6964223a225245432d55462d444952545922"
    "2c227469746c65223a22e4b88be6baa2e5a4b9e5b8a6222c22626f6479223a22e8b49fe995bf"
    "e5baa6e5908ee8b5b0e7a781e6a0b7e69cac227d"
)
SESSION = "DEC-2508A"
HEAP_LIMIT_KB = 8192  # 当班上限：与内存与稳定看板 heap_limit_kb 同源
WARMUP_ROUNDS = 20
STRESS_ROUNDS = 200


def _rss_kb() -> int:
    with open("/proc/self/status", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise RuntimeError("读不到 VmRSS")


def _feed(client, headers, stream_id):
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


def test_loop_feed_underflow_memory_within_ceiling(authed):
    client, headers = authed
    summary0 = client.get(f"/api/fence/sessions/{SESSION}/summary", headers=headers).json()

    for i in range(WARMUP_ROUNDS):
        _feed(client, headers, f"uf02-warm-{i}")
    gc.collect()
    rss_before = _rss_kb()

    for i in range(STRESS_ROUNDS):
        body = _feed(client, headers, f"uf02-stress-{i}")
        assert body["frames_ok"] == 0, "下溢样本任何一轮都不得解出正式帧"
        assert body["buffer_len"] == 0, "污染段不得挂在缓冲里累积"
    gc.collect()
    rss_after = _rss_kb()

    delta_kb = rss_after - rss_before
    assert delta_kb <= HEAP_LIMIT_KB, (
        f"循环投喂 {STRESS_ROUNDS} 轮下溢样本后 RSS 增长 {delta_kb} KB，"
        f"越出当班上限 {HEAP_LIMIT_KB} KB"
    )

    summary1 = client.get(f"/api/fence/sessions/{SESSION}/summary", headers=headers).json()
    total = WARMUP_ROUNDS + STRESS_ROUNDS
    assert summary1["official_count"] == summary0["official_count"], "正式册必须零增"
    assert summary1["isolated_count"] == summary0["isolated_count"] + total
