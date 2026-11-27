"""Compute every print from scratch: segment series, government series, real series, composite."""
from __future__ import annotations

import datetime as dt
import json
import statistics

from .calc import round_to, run_series
from .common import DATA, OUT, d, read_csv, today, write_csv, mondays
from .normalise import CPI, FX, Utilisation, load_observations

RIDESHARE_METRICS = {  # metric -> (label, unit)
    "usd_per_kg_100": ("USD/kg, 100 kg reference payload", "USD/kg"),
    "usd_per_kg_50": ("USD/kg, 50 kg payload", "USD/kg"),
    "usd_per_kg_300": ("USD/kg, 300 kg payload", "USD/kg"),
}
DEDICATED_METRICS = {
    "usd_per_launch": ("USD per launch", "USD"),
    "usd_per_kg_capacity": ("USD/kg at full LEO capacity", "USD/kg"),
    "usd_per_kg_typical": ("USD/kg at typical utilisation (GCAT rolling median mass flown)", "USD/kg"),
}
PRINT_COLS = ["date", "series", "metric", "value", "real_value", "unit", "status", "data_label", "tier_pool",
              "tier_best", "n_inputs", "n_contributors", "carried_from", "cap_infeasible", "outlier_ids",
              "input_ids", "value_raw"]


def headline_metric(series: str) -> str:
    return "usd_per_kg_100" if series.startswith("RS-") else "usd_per_launch"


def compute(cfg: dict, as_of: dt.date | None = None, rows=None, vehicles=None, fx=None, cpi=None, util=None) -> dict:
    as_of = as_of or today()
    calc = cfg["calculation"]
    fx = fx or FX()
    cpi = cpi or CPI()
    ucfg = cfg["utilisation"]
    util = util or Utilisation(window_days=ucfg["window_days"], min_launches=ucfg["min_launches"])
    vehicles = vehicles if vehicles is not None else read_csv(DATA / "vehicles.csv")
    gcat_lv = {v["vehicle"]: v.get("gcat_lv_type") or v["vehicle"] for v in vehicles}
    obs = load_observations(cfg, fx, rows=rows, vehicles=vehicles)

    dates = mondays(d(cfg["backfill_start"]), as_of)
    live_from = d(cfg["live_from"])
    rnd = cfg["rounding"]
    base_month = cfg["normalisation"]["real_base_month"]
    cpi_base = cpi.get(base_month)

    usable = [o for o in obs if o.active and o.exclusion is None and o.series]
    series_codes = list(cfg["segments"])
    gov = sorted({o.series for o in usable if o.series.endswith("-GOV")})
    all_series = series_codes + gov

    def metric_fn(name):
        if name == "usd_per_kg_typical":
            def f(o, on):
                p = o.usd.get("usd_per_launch")
                mm = util.median_mass(gcat_lv.get(o.vehicle, o.vehicle), on)
                return None if (p is None or mm is None) else p / mm[0]
            return f
        return lambda o, on: o.usd.get(name)

    prints: list[dict] = []
    results: dict[str, dict[str, list[dict]]] = {}
    for s in all_series:
        sobs = [o for o in usable if o.series == s]
        metrics = RIDESHARE_METRICS if s.startswith("RS-") else DEDICATED_METRICS
        results[s] = {}
        for m, (_, unit) in metrics.items():
            step = rnd["rideshare_usd_per_kg"] if s.startswith("RS-") else (
                rnd["dedicated_usd_per_launch"] if m == "usd_per_launch" else rnd["dedicated_usd_per_kg"])
            recs = run_series(sobs, dates, metric_fn(m), calc, step)
            for r in recs:
                c = cpi.get(r["date"].isoformat()[:7])
                r["real_value"] = round_to(r["value_raw"] * cpi_base / c, step) if (
                    r["value_raw"] is not None and c and cpi_base) else None
                r["series"], r["metric"], r["unit"] = s, m, unit
                live = r["date"] >= live_from
                r["data_label"] = ("live" if live else "reconstructed") + (
                    f", tier {r['tier_pool']}" if r["tier_pool"] else "")
                prints.append(r)
            results[s][m] = recs

    # ---------------- composite (fixed weights, 100 = mean of Jan-2021 prints) ----------------
    comp = cfg["composite"]
    b0, b1 = d(comp["base_period_start"]), d(comp["base_period_end"])
    bases, bases_real = {}, {}
    for s in series_codes:
        recs = results[s][headline_metric(s)]
        vals = [r["value"] for r in recs if b0 <= r["date"] <= b1 and r["status"] == "ok" and r["value"]]
        rvals = [r["real_value"] for r in recs if b0 <= r["date"] <= b1 and r["status"] == "ok" and r["real_value"]]
        bases[s] = statistics.mean(vals) if vals else None
        bases_real[s] = statistics.mean(rvals) if rvals else None
    composite = []
    for i, on in enumerate(dates):
        num_, den, num_r, den_r, inc, stat = 0.0, 0.0, 0.0, 0.0, [], {}
        for s, w in comp["weights"].items():
            r = results[s][headline_metric(s)][i]
            stat[s] = r["status"] if r["value"] is not None else "no_value"
            if bases[s] and r["value"] is not None:
                num_ += w * 100.0 * r["value"] / bases[s]
                den += w
                inc.append(s)
                if bases_real[s] and r["real_value"] is not None:
                    num_r += w * 100.0 * r["real_value"] / bases_real[s]
                    den_r += w
        full = len(inc) == len(comp["weights"])
        composite.append({
            "date": on,
            "value": round(num_ / den, 1) if den else None,
            "real_value": round(num_r / den_r, 1) if den_r and abs(den_r - den) < 1e-9 else None,
            "status": ("ok" if full else "partial") if den else "insufficient_data",
            "segments_included": " ".join(inc),
            "segment_status": " ".join(f"{k}:{v}" for k, v in stat.items()),
            "data_label": "live" if on >= live_from else "reconstructed",
        })

    # ---------------- review queue ----------------
    review = []
    seen = {}
    for r in prints:
        for f in r.get("outliers") or []:
            key = (r["series"], r["metric"], f["obs_id"])
            if key not in seen:
                seen[key] = {"type": "outlier_3MAD", "series": r["series"], "metric": r["metric"],
                             "obs_id": f["obs_id"], "first_week": r["date"], "last_week": r["date"],
                             "detail": f"value {f['value']:,.0f} vs median {f['median']:,.0f}, MAD {f['mad']:,.0f}"}
                review.append(seen[key])
            else:
                seen[key]["last_week"] = r["date"]
                seen[key]["detail"] = f"value {f['value']:,.0f} vs median {f['median']:,.0f}, MAD {f['mad']:,.0f}"
    for o in obs:
        if o.active and o.exclusion:
            review.append({"type": "not_usable", "series": "", "metric": "", "obs_id": o.id,
                           "first_week": "", "last_week": "", "detail": o.exclusion})
        if not o.active and "review" in (o.row.get("status") or "").lower():
            review.append({"type": "pending_review", "series": "", "metric": "", "obs_id": o.id,
                           "first_week": "", "last_week": "", "detail": o.row.get("status_reason", "")})
    for s in all_series:
        recs = results[s][headline_metric(s)]
        n_inf = sum(1 for r in recs if r.get("cap_infeasible"))
        if n_inf:
            last = max(r["date"] for r in recs if r.get("cap_infeasible"))
            review.append({"type": "cap_infeasible", "series": s, "metric": headline_metric(s), "obs_id": "",
                           "first_week": min(r["date"] for r in recs if r.get("cap_infeasible")), "last_week": last,
                           "detail": f"{n_inf} weeks with fewer than {int(1 / calc['contributor_cap'])} contributors; "
                                     "25% cap cannot bind, contributors weighted equally"})

    return {"obs": obs, "prints": prints, "results": results, "composite": composite, "bases": bases,
            "bases_real": bases_real, "review": review, "dates": dates, "all_series": all_series,
            "as_of": as_of, "cpi_base": cpi_base}


def write_outputs(cfg: dict, res: dict) -> None:
    OUT.mkdir(exist_ok=True)
    rows = []
    for r in res["prints"]:
        rows.append({**r, "outlier_ids": " ".join(f["obs_id"] for f in r.get("outliers") or []),
                     "input_ids": " ".join(r.get("input_ids") or []),
                     "value_raw": "" if r["value_raw"] is None else round(r["value_raw"], 2),
                     "cap_infeasible": "Y" if r.get("cap_infeasible") else ""})
    write_csv(OUT / "prints.csv", rows, PRINT_COLS)
    write_csv(OUT / "composite.csv", res["composite"],
              ["date", "value", "real_value", "status", "data_label", "segments_included", "segment_status"])
    write_csv(OUT / "review_queue.csv", res["review"],
              ["type", "series", "metric", "obs_id", "first_week", "last_week", "detail"])
    norm = []
    for o in res["obs"]:
        norm.append({"obs_id": o.id, "status": o.row.get("status"), "series": o.series or "",
                     "usable": "Y" if (o.active and not o.exclusion and o.series) else "",
                     "exclusion": o.exclusion or o.row.get("status_reason", ""),
                     "fx_rate": o.fx_rate or "", "fx_date": o.fx_date or "",
                     **{k: ("" if v is None else round(v, 2)) for k, v in o.usd.items()},
                     "flags": " ".join(o.flags)})
    write_csv(OUT / "observations_normalised.csv", norm,
              ["obs_id", "status", "series", "usable", "exclusion", "fx_rate", "fx_date", "usd_per_kg_100",
               "usd_per_kg_50", "usd_per_kg_300", "usd_per_launch", "usd_per_kg_capacity", "flags"])
    (OUT / "latest.json").write_text(json.dumps(latest_summary(cfg, res), indent=2, default=str))


def latest_summary(cfg: dict, res: dict) -> dict:
    out = {"as_of": res["as_of"], "print_date": res["dates"][-1], "methodology_version": cfg["version"],
           "composite": res["composite"][-1], "series": {}}
    for s in res["all_series"]:
        m = headline_metric(s)
        r = res["results"][s][m][-1]
        out["series"][s] = {k: r.get(k) for k in ("value", "real_value", "unit", "status", "data_label",
                                                   "tier_pool", "n_inputs", "n_contributors", "carried_from",
                                                   "input_ids")}
        out["series"][s]["metric"] = m
    return out
