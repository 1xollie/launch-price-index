"""Normalisation: currency, rideshare reference prices, dedicated per-launch and per-kg, segment mapping.

Nothing here estimates a price. If a figure can't be derived directly from what the source states,
the function returns None and the observation simply doesn't contribute to that metric.
"""
from __future__ import annotations

import bisect
import datetime as dt
import statistics
from dataclasses import dataclass, field

from .common import DATA, d, num, read_csv


# ---------------------------------------------------------------- FX (ECB reference rates)
class FX:
    """ECB euro reference rates (USD per EUR). Rate on the price date; on a non-publication day
    (weekend / TARGET holiday) the most recent earlier ECB rate is used."""

    def __init__(self, rows: list[dict] | None = None):
        rows = rows if rows is not None else read_csv(DATA / "fx" / "ecb_usd_per_eur.csv")
        pairs = sorted((d(r["date"]), float(r["usd_per_eur"])) for r in rows if r.get("usd_per_eur"))
        self.dates = [p[0] for p in pairs]
        self.rates = [p[1] for p in pairs]

    def rate(self, currency: str, on: dt.date) -> tuple[float, dt.date] | None:
        currency = (currency or "USD").upper()
        if currency == "USD":
            return 1.0, on
        if currency != "EUR":
            return None                                  # unsupported currency -> not normalised
        i = bisect.bisect_right(self.dates, on) - 1
        if i < 0 or (on - self.dates[i]).days > 7:       # no rate within a week -> refuse
            return None
        return self.rates[i], self.dates[i]


# ---------------------------------------------------------------- CPI (US CPI-U, NSA)
class CPI:
    def __init__(self, rows: list[dict] | None = None):
        rows = rows if rows is not None else read_csv(DATA / "cpi" / "us_cpi_u_nsa.csv")
        self.by_month = {r["month"][:7]: float(r["cpi"]) for r in rows if r.get("cpi")}

    def get(self, month: str) -> float | None:
        return self.by_month.get(month[:7])


# ---------------------------------------------------------------- Typical utilisation (GCAT)
class Utilisation:
    """Rolling median payload mass actually flown per launch, from GCAT (J. McDowell).
    Uses successful orbital launches (LaunchCode 'OS') of the vehicle in the window before the date."""

    def __init__(self, rows: list[dict] | None = None, window_days: int = 365, min_launches: int = 3):
        rows = rows if rows is not None else read_csv(DATA / "gcat" / "launches.csv")
        self.window = dt.timedelta(days=window_days)
        self.min_launches = min_launches
        self.by_lv: dict[str, list[tuple[dt.date, float]]] = {}
        for r in rows:
            if not r.get("orbpay_kg") or not r.get("launch_code", "").startswith("OS"):
                continue
            self.by_lv.setdefault(r["lv_type"], []).append((d(r["date"]), float(r["orbpay_kg"])))
        for v in self.by_lv.values():
            v.sort()

    def median_mass(self, lv_type: str, on: dt.date) -> tuple[float, int] | None:
        launches = [m for (ld, m) in self.by_lv.get(lv_type, []) if on - self.window < ld <= on and m > 0]
        if len(launches) < self.min_launches:
            return None
        return statistics.median(launches), len(launches)


# ---------------------------------------------------------------- Observations
@dataclass
class Obs:
    row: dict
    id: str
    provider: str
    vehicle: str
    service: str
    orbit: str
    government: bool
    tier: int | None
    price_date: dt.date | None
    capture_date: dt.date | None
    valid_to: dt.date | None
    active: bool
    fx_rate: float | None = None
    fx_date: dt.date | None = None
    usd: dict = field(default_factory=dict)        # normalised USD figures
    flags: list = field(default_factory=list)
    series: str | None = None                       # e.g. RS-SSO, DED-M, DED-S-GOV
    exclusion: str | None = None                    # why an active row can't be used
    seen: list = field(default_factory=list)        # dates the price was seen as current
    confidential: bool = False                      # contributor data from the private store

    def last_seen(self, on: dt.date) -> dt.date | None:
        """Latest date on or before `on` when this price was seen as current."""
        past = [x for x in self.seen if x <= on]
        return max(past) if past else None


def rideshare_price(block_price, block_mass, per_kg, mass: float) -> float | None:
    """Price in source currency for `mass` kg from block + per-kg pricing, or None if not derivable."""
    if block_price is not None and block_mass is not None:
        if mass <= block_mass:
            return block_price
        if per_kg is not None:
            return block_price + (mass - block_mass) * per_kg
        return None                                      # extra mass price not published
    if block_price is None and per_kg is not None:
        return mass * per_kg                             # pure per-kg tariff
    return None


def per_launch_price(row: dict) -> tuple[float | None, bool]:
    """Per-launch price in source currency; bundles split evenly (flagged)."""
    lp = num(row.get("launch_price"))
    if lp is not None:
        return lp, False
    total, n = num(row.get("bundle_total")), num(row.get("bundle_launches"))
    if total is not None and n:
        return total / n, True
    return None, False


