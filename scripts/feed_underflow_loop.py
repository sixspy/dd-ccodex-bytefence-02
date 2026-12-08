#!/usr/bin/env python3
"""循环投喂下溢样本（SMP-LEN-UF-02）· 终端压测脚本（bytefence-02）。

对着运行中的服务反复投喂负长度样本，每轮校验：
  - frames_ok == 0（游标不得推进）
  - buffer_len == 0（污染段不得挂缓冲累积）
  - 正式册零增、隔离草稿每轮 +1（乙路径口径）
  - 服务进程 RSS 增量不得越出当班上限（默认 8192 KB，与看板 heap_limit_kb 同源）

用法：
  python3 scripts/feed_underflow_loop.py --url http://127.0.0.1:14711 \
      --pid <uvicorn_pid> [--rounds 300] [--ceiling-kb 8192]
"""

import argparse
import json
import sys
import urllib.request

SMP_LEN_UF_02 = (
    "42463032010001ffffffff"
    "42463032010001000000557b227265636f72645f6964223a225245432d55462d444952545922"
    "2c227469746c65223a22e4b88be6baa2e5a4b9e5b8a6222c22626f6479223a22e8b49fe995bf"
    "e5baa6e5908ee8b5b0e7a781e6a0b7e69cac227d"
)
SESSION = "DEC-2508A"
UNDERFLOW_REASON = "长度下溢（负长度）"


def call(url, token, method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())


def rss_kb(pid):
    with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise RuntimeError(f"读不到 pid {pid} 的 VmRSS")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:14711")
    parser.add_argument("--pid", type=int, required=True, help="uvicorn 服务进程 PID")
    parser.add_argument("--rounds", type=int, default=300)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--ceiling-kb", type=int, default=8192)
    parser.add_argument("--user", default="fence01")
    parser.add_argument("--password", default="fence01")
    args = parser.parse_args()

    login = call(args.url, None, "POST", "/api/fence/session/enter",
                 {"username": args.user, "password": args.password})
    token = login["token"]

    samples = call(args.url, token, "GET", "/api/fence/samples")
    pinned = {s["sample_code"]: s["hex_preview"] for s in samples}
    assert pinned.get("SMP-LEN-UF-02") == SMP_LEN_UF_02, "目录里的 SMP-LEN-UF-02 与夹具不一致"

    summary0 = call(args.url, token, "GET", f"/api/fence/sessions/{SESSION}/summary")

    def feed(stream_id):
        return call(args.url, token, "POST", "/api/fence/ingest/chunk", {
            "session_code": SESSION,
            "stream_id": stream_id,
            "body": SMP_LEN_UF_02,
            "encoding": "hex",
        })

    for i in range(args.warmup):
        feed(f"uf02-warm-{i}")
    rss_before = rss_kb(args.pid)

    bad = 0
    for i in range(args.rounds):
        body = feed(f"uf02-loop-{i}")
        ok = (
            body["frames_ok"] == 0
            and body["buffer_len"] == 0
            and [r["reason"] for r in body["rejects"]] == [UNDERFLOW_REASON]
        )
        if not ok:
            bad += 1
            print(f"[红] 第 {i} 轮游标面失守: {body}", flush=True)
    rss_after = rss_kb(args.pid)

    summary1 = call(args.url, token, "GET", f"/api/fence/sessions/{SESSION}/summary")
    official_delta = summary1["official_count"] - summary0["official_count"]
    isolated_delta = summary1["isolated_count"] - summary0["isolated_count"]
    rss_delta = rss_after - rss_before

    print(f"轮次 {args.rounds}（另热身 {args.warmup}）· 失守轮 {bad}")
    print(f"正式册增量 {official_delta}（口径：0）· 隔离草稿增量 {isolated_delta}"
          f"（口径：{args.warmup + args.rounds}）")
    print(f"服务 RSS {rss_before} → {rss_after} KB，增量 {rss_delta} KB"
          f"（当班上限 {args.ceiling_kb} KB）")

    ok = (
        bad == 0
        and official_delta == 0
        and isolated_delta == args.warmup + args.rounds
        and rss_delta <= args.ceiling_kb
    )
    print("结论:", "绿·内存未越线且口径一致" if ok else "红·目标未齐")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
