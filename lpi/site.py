"""Static site generator: _site/ (deployed to GitHub Pages).

Every figure on the site is read from the computed results (the same objects written to outputs/latest.json
and outputs/prints.csv in the same run) or from the ledger. Nothing here states a price of its own.

Visual rule used throughout: ink is evidence. A print's evidence class decides how it is drawn:
  e12       tier 1-2 (executed contracts, firm quotes)   heaviest
  e3        tier 3 (published list prices)               regular
  e4        tier 4 (documented assessment)               light
  carried   no admissible input; last value carried      hollow
  void      no value                                     hatched
  withheld  suppressed for confidentiality               bar
"""
from __future__ import annotations

import datetime as dt
import json
import math
import shutil

import markdown
import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

from .common import DATA, OUT, ROOT, SITE, num, read_csv
from .index import DEDICATED_METRICS, RIDESHARE_METRICS, headline_metric

TEMPLATES = ROOT / "site_src" / "templates"
STATIC = ROOT / "site_src" / "static"

TIERS = {1: "Executed contract", 2: "Firm quote", 3: "Published list price",
         4: "Documented expert assessment with written reasoning"}


# ---------------------------------------------------------------- formatting
def _millions(v: float) -> str:
    s = f"{v / 1e6:,.2f}"
    return s[:-1] if s.endswith("0") else s             # 72.00 -> 72.0, 69.85 stays


def fmt_money(v, unit):
    if v is None or v == "":
        return "—"
    v = float(v)
    if unit == "USD":
        return f"${_millions(v)}M"
    if unit == "index":
        return f"{v:.1f}"
    return f"${v:,.0f}/kg"


def fmt_split(v, unit):
    """(main, suffix) for large display."""
    if v is None or v == "":
        return "—", ""
    v = float(v)
    if unit == "USD":
        return f"${_millions(v)}M", ""
    if unit == "index":
        return f"{v:.1f}", ""
    return f"${v:,.0f}", "/kg"


def fmt_date(x, long=False):
    if not x:
        return "—"
    if not isinstance(x, dt.date):
        try:
            x = dt.date.fromisoformat(str(x)[:10])
        except ValueError:
            return str(x)
    return f"{x.day} {x.strftime('%B' if long else '%b')} {x.year}"


def fmt_native(row):
    """Price as stated in the source, in its own currency."""
    cur = {"USD": "$", "EUR": "€"}.get(row.get("currency") or "USD", row.get("currency", "") + " ")
    parts = []
    bp, bm, pk = num(row.get("block_price")), num(row.get("block_mass_kg")), num(row.get("per_kg_price"))
    lp, bt, bn = num(row.get("launch_price")), num(row.get("bundle_total")), num(row.get("bundle_launches"))
    if bp is not None:
        parts.append(f"{cur}{bp:,.0f} for {bm:,.0f} kg" if bm else f"{cur}{bp:,.0f} block")
    if pk is not None:
        parts.append(f"{'+ ' if parts else ''}{cur}{pk:,.0f}/kg")
    if lp is not None:
        parts.append(f"{cur}{lp:,.0f} per launch")
    if bt is not None:
        parts.append(f"{cur}{bt:,.0f} for {bn:g} launches" if bn else f"{cur}{bt:,.0f} bundle")
    return " ".join(parts) or "—"


def native_shape(row):
    """How the source states its price (for the 'units' exhibit)."""
    cur = row.get("currency") or "USD"
    if num(row.get("bundle_total")) is not None:
        return f"multi-launch bundle, {cur}"
    if num(row.get("block_price")) is not None and num(row.get("per_kg_price")) is not None:
        return f"block plus per-kilogram rate, {cur}"
    if num(row.get("block_price")) is not None:
        return f"block price, {cur}"
    if num(row.get("per_kg_price")) is not None:
        return f"per-kilogram rate, {cur}"
    if num(row.get("launch_price")) is not None:
        return f"per launch, {cur}"
    return None


