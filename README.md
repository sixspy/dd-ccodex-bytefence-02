# 畸形字节流对抗编解码台（bytefence）

## 所属领域与场景

- **所属领域：系统与存储**
- **子方向：畸形字节流对抗编解码**
- **产品：嵌套 TLV 容器 BF02 的投喂/解码/正式册/隔离草稿/内存稳定看板**
- **正交说明：与 `projects/42-siloflux`（筒仓探头分片）不同机理，不考仓温/切流**

## 一键起环境

```bash
cd projects/43-bytefence
docker compose up -d --build
```

浏览器访问 `http://127.0.0.1:14712` ，工号 **fence01** / 口令 **fence01**。

本地开发（推荐跑题反馈）：

```bash
cd projects/43-bytefence
pip install -r requirements.txt
set BYTEFENCE_DB=data/bytefence.sqlite
uvicorn backend.bytefence.app:app --reload --port 14711
python -m pytest
```

环境变量 `BYTEFENCE_DB` 默认本地 `data/bytefence.sqlite`；Compose 内为 `/data/bytefence.sqlite`。

## 页面

| 页面 | 说明 |
| --- | --- |
| 登录 | 编解码值班登录 |
| 样本投喂台 | 十六进制/Base64 样本追加投喂与目录夹具 |
| 解码预览 | TLV 树预览与整包一次写入 |
| 正式记录册 | 解码成功的正式业务记录 |
| 隔离草稿台 | 畸形样本拒写后的隔离痕迹 |
| 内存与稳定看板 | 解码堆、尖峰、首包与齐套绿 |

## 容器格式（BF02）

字节序均为大端（BE）：

| 偏移 | 长度 | 含义 |
| --- | ---: | --- |
| 0 | 4 | 魔数 ASCII `BF02` |
| 4 | 1 | `version` 版本号 |
| 5 | … | TLV 序列：`tag` u16、`len` u32、value 字节 |

可选标签：`0x0001` 载荷 JSON、`0x0002` 嵌套容器、`0x0003` deflate 包裹、`0x0004` 字典项、`0x0005` 字典引用（u16 id）、`0x0006` 前一值 CRC32、`0x0007` 对齐填充。

投喂：`POST /api/fence/ingest/chunk`，字段 `session_code`、`stream_id`、`body`（hex/base64）、`encoding`。合法帧写入 `official_records`；基础畸形拒收并记隔离/拒收，**进程不崩**（主链路已实现浅树解析与结构化拒写）。

## 主接口

- `GET /api/fence/health`
- `POST /api/fence/session/enter` / `leave`
- `GET /api/fence/samples`、`/sessions`、`/records`、`/isolated`、`/buffers`
- `POST /api/fence/ingest/chunk`、`/ingest/oneshot`、`/decode/preview`
- `GET /api/fence/perf/snapshot`

十五个切口见 [CUTS.md](./CUTS.md)。
### 切口 2 已落地：负长度或下溢长度禁推进游标（bytefence-02）

- 复现样本 `SMP-LEN-UF-02`：`BF02 01` + `tag=0x0001` + `len=0xFFFFFFFF` + 尾随字节；
  长度按有符号读作 -1、按 32 位游标加法为下溢。
- **唯一裁定**：`codec/frame.length_underflows()` 判为真即不执行 `pos += length`，
  解码器回报 `underflow / cursor_before / cursor_after / advance_by`。
- **甲路径**：`POST /api/fence/codec/len-underflow/block`，body `mode=official`；
  只证明“游标不推进、正式册零增”，不写库。
- **乙路径**：同接口默认 `mode=draft`；下溢样本进隔离草稿（`status=quarantined`），
  正式册裁定前零增；`POST /api/fence/codec/len-underflow/adjudicate` 裁定为
  `rejected`，裁定后仍不升正式；草稿台永不显示“已接纳完整帧”。
- **争用**：写事务 `BEGIN IMMEDIATE` 串行化裁定与正式册增量；多路并发同下溢样本只
  累加 `repeat_count`，草稿行与正式册增量都零增。
- **多目标/内存**：循环投喂下溢样本时半包缓冲有界（≤1 MiB）、重复样本去重；
  看板 `GET /api/fence/perf/live` 按库面实测堆与尖峰；`GET /api/fence/metrics/underflow`
  一次读全 游标面 / 正式册面 / 隔离展示面，`three_faces_ok` 为终态判据。

终端自检：

```bash
export BYTEFENCE_DB=data/bytefence.sqlite
# 甲：零增
curl -s -X POST localhost:14711/api/fence/codec/len-underflow/block \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"session_code":"DEC-2508A","hex_body":"42463032010001ffffffffdeadbeef","mode":"official"}' | jq .official_grew   # false
# 三面
curl -s localhost:14711/api/fence/metrics/underflow -H "Authorization: Bearer $TOKEN" | jq .three_faces_ok       # true
```


## 种子

`fixtures/`：≥5 样本夹具（合法 + 多种畸形）、≥2 路解码会话、正式记录、隔离草稿、半包缓冲与内存快照种子行。