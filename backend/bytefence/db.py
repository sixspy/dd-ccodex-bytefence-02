"""SQLite 连接与表结构。库路径由环境变量 BYTEFENCE_DB 指定。"""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL,
  role_name TEXT NOT NULL,
  bench_lane TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  username TEXT NOT NULL REFERENCES users(username),
  issued_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sample_catalog (
  id INTEGER PRIMARY KEY,
  sample_code TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  kind TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  hex_preview TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS decode_sessions (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL,
  operator_name TEXT NOT NULL,
  opened_at TEXT NOT NULL,
  closed_at TEXT,
  status TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS ingest_buffer (
  session_code TEXT NOT NULL,
  stream_id TEXT NOT NULL,
  raw_bytes BLOB NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (session_code, stream_id)
);

CREATE TABLE IF NOT EXISTS official_records (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL REFERENCES decode_sessions(session_code),
  record_id TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  decoded_at TEXT NOT NULL,
  container_version INTEGER NOT NULL,
  official INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS isolated_drafts (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL,
  reason TEXT NOT NULL,
  hex_preview TEXT NOT NULL,
  isolated_at TEXT NOT NULL,
  byte_len INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_rejects (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL,
  stream_id TEXT NOT NULL,
  reason TEXT NOT NULL,
  rejected_at TEXT NOT NULL,
  byte_len INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_stability_log (
  id INTEGER PRIMARY KEY,
  captured_at TEXT NOT NULL,
  decode_heap_kb REAL NOT NULL,
  peak_heap_kb REAL NOT NULL,
  samples_decoded INTEGER NOT NULL,
  rejects_count INTEGER NOT NULL,
  budget_green INTEGER NOT NULL DEFAULT 0,
  ttfb_ms REAL NOT NULL,
  notes TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_records_session ON official_records (session_code, decoded_at);
CREATE INDEX IF NOT EXISTS idx_drafts_session ON isolated_drafts (session_code, isolated_at);
CREATE INDEX IF NOT EXISTS idx_reject_session ON ingest_rejects (session_code, rejected_at);
CREATE INDEX IF NOT EXISTS idx_decode_open ON decode_sessions (status, opened_at);
"""

# 切口 2 的表结构：隔离草稿的裁定侧栏 + 唯一同源裁定记录表。
# 全部为附加列/附加表，冷库升级无害，不改动既有表语义。
UNDERFLOW_DDL = """
ALTER TABLE isolated_drafts ADD COLUMN status TEXT NOT NULL DEFAULT 'quarantined';
ALTER TABLE isolated_drafts ADD COLUMN verdict TEXT NOT NULL DEFAULT '';
ALTER TABLE isolated_drafts ADD COLUMN cursor_before INTEGER;
ALTER TABLE isolated_drafts ADD COLUMN cursor_after INTEGER;
ALTER TABLE isolated_drafts ADD COLUMN advance_by INTEGER;
ALTER TABLE isolated_drafts ADD COLUMN official_before INTEGER NOT NULL DEFAULT 0;
ALTER TABLE isolated_drafts ADD COLUMN official_after INTEGER NOT NULL DEFAULT 0;
ALTER TABLE isolated_drafts ADD COLUMN adjudicated_at TEXT;
ALTER TABLE isolated_drafts ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE isolated_drafts ADD COLUMN channel TEXT NOT NULL DEFAULT '';
ALTER TABLE isolated_drafts ADD COLUMN frame_state TEXT NOT NULL DEFAULT '';
ALTER TABLE isolated_drafts ADD COLUMN repeat_count INTEGER NOT NULL DEFAULT 1;
CREATE TABLE IF NOT EXISTS underflow_adjudications (
  id INTEGER PRIMARY KEY,
  session_code TEXT NOT NULL,
  draft_id INTEGER NOT NULL,
  verdict TEXT NOT NULL,
  cursor_before INTEGER,
  cursor_after INTEGER,
  advance_by INTEGER,
  official_before INTEGER NOT NULL DEFAULT 0,
  official_after INTEGER NOT NULL DEFAULT 0,
  adjudicated_at TEXT NOT NULL,
  operator TEXT NOT NULL DEFAULT ''
);
"""

# 端口 1 之前 INSERT isolated_drafts 只给五列的写法仍要兼容，故 core 行不含新增列。
DRAFT_INSERT_COLUMNS = "session_code, reason, hex_preview, isolated_at, byte_len"

_UNDERFLOW_COLUMNS_READY = False


def _apply_underflow_schema(conn: sqlite3.Connection) -> None:
    """逐条执行 ADD COLUMN；重复列以 duplicate column 报错，忽略即可。"""
    for stmt in UNDERFLOW_DDL.strip().split(";"):
        stmt = stmt.strip()
        if not stmt:
            continue
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc).lower():
                raise


def db_path() -> Path:
    raw = os.environ.get("BYTEFENCE_DB")
    if raw:
        return Path(raw)
    return ROOT / "data" / "bytefence.sqlite"


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _apply_underflow_schema(conn)


def one(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchone()


def all_rows(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchall()


def as_bool(value) -> bool:
    return bool(value)


def num(value, places: int = 2):
    if value is None:
        return None
    return round(float(value), places)


@contextmanager
def session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def write_session():
    """写事务：BEGIN IMMEDIATE 先取写锁，使长度裁定与正式册写入在同一临界区。

    并发两路同下溢样本时，后者等待前者提交后在同一把写锁内重新裁定，
    裁定与正式增量为零这在库层面可判定，不依赖应用内的“先读后写”。
    """
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