def tier_label(pool):
    return {"1-2": "Tier 1–2 · executed contracts and firm quotes", "3": "Tier 3 · published list prices",
            "4": "Tier 4 · documented assessment"}.get(pool or "", "No data")


def tier_short(pool):
    return {"1-2": "T1–2", "3": "T3", "4": "T4"}.get(pool or "", "—")


FLAG_TEXT = {"low_n": "low n: fewer than 3 tier 1–2 inputs",
             "stale": "stale input: unseen for over 12 months",
             "lt4_contributors": "fewer than 4 contributors: equal weights",
             "suppressed_confidential": "withheld",
             "withdrawn_not_carried": "withdrawn price, not carried",
             "reweighted": "reweighted: not every segment is live",
             "contains_carried": "includes a carried segment",
             "no_live_segments": "no live segments"}


def flagtext(f):
    return FLAG_TEXT.get(f, f.replace("_", " "))


# ---------------------------------------------------------------- evidence classes
EV_TEXT = {"e12": "executed contracts and firm quotes (tier 1–2)",
           "e3": "published list prices (tier 3)",
           "e4": "documented assessment (tier 4)",
           "carried": "carried forward: no admissible input",
           "void": "no value",
           "withheld": "withheld for confidentiality",
           "full": "all segments live",
           "rew": "reweighted: not every segment is live"}
EV_ORDER = ["e12", "e3", "e4", "carried", "withheld", "void"]


def ev_of(rec) -> str:
    if rec.get("status") == "suppressed_confidential":
        return "withheld"
    if rec.get("value") is None:
        return "void"
    if rec.get("status") != "ok":
        return "carried"
    return {"1-2": "e12", "3": "e3", "4": "e4"}.get(rec.get("tier_pool") or "", "e3")


def ev_comp(c) -> str:
    if c.get("value") is None:
        return "void"
    return "rew" if "reweighted" in (c.get("flags") or "") else "full"


def runs(evs):
    """[(start, end_exclusive, ev)] for consecutive equal items."""
    out, s = [], 0
    for i in range(1, len(evs) + 1):
        if i == len(evs) or evs[i] != evs[s]:
            out.append((s, i, evs[s]))
            s = i
    return out


def tape_html(dates, evs, label):
    """One cell per week, merged into runs. Drawn in HTML so it scales without distortion."""
    n = len(evs)
    cells = []
    for a, b, ev in runs(evs):
        title = f"{fmt_date(dates[a])} to {fmt_date(dates[b - 1])}: {EV_TEXT[ev]} ({b - a} weeks)"
        cells.append(f'<i class="tp tp-{ev}" style="left:{100 * a / n:.3f}%;width:{100 * (b - a) / n:.3f}%" '
                     f'title="{escape(title)}"></i>')
    return Markup(f'<div class="tape" role="img" aria-label="{escape(label)}">{"".join(cells)}</div>')


def year_marks(dates):
    n = len(dates)
    out = []
    for i, x in enumerate(dates):
        if i and x.year != dates[i - 1].year:
            out.append({"year": x.year, "left": round(100 * i / n, 3)})
    return out


# ---------------------------------------------------------------- charts
def nice_scale(v, ticks=4):
    """(ymax, step) with a round step so that ymax = step * n, n <= ticks."""
    if v <= 0:
        return 1, 0.25
    raw = v / ticks
    exp = 10 ** math.floor(math.log10(raw))
    step = 10 * exp
    for m in (1, 2, 2.5, 5, 10):
        if m * exp >= raw:
            step = m * exp
            break
    return step * math.ceil(v / step), step


def axis_label(v, unit):
    if unit == "USD":
        return f"${v / 1e6:g}M"
    if unit == "index":
        return f"{v:g}"
    return f"${v:,.0f}"


