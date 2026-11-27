"""Shared helpers: paths, config, dates, CSV IO, HTTP (via curl, which respects system certificates)."""
from __future__ import annotations

import csv
import datetime as dt
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "outputs"          # computed results (committed, so history is auditable)
SITE = ROOT / "_site"           # generated website (not committed; built in CI)

OBS_COLS = ["obs_id", "status", "status_reason", "provider", "vehicle", "service", "orbit", "government",
            "customer", "tier", "currency", "block_price", "block_mass_kg", "per_kg_price", "launch_price",
            "bundle_total", "bundle_launches", "price_date", "price_date_basis", "launch_date", "valid_to",
            "capture_date", "recorded_on", "last_confirmed", "seen_dates", "source_type", "source_url", "archive_url",
            "quote", "notes", "added_by"]


def load_config(path: Path | None = None) -> dict:
    return yaml.safe_load((path or ROOT / "config" / "methodology.yaml").read_text())


def d(s) -> dt.date | None:
    """Parse YYYY-MM-DD (or date) -> date; blank -> None."""
    if s in (None, ""):
        return None
    if isinstance(s, dt.date):
        return s
    return dt.date.fromisoformat(str(s).strip()[:10])


def num(s) -> float | None:
    if s in (None, ""):
        return None
    return float(str(s).replace(",", "").strip())


def today() -> dt.date:
    return dt.date.today()


def mondays(start: dt.date, end: dt.date) -> list[dt.date]:
    cur = start - dt.timedelta(days=start.weekday())
    if cur < start:
        cur += dt.timedelta(days=7)
    out = []
    while cur <= end:
        out.append(cur)
        cur += dt.timedelta(days=7)
    return out


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict], cols: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in cols})


def http_get(url: str, timeout: int = 90) -> bytes:
    """GET via curl (works behind TLS-inspecting proxies where Python's bundle fails)."""
    r = subprocess.run(["curl", "-sSL", "--fail", "--retry", "2", "--max-time", str(timeout),
                        "-A", "LaunchPriceIndex/0.1 (+https://github.com/1xollie/launch-price-index)", url],
                       capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"GET {url} failed: {r.stderr.decode(errors='ignore').strip()[:200]}")
    return r.stdout
