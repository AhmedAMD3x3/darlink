"""Database access. One SQLite connection per request, foreign keys always on."""
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import current_app, g

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(path):
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_error=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def create_schema(path):
    con = connect(path)
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.commit()
    con.close()


def now():
    """Local time as text that sorts correctly, e.g. 2026-12-22 14:30:00."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def one(sql, args=()):
    return get_db().execute(sql, args).fetchone()


def many(sql, args=()):
    return get_db().execute(sql, args).fetchall()