def chart_html(points, unit, cid, caption=""):
    """Step chart. points: [(date, value, ev)]. Line weight follows the evidence class; weeks with no
    value are hatched. The plot is an SVG stretched to its box (non-scaling strokes); labels are HTML."""
    vals = [p[1] for p in points if p[1] is not None]
    if not vals:
        return Markup('<p class="empty">No prints yet for this series.</p>')
    n = len(points)
    dates = [p[0] for p in points]
    if unit == "index":
        lo = 10 * math.floor((min(vals) - 2) / 10)
        hi = 10 * math.ceil((max(vals) + 2) / 10)
        step = 10 if (hi - lo) <= 50 else 20
    else:
        lo = 0
        hi, step = nice_scale(max(vals) * 1.05)
    W, H = 1000.0, 100.0
    w = W / n
    y = lambda v: H * (1 - (v - lo) / (hi - lo))
    evs = [p[2] for p in points]
    paths, voids = [], []
    for a, b, ev in runs(evs):
        if ev in ("void", "withheld"):
            voids.append(f'<i class="void void-{ev}" style="left:{100 * a / n:.3f}%;width:{100 * (b - a) / n:.3f}%"></i>')
            continue
        seg = []
        prev = points[a - 1][1] if a > 0 else None
        if prev is not None:
            seg.append((a * w, y(prev)))
        for i in range(a, b):
            v = points[i][1]
            seg.append((i * w, y(v)))
            seg.append(((i + 1) * w, y(v)))
        d = "M" + " L".join(f"{px:.1f},{py:.2f}" for px, py in seg)
        paths.append(f'<path class="ln ln-{ev}" d="{d}"/>')
    grid, ylabs = [], []
    k = 0
    while lo + k * step <= hi + 1e-9:
        v = lo + k * step
        yy = y(v)
        grid.append(f'<line class="grid{" base" if k == 0 else ""}" x1="0" x2="{W:g}" y1="{yy:.2f}" y2="{yy:.2f}"/>')
        ylabs.append(f'<span style="top:{yy:.2f}%">{axis_label(v, unit)}</span>')
        k += 1
    xl = "".join(f'<span style="left:{m["left"]}%">{m["year"]}</span>' for m in year_marks(dates))
    # run-length data for the hover readout: [start index, end index, value label, evidence text]
    rl, s = [], 0
    for i in range(1, n + 1):
        if i == n or points[i][1:] != points[s][1:]:
            rl.append([s, i, fmt_money(points[s][1], unit), EV_TEXT[points[s][2]]])
            s = i
    data = json.dumps({"d0": dates[0].isoformat(), "n": n, "runs": rl}, separators=(",", ":"))
    last = points[-1]
    aria = (f"Step chart of weekly prints, {fmt_date(dates[0])} to {fmt_date(dates[-1])}. "
            f"Latest: {fmt_money(last[1], unit)}, {EV_TEXT[last[2]]}.")
    return Markup(
        f'<figure class="chart" id="{cid}">'
        f'<div class="plot-wrap"><div class="ylabs" aria-hidden="true">{"".join(ylabs)}</div>'
        f'<div class="plot" data-chart="{escape(data)}">{"".join(voids)}'
        f'<svg viewBox="0 0 {W:g} {H:g}" preserveAspectRatio="none" role="img" aria-label="{escape(aria)}">'
        f'{"".join(grid)}{"".join(paths)}</svg>'
        f'<div class="cursor" hidden></div><output class="readout" hidden></output></div></div>'
        f'{tape_html(dates, evs, "Evidence behind each week of the chart above")}'
        f'<div class="xlabs" aria-hidden="true">{xl}</div>'
        f'{f"<figcaption>{caption}</figcaption>" if caption else ""}'
        f'</figure>')


