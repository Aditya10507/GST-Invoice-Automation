# Backend/config.py
# One place for paths. DATA_DIR lets Docker keep the database, uploads and
# watched folder in one mounted folder instead of bind-mounting a single file.

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, "frozen", False))

# PyInstaller puts bundled data next to the app inside _MEIPASS.
# In development the Frontend folder sits one level above Backend.
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR.parent))
FRONTEND_DIR = BUNDLE_DIR / "Frontend"

# A frozen install must not write inside Program Files, so use the user's
# local app-data folder. Docker/local runs keep the existing DATA_DIR override.
DEFAULT_DATA_DIR = (
    Path(os.environ.get("LOCALAPPDATA", Path.home())) / "GSTInvoiceInbox"
    if FROZEN else BASE_DIR
)
DATA_DIR = Path(os.environ.get("DATA_DIR", DEFAULT_DATA_DIR)).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
WATCHED_DIR = DATA_DIR / "watched_folder"
DB_PATH = Path(os.environ.get("DB_PATH", DATA_DIR / "gst_inbox.db"))

for folder in (DATA_DIR, UPLOAD_DIR, WATCHED_DIR):
    folder.mkdir(parents=True, exist_ok=True)
