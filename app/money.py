"""Small date helper used by the Kailash stock store."""
from __future__ import annotations

from datetime import datetime


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
