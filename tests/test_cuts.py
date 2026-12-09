from backend.bytefence.cut_registry import MODULES, all_cuts


def test_fifteen_cuts_registered():
    book = all_cuts()
    assert len(book) == 15
    assert [item["cut"] for item in book] == list(range(1, 16))


def test_each_cut_pending(authed):
    client, headers = authed
    for mod in MODULES:
        if mod.CUT_NO == 15:
            response = client.post(mod.PATH, headers=headers, json={})
        elif mod.CUT_NO == 10:
            response = client.post(mod.PATH, headers=headers, json={"session_code": "DEC-2508A"})
        elif mod.CUT_NO == 14:
            response = client.post(
                mod.PATH,
                headers=headers,
                json={"session_code": "DEC-2508A", "last_block": 2},
            )
        elif mod.CUT_NO in (12, 13):
            response = client.post(
                mod.PATH,
                headers=headers,
                json={"session_code": "DEC-2508A", "stream_id": "cut-test"},
            )
        elif mod.CUT_NO == 2:
            # 切口 2 已实现：真实下溢裁定（详见 test_underflow.py）。
            response = client.post(
                mod.PATH,
                headers=headers,
                json={
                    "session_code": "DEC-2508A",
                    "hex_body": "42463032010001ffffffffdeadbeefdeadbeef",
                },
            )
        else:
            response = client.post(
                mod.PATH,
                headers=headers,
                json={"session_code": "DEC-2508A", "hex_body": "424630320100"},
            )
        assert response.status_code == 200, mod.PATH
        data = response.json()
        if mod.CUT_NO == 2:
            # 已实现切口：下溢不推进游标、不写正式。
            assert data.get("pending") is False
            assert data.get("underflow") is True
            assert data.get("cursor_advanced") is False
            assert data.get("wrote_official") is False
            continue
        assert data.get("pending") is True
        assert data.get("wrote") is False