#!/usr/bin/env python3
"""并发双请求·同下溢样本争用测（bytefence-02 / SMP-LEN-UF-02）。

争用失败测：两路同下溢样本并发，不得都推进成功。
口径（乙路径）：两路都必须同源拒解（长度下溢）、正式册零增、
隔离草稿 +2（一路一草稿），结局一致才算绿。

用法：
  python3 scripts/race_underflow.py --url http://127.0.0.1:14711
"""

import argparse
import json
import sys
import threading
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:14711")
    parser.add_argument("--user", default="fence01")
    parser.add_argument("--password", default="fence01")
    args = parser.parse_args()

    login = call(args.url, None, "POST", "/api/fence/session/enter",
                 {"username": args.user, "password": args.password})
    token = login["token"]
    summary0 = call(args.url, token, "GET", f"/api/fence/sessions/{SESSION}/summary")

    barrier = threading.Barrier(2)
    results = [None, None]
    errors = [None, None]

    def worker(slot, stream_id):
        try:
            barrier.wait(timeout=10)
            results[slot] = call(args.url, token, "POST", "/api/fence/ingest/chunk", {
                "session_code": SESSION,
                "stream_id": stream_id,
                "body": SMP_LEN_UF_02,
                "encoding": "hex",
            })
        except Exception as exc:  # noqa: BLE001 - 争用测要把异常当失败亮出来
            errors[slot] = exc

    threads = [
        threading.Thread(target=worker, args=(0, "uf02-race-a")),
        threading.Thread(target=worker, args=(1, "uf02-race-b")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    summary1 = call(args.url, token, "GET", f"/api/fence/sessions/{SESSION}/summary")
    official_delta = summary1["official_count"] - summary0["official_count"]
    isolated_delta = summary1["isolated_count"] - summary0["isolated_count"]

    ok = True
    for slot in (0, 1):
        if errors[slot] is not None:
            print(f"[红] 路 {slot} 请求异常: {errors[slot]}")
            ok = False
            continue
        body = results[slot]
        reasons = [r["reason"] for r in body["rejects"]]
        lane_ok = (
            body["frames_ok"] == 0
            and body["official_ids"] == []
            and reasons == [UNDERFLOW_REASON]
            and body["buffer_len"] == 0
        )
        print(f"路 {slot}: frames_ok={body['frames_ok']} official_ids={body['official_ids']}"
              f" rejects={reasons} buffer_len={body['buffer_len']} → {'绿' if lane_ok else '红'}")
        ok = ok and lane_ok

    print(f"正式册增量 {official_delta}（口径：0）· 隔离草稿增量 {isolated_delta}（口径：2）")
    ok = ok and official_delta == 0 and isolated_delta == 2
    print("结论:", "绿·两路同拒、无双成、无脏行" if ok else "红·争用失守")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
