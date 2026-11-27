"""The weekly calculation, implemented exactly as methodology v0.1 sections 'Calculation, per segment, weekly'.

1. Tier 1-2 inputs from a 13-week window; the latest 4 weeks weigh double.
   Tier 3 (and tier 4) = the latest captured value per provider; flagged stale if unseen >12 months,
   excluded if unseen >24 months (v0.2).
2. Each contributor's (weighted) median first, then the weighted median across contributors,
   with no contributor above 25% of the weight.
3. Outliers beyond 3 MAD are flagged for review, never removed.
4. Fewer than 3 tier 1-2 inputs -> fall back to the next tier. If no lower tier exists, print from the
   available tier 1-2 inputs, flagged low_n (v0.2). Nothing -> carry the last value forward,
   marked insufficient_data, unless one of its inputs has been withdrawn (v0.3).
5. Round rideshare to 100 USD/kg and dedicated to 0.5M USD.
"""
from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict
from typing import Callable

EPS = 1e-12


def weighted_median(values: list[float], weights: list[float]) -> float:
    """Weighted median. If the cumulative weight hits exactly half at a value, average it with the next."""
    if not values:
        raise ValueError("empty")
    pairs = sorted(zip(values, weights))
    total = sum(w for _, w in pairs)
    half, cum = total / 2.0, 0.0
    for i, (v, w) in enumerate(pairs):
        cum += w
        if abs(cum - half) <= EPS * max(1.0, total) and i + 1 < len(pairs):
            return (v + pairs[i + 1][0]) / 2.0
        if cum > half:
            return v
    return pairs[-1][0]


def cap_weights(weights: dict[str, float], cap: float) -> tuple[dict[str, float], bool]:
    """Normalise weights and cap each at `cap`, redistributing the excess pro rata to the rest.

    With fewer than 1/cap contributors no allocation can respect the cap (e.g. 3 contributors can't
    all be <= 25%). The closest feasible allocation is then equal weights; returns infeasible=True.
    """
    keys = list(weights)
    n = len(keys)
    if n == 0:
        return {}, False
    if n * cap < 1.0 - 1e-9:
        return {k: 1.0 / n for k in keys}, True
    total = sum(weights.values())
    w = {k: weights[k] / total for k in keys}
    fixed: set[str] = set()
    for _ in range(n + 1):
        over = [k for k in keys if k not in fixed and w[k] > cap + 1e-12]
        if not over:
            break
        fixed.update(over)
        free = [k for k in keys if k not in fixed]
        remaining = 1.0 - cap * len(fixed)
        free_total = sum(weights[k] for k in free)
        for k in fixed:
            w[k] = cap
        for k in free:
            w[k] = remaining * weights[k] / free_total if free_total > 0 else remaining / len(free)
    return w, False


def mad_outliers(items: list[tuple[str, float]], k: float) -> tuple[list[dict], float, float]:
    """Flag inputs with |x - median| > k * MAD. Returns (flags, median, MAD). Nothing is removed."""
    if not items:
        return [], math.nan, math.nan
    vals = [v for _, v in items]
    med = statistics.median(vals)
    mad = statistics.median([abs(v - med) for v in vals])
    flags = [{"obs_id": i, "value": v, "median": med, "mad": mad}
             for i, v in items if abs(v - med) > k * mad + 1e-9]
    return flags, med, mad


def round_to(x: float | None, step: float) -> float | None:
    if x is None:
        return None
    return math.floor(x / step + 0.5) * step


def _latest_per_provider(obs: list, tier: int, on: dt.date, calc: dict) -> tuple[list, list]:
    """Tier 3/4: the latest captured value per provider, subject to withdrawal and age.
    Returns (usable, stale) where `stale` is the subset seen >stale_after days ago (still used)."""
    latest = {}
    for o in obs:
        if o.tier != tier:
            continue
        key = (o.price_date, o.capture_date or o.price_date, o.id)
        if o.provider not in latest or key > latest[o.provider][0]:
            latest[o.provider] = (key, o)
    out, stale = [], []
    stale_days, excl_days = calc.get("tier34_stale_after_days"), calc.get("tier34_exclude_after_days")
    for _, o in latest.values():
        if o.valid_to and o.valid_to <= on:
            continue                     # provider withdrew this price; latest capture = no price
        age = (on - (o.last_seen(on) or o.price_date)).days
        if excl_days and age > excl_days:
            continue                     # unseen for too long: no longer counts
        if stale_days and age > stale_days:
            stale.append(o)
        out.append(o)
    return out, stale


