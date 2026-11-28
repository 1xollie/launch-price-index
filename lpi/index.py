"""Compute every print from scratch: segment series, government series, real series, composite."""
from __future__ import annotations

import datetime as dt
import json
import statistics

from .calc import chain_link, round_to, run_series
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
PRINT_COLS = ["date", "series", "metric", "value", "real_value", "index_level", "real_index_level", "unit", "status", "data_label", "tier_pool",
              "tier_best", "n_inputs", "n_contributors", "flags", "carried_from", "stale_ids", "outlier_ids",
              "input_ids", "value_raw"]


def public_id(obs_id: str, confidential: set) -> str:
    return "confidential" if obs_id in confidential else obs_id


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
            min_priv = cfg.get("confidentiality", {}).get("min_private_contributors", 3)
            withheld = set()
            for r in recs:
                # Disclosure control: a print resting on private inputs from too few contributors is withheld,
                # and so is any week that carries such a print forward.
                if (r.get("n_private_contributors") and r["n_private_contributors"] < min_priv) or \
                        (r.get("carried_from") in withheld):
                    withheld.add(r["date"] if r["status"] == "ok" else r.get("carried_from"))
                    r.update(value=None, value_raw=None, status="suppressed_confidential")
                    r["flags"] = list(r.get("flags") or []) + ["suppressed_confidential"]
                c = cpi.get(r["date"].isoformat()[:7])
                r["real_value"] = round_to(r["value_raw"] * cpi_base / c, step) if (
                    r["value_raw"] is not None and c and cpi_base) else None
                r["series"], r["metric"], r["unit"] = s, m, unit
                live = r["date"] >= live_from
                r["data_label"] = ("live" if live else "reconstructed") + (
                    f", tier {r['tier_pool']}" if r["tier_pool"] else "")
                prints.append(r)
            results[s][m] = recs

    # ---------------- composite (fixed weights, 100 = first week all four segments print) ----------------
    comp = cfg["composite"]
    hl = {s: results[s][headline_metric(s)] for s in series_codes}
    full_weeks = [i for i in range(len(dates)) if all(hl[s][i]["status"] == "ok" for s in series_codes)]
    first_full = dates[full_weeks[0]] if full_weeks else None
    bw = comp.get("base_week")
    base_date = first_full if bw in (None, "auto") else d(bw)
    bi = dates.index(base_date) if base_date in dates else None
    bases, bases_real = {}, {}
    for s in series_codes:
        r = hl[s][bi] if bi is not None else None
        bases[s] = r["value"] if r and r["status"] == "ok" else None
        bases_real[s] = r["real_value"] if r and r["status"] == "ok" else None
    # ---------------- chain-linked index levels (v0.4) ----------------
    cap = calc["contributor_cap"]
    month_cpi = lambda dd: cpi.get(dd.isoformat()[:7])
    changes = []                                       # composition changes, for the site and outputs

    def label(c):
        return "a confidential contributor" if c.get("confidential") else \
            f"{c['provider']} ({', '.join(c.get('vehicles') or [])})" if c.get("vehicles") else c["provider"]

    levels = {s: [None] * len(dates) for s in series_codes}
    if bi is not None and all(bases.values()):
        for s in series_codes:
            recs = hl[s]
            prev, prev_lab = None, {}
            for i in range(bi, len(dates)):
                r = recs[i]
                if i == bi:
                    levels[s][i] = 100.0
                else:
                    levels[s][i] = levels[s][i - 1]
                if r["status"] != "ok":
                    # carried / no value: level held. No input qualifies, so every provider has exited
                    # (price expired or withdrawn); the next print is a re-entry, not a matched link (v0.4.1).
                    if prev:
                        changes.append({"date": r["date"], "series": s, "event": "composition_change",
                                        "entered": "", "exited": "; ".join(prev_lab[p] for p in sorted(prev)),
                                        "matched": "", "link": 1.0})
                        prev, prev_lab = {}, {}
                    continue
                cur = {c["provider"]: (c["value"], c["raw_weight"]) for c in r["contributors"]}
                lab = {c["provider"]: label(c) for c in r["contributors"]}
                if prev is not None:
                    link, matched, entered, exited = chain_link(prev, cur, cap)
                    levels[s][i] = levels[s][i - 1] * link
                    if entered or exited:
                        changes.append({"date": r["date"], "series": s, "event": "composition_change",
                                        "entered": "; ".join(lab[p] for p in sorted(entered)),
                                        "exited": "; ".join(prev_lab[p] for p in sorted(exited)),
                                        "matched": "; ".join(lab[p] for p in sorted(matched)),
                                        "link": round(link, 6)})
                prev, prev_lab = cur, lab
        for s in series_codes:
            for i, r in enumerate(hl[s]):
                r["index_level"] = round(levels[s][i], 1) if levels[s][i] is not None else None
                cb, ct = month_cpi(base_date), month_cpi(r["date"])
                r["real_index_level"] = round(levels[s][i] * cb / ct, 1) if (
                    levels[s][i] is not None and cb and ct) else None

    composite = []
    max_carry = dt.timedelta(weeks=comp.get("max_carry_weeks", 13))
    prev_live, level = None, None
    for i, on in enumerate(dates):
        stat, live = {}, []
        for s in comp["weights"]:
            r = hl[s][i]
            stat[s] = r["status"] if r["value"] is not None else "no_value"
            fresh = r["status"] == "ok" or (r["status"] == "insufficient_data" and r.get("carried_from")
                                            and on - r["carried_from"] <= max_carry)
            if r["value"] is not None and fresh and levels[s][i] is not None:
                live.append(s)
        started = bi is not None and i >= bi and all(bases.values())
        if started:
            if i == bi:
                level = 100.0
            else:
                both = [s for s in live if s in prev_live]
                if both:
                    tw = sum(comp["weights"][s] for s in both)
                    level *= sum(comp["weights"][s] * levels[s][i] / levels[s][i - 1] for s in both) / tw
                joined, left = sorted(set(live) - set(prev_live)), sorted(set(prev_live) - set(live))
                if joined or left:
                    changes.append({"date": on, "series": comp["code"], "event": "composite_reweighting",
                                    "entered": "; ".join(joined), "exited": "; ".join(left),
                                    "matched": "; ".join(both), "link": ""})
            prev_live = live
        value = round(level, 1) if started and level is not None else None
        cb, ct = month_cpi(base_date) if base_date else None, month_cpi(on)
        real = round(level * cb / ct, 1) if (value is not None and cb and ct) else None
        reweighted = started and len(live) < len(comp["weights"])
        flags = (["reweighted"] if reweighted else []) + (
            ["contains_carried"] if started and any(hl[s][i]["status"] != "ok" for s in live) else []) + (
            ["no_live_segments"] if started and not live else [])
        composite.append({
            "date": on, "value": value, "real_value": real,
            "status": ("ok" if value is not None and live else "insufficient_data" if value is not None else
                       ("before_base" if bi is not None and i < bi else "insufficient_data")),
            "flags": " ".join(flags),
            "live_segments": " ".join(live) if started else "",
            "segment_status": " ".join(f"{k}:{v}" for k, v in stat.items()),
            "data_label": "live" if on >= live_from else "reconstructed",
        })

    # ---------------- review queue ----------------
    review = []
    seen = {}
    rw = [c for c in composite if "reweighted" in c["flags"]]
    if rw:
        review.append({"type": "composite_reweighted", "series": comp["code"], "metric": "", "obs_id": "",
                       "first_week": rw[0]["date"], "last_week": rw[-1]["date"],
                       "detail": f"{len(rw)} weeks reweighted across live segments (latest: {rw[-1]['live_segments']})"})
    if first_full != base_date:
        review.append({"type": "composite_base_check", "series": comp["code"], "metric": "", "obs_id": "",
                       "first_week": base_date, "last_week": first_full or "",
                       "detail": f"pinned base week {base_date} differs from first week all four segments print "
                                 f"({first_full}); review before restating"})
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
        for flag, label in (("stale", "uses a tier 3/4 price unseen for over 12 months"),
                            ("low_n", "printed from fewer than 3 tier 1-2 inputs (no lower tier)"),
                            ("lt4_contributors", "fewer than 4 contributors: equal weights, 25% cap cannot bind"),
                            ("suppressed_confidential", "withheld: private inputs from too few contributors"),
                            ("withdrawn_not_carried", "no value: last print's input was withdrawn, so not carried forward")):
            hit = [r for r in recs if flag in (r.get("flags") or [])]
            if hit:
                ids = sorted({i for r in hit for i in (r.get("stale_ids") or [])}) if flag == "stale" else []
                review.append({"type": flag, "series": s, "metric": headline_metric(s), "obs_id": " ".join(ids),
                               "first_week": hit[0]["date"], "last_week": hit[-1]["date"],
                               "detail": f"{len(hit)} weeks: {label}"})
    conf = {o.id for o in obs if o.confidential}
    private_review = [dict(r) for r in review if any(i in conf for i in str(r["obs_id"]).split())]
    for r in review:
        if any(i in conf for i in str(r["obs_id"]).split()):
            r["detail"] = "confidential input: details in the private review file"
        r["obs_id"] = " ".join(public_id(i, conf) for i in str(r["obs_id"]).split())

    return {"obs": obs, "prints": prints, "results": results, "composite": composite, "bases": bases,
            "bases_real": bases_real, "changes": changes, "private_review": private_review, "base_date": base_date, "first_full": first_full, "review": review, "dates": dates, "all_series": all_series,
            "as_of": as_of, "cpi_base": cpi_base}


