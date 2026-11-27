"""Command line.

  python -m lpi weekly        refresh reference data + scrape list prices + archive + compute + build site
  python -m lpi compute       recompute every print and rebuild the site (no network)
  python -m lpi refresh       refresh ECB FX, US CPI, GCAT
  python -m lpi scrape        run list-price scrapers only
  python -m lpi archive       request Wayback snapshots for observations that lack one
  python -m lpi add FILE      add an observation from issue-form text in FILE
"""
from __future__ import annotations

import sys

from .common import DATA, OBS_COLS, load_config, read_csv, write_csv


def cmd_refresh() -> list[str]:
    from . import fetch
    msgs = []
    for f in (fetch.refresh_fx, fetch.refresh_cpi, fetch.refresh_gcat):
        try:
            msgs.append(f"{f.__name__}: {f()}")
        except Exception as e:  # noqa: BLE001 - keep previous file, report
            msgs.append(f"{f.__name__}: FAILED ({e}); previous data kept")
    return msgs


def cmd_archive(limit: int = 15) -> list[str]:
    from .archive import save_page_now
    rows = read_csv(DATA / "observations.csv")
    msgs, n = [], 0
    for r in rows:
        if r.get("archive_url") or not r.get("source_url") or n >= limit:
            continue
        n += 1
        url = save_page_now(r["source_url"])
        if url:
            r["archive_url"] = url
            msgs.append(f"archived {r['obs_id']}: {url}")
        else:
            msgs.append(f"archive FAILED {r['obs_id']} (will retry next run)")
    write_csv(DATA / "observations.csv", rows, OBS_COLS)
    return msgs


def cmd_compute() -> dict:
    from .index import compute, write_outputs
    from .site import build
    cfg = load_config()
    res = compute(cfg)
    write_outputs(cfg, res)
    build(cfg, res)
    return res


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "compute"
    if cmd == "refresh":
        print("\n".join(cmd_refresh()))
    elif cmd == "scrape":
        from .scrape import run_scrapers
        for r in run_scrapers():
            print(r)
    elif cmd == "archive":
        print("\n".join(cmd_archive()))
    elif cmd == "compute":
        res = cmd_compute()
        print(f"computed {len(res['prints'])} prints to {res['dates'][-1]}; site built in _site/")
    elif cmd == "weekly":
        from .scrape import run_scrapers
        print("\n".join(cmd_refresh()))
        for r in run_scrapers():
            print("scrape:", r.get("scraper"), r.get("status"), r.get("detail"))
        print("\n".join(cmd_archive()))
        res = cmd_compute()
        print(f"computed {len(res['prints'])} prints to {res['dates'][-1]}")
    elif cmd == "add":
        from .add_price import add_from_text
        body = open(argv[1], encoding="utf-8").read()
        who = argv[2] if len(argv) > 2 else "form"
        row, errs = add_from_text(body, added_by=who)
        if errs:
            print("REJECTED:\n- " + "\n- ".join(errs))
            return 2
        print(f"ADDED {row['obs_id']} ({row['provider']} {row['vehicle']}, tier {row['tier']}, {row['price_date']})"
              f"\narchive: {row['archive_url'] or 'pending'}")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
