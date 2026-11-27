"""Add a price observation from the 'Add a price' GitHub issue form (or any text in the same format).

The form produces markdown like:
    ### Provider
    SpaceX
    ### Vehicle
    Falcon 9
    ...
This module parses it, validates it against the sourcing rules, requests a Wayback snapshot of the
source, and appends one row to data/observations.csv (and to data/vehicles.csv for a new vehicle).
"""
from __future__ import annotations

import datetime as dt
import re

from .archive import save_page_now
from .common import DATA, OBS_COLS, num, read_csv, today, write_csv

FIELDS = {  # form label -> key
    "Provider": "provider", "Vehicle": "vehicle", "Service": "service", "Orbit (rideshare only)": "orbit",
    "Government purchase?": "government", "Data tier": "tier", "Currency": "currency",
    "Price per launch (dedicated)": "launch_price", "Bundle total (multi-launch deals)": "bundle_total",
    "Number of launches in bundle": "bundle_launches", "Block price (rideshare)": "block_price",
    "Mass included in block, kg (rideshare)": "block_mass_kg", "Price per extra kg (rideshare)": "per_kg_price",
    "Date the price was set": "price_date", "How do you know that date?": "price_date_basis",
    "Intended launch date (if known)": "launch_date", "Customer (if known)": "customer",
    "Source URL": "source_url", "Archive URL (optional)": "archive_url",
    "Exact quote from the source": "quote", "Notes": "notes",
    "Vehicle LEO capacity, kg (only for a new vehicle)": "leo_capacity_kg",
    "Capacity source URL (only for a new vehicle)": "capacity_source_url",
}
NO_RESPONSE = {"", "_no response_", "none", "n/a", "-"}


def parse_issue(body: str) -> dict:
    out, cur, buf = {}, None, []
    for line in body.splitlines() + ["### __end__"]:
        m = re.match(r"^###\s+(.*)$", line)
        if m:
            if cur in FIELDS:
                val = "\n".join(buf).strip()
                out[FIELDS[cur]] = "" if val.lower() in NO_RESPONSE else val
            cur, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    return out


def _clean_money(v: str) -> str:
    if not v:
        return ""
    s = v.replace(",", "").replace("$", "").replace("€", "").replace("USD", "").replace("EUR", "").strip().lower()
    mult = 1
    if s.endswith("m"):
        mult, s = 1_000_000, s[:-1]
    elif s.endswith("k"):
        mult, s = 1_000, s[:-1]
    return f"{float(s) * mult:.0f}" if s else ""


