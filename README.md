# Hohmann Launch Index (HLI)

Hohmann is an independent price benchmark for space launch. This repository holds the ledger, the methodology,
the weekly pipeline and the website. Live site:
**https://1xollie.github.io/launch-price-index/**

## Everyday tasks

**Add a price** (one step, no code): open
[New issue → Add a price](https://github.com/1xollie/launch-price-index/issues/new?template=add-price.yml),
fill in the form and submit. A bot checks it against the sourcing rules, saves a Wayback snapshot, adds it to
`data/observations.csv`, recomputes every print and republishes the site. It replies on the issue: ✅ added, or ❌ with
what to fix (edit the issue and it tries again). Only you and collaborators can add prices this way.

**Run the weekly update now:** Actions → *Publish index* → *Run workflow*. It runs by itself every Monday at 07:00 UTC.

**Correct or withdraw a price:** edit the row in `data/observations.csv` on GitHub (pencil icon). Never delete
a row. Set `status` to `excluded` and write the reason in `status_reason`, then add a line to the changelog in
`docs/methodology.md`. Saving triggers a recompute.

**Change a methodology parameter** (window, cap, weights, rounding, segment bands): edit
`config/methodology.yaml`, then log it in the changelog in `docs/methodology.md`.

## Where things are

| Path | What it is |
|---|---|
| `data/observations.csv` | The ledger: every price, with source, archive link, quote and tier. The only input that matters. |
| `data/vehicles.csv` | Vehicle LEO capacities (these decide the segment), each with a source. |
| `data/gaps.md` | Known data gaps, shown on the sources page. |
| `data/scrape_log.csv` | Every scraper run: ok / changed / failed. |
| `config/methodology.yaml` | All methodology parameters. |
| `config/site.yaml` | Website settings: name, URL, public contact address. Nothing here affects a print. |
| `site_src/` | Website templates, stylesheet and fonts. `lpi/site.py` builds `_site/` from them and from the computed prints. |
| `docs/methodology.md` | The written methodology, corrections process, changelog. |
| `outputs/` | Computed prints (`prints.csv`, `composite.csv`), review queue. Rebuilt every run. |
| `archive/` | Local text snapshots of scraped pages, with SHA-256 in the scrape log. |
| `lpi/` | The code. `calc.py` is the methodology; `scrape.py` the scrapers. |
| `tests/` | Tests for normalisation, tier fallback, weight caps, outliers, insufficient data, form parsing. |

## For engineers

```
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q          # tests
.venv/bin/python -m lpi compute        # recompute from the ledger, build _site/ (no network)
.venv/bin/python -m lpi weekly         # refresh FX/CPI/GCAT, scrape, archive, compute (needs Chrome)
```

Static site on GitHub Pages; pipeline on GitHub Actions; storage is CSV in git, so every change to every
price has a dated, attributable history.

Launch log and payload masses: data from GCAT (J. McDowell, planet4589.org/space/gcat), CC-BY.