def compute_print(obs: list, on: dt.date, metric: Callable, calc: dict) -> dict | None:
    """One weekly print for one series and one metric. `obs` are the series' usable observations;
    `metric(o, on)` returns the observation's USD value for this metric or None.
    Returns None when no tier has any input (caller carries forward)."""
    eligible = [o for o in obs if o.price_date and o.price_date <= on]
    window_start = on - dt.timedelta(weeks=calc["window_weeks"])
    recent_start = on - dt.timedelta(weeks=calc["recent_weeks"])

    pool, tier_pool, flags, stale = [], None, [], []
    t12 = [o for o in eligible if o.tier in (1, 2) and window_start < o.price_date <= on]
    t12 = [(o, metric(o, on)) for o in t12]
    t12 = [(o, v, calc["recent_weight"] if o.price_date > recent_start else 1.0) for o, v in t12 if v is not None]
    if len(t12) >= calc["min_tier12_inputs"]:
        pool, tier_pool = t12, "1-2"
    else:
        for tier in (3, 4):
            cands, st = _latest_per_provider(eligible, tier, on, calc)
            cands = [(o, metric(o, on), 1.0) for o in cands]
            cands = [c for c in cands if c[1] is not None]
            if cands:
                pool, tier_pool = cands, str(tier)
                stale = [o.id for o in st if any(c[0] is o for c in cands)]
                break
        if not pool and t12 and calc.get("low_n_fallback"):
            pool, tier_pool = t12, "1-2"          # v0.2: no lower tier -> use the few tier 1-2 inputs
            flags.append("low_n")
    if not pool:
        return None
    if stale:
        flags.append("stale")

    by_contrib = defaultdict(list)
    for o, v, w in pool:
        by_contrib[o.provider].append((v, w))
    contrib_val = {c: weighted_median([v for v, _ in xs], [w for _, w in xs]) for c, xs in by_contrib.items()}
    contrib_wt = {c: sum(w for _, w in xs) for c, xs in by_contrib.items()}
    capped, infeasible = cap_weights(contrib_wt, calc["contributor_cap"])
    if infeasible:
        flags.append("lt4_contributors")          # v0.2: equal weights, always flagged
    value = weighted_median([contrib_val[c] for c in capped], [capped[c] for c in capped])
    outliers, med, mad = mad_outliers([(o.id, v) for o, v, _ in pool], calc["outlier_mad_multiple"])
    private_contribs = {o.provider for o, _, _ in pool if getattr(o, "confidential", False)}

    return {
        "value_raw": value,
        "tier_pool": tier_pool,
        "tier_best": min(o.tier for o, _, _ in pool),
        "n_inputs": len(pool),
        "n_contributors": len(capped),
        "input_ids": [o.id for o, _, _ in pool],
        "confidential_ids": [o.id for o, _, _ in pool if getattr(o, "confidential", False)],
        "n_private_contributors": len(private_contribs),
        "contributors": [{"provider": c, "value": contrib_val[c], "weight": capped[c], "raw_weight": contrib_wt[c],
                          "confidential": any(getattr(o, "confidential", False) for o, _, _ in pool if o.provider == c),
                          "vehicles": sorted({o.vehicle for o, _, _ in pool if o.provider == c})}
                         for c in sorted(capped)],
        "cap_infeasible": infeasible,
        "flags": flags,
        "stale_ids": stale,
        "outliers": outliers,
        "median": med,
        "mad": mad,
    }


def run_series(obs: list, dates: list[dt.date], metric: Callable, calc: dict, step: float) -> list[dict]:
    """Weekly prints for one series/metric over `dates`, with tier fallback and carry-forward.
    A value is never carried forward once any of its inputs has been withdrawn by the provider (v0.3)."""
    by_id = {o.id: o for o in obs}
    out, last = [], None
    for on in dates:
        p = compute_print(obs, on, metric, calc)
        if p is None:
            withdrawn = bool(last) and any(by_id[i].valid_to and by_id[i].valid_to <= on
                                           for i in last["input_ids"] if i in by_id)
            carry = last if (last and not withdrawn) else None
            rec = {"date": on, "status": "insufficient_data",
                   "value_raw": carry["value_raw"] if carry else None,
                   "tier_pool": carry["tier_pool"] if carry else None,
                   "tier_best": carry["tier_best"] if carry else None,
                   "n_inputs": 0, "n_contributors": 0, "input_ids": [], "confidential_ids": [],
                   "n_private_contributors": 0, "contributors": [], "cap_infeasible": False,
                   "flags": ["withdrawn_not_carried"] if withdrawn else [],
                   "stale_ids": [], "outliers": [], "carried_from": carry["date"] if carry else None}
        else:
            rec = {"date": on, "status": "ok", "carried_from": None, **p}
        rec["value"] = round_to(rec["value_raw"], step)
        out.append(rec)
        if p is not None:
            last = rec
    return out


def chain_link(prev: dict, cur: dict, cap: float) -> tuple[float, set, set, set]:
    """Matched-provider link between two prints (v0.4).
    prev/cur: {provider: (value, raw_weight)}. The link is the ratio of the segment aggregate over providers present
    in both prints, using the current print's (capped) weights for both weeks. Entries and exits don't move it;
    with no matched provider the link is 1. Returns (link, matched, entered, exited)."""
    matched = set(prev) & set(cur)
    entered, exited = set(cur) - set(prev), set(prev) - set(cur)
    if not matched:
        return 1.0, matched, entered, exited
    order = sorted(matched)
    w, _ = cap_weights({p: cur[p][1] for p in order}, cap)
    num = weighted_median([cur[p][0] for p in order], [w[p] for p in order])
    den = weighted_median([prev[p][0] for p in order], [w[p] for p in order])
    return (num / den if den else 1.0), matched, entered, exited
