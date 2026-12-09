export function buildCutBody(cut, sessionCode, streamId) {
  const base = { session_code: sessionCode, stream_id: streamId || "demo-stream" };
  if (cut === 10 || cut === 15) {
    if (cut === 15) {
      return {};
    }
    return { session_code: sessionCode };
  }
  if (cut === 12 || cut === 13) {
    return base;
  }
  if (cut === 14) {
    return { session_code: sessionCode, last_block: 3 };
  }
  if (cut === 2) {
    // 切口 2 的复现样本：SMP-LEN-UF-02（len=0xFFFFFFFF，读作负值/32 位下溢）。
    return {
      session_code: sessionCode,
      hex_body: "42463032010001ffffffffdeadbeefdeadbeefdeadbeefdeadbeef",
    };
  }
  return { session_code: sessionCode, hex_body: "424630320100" };
}