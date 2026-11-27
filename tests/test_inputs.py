"""Tests for data entry (issue form) and scraper parsing, plus an integrity check of the real ledger."""
import pytest

from lpi.add_price import build_row, parse_issue
from lpi.common import DATA, read_csv
from lpi.scrape import derive_block, parse_spacex_estimate

FORM = """### Provider

Rocket Lab

### Vehicle

Electron

### Service

dedicated

### Orbit (rideshare only)

_No response_

### Government purchase?

No

### Data tier

3 - published list price

### Currency

USD

### Price per launch (dedicated)

$8.5M

### Date the price was set

2026-11-20

### Source URL

https://example.com/electron-price

### Exact quote from the source

Electron now costs $8.5 million per launch.
"""

VEH = [{"vehicle": "Electron", "provider": "Rocket Lab", "leo_capacity_kg": "300"}]


def test_parse_issue_form():
    f = parse_issue(FORM)
    assert f["provider"] == "Rocket Lab" and f["orbit"] == "" and f["launch_price"] == "$8.5M"


def test_build_row_valid():
    row, newv, errs = build_row(parse_issue(FORM), [], VEH, "tester")
    assert errs == [] and newv is None
    assert row["launch_price"] == "8500000" and row["tier"] == "3" and row["government"] == "N"
    assert row["obs_id"] == "MAN-ROC-20261120-1" and row["status"] == "active"


def test_build_row_rejects_missing_source_and_bad_tier():
    body = FORM.replace("https://example.com/electron-price", "_No response_").replace("3 - published list price", "9")
    _, _, errs = build_row(parse_issue(body), [], VEH, "t")
    assert any("Source URL" in e for e in errs) and any("tier" in e for e in errs)


def test_new_vehicle_needs_capacity_source():
    body = FORM.replace("Electron\n", "Neutron Heavy\n")
    _, _, errs = build_row(parse_issue(body), [], VEH, "t")
    assert any("new vehicle" in e for e in errs)


def test_spacex_estimate_parse_and_block():
    assert parse_spacex_estimate("SSO Estimated Price $0.35 M arrow_forward") == 350_000
    assert derive_block(350_000, 700_000, 2_100_000) == (350_000, 7_000)
    with pytest.raises(ValueError):
        derive_block(350_000, 900_000, 2_100_000)
    with pytest.raises(ValueError):
        parse_spacex_estimate("Estimated Price --")


def test_ledger_integrity():
    """Every active observation has a source, quote, tier, price date, and unique id."""
    rows = read_csv(DATA / "observations.csv")
    ids = [r["obs_id"] for r in rows]
    assert len(ids) == len(set(ids))
    for r in rows:
        assert r["source_url"].startswith("http"), r["obs_id"]
        if r["status"] == "active":
            assert r["tier"] in ("1", "2", "3", "4"), r["obs_id"]
            assert r["price_date"], r["obs_id"]
            assert r["quote"], r["obs_id"]
        else:
            assert r["status_reason"], r["obs_id"]


def test_duplicate_submission_rejected():
    row, _, errs = build_row(parse_issue(FORM), [], VEH, "t")
    assert not errs
    _, _, errs2 = build_row(parse_issue(FORM), [row], VEH, "t")
    assert any("already in the ledger" in e for e in errs2)


def test_public_form_rejects_firm_quotes():
    body = FORM.replace("3 - published list price", "2 - firm quote")
    _, _, errs = build_row(parse_issue(body), [], VEH, "t")
    assert any("private repository" in e for e in errs)


def test_private_entry_needs_private_copy_and_is_prefixed():
    body = FORM.replace("3 - published list price", "2 - firm quote")
    _, _, errs = build_row(parse_issue(body), [], VEH, "t", private=True)
    assert any("private copy" in e for e in errs)
    body += "\n### Archive URL (optional)\n\ndocs/quote-2026-11.pdf\n"
    row, _, errs = build_row(parse_issue(body), [], VEH, "t", private=True)
    assert errs == [] and row["obs_id"].startswith("CONF-") and row["source_type"] == "contributor"


def test_public_repo_holds_no_contributor_data():
    """Guard: contributor (tier 2 or 'contributor'-sourced) rows must never be committed to the public ledger."""
    rows = read_csv(DATA / "observations.csv")
    assert not [r["obs_id"] for r in rows if r["tier"] == "2" or r["source_type"] == "contributor"
                or r["obs_id"].startswith("CONF-")]
    gi = (DATA.parent / ".gitignore").read_text()
    assert "private/" in gi