def segment_for(cfg: dict, service: str, orbit: str, capacity_kg: float | None) -> str | None:
    for code, s in cfg["segments"].items():
        if s["service"] != service:
            continue
        if service == "rideshare" and s["orbit"] == (orbit or "").upper():
            return code
        if service == "dedicated" and capacity_kg is not None:
            if s["min_leo_kg_exclusive"] < capacity_kg <= s["max_leo_kg_inclusive"]:
                return code
    return None


def banding_capacity(cfg: dict, v: dict | None) -> float | None:
    """Capacity used for segment bands and USD/kg at full capacity: reusable where one exists (v0.2)."""
    if not v:
        return None
    if cfg.get("capacity_basis", "published") == "reusable_where_available" and num(v.get("reusable_leo_capacity_kg")):
        return num(v["reusable_leo_capacity_kg"])
    return num(v.get("leo_capacity_kg"))


def private_rows(cfg: dict) -> list[dict]:
    """Contributor data from the private repository checkout, if present (never committed publicly)."""
    from .common import ROOT
    path = ROOT / cfg.get("confidentiality", {}).get("private_dir", "private") / "contributions.csv"
    return read_csv(path)


def load_observations(cfg: dict, fx: FX, rows: list[dict] | None = None,
                      vehicles: list[dict] | None = None, private: list[dict] | None = None) -> list[Obs]:
    if private is None:                 # real run: load the private store; explicit rows (tests): none
        private = private_rows(cfg) if rows is None else []
    rows = rows if rows is not None else read_csv(DATA / "observations.csv")
    rows = [dict(r, _confidential="") for r in rows] + [dict(r, _confidential="Y") for r in (private or [])]
    vehicles = vehicles if vehicles is not None else read_csv(DATA / "vehicles.csv")
    veh = {v["vehicle"]: v for v in vehicles}
    ref = cfg["normalisation"]["rideshare_reference_kg"]
    masses = [ref] + list(cfg["normalisation"]["rideshare_alternate_kg"])
    out = []
    for r in rows:
        tier = int(r["tier"]) if str(r.get("tier", "")).strip().isdigit() else None
        o = Obs(row=r, id=r["obs_id"], provider=r["provider"], vehicle=r["vehicle"],
                service=r["service"].strip().lower(), orbit=(r.get("orbit") or "").strip().upper(),
                government=str(r.get("government", "")).strip().upper() in ("Y", "YES", "TRUE", "1"),
                tier=tier, price_date=d(r.get("price_date")), capture_date=d(r.get("capture_date")),
                valid_to=d(r.get("valid_to")), active=r.get("status", "active").strip().lower() == "active",
                confidential=r.get("_confidential") == "Y")
        o.seen = sorted({x for x in [o.price_date, d(r.get("last_confirmed"))]
                         + [d(t) for t in (r.get("seen_dates") or "").split()] if x})
        if not o.active:
            out.append(o)
            continue
        if o.tier not in (1, 2, 3, 4):
            o.exclusion = "missing or invalid tier"
        elif o.price_date is None:
            o.exclusion = "missing price date"
        else:
            fxr = fx.rate(r.get("currency", "USD"), o.price_date)
            if fxr is None:
                o.exclusion = f"no ECB rate for {r.get('currency')} on {o.price_date}"
            else:
                o.fx_rate, o.fx_date = fxr
        if o.exclusion is None:
            if o.service == "rideshare":
                bp, bm, pk = num(r.get("block_price")), num(r.get("block_mass_kg")), num(r.get("per_kg_price"))
                for m in masses:
                    p = rideshare_price(bp, bm, pk, m)
                    o.usd[f"usd_per_kg_{m}"] = None if p is None else p * o.fx_rate / m
                if o.usd.get(f"usd_per_kg_{ref}") is None:
                    o.exclusion = f"no {ref} kg reference price derivable"
                cap = None
            elif o.service == "dedicated":
                p, bundled = per_launch_price(r)
                if bundled:
                    o.flags.append("bundle_split_evenly")
                if p is None:
                    o.exclusion = "no per-launch price"
                else:
                    o.usd["usd_per_launch"] = p * o.fx_rate
                cap = banding_capacity(cfg, veh.get(o.vehicle))
                if cap is None and o.exclusion is None:
                    o.exclusion = f"vehicle '{o.vehicle}' missing from data/vehicles.csv"
                if cap and p is not None:
                    o.usd["usd_per_kg_capacity"] = p * o.fx_rate / cap
            else:
                o.exclusion = f"unknown service '{o.service}'"
                cap = None
        if o.exclusion is None:
            seg = segment_for(cfg, o.service, o.orbit, cap)
            if seg is None:
                o.exclusion = ("outside all segment bands (LEO capacity %s kg)" % f"{cap:,.0f}"
                               if o.service == "dedicated" else f"orbit '{o.orbit}' not a rideshare segment")
            else:
                o.series = seg + ("-GOV" if o.government else "")
        out.append(o)
    return out