def orbits_svg(n_stages, here=0):
    """Concentric orbits joined by Hohmann transfer arcs. The orbit reached so far is drawn solid; the rest dashed."""
    cx, cy, r0, gap = 210, 210, 44, 50
    radii = [r0 + gap * i for i in range(n_stages)]
    out = [f'<svg class="orbits" viewBox="0 0 420 420" role="img" '
           f'aria-label="Diagram: {n_stages} concentric orbits joined by transfer arcs. Only the innermost is drawn solid.">',
           f'<circle class="body" cx="{cx}" cy="{cy}" r="9"/>']
    for i, r in enumerate(radii):
        out.append(f'<circle class="orbit {"reached" if i <= here else "ahead"}" cx="{cx}" cy="{cy}" r="{r}"/>')
    for i in range(n_stages - 1):
        ra, rb = radii[i], radii[i + 1]
        sgn = 1 if i % 2 == 0 else -1                    # start on the right, then alternate sides
        x0, x1 = cx + sgn * ra, cx - sgn * rb
        a, b = (ra + rb) / 2, math.sqrt(ra * rb)
        out.append(f'<path class="transfer" d="M{x0} {cy} A{a:g} {b:.2f} 0 0 0 {x1} {cy}"/>')
        out.append(f'<circle class="burn" cx="{x1}" cy="{cy}" r="3.2"/>')
    out.append(f'<circle class="here" cx="{cx + radii[here]}" cy="{cy}" r="6.5"/>')
    for i, r in enumerate(radii):
        out.append(f'<text class="olab" x="{cx}" y="{cy - r - 6}" text-anchor="middle">{i + 1}</text>')
    out.append("</svg>")
    return Markup("".join(out))


# ---------------------------------------------------------------- build
def load_site_config() -> dict:
    p = ROOT / "config" / "site.yaml"
    return (yaml.safe_load(p.read_text()) or {}) if p.exists() else {}


