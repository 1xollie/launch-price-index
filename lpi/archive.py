"""Archiving: Wayback Machine 'Save Page Now', plus a local text snapshot committed to the repo."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import subprocess
from pathlib import Path

from .common import ROOT

SNAP_DIR = ROOT / "archive"


def save_page_now(url: str, timeout: int = 150) -> str | None:
    """Ask the Wayback Machine to capture `url`. Returns the snapshot URL, or None on failure."""
    r = subprocess.run(["curl", "-sS", "-L", "-o", "/dev/null", "--max-time", str(timeout),
                        "-w", "%{url_effective}", "-A", "LaunchPriceIndex/0.1",
                        "https://web.archive.org/save/" + url], capture_output=True, text=True)
    final = (r.stdout or "").strip()
    if re.match(r"^https?://web\.archive\.org/web/\d{8,14}", final):
        return final.replace("http://", "https://", 1)
    # Fall back to the newest existing capture, if it is from today
    r2 = subprocess.run(["curl", "-sS", "--max-time", "60",
                         "https://archive.org/wayback/available?url=" + url], capture_output=True, text=True)
    m = re.search(r'"url":\s*"(http[^"]+/web/(\d{14})/[^"]+)"', r2.stdout or "")
    if m and m.group(2)[:8] == dt.date.today().strftime("%Y%m%d"):
        return m.group(1).replace("http://", "https://", 1)
    return None


def save_local(name: str, content: str | bytes, ext: str = "txt") -> tuple[str, str]:
    """Write a local snapshot under archive/YYYY-MM-DD/. Returns (relative path, sha256)."""
    day = dt.date.today().isoformat()
    folder = SNAP_DIR / day
    folder.mkdir(parents=True, exist_ok=True)
    data = content.encode() if isinstance(content, str) else content
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:120]
    p = folder / f"{safe}.{ext}"
    p.write_bytes(data)
    return str(p.relative_to(ROOT)), hashlib.sha256(data).hexdigest()