def write_outputs(cfg: dict, res: dict) -> None:
    OUT.mkdir(exist_ok=True)
    conf = {o.id for o in res["obs"] if o.confidential}
    rows = []
    for r in res["prints"]:
        rows.append({**r, "outlier_ids": " ".join(public_id(f["obs_id"], conf) for f in r.get("outliers") or []),
                     "input_ids": " ".join(public_id(i, conf) for i in r.get("input_ids") or []),
                     "stale_ids": " ".join(r.get("stale_ids") or []),
                     "flags": " ".join(r.get("flags") or []),
                     "value_raw": "" if r["value_raw"] is None else round(r["value_raw"], 2)})
    write_csv(OUT / "prints.csv", rows, PRINT_COLS)
    write_csv(OUT / "composite.csv", res["composite"],
              ["date", "value", "real_value", "status", "flags", "live_segments", "data_label", "segment_status"])
    write_csv(OUT / "composition_changes.csv", res["changes"],
              ["date", "series", "event", "entered", "exited", "matched", "link"])
    write_csv(OUT / "review_queue.csv", res["review"],
              ["type", "series", "metric", "obs_id", "first_week", "last_week", "detail"])
    norm = []
    for o in res["obs"]:
        if o.confidential:
            continue                                   # never written to public outputs
        norm.append({"obs_id": o.id, "status": o.row.get("status"), "series": o.series or "",
                     "usable": "Y" if (o.active and not o.exclusion and o.series) else "",
                     "exclusion": o.exclusion or o.row.get("status_reason", ""),
                     "fx_rate": o.fx_rate or "", "fx_date": o.fx_date or "",
                     **{k: ("" if v is None else round(v, 2)) for k, v in o.usd.items()},
                     "flags": " ".join(o.flags)})
    write_csv(OUT / "observations_normalised.csv", norm,
              ["obs_id", "status", "series", "usable", "exclusion", "fx_rate", "fx_date", "usd_per_kg_100",
               "usd_per_kg_50", "usd_per_kg_300", "usd_per_launch", "usd_per_kg_capacity", "flags"])
    from .common import ROOT
    pdir = ROOT / cfg.get("confidentiality", {}).get("private_dir", "private")
    if pdir.exists() and res.get("private_review"):
        write_csv(pdir / "review_private.csv", res["private_review"],
                  ["type", "series", "metric", "obs_id", "first_week", "last_week", "detail"])
    (OUT / "latest.json").write_text(json.dumps(latest_summary(cfg, res), indent=2, default=str))


def latest_summary(cfg: dict, res: dict) -> dict:
    conf = {o.id for o in res["obs"] if o.confidential}
    out = {"as_of": res["as_of"], "print_date": res["dates"][-1], "methodology_version": cfg["version"],
           "composite_base_week": res["base_date"], "composite": res["composite"][-1], "series": {}}
    for s in res["all_series"]:
        m = headline_metric(s)
        r = res["results"][s][m][-1]
        out["series"][s] = {k: r.get(k) for k in ("value", "real_value", "index_level", "unit", "status", "data_label",
                                                   "tier_pool", "n_inputs", "n_contributors", "carried_from",
                                                   "flags")}
        out["series"][s]["input_ids"] = [public_id(i, conf) for i in r.get("input_ids") or []]
        out["series"][s]["metric"] = m
    return out
