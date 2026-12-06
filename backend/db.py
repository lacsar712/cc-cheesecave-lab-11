# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("CHEESECAVE_DATA") or "/data")
DB_PATH = DATA / "cheesecave.sqlite3"

# 进程内写锁：同进程多线程并发签发的第一道串行化闸。
_WRITE_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS milk_tank(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tank_no TEXT NOT NULL,
  farm TEXT NOT NULL,
  liters REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS curd_cut(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  curd_no TEXT NOT NULL,
  tank_no TEXT NOT NULL,
  cut_min REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS press_form(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  press_no TEXT NOT NULL,
  curd_no TEXT NOT NULL,
  press_bar REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS brine_bath(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  brine_no TEXT NOT NULL,
  press_no TEXT NOT NULL,
  salt_pct REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cave_rack(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rack_no TEXT NOT NULL,
  brine_no TEXT NOT NULL,
  shelf TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS flip_patrol(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  flip_no TEXT NOT NULL,
  rack_no TEXT NOT NULL,
  flip_n REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS ripen_judge(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ripen_no TEXT NOT NULL,
  rack_no TEXT NOT NULL,
  days REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS crate_seal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  crate_no TEXT NOT NULL,
  ripen_no TEXT NOT NULL,
  box_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 检疫边：每次正式签发必须同事务落一条（edge_no 唯一，缺边即禁签）
CREATE TABLE IF NOT EXISTS crate_quarantine(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  edge_no TEXT NOT NULL UNIQUE,
  crate_no TEXT NOT NULL UNIQUE,
  ripen_no TEXT NOT NULL,
  status TEXT NOT NULL,
  result TEXT,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 双轨分流：intent 意图轨 / formal 正式轨；无检疫边的签行一律 intent+read_only
CREATE TABLE IF NOT EXISTS crate_seal_route(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  crate_no TEXT NOT NULL UNIQUE,
  ripen_no TEXT NOT NULL,
  track TEXT NOT NULL,
  read_only INTEGER NOT NULL DEFAULT 0,
  note TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.commit()


@contextmanager
def transaction():
    """串行化写事务：BEGIN IMMEDIATE 取写锁，异常整笔回滚。

    sqlite 写事务与进程内多线程并发时，先以模块锁串行化，再用
    BEGIN IMMEDIATE 保证跨连接/跨进程也不会撕裂账实。
    """
    with _WRITE_LOCK:
        conn = connect()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()


def audit(table: str, row_id: int, action: str, detail: str, actor: str, conn: sqlite3.Connection | None = None) -> None:
    sql = "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)"
    params = (table, row_id, action, detail, actor, now_iso())
    if conn is not None:
        # 在同一事务内落审计，保证与业务行同生共死
        conn.execute(sql, params)
        return
    with connect() as own:
        own.execute(sql, params)
        own.commit()
