# -*- coding: utf-8 -*-
"""Shared test bootstrap: isolate the sqlite DB and reset it before each test."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="cheesecave-tests-")
os.environ["CHEESECAVE_DATA"] = _TMP
os.environ.setdefault("LAB_FRONTEND", str(Path(__file__).resolve().parents[1] / "frontend"))

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


@pytest.fixture(autouse=True)
def fresh_db():
    """Create the schema and wipe every business table before each test."""
    from db import connect, ensure_db

    ensure_db()
    with connect() as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        for t in tables:
            conn.execute(f"DELETE FROM {t}")
        conn.commit()
    from auth import ensure_users

    ensure_users()
    yield
