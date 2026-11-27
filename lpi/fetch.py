"""Refresh reference data: ECB USD/EUR, US CPI-U (NSA), GCAT launch log. Each refresher keeps the
existing file if the fetch fails, and reports the failure (never fabricates)."""
from __future__ import annotations

import csv
import io

from .common import DATA, http_get, read_csv, write_csv

ECB_URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?format=csvdata&startPeriod=2015-01-01"
CPI_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS"
GCAT_URL = "https://planet4589.org/space/gcat/tsv/launch/launch.tsv"


def refresh_fx() -> str:
    raw = http_get(ECB_URL).decode()
    rows = [{"date": r["TIME_PERIOD"], "usd_per_eur": r["OBS_VALUE"]}
            for r in csv.DictReader(io.StringIO(raw)) if r.get("OBS_VALUE")]
    if len(rows) < 1000:
        raise RuntimeError(f"ECB returned only {len(rows)} rates")
    write_csv(DATA / "fx" / "ecb_usd_per_eur.csv", rows, ["date", "usd_per_eur"])
    return f"{len(rows)} ECB rates, latest {rows[-1]['date']}"


def refresh_cpi() -> str:
    raw = http_get(CPI_URL).decode()
    rd = csv.reader(io.StringIO(raw))
    next(rd)
    rows = [{"month": r[0][:7], "cpi": r[1]} for r in rd if len(r) > 1 and r[1] not in ("", ".")]
    if len(rows) < 100:
        raise RuntimeError("CPI series too short")
    write_csv(DATA / "cpi" / "us_cpi_u_nsa.csv", rows, ["month", "cpi"])
    return f"{len(rows)} CPI months, latest {rows[-1]['month']}"


def refresh_gcat() -> str:
    """Keep only the launch-log columns we use, for vehicles listed in data/vehicles.csv."""
    lvs = {v.get("gcat_lv_type") or v["vehicle"] for v in read_csv(DATA / "vehicles.csv")}
    text = http_get(GCAT_URL, timeout=180).decode("utf-8", errors="replace")
    lines = text.splitlines()
    header = lines[0].lstrip("#").split("\t")
    ix = {h.strip(): i for i, h in enumerate(header)}
    months = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
    out = []
    for ln in lines[1:]:
        if ln.startswith("#"):
            continue
        f = ln.split("\t")
        if len(f) < len(header):
            continue
        lv = f[ix["LV_Type"]].strip()
        if lv not in lvs:
            continue
        parts = f[ix["Launch_Date"]].split()
        try:
            date = f"{int(parts[0]):04d}-{months[parts[1][:3]]:02d}-{int(parts[2].rstrip('?')):02d}"
        except (IndexError, KeyError, ValueError):
            continue
        op = f[ix["OrbPay"]].strip()
        try:
            kg = round(float(op) * 1000.0, 1)          # GCAT OrbPay is in tonnes
        except ValueError:
            kg = ""
        out.append({"launch_tag": f[ix["Launch_Tag"]].strip(), "date": date, "lv_type": lv,
                    "mission": f[ix["Mission"]].strip(), "orbpay_kg": kg, "launch_code": f[ix["LaunchCode"]].strip()})
    if not out:
        raise RuntimeError("GCAT parse produced no rows")
    write_csv(DATA / "gcat" / "launches.csv", out, ["launch_tag", "date", "lv_type", "mission", "orbpay_kg", "launch_code"])
    stamp = next((ln for ln in lines[:3] if "Updated" in ln), "").lstrip("# ").strip()
    (DATA / "gcat" / "SOURCE.txt").write_text(
        "Data from GCAT (J. McDowell, planet4589.org/space/gcat), CC-BY.\n"
        f"Source file: {GCAT_URL}\nGCAT stamp: {stamp}\n"
        "Filtered to vehicles in data/vehicles.csv; columns Launch_Tag, Launch_Date, LV_Type, Mission, "
        "OrbPay (converted from tonnes to kg), LaunchCode.\n")
    return f"{len(out)} GCAT launches ({stamp})"
