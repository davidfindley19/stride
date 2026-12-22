"""A daily copy of everything Stride can't download again: the database, goals,
race, weights, shoes and the training plan. Kept in backup/auto/ (not in git)
for two weeks. Tokens, passcodes and API keys are never included.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import date

log = logging.getLogger("stride.backups")
KEEP = 14
FILES = ("goals.json", "race.json", "weight_log.json", "shoes.json", "winter_plan.json", "meals.json", "recovery_meals.json")
_NAME = re.compile(r"^stride-(\d{4}-\d{2}-\d{2})\.zip$")


def folder(here: str) -> str:
    return os.path.join(here, "backup", "auto")


def dates(here: str) -> list[str]:
    try:
        return sorted(m.group(1) for m in map(_NAME.match, os.listdir(folder(here))) if m)
    except FileNotFoundError:
        return []


def make(here: str, db_path: str, day: date) -> str:
    """Write the day's backup (replacing an earlier one from the same day) and drop old ones."""
    out_dir = folder(here)
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    final = os.path.join(out_dir, f"stride-{day.isoformat()}.zip")
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        snap = os.path.join(tmp, "stride.db")
        src, dst = sqlite3.connect(db_path), sqlite3.connect(snap)
        try:
            src.backup(dst)          # a consistent copy even while Stride is writing
            if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("the database copy didn't pass its check")
        finally:
            src.close()
            dst.close()
        part = os.path.join(tmp, "part.zip")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "stride.db")
            for name in FILES:
                p = os.path.join(here, name)
                if os.path.isfile(p):
                    z.write(p, name)
        os.chmod(part, 0o600)
        os.replace(part, final)
    for old in dates(here)[:-KEEP]:
        os.remove(os.path.join(out_dir, f"stride-{old}.zip"))
    return final


def start(here: str, db_path: str) -> None:
    """Check every hour, so a Mac that was asleep still gets its backup when it wakes."""
    def loop():
        while True:
            try:
                today = date.today()
                if today.isoformat() not in dates(here):
                    make(here, db_path, today)
            except Exception:  # noqa: BLE001 - try again next hour
                log.exception("backup failed")
            time.sleep(3600)
    threading.Thread(target=loop, name="backups", daemon=True).start()
