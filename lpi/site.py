"""Static site generator: _site/ (deployed to GitHub Pages)."""
from __future__ import annotations

import datetime as dt
import html
import json
import shutil

import markdown
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .common import DATA, OUT, ROOT, SITE, num, read_csv
from .index import DEDICATED_METRICS, RIDESHARE_METRICS, headline_metric

TEMPLATES = ROOT / "site_src" / "templates"
STATIC = ROOT / "site_src" / "static"


# ---------------------------------------------------------------- formatting
def fmt_money(v, unit):
    if v is None or v == "":
        return "—"
    v = float(v)
    if unit == "USD":
        return f"${v / 1e6:,.1f}M"
    return f"${v:,.0f}/kg"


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


def tier_label(pool):
    return {"1-2": "Tier 1–2 · transactions & firm quotes", "3": "Tier 3 · published list prices",
            "4": "Tier 4 · expert assessment"}.get(pool or "", "No data")


FLAG_TEXT = {"low_n": "low n (<3 tier 1–2)", "stale": "stale input (>12 months unseen)",
             "lt4_contributors": "<4 contributors, equal weights", "suppressed_confidential": "withheld",
             "withdrawn_not_carried": "withdrawn price, not carried"}


def flagtext(f):
    return FLAG_TEXT.get(f, f)


def tier_short(pool):
    return {"1-2": "T1–2", "3": "T3", "4": "T4"}.get(pool or "", "—")


# ---------------------------------------------------------------- charts (inline SVG + JSON for hover)
def nice_scale(v, ticks=4):
    """(ymax, step) with a round step so that ymax = step * n, n <= ticks."""
    import math
    if v <= 0:
        return 1, 0.25
    raw = v / ticks
    exp = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if m * exp >= raw:
            step = m * exp
            break
    return step * math.ceil(v / step), step


def chart_svg(points, unit, chart_id, height=300, spark=False):
    """Step chart. points: [(date, value, status, tier_pool)]. Carried-forward stretches are dashed."""
    W, H = (240, 56) if spark else (960, height)
    pl, pr, pt, pb = (2, 2, 4, 4) if spark else (64, 16, 16, 28)
    vals = [p[1] for p in points if p[1] is not None]
    if not vals:
        return f'<div class="empty-chart">No prints yet for this series.</div>' if not spark else ""
    d0, d1 = points[0][0], points[-1][0]
    span = max((d1 - d0).days, 1)
    ymax, ystep = nice_scale(max(vals) * 1.05)
    x = lambda dd: pl + (W - pl - pr) * (dd - d0).days / span
    y = lambda v: pt + (H - pt - pb) * (1 - v / ymax)
    solid, dashed, cur, curk = [], [], [], None
    def flush():
        if cur:
            (solid if curk == "ok" else dashed).append(cur[:])
    prev = None
    for dd, v, st, _ in points:
        k = "ok" if st == "ok" else "cf"
        if v is None:
            flush(); cur, curk, prev = [], None, None
            continue
        if curk is not None and k != curk:
            flush()
            cur = [(x(dd), y(prev))] if prev is not None else []
        curk = k
        if prev is not None and cur:
            cur.append((x(dd), y(prev)))
        cur.append((x(dd), y(v)))
        prev = v
    flush()
    path = lambda seg: "M" + " L".join(f"{a:.1f},{b:.1f}" for a, b in seg)
    out = [f'<svg class="chart{" spark" if spark else ""}" viewBox="0 0 {W} {H}" preserveAspectRatio="none" '
           f'role="img" aria-label="Weekly prints chart" id="{chart_id}">']
    if not spark:
        for i in range(int(round(ymax / ystep)) + 1):
            v = ystep * i
            yy = y(v)
            lab = f"${v / 1e6:,.0f}M" if unit == "USD" else (f"{v:,.0f}" if unit == "index" else f"${v / 1000:,.0f}k")
            out.append(f'<line class="grid" x1="{pl}" x2="{W - pr}" y1="{yy:.1f}" y2="{yy:.1f}"/>'
                       f'<text class="axis" x="{pl - 8}" y="{yy + 4:.1f}" text-anchor="end">{lab}</text>')
        for yr in range(d0.year + (0 if d0.month == 1 and d0.day < 8 else 1), d1.year + 1):
            xx = x(dt.date(yr, 1, 1))
            out.append(f'<line class="tick" x1="{xx:.1f}" x2="{xx:.1f}" y1="{H - pb}" y2="{H - pb + 5}"/>'
                       f'<text class="axis" x="{xx:.1f}" y="{H - 8}" text-anchor="middle">{yr}</text>')
        out.append(f'<line class="baseline" x1="{pl}" x2="{W - pr}" y1="{H - pb}" y2="{H - pb}"/>')
    for seg in dashed:
        out.append(f'<path class="line carried" d="{path(seg)}"/>')
    for seg in solid:
        out.append(f'<path class="line" d="{path(seg)}"/>')
    if spark:
        lx = [(x(dd), y(v)) for dd, v, _, _ in points if v is not None][-1]
        out.append(f'<circle class="end" cx="{lx[0]:.1f}" cy="{lx[1]:.1f}" r="2.5"/>')
    if not spark:
        out.append(f'<line class="crosshair" x1="0" x2="0" y1="{pt}" y2="{H - pb}" visibility="hidden"/>'
                   f'<circle class="dot" r="4" cx="0" cy="0" visibility="hidden"/>'
                   f'<rect class="hit" x="{pl}" y="{pt}" width="{W - pl - pr}" height="{H - pt - pb}"/>')
    out.append("</svg>")
    if not spark:
        data = {"unit": unit, "ymax": ymax, "pl": pl, "pr": pr, "pt": pt, "pb": pb, "W": W, "H": H,
                "d0": d0.isoformat(), "span": span,
                "p": [[p[0].isoformat(), p[1], p[2], p[3]] for p in points]}
        out.append(f'<script type="application/json" data-for="{chart_id}">{html.escape(json.dumps(data), quote=False)}</script>')
    return "".join(out)