def build_row(f: dict, rows: list[dict], vehicles: list[dict], added_by: str,
              private: bool = False) -> tuple[dict, dict | None, list[str]]:
    errs = []
    r = {c: "" for c in OBS_COLS}
    r.update({k: v for k, v in f.items() if k in OBS_COLS})
    r["service"] = f.get("service", "").lower().split()[0] if f.get("service") else ""
    orbit = (f.get("orbit") or "").upper()
    r["orbit"] = "SSO" if orbit.startswith("SSO") else "MID" if orbit.startswith("MID") else ""
    r["government"] = "Y" if (f.get("government") or "").lower().startswith("y") else "N"
    r["tier"] = (re.match(r"\d", f.get("tier", "")) or [""])[0]
    r["currency"] = (f.get("currency") or "USD").upper()[:3]
    try:
        for k in ("launch_price", "bundle_total", "block_price", "per_kg_price"):
            r[k] = _clean_money(f.get(k, ""))
        for k in ("bundle_launches", "block_mass_kg"):
            r[k] = f"{num(f.get(k)):g}" if f.get(k) else ""
    except ValueError as e:
        errs.append(f"could not read a number: {e}")
    for k in ("price_date", "launch_date"):
        if r.get(k):
            try:
                r[k] = dt.date.fromisoformat(r[k].strip()).isoformat()
            except ValueError:
                errs.append(f"{k} must be YYYY-MM-DD (got '{r[k]}')")
    # --- sourcing rules
    for k, label in (("provider", "Provider"), ("vehicle", "Vehicle"), ("source_url", "Source URL"),
                     ("quote", "Exact quote"), ("price_date", "Date the price was set")):
        if not r.get(k):
            errs.append(f"{label} is required")
    if r["service"] not in ("rideshare", "dedicated"):
        errs.append("Service must be rideshare or dedicated")
    if r["tier"] not in ("1", "2", "3", "4"):
        errs.append("Data tier must be 1, 2, 3 or 4")
    if not private and r["tier"] == "2":
        errs.append("Firm quotes (tier 2) are contributor data: add them in the private repository "
                    "(1xollie/lpi-private), never here. This issue is public: consider deleting it.")
    if private and not r.get("archive_url"):
        errs.append("Private entries need a private copy of the document (path in the private repo, or a private link) "
                    "in 'Archive URL'; it is never sent to the Wayback Machine")
    if r["currency"] not in ("USD", "EUR"):
        errs.append("Currency must be USD or EUR")
    if r["source_url"] and not private and not r["source_url"].startswith("http"):
        errs.append("Source URL must start with http")
    if r["service"] == "rideshare":
        if r["orbit"] not in ("SSO", "MID"):
            errs.append("Rideshare needs an orbit: SSO or MID")
        if not (r["block_price"] or r["per_kg_price"]):
            errs.append("Rideshare needs a block price and/or a per-kg price")
        if r["block_price"] and not r["block_mass_kg"]:
            errs.append("A block price needs the mass it includes")
    if r["service"] == "dedicated":
        if not (r["launch_price"] or (r["bundle_total"] and r["bundle_launches"])):
            errs.append("Dedicated needs a price per launch, or a bundle total and number of launches")
    if r["price_date"] and r["price_date"] > today().isoformat():
        errs.append("Date the price was set is in the future")
    new_vehicle = None
    if r["service"] == "dedicated" and r["vehicle"] and r["vehicle"] not in {v["vehicle"] for v in vehicles}:
        if f.get("leo_capacity_kg") and f.get("capacity_source_url"):
            new_vehicle = {"vehicle": r["vehicle"], "provider": r["provider"],
                           "leo_capacity_kg": f"{num(f['leo_capacity_kg']):g}",
                           "capacity_source_url": f["capacity_source_url"], "capacity_note": "added via form",
                           "gcat_lv_type": r["vehicle"]}
        else:
            errs.append(f"'{r['vehicle']}' is a new vehicle: please give its LEO capacity and a source for it")
    key = ("provider", "vehicle", "service", "orbit", "price_date", "source_url", "launch_price", "block_price",
           "per_kg_price", "bundle_total", "government", "tier")
    if any(x.get("status") == "active" and all((x.get(k) or "") == (r.get(k) or "") for k in key) for x in rows):
        errs.append("this exact observation is already in the ledger")
    if r["bundle_total"]:
        r["notes"] = (r["notes"] + " Multi-launch bundle: split evenly per launch.").strip()
    # --- id
    base = re.sub(r"[^A-Z0-9]", "", r["provider"].upper())[:3] or "OBS"
    prefix = "CONF" if private else "MAN"
    stem = f"{prefix}-{base}-{r['price_date'].replace('-', '')}" if r["price_date"] else f"{prefix}-{base}"
    n, existing = 1, {x["obs_id"] for x in rows}
    while f"{stem}-{n}" in existing:
        n += 1
    r["obs_id"] = f"{stem}-{n}"
    r["status"] = "active"
    r["recorded_on"] = r["capture_date"] = today().isoformat()
    r["seen_dates"] = ""
    r["source_type"] = r.get("source_type") or ("contributor" if private else "primary")
    r["added_by"] = added_by
    return r, new_vehicle, errs


def add_from_text(body: str, added_by: str = "form", archive: bool = True,
                  private_path=None) -> tuple[dict | None, list[str]]:
    """Add to the public ledger, or (private_path given) to the private contributions file."""
    from pathlib import Path
    f = parse_issue(body)
    target = Path(private_path) if private_path else DATA / "observations.csv"
    rows = read_csv(target)
    vehicles = read_csv(DATA / "vehicles.csv")
    row, new_vehicle, errs = build_row(f, rows, vehicles, added_by, private=bool(private_path))
    if private_path and new_vehicle:
        errs.append("Add new vehicles via the public form or data/vehicles.csv first (capacities are public)")
    if errs:
        return None, errs
    if private_path:
        rows.append(row)
        write_csv(target, rows, OBS_COLS)           # private: never archived publicly
        return row, []
    if archive and not row.get("archive_url"):
        row["archive_url"] = save_page_now(row["source_url"]) or ""
        if not row["archive_url"]:
            row["notes"] = (row["notes"] + " Wayback snapshot failed at entry; will retry on the weekly run.").strip()
    rows.append(row)
    write_csv(DATA / "observations.csv", rows, OBS_COLS)
    if new_vehicle:
        vehicles.append(new_vehicle)
        write_csv(DATA / "vehicles.csv", vehicles, list(vehicles[0].keys()))
    return row, []
