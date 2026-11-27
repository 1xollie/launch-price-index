"""Weekly list-price scrapers.

Each scraper reads a provider's public page, and either
  * confirms the current ledger value (updates `last_confirmed`),
  * appends a new dated tier 3 observation when the published price changed, or
  * records that a published price was withdrawn (sets `valid_to`),
and writes one line to data/scrape_log.csv. On any error it logs status=failed and changes nothing,
so last week's value stands. It never guesses.
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import io
import os
import re
import shutil
import subprocess
import tempfile

from .archive import save_local, save_page_now
from .common import DATA, OBS_COLS, http_get, num, read_csv, today, write_csv

LOG_COLS = ["run_date", "scraper", "status", "detail", "values", "source_url", "archive_url", "local_snapshot", "sha256"]


# ---------------------------------------------------------------- helpers
def chrome_bin() -> str | None:
    cands = [os.environ.get("CHROME_BIN"), "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
             "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for c in cands:
        if c and (shutil.which(c) or os.path.exists(c)):
            return shutil.which(c) or c
    return None


def render(url: str, budget_ms: int = 25000) -> str:
    """Render a JavaScript page with headless Chrome and return the DOM."""
    exe = chrome_bin()
    if not exe:
        raise RuntimeError("Chrome not found (set CHROME_BIN)")
    with tempfile.TemporaryDirectory() as prof:
        r = subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                            f"--user-data-dir={prof}", f"--virtual-time-budget={budget_ms}", "--dump-dom", url],
                           capture_output=True, timeout=120)
    dom = r.stdout.decode("utf-8", errors="ignore")
    if len(dom) < 200:
        raise RuntimeError(f"empty render for {url}")
    return dom


def visible_text(dom: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", dom, flags=re.S)
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", t))).strip()


def latest_row(rows, provider, vehicle, service, orbit="", tier="3"):
    cands = [r for r in rows if r["provider"] == provider and r["vehicle"] == vehicle and r["service"] == service
             and (r.get("orbit") or "") == orbit and str(r.get("tier")) == tier and r.get("status") == "active"
             and r.get("government", "N") != "Y"]
    return max(cands, key=lambda r: (r["price_date"], r.get("capture_date") or ""), default=None)


# ---------------------------------------------------------------- SpaceX rideshare estimator
SPX_URL = "https://rideshare.spacex.com/search?orbitClassification={oc}&launchDate={ld}&payloadMass={m}"
SPX_ORBITS = {"SSO": 2, "MID": 1}     # SpaceX classes: 2 = SSO, 1 = 'LEO' (mid-inclination service)


def parse_spacex_estimate(text: str) -> float:
    m = re.search(r"Estimated Price\s*\$\s*([0-9]+(?:\.[0-9]+)?)\s*M", text)
    if not m:
        raise ValueError("'Estimated Price $X M' not found")
    return round(float(m.group(1)) * 1_000_000)


def derive_block(p50: float, p100: float, p300: float) -> tuple[float, float]:
    """Block (50 kg) + per-kg from three displayed prices. The display has $10k resolution, so the
    100 kg price must agree with block + 50 x per-kg to within $10k or the capture is rejected."""
    per_kg = (p300 - p100) / 200.0
    if per_kg <= 0 or abs((p50 + 50 * per_kg) - p100) > 10_000:
        raise ValueError(f"inconsistent estimates 50/100/300 kg = {p50}/{p100}/{p300}")
    return p50, per_kg


def scrape_spacex(rows: list[dict], run: dt.date, log: list[dict]) -> None:
    ld = dt.date(run.year + 1, 1, 1).isoformat()
    for orbit, oc in SPX_ORBITS.items():
        name = f"spacex_rideshare_{orbit.lower()}"
        url100 = SPX_URL.format(oc=oc, ld=ld, m=100)
        try:
            texts, prices = [], {}
            for m in (50, 100, 300):
                t = visible_text(render(SPX_URL.format(oc=oc, ld=ld, m=m)))
                prices[m] = parse_spacex_estimate(t)
                texts.append(f"--- payloadMass={m}\n{t}")
            block, per_kg = derive_block(prices[50], prices[100], prices[300])
            snap, sha = save_local(name, "\n".join(texts))
            vals = f"50kg={prices[50]:.0f} 100kg={prices[100]:.0f} 300kg={prices[300]:.0f} -> block {block:.0f}/50kg + {per_kg:.0f}/kg"
            prev = latest_row(rows, "SpaceX", "Falcon 9", "rideshare", orbit)
            same = prev and num(prev["block_price"]) == block and num(prev["block_mass_kg"]) == 50 \
                and num(prev["per_kg_price"]) == per_kg
            if same:
                prev["last_confirmed"] = run.isoformat()
                log.append(dict(run_date=run, scraper=name, status="ok", detail="unchanged; confirmed",
                                values=vals, source_url=url100, local_snapshot=snap, sha256=sha))
                continue
            arch = save_page_now(url100) or ""
            rows.append({c: "" for c in OBS_COLS} | {
                "obs_id": f"SPX-RS-{orbit}-{run:%Y%m%d}", "status": "active", "provider": "SpaceX",
                "vehicle": "Falcon 9", "service": "rideshare", "orbit": orbit, "government": "N", "tier": "3",
                "currency": "USD", "block_price": f"{block:.0f}", "block_mass_kg": "50", "per_kg_price": f"{per_kg:.0f}",
                "price_date": run.isoformat(), "price_date_basis": "live capture (scraper)",
                "capture_date": run.isoformat(), "recorded_on": run.isoformat(), "last_confirmed": run.isoformat(),
                "source_type": "primary", "source_url": url100, "archive_url": arch,
                "quote": f"Estimated Price ${prices[50] / 1e6:g} M (50 kg); ${prices[100] / 1e6:g} M (100 kg); ${prices[300] / 1e6:g} M (300 kg)",
                "notes": f"Auto-captured from SpaceX's public rideshare estimator. Local snapshot {snap} (sha256 {sha[:12]}).",
                "added_by": "scraper"})
            log.append(dict(run_date=run, scraper=name, status="changed", detail="new price recorded; review",
                            values=vals, source_url=url100, archive_url=arch, local_snapshot=snap, sha256=sha))
        except Exception as e:  # noqa: BLE001 - any failure must leave the ledger untouched
            log.append(dict(run_date=run, scraper=name, status="failed", detail=str(e)[:300], source_url=url100))


# ---------------------------------------------------------------- Firefly Alpha user's guide
FF_PAGE = "https://fireflyspace.com/alpha/"
FF_PRICE = re.compile(r"at a price of \$\s?([0-9]+(?:\.[0-9]+)?)\s?M", re.I)


def pdf_text(data: bytes, pages: int = 12) -> str:
    import pypdf
    r = pypdf.PdfReader(io.BytesIO(data), strict=False)
    return re.sub(r"\s+", " ", " ".join((p.extract_text() or "") for p in r.pages[:pages]))


def scrape_firefly(rows: list[dict], run: dt.date, log: list[dict]) -> None:
    name = "firefly_alpha_pug"
    try:
        dom = render(FF_PAGE, 15000)
        links = sorted(set(re.findall(r"https?://[^\"']*Alpha-PUG[^\"']*\.pdf", dom)))
        if not links:
            raise RuntimeError("no Alpha Payload User's Guide link found on page")
        url = links[-1]
        text = pdf_text(http_get(url))
        if "Alpha" not in text or len(text) < 2000:
            raise RuntimeError("guide text not extracted")
        snap, sha = save_local(name, text)
        m = FF_PRICE.search(text)
        prev = latest_row(rows, "Firefly Aerospace", "Alpha", "dedicated")
        if m is None:
            # The guide no longer states a price. Record withdrawal if the latest row is still open.
            if prev and not prev.get("valid_to"):
                prev["valid_to"] = run.isoformat()
                prev["notes"] = (prev.get("notes", "") + f" Withdrawn: {url} states no price (seen {run}).").strip()
                status, detail = "changed", "published price withdrawn; valid_to set; review"
            else:
                status, detail = "ok", "guide states no price (withdrawal already recorded)"
            log.append(dict(run_date=run, scraper=name, status=status, detail=detail, values="no price",
                            source_url=url, local_snapshot=snap, sha256=sha))
            return
        price = float(m.group(1)) * 1_000_000
        sentence = text[max(0, m.start() - 120): m.end() + 60]
        if prev and num(prev["launch_price"]) == price and not prev.get("valid_to"):
            prev["last_confirmed"] = run.isoformat()
            log.append(dict(run_date=run, scraper=name, status="ok", detail="unchanged; confirmed",
                            values=f"{price:.0f}", source_url=url, local_snapshot=snap, sha256=sha))
            return
        arch = save_page_now(url) or ""
        rows.append({c: "" for c in OBS_COLS} | {
            "obs_id": f"FFA-ALP-{run:%Y%m%d}", "status": "active", "provider": "Firefly Aerospace", "vehicle": "Alpha",
            "service": "dedicated", "government": "N", "tier": "3", "currency": "USD", "launch_price": f"{price:.0f}",
            "price_date": run.isoformat(), "price_date_basis": "live capture (scraper)", "capture_date": run.isoformat(),
            "recorded_on": run.isoformat(), "last_confirmed": run.isoformat(), "source_type": "primary",
            "source_url": url, "archive_url": arch, "quote": sentence.strip(),
            "notes": f"Auto-captured from Firefly's Alpha Payload User's Guide. Local snapshot {snap}.",
            "added_by": "scraper"})
        log.append(dict(run_date=run, scraper=name, status="changed", detail="new price recorded; review",
                        values=f"{price:.0f}", source_url=url, archive_url=arch, local_snapshot=snap, sha256=sha))
    except Exception as e:  # noqa: BLE001
        log.append(dict(run_date=run, scraper=name, status="failed", detail=str(e)[:300], source_url=FF_PAGE))


SCRAPERS = [scrape_spacex, scrape_firefly]


def run_scrapers(run: dt.date | None = None) -> list[dict]:
    run = run or today()
    path = DATA / "observations.csv"
    rows = read_csv(path)
    log: list[dict] = []
    for s in SCRAPERS:
        s(rows, run, log)
    write_csv(path, rows, OBS_COLS)
    old = read_csv(DATA / "scrape_log.csv")
    write_csv(DATA / "scrape_log.csv", old + log, LOG_COLS)
    return log