# ---------------------------------------------------------------- build
def build(cfg: dict, res: dict) -> None:
    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "series").mkdir(parents=True)
    (SITE / "data").mkdir()
    for f in STATIC.iterdir():
        shutil.copy(f, SITE / f.name)
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    env.filters.update(money=fmt_money, tier_label=tier_label, tier_short=tier_short, flagtext=flagtext)
    obs_rows = {r["obs_id"]: r for r in read_csv(DATA / "observations.csv")}
    obs_by_id = {o.id: o for o in res["obs"]}
    log = read_csv(DATA / "scrape_log.csv")
    last_run = max((r["run_date"] for r in log), default="")
    latest_log = [r for r in log if r["run_date"] == last_run]
    print_date = res["dates"][-1]
    segs = cfg["segments"]

    def series_meta(s):
        base = s.replace("-GOV", "")
        name = segs[base]["name"] + (" — government purchases" if s.endswith("-GOV") else "")
        return {"code": s, "name": name, "short": segs[base]["short"] + (" (gov)" if s.endswith("-GOV") else "")}

    cards = []
    for s in res["all_series"]:
        m = headline_metric(s)
        recs = res["results"][s][m]
        last = recs[-1]
        unit = recs[-1]["unit"]
        pts = [(r["date"], r["value"], r["status"], r["tier_pool"]) for r in recs]
        cards.append({**series_meta(s), "rec": last, "unit": unit, "metric": m,
                      "spark": chart_svg(pts, unit, f"spark-{s}", spark=True),
                      "gov": s.endswith("-GOV"), "base": res["bases"].get(s)})

    comp = res["composite"]
    comp_pts = [(c["date"], c["value"], "cf" if "reweighted" in (c.get("flags") or "") else "ok", None) for c in comp
                if res["base_date"] and c["date"] >= res["base_date"]]
    common = dict(cfg=cfg, print_date=print_date, base_date=res["base_date"], as_of=res["as_of"], last_run=last_run,
                  scraper_failures=[r for r in latest_log if r["status"] == "failed"],
                  version=cfg["version"], live=print_date >= dt.date.fromisoformat(str(cfg["live_from"])))

    def render(tpl, path, **kw):
        (SITE / path).write_text(env.get_template(tpl).render(**common, **kw, root="../" if "/" in path else ""))

    comp_changes = list(reversed([ch for ch in res.get("changes", []) if ch["series"] == cfg["composite"]["code"]]))
    render("index.html", "index.html", cards=cards, comp=comp[-1], comp_changes=comp_changes,
           comp_chart=chart_svg(comp_pts, "index", "chart-comp"), weights=cfg["composite"]["weights"])

    for c in cards:
        s, m = c["code"], c["metric"]
        recs = res["results"][s][m]
        metrics = RIDESHARE_METRICS if s.startswith("RS-") else DEDICATED_METRICS
        others = [{"label": lbl, "unit": u, "rec": res["results"][s][k][-1]} for k, (lbl, u) in metrics.items()]
        last = recs[-1]
        src_ids = last["input_ids"] or ([] if not last.get("carried_from") else next(
            (r["input_ids"] for r in reversed(recs) if r["date"] == last["carried_from"]), []))
        inputs, n_conf = [], 0
        for i in src_ids:
            o = obs_by_id[i]
            if o.confidential:
                n_conf += 1
                continue
            inputs.append({"id": i, "row": obs_rows[i], "usd": o.usd.get(m), "native": fmt_native(obs_rows[i])})
        pts = [(r["date"], r["value"], r["status"], r["tier_pool"]) for r in recs]
        table = list(reversed(recs))[:104]
        changes = [ch for ch in res.get("changes", []) if ch["series"] == s]
        lt4_weeks = sum(1 for r in recs if "lt4_contributors" in (r.get("flags") or []))
        n_printed = sum(1 for r in recs if r["status"] == "ok")
        render("series.html", f"series/{s}.html", c=c, others=others, inputs=inputs, table=table, n_conf=n_conf,
               lt4_weeks=lt4_weeks, n_printed=n_printed, changes=list(reversed(changes)),
               chart=chart_svg(pts, c["unit"], f"chart-{s}"), metric_label=metrics[m][0])

    groups = {"used": [], "outside": [], "excluded": []}
    for o in res["obs"]:
        if o.confidential:
            continue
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
    gaps = markdown.markdown((DATA / "gaps.md").read_text(), extensions=["tables"]) if (DATA / "gaps.md").exists() else ""
    render("sources.html", "sources.html", groups=groups, vehicles=read_csv(DATA / "vehicles.csv"), gaps=gaps,
           gcat_stamp=(DATA / "gcat" / "SOURCE.txt").read_text() if (DATA / "gcat" / "SOURCE.txt").exists() else "")

    md = (ROOT / "docs" / "methodology.md").read_text()
    render("page.html", "methodology.html", title="Methodology",
           body=markdown.markdown(md, extensions=["tables", "toc", "fenced_code", "attr_list"]))
    render("status.html", "status.html", log=list(reversed(log))[:60], review=res["review"])

    for f in ("prints.csv", "composite.csv", "review_queue.csv", "observations_normalised.csv", "latest.json"):
        if (OUT / f).exists():
            shutil.copy(OUT / f, SITE / "data" / f)
    shutil.copy(DATA / "observations.csv", SITE / "data" / "observations.csv")
    (SITE / ".nojekyll").write_text("")