def build(cfg: dict, res: dict) -> None:
    if SITE.exists():
        shutil.rmtree(SITE)
    shutil.copytree(STATIC, SITE)
    (SITE / "series").mkdir(parents=True)
    (SITE / "data").mkdir()
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.filters.update(money=fmt_money, split=fmt_split, tier_label=tier_label, tier_short=tier_short,
                       flagtext=flagtext, date=fmt_date, evtext=lambda e: EV_TEXT.get(e, e))
    site = load_site_config()
    obs_rows = {r["obs_id"]: r for r in read_csv(DATA / "observations.csv")}
    obs_by_id = {o.id: o for o in res["obs"]}
    log = read_csv(DATA / "scrape_log.csv")
    last_run = max((r["run_date"] for r in log), default="")
    latest_log = [r for r in log if r["run_date"] == last_run]
    dates = res["dates"]
    print_date = dates[-1]
    segs = cfg["segments"]
    comp_cfg = cfg["composite"]
    live_from = dt.date.fromisoformat(str(cfg["live_from"]))

    def series_meta(s):
        base = s.replace("-GOV", "")
        gov = s.endswith("-GOV")
        return {"code": s, "name": segs[base]["name"] + (", government purchases" if gov else ""),
                "short": segs[base]["short"] + (" (government)" if gov else ""), "gov": gov}

    def unchanged_since(recs, key="value"):
        last = recs[-1].get(key)
        if last is None:
            return None
        i = len(recs) - 1
        while i > 0 and recs[i - 1].get(key) == last:
            i -= 1
        return recs[i]["date"]

    def print_inputs(recs, metric):
        """Public inputs behind the latest print (or behind the print it is carried from)."""
        last = recs[-1]
        src_ids = last["input_ids"] or ([] if not last.get("carried_from") else next(
            (r["input_ids"] for r in reversed(recs) if r["date"] == last["carried_from"]), []))
        inputs, n_conf = [], 0
        for i in src_ids:
            o = obs_by_id[i]
            if o.confidential:
                n_conf += 1
                continue
            inputs.append({"id": i, "row": obs_rows[i], "usd": o.usd.get(metric), "native": fmt_native(obs_rows[i]),
                           "last_seen": o.last_seen(print_date)})
        return inputs, n_conf

    def ev_stats(evs):
        return {e: evs.count(e) for e in EV_ORDER if evs.count(e)}

    # ---- series cards (headline metric per series)
    cards = []
    for s in res["all_series"]:
        m = headline_metric(s)
        recs = res["results"][s][m]
        last = recs[-1]
        unit = last["unit"]
        evs = [ev_of(r) for r in recs]
        inputs, n_conf = print_inputs(recs, m)
        cards.append({**series_meta(s), "rec": last, "unit": unit, "metric": m, "ev": evs[-1],
                      "since": unchanged_since(recs), "inputs": inputs, "n_conf": n_conf,
                      "tape": tape_html(dates, evs, f"{s}: evidence behind each weekly print since {fmt_date(dates[0])}"),
                      "stats": ev_stats(evs), "weeks": len(recs),
                      "sub": ("100 kg reference payload" if s.startswith("RS-") else "per launch"),
                      "base": res["bases"].get(s)})
    by_code = {c["code"]: c for c in cards}

    # ---- composite
    comp = res["composite"]
    comp_last = comp[-1]
    comp_evs = [ev_comp(c) for c in comp]
    live_now = (comp_last.get("live_segments") or "").split()
    order = {"e12": 0, "e3": 1, "e4": 2, "carried": 3}
    live_evs = [by_code[s]["ev"] for s in live_now if s in by_code]
    comp_ink = max(live_evs, key=lambda e: order.get(e, 3)) if live_evs and comp_last["value"] is not None else "void"
    comp_card = {"code": comp_cfg["code"], "name": comp_cfg["name"], "rec": comp_last, "ev": comp_ink,
                 "since": unchanged_since(comp), "live": live_now,
                 "cells": [{"code": s, "ev": by_code[s]["ev"], "live": s in live_now,
                            "level": by_code[s]["rec"].get("index_level")} for s in comp_cfg["weights"]],
                 "tape": tape_html(dates, ["void" if e == "void" else ("carried" if e == "rew" else "e3") for e in comp_evs],
                                   "Composite: weeks published in full, reweighted, or not published"),
                 "weeks_full": comp_evs.count("full"), "weeks_rew": comp_evs.count("rew"),
                 "weeks_void": comp_evs.count("void")}
    comp_pts = [(c["date"], c["value"], e) for c, e in zip(comp, comp_evs)
                if res["base_date"] and c["date"] >= res["base_date"]]
    comp_changes = list(reversed([ch for ch in res.get("changes", []) if ch["series"] == comp_cfg["code"]]))

    # ---- what this week's sheet rests on (drives the honest summary line on the home page)
    commercial = [c for c in cards if not c["gov"]]
    tiers_now = sorted({c["ev"] for c in commercial})
    n_conf_total = sum(1 for o in res["obs"] if o.confidential)
    public_obs = [o for o in res["obs"] if not o.confidential]

    # ---- exhibits: things the ledger has recorded, quoted verbatim, never paraphrased into new figures
    def exhibit(obs_id):
        r = obs_rows.get(obs_id)
        return {"id": obs_id, "row": r, "native": fmt_native(r)} if r else None
    shapes = {}
    for o in sorted(public_obs, key=lambda o: o.price_date or dt.date.min):
        r = obs_rows.get(o.id)
        sh = native_shape(r) if r and o.price_date and o.active else None
        if sh:
            shapes[sh] = {"shape": sh, "id": o.id, "row": r, "native": fmt_native(r)}   # latest per shape wins
    exhibits = {"withdrawn": next(({"id": o.id, "row": obs_rows[o.id], "native": fmt_native(obs_rows[o.id])}
                                   for o in sorted(public_obs, key=lambda o: o.valid_to or dt.date.min, reverse=True)
                                   if o.valid_to and o.id in obs_rows), None),
                "reset": exhibit(site.get("exhibit_price_reset", "")),
                "shapes": sorted(shapes.values(), key=lambda x: x["shape"])}

    common = dict(cfg=cfg, site=site, print_date=print_date, base_date=res["base_date"], as_of=res["as_of"],
                  last_run=last_run, scraper_failures=[r for r in latest_log if r["status"] == "failed"],
                  version=cfg["version"], live=print_date >= live_from, live_from=live_from,
                  comp_code=comp_cfg["code"], tiers=TIERS, year0=dates[0].year, first_date=dates[0])

    def render(tpl, path, **kw):
        (SITE / path).write_text(env.get_template(tpl).render(**common, **kw, root="../" if "/" in path else "",
                                                               page=path))

    gaps_md = (DATA / "gaps.md").read_text() if (DATA / "gaps.md").exists() else ""
    gaps = Markup(markdown.markdown(gaps_md, extensions=["tables"])) if gaps_md else ""

    render("index.html", "index.html", cards=cards, commercial=commercial, gov=[c for c in cards if c["gov"]],
           comp=comp_card, comp_changes=comp_changes, tiers_now=tiers_now, n_conf_total=n_conf_total,
           comp_chart=chart_html(comp_pts, "index", "chart-comp"), weights=comp_cfg["weights"],
           exhibits=exhibits, gaps=gaps, n_obs=len(public_obs),
           n_obs_used=sum(1 for o in public_obs if o.active and not o.exclusion and o.series),
           n_obs_excluded=sum(1 for o in public_obs if not o.active),
           years=year_marks(dates), orbits=orbits_svg(4))

    for c in cards:
        s, m = c["code"], c["metric"]
        recs = res["results"][s][m]
        metrics = RIDESHARE_METRICS if s.startswith("RS-") else DEDICATED_METRICS
        others = [{"label": lbl, "unit": u, "rec": res["results"][s][k][-1], "ev": ev_of(res["results"][s][k][-1])}
                  for k, (lbl, u) in metrics.items()]
        pts = [(r["date"], r["value"], ev_of(r)) for r in recs]
        table = [{**r, "ev": ev_of(r)} for r in list(reversed(recs))[:104]]
        changes = [ch for ch in res.get("changes", []) if ch["series"] == s]
        lt4_weeks = sum(1 for r in recs if "lt4_contributors" in (r.get("flags") or []))
        n_printed = sum(1 for r in recs if r["status"] == "ok")
        render("series.html", f"series/{s}.html", c=c, others=others, table=table,
               lt4_weeks=lt4_weeks, n_printed=n_printed, changes=list(reversed(changes)),
               chart=chart_html(pts, c["unit"], f"chart-{s}"), metric_label=metrics[m][0], cards=cards)

    groups = {"used": [], "outside": [], "excluded": []}
    for o in public_obs:
        r = obs_rows[o.id]
        item = {"o": o, "r": r, "native": fmt_native(r),
                "usd": o.usd.get("usd_per_kg_100") if o.service == "rideshare" else o.usd.get("usd_per_launch"),
                "unit": "USD/kg" if o.service == "rideshare" else "USD"}
        if not o.active:
            groups["excluded"].append(item)
        elif o.exclusion or not o.series:
            groups["outside"].append(item)
        else:
            groups["used"].append(item)
    render("sources.html", "sources.html", groups=groups, vehicles=read_csv(DATA / "vehicles.csv"), gaps=gaps,
           gcat_stamp=(DATA / "gcat" / "SOURCE.txt").read_text() if (DATA / "gcat" / "SOURCE.txt").exists() else "")

    md = (ROOT / "docs" / "methodology.md").read_text()
    render("page.html", "methodology.html", title="Methodology",
           body=Markup(markdown.markdown(md, extensions=["tables", "toc", "fenced_code", "attr_list"])))
    render("status.html", "status.html", log=list(reversed(log))[:60], review=res["review"])
    render("404.html", "404.html")

    for f in ("prints.csv", "composite.csv", "composition_changes.csv", "review_queue.csv",
              "observations_normalised.csv", "latest.json"):
        if (OUT / f).exists():
            shutil.copy(OUT / f, SITE / "data" / f)
    shutil.copy(DATA / "observations.csv", SITE / "data" / "observations.csv")
    (SITE / ".nojekyll").write_text("")
