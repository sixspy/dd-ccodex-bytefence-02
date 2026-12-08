"""切口 2：负长度或下溢长度禁推进游标。

当班口径（乙路径，选定不改口）：下溢长度到达时游标不得推进；
下溢意图进隔离草稿，正式册在裁定前零增，裁定后不得把下溢样升正式。
本端点只做观测回包（空桩纪律：pending、不写正式表），
真正的拦截在主链路 codec/frame.py 与 stream/decode_ingest.py。
"""

from backend.bytefence.codec.frame import (
    LEN_UNDERFLOW_REASON,
    DecodeReject,
    decode_container,
)
from backend.bytefence.lookup import require_session
from backend.bytefence.pending import cut_response

CUT_NO = 2
TITLE = "负长度或下溢长度禁推进游标"
PATH = "/api/fence/codec/len-underflow/block"
DOCTRINE = "乙路径：下溢意图进隔离草稿，正式册零增，裁定不升正式"


def block_len_underflow(conn, session_code: str, hex_body: str, *, operator: str) -> dict:
    require_session(conn, session_code)
    text = (hex_body or "").strip()
    observation = {
        "session_code": session_code,
        "hex_len": len(text),
        "operator": operator,
        "doctrine": DOCTRINE,
        "official_growth": 0,
    }
    raw = b""
    if text:
        try:
            raw = bytes.fromhex(text)
        except ValueError:
            observation["hex_error"] = "十六进制无法解析"
            return cut_response(CUT_NO, TITLE, "样本非合法十六进制", observation=observation)
    if raw:
        parsed = decode_container(raw, allow_trailing=True)
        if isinstance(parsed, DecodeReject):
            observation.update(
                {
                    "rejected": True,
                    "reason": parsed.reason,
                    "cursor_at": parsed.at_offset,
                    "underflow_blocked": parsed.reason == LEN_UNDERFLOW_REASON,
                }
            )
        else:
            observation.update(
                {
                    "rejected": False,
                    "records_seen": len(parsed.records),
                    "note": "非下溢样本，本切口不拦截",
                }
            )
    return cut_response(
        CUT_NO,
        TITLE,
        "主链路已接通：负长度或下溢长度到达时游标停推进，样本落隔离草稿，正式册零增",
        observation=observation,
    )
