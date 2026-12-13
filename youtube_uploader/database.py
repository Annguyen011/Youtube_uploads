"""SQLite persistence layer (WAL) for YouTube Automation Studio.

Provides schema, connection helpers, and idempotent migration from legacy JSON.
"""
import json
import os
import shutil
import sqlite3
import threading
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "studio.db")
_MIGRATION_LOCK = threading.Lock()


def _ensure_dir():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


def connect():
    _ensure_dir()
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    filename TEXT,
    size INTEGER,
    duration REAL,
    width INTEGER,
    height INTEGER,
    classification TEXT,
    fingerprint TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS upload_batches (
    id TEXT PRIMARY KEY,
    schedule_mode TEXT,
    options TEXT,
    halt_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS upload_jobs (
    id TEXT PRIMARY KEY,
    batch_id TEXT,
    video_id TEXT,
    title TEXT,
    path TEXT,
    schedule_mode TEXT,
    run_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    youtube_video_id TEXT,
    error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (batch_id) REFERENCES upload_batches(id)
);
CREATE TABLE IF NOT EXISTS upload_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    youtube_video_id TEXT,
    status TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY,
    job_id TEXT,
    run_at TEXT NOT NULL,
    timezone TEXT,
    status TEXT NOT NULL DEFAULT 'scheduled',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_cache (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trend_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT,
    payload TEXT NOT NULL,
    source TEXT,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_analytics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content_plans (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS error_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT,
    message TEXT NOT NULL,
    context TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cleanup_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    action TEXT NOT NULL,
    job_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_upload_jobs_status ON upload_jobs(status);
CREATE INDEX IF NOT EXISTS idx_upload_jobs_batch ON upload_jobs(batch_id);
CREATE INDEX IF NOT EXISTS idx_schedules_run_at ON schedules(run_at);
"""


def init_db():
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def migrate_from_json():
    """Idempotent migration from legacy JSON stores. Backs up originals."""
    with _MIGRATION_LOCK:
        init_db()
        backup_dir = os.path.join(BASE_DIR, "data", "json_backup")
        os.makedirs(backup_dir, exist_ok=True)
        # settings
        settings_path = os.path.join(BASE_DIR, "config", "settings.json")
        if os.path.exists(settings_path):
            try:
                with open(settings_path, encoding="utf-8") as f:
                    data = json.load(f)
                conn = connect()
                try:
                    now = datetime.utcnow().isoformat() + "Z"
                    for k, v in (data or {}).items():
                        conn.execute(
                            "INSERT OR IGNORE INTO settings (key,value,updated_at) VALUES (?,?,?)",
                            (str(k), json.dumps(v), now),
                        )
                    conn.commit()
                finally:
                    conn.close()
                shutil.copy2(settings_path, os.path.join(backup_dir, "settings.json"))
            except Exception:
                pass
        # scheduler jobs
        jobs_path = os.path.join(BASE_DIR, "jobs", "jobs.json")
        if os.path.exists(jobs_path):
            try:
                with open(jobs_path, encoding="utf-8") as f:
                    jobs = json.load(f)
                conn = connect()
                try:
                    now = datetime.utcnow().isoformat() + "Z"
                    for j in (jobs or []):
                        conn.execute(
                            "INSERT OR IGNORE INTO schedules (id,job_id,run_at,timezone,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                            (str(j.get("id")), str(j.get("id")), j.get("run_at"), None, j.get("status", "scheduled"), now, now),
                        )
                    conn.commit()
                finally:
                    conn.close()
                shutil.copy2(jobs_path, os.path.join(backup_dir, "jobs.json"))
            except Exception:
                pass
        # batches
        batches_dir = os.path.join(BASE_DIR, "jobs", "batches")
        if os.path.isdir(batches_dir):
            conn = connect()
            try:
                now = datetime.utcnow().isoformat() + "Z"
                for name in os.listdir(batches_dir):
                    if not name.endswith(".json"):
                        continue
                    p = os.path.join(batches_dir, name)
                    try:
                        with open(p, encoding="utf-8") as f:
                            b = json.load(f)
                    except Exception:
                        continue
                    bid = b.get("id") or name[:-5]
                    conn.execute(
                        "INSERT OR IGNORE INTO upload_batches (id,schedule_mode,options,halt_reason,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                        (str(bid), b.get("schedule_mode"), json.dumps(b.get("options", {})), b.get("halt_reason"), now, now),
                    )
                    for it in (b.get("items") or []):
                        conn.execute(
                            "INSERT OR IGNORE INTO upload_jobs (id,batch_id,title,path,schedule_mode,run_at,status,youtube_video_id,error,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (str(it.get("id", bid + "_" + str(it.get("index", 0)))), str(bid), it.get("title"), it.get("path"), b.get("schedule_mode"), it.get("schedule"), it.get("status", "pending"), it.get("youtube_video_id"), it.get("error"), now, now),
                        )
                conn.commit()
            finally:
                conn.close()
        return True
EOF
echo done