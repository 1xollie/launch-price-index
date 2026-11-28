"""Tests for the methodology: normalisation, tier fallback, weight caps, outlier flags, insufficient data."""
import datetime as dt

import pytest

from lpi.calc import cap_weights, compute_print, mad_outliers, round_to, run_series, weighted_median
from lpi.common import load_config, mondays
from lpi.index import compute
from lpi.normalise import CPI, FX, Utilisation, load_observations, per_launch_price, rideshare_price, segment_for

CFG = load_config()
CALC = CFG["calculation"]
D = dt.date


# ------------------------------------------------------------------ fixtures
def obs_row(i, **k):
    base = {"obs_id": i, "status": "active", "provider": "P", "vehicle": "V", "service": "dedicated", "orbit": "",
            "government": "N", "tier": "3", "currency": "USD", "price_date": "2026-01-05", "capture_date": "",
            "valid_to": "", "launch_price": "10000000", "block_price": "", "block_mass_kg": "", "per_kg_price": "",
            "bundle_total": "", "bundle_launches": ""}
    base.update({kk: str(v) for kk, v in k.items()})
    return base


VEH = [{"vehicle": "V", "provider": "P", "leo_capacity_kg": "1000", "gcat_lv_type": "V"},
       {"vehicle": "M", "provider": "P", "leo_capacity_kg": "10000", "gcat_lv_type": "M"},
       {"vehicle": "BIG", "provider": "P", "leo_capacity_kg": "22800", "gcat_lv_type": "BIG"}]
FX_FIXTURE = FX([{"date": "2026-01-02", "usd_per_eur": "1.10"}, {"date": "2026-01-05", "usd_per_eur": "1.20"},
                 {"date": "2026-01-06", "usd_per_eur": "1.25"}])


def load(rows):
    return [o for o in load_observations(CFG, FX_FIXTURE, rows=rows, vehicles=VEH)]


def usd(o, on):
    return o.usd.get("usd_per_launch")


# ------------------------------------------------------------------ normalisation
class TestNormalisation:
    def test_rideshare_block_plus_per_kg(self):
        # SpaceX 2026: $350k for 50 kg + $7k/kg
        assert rideshare_price(350_000, 50, 7_000, 50) == 350_000
        assert rideshare_price(350_000, 50, 7_000, 100) == 700_000
        assert rideshare_price(350_000, 50, 7_000, 300) == 2_100_000

    def test_rideshare_mass_inside_block_pays_block(self):
        # 2019: $1M for up to 200 kg -> 100 kg payload pays $1M = $10,000/kg
        assert rideshare_price(1_000_000, 200, None, 100) == 1_000_000

    def test_rideshare_no_extra_mass_rate_is_not_assumed(self):
        assert rideshare_price(2_250_000, 150, None, 300) is None

    def test_rideshare_pure_per_kg(self):
        assert rideshare_price(None, None, 5_500, 100) == 550_000

    def test_reference_metrics_usd_per_kg(self):
        o, = load([obs_row("a", service="rideshare", orbit="SSO", launch_price="", block_price=350000,
                           block_mass_kg=50, per_kg_price=7000)])
        assert o.series == "RS-SSO"
        assert o.usd["usd_per_kg_100"] == pytest.approx(7000)
        assert o.usd["usd_per_kg_50"] == pytest.approx(7000)
        assert o.usd["usd_per_kg_300"] == pytest.approx(7000)

    def test_ecb_rate_on_price_date(self):
        o, = load([obs_row("e", currency="EUR", launch_price=10_000_000, price_date="2026-01-05")])
        assert o.fx_rate == 1.20 and o.usd["usd_per_launch"] == pytest.approx(12_000_000)

    def test_ecb_weekend_uses_previous_fixing(self):
        o, = load([obs_row("e", currency="EUR", launch_price=10_000_000, price_date="2026-01-04")])  # Sunday
        assert o.fx_rate == 1.10 and o.fx_date == D(2026, 1, 2)

    def test_unsupported_currency_is_not_used(self):
        o, = load([obs_row("j", currency="JPY")])
        assert o.exclusion and o.series is None

    def test_bundle_split_evenly_and_flagged(self):
        assert per_launch_price({"bundle_total": "515000000", "bundle_launches": "8"}) == (64_375_000, True)
        o, = load([obs_row("b", launch_price="", bundle_total=30_000_000, bundle_launches=3)])
        assert o.usd["usd_per_launch"] == 10_000_000 and "bundle_split_evenly" in o.flags

    def test_dedicated_per_kg_at_capacity(self):
        o, = load([obs_row("c")])
        assert o.usd["usd_per_kg_capacity"] == pytest.approx(10_000)

    def test_segments_by_capacity_and_orbit(self):
        assert segment_for(CFG, "dedicated", "", 2000) == "DED-S"       # "up to 2,000 kg"
        assert segment_for(CFG, "dedicated", "", 2001) == "DED-M"
        assert segment_for(CFG, "dedicated", "", 20000) == "DED-M"
        assert segment_for(CFG, "dedicated", "", 22800) is None          # above DED-M
        assert segment_for(CFG, "rideshare", "MID", None) == "RS-MID"
        assert segment_for(CFG, "rideshare", "GTO", None) is None        # no conversion between orbits

    def test_government_is_separate_series(self):
        o, = load([obs_row("g", government="Y", tier=1)])
        assert o.series == "DED-S-GOV"

    def test_typical_utilisation_rolling_median(self):
        rows = [{"lv_type": "V", "date": f"2026-0{m}-01", "orbpay_kg": str(kg), "launch_code": "OS"}
                for m, kg in ((1, 100), (2, 200), (3, 900))]
        rows.append({"lv_type": "V", "date": "2026-03-15", "orbpay_kg": "5000", "launch_code": "OF"})  # failure ignored
        u = Utilisation(rows, window_days=365, min_launches=3)
        assert u.median_mass("V", D(2026, 4, 1)) == (200, 3)
        assert u.median_mass("V", D(2026, 2, 15)) is None                  # fewer than 3 launches

    def test_real_series_uses_cpi(self):
        res = compute(CFG, as_of=D(2021, 2, 1), rows=[obs_row("r", price_date="2020-12-28")], vehicles=VEH,
                      fx=FX_FIXTURE, cpi=CPI([{"month": "2021-01", "cpi": "100"}]), util=Utilisation([]))
        r = res["results"]["DED-S"]["usd_per_launch"]
        jan = [x for x in r if x["date"].month == 1 and x["date"].year == 2021]
        assert jan[0]["real_value"] == 10_000_000
        assert r[-1]["real_value"] is None                                 # Feb CPI not published -> no projection


# ------------------------------------------------------------------ weighting
class TestWeights:
    def test_weighted_median_basic(self):
        assert weighted_median([1, 2, 3], [1, 1, 1]) == 2
        assert weighted_median([1, 2, 3], [1, 1, 5]) == 3

    def test_weighted_median_exact_half_averages(self):
        assert weighted_median([10, 20], [1, 1]) == 15

    def test_cap_redistributes_excess(self):
        w, infeasible = cap_weights({"a": 10, "b": 1, "c": 1, "d": 1, "e": 1}, 0.25)
        assert not infeasible
        assert w["a"] == pytest.approx(0.25)
        assert all(w[k] == pytest.approx(0.1875) for k in "bcde")
        assert sum(w.values()) == pytest.approx(1)

    def test_cap_iterates_when_redistribution_pushes_others_over(self):
        w, _ = cap_weights({"a": 40, "b": 30, "c": 20, "d": 5, "e": 5}, 0.25)
        assert max(w.values()) <= 0.25 + 1e-9 and sum(w.values()) == pytest.approx(1)

    def test_cap_no_change_when_under(self):
        w, _ = cap_weights({k: 1 for k in "abcde"}, 0.25)
        assert all(v == pytest.approx(0.2) for v in w.values())

    def test_cap_infeasible_with_fewer_than_four(self):
        w, infeasible = cap_weights({"a": 9, "b": 1}, 0.25)
        assert infeasible and w == {"a": 0.5, "b": 0.5}

    def test_cap_changes_the_print(self):
        # contributor A has 4 recent tier-1 inputs at 100; B..E one each at 10..13
        rows = [obs_row(f"a{i}", provider="A", tier=1, launch_price=100, price_date="2026-03-02") for i in range(4)]
        rows += [obs_row(p, provider=p, tier=1, launch_price=v, price_date="2026-03-02")
                 for p, v in (("B", 10), ("C", 11), ("D", 12), ("E", 13))]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        # uncapped: A holds 8/12 of weight -> median 100. capped at 25% -> median among B..E side
        assert p["value_raw"] == 12          # uncapped would be mean(13, 100) = 56.5
        assert dict((c["provider"], c["weight"]) for c in p["contributors"])["A"] == pytest.approx(0.25)

    def test_contributor_median_first(self):
        rows = [obs_row("a1", provider="A", tier=1, launch_price=10, price_date="2026-03-02"),
                obs_row("a2", provider="A", tier=1, launch_price=12, price_date="2026-03-02"),
                obs_row("a3", provider="A", tier=1, launch_price=50, price_date="2026-03-02")]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        assert p["contributors"][0]["value"] == 12 and p["value_raw"] == 12

    def test_recent_four_weeks_weigh_double(self):
        rows = [obs_row("old1", provider="A", tier=1, launch_price=10, price_date="2026-01-05"),
                obs_row("old2", provider="A", tier=1, launch_price=10, price_date="2026-01-12"),
                obs_row("new1", provider="A", tier=1, launch_price=30, price_date="2026-03-02")]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        # weights 1,1,2 -> cumulative half (2 of 4) reached exactly at 10 -> mean(10, 30) = 20
        assert p["value_raw"] == 20

    def test_window_is_13_weeks(self):
        rows = [obs_row(f"x{i}", provider=f"P{i}", tier=1, price_date="2025-11-03") for i in range(3)]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)   # 18 weeks later
        assert p is None


# ------------------------------------------------------------------ outliers
class TestOutliers:
    def test_flags_beyond_3_mad(self):
        flags, med, mad = mad_outliers([("a", 10), ("b", 11), ("c", 12), ("d", 13), ("e", 100)], 3)
        assert [f["obs_id"] for f in flags] == ["e"] and med == 12 and mad == 1

    def test_within_3_mad_not_flagged(self):
        flags, _, _ = mad_outliers([("a", 10), ("b", 11), ("c", 12), ("d", 13), ("e", 15)], 3)
        assert flags == []

    def test_outlier_is_flagged_not_removed(self):
        rows = [obs_row(p, provider=p, tier=1, launch_price=v, price_date="2026-03-02")
                for p, v in (("A", 10), ("B", 11), ("C", 12), ("D", 13), ("E", 1000))]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        assert [f["obs_id"] for f in p["outliers"]] == ["E"]
        assert "E" in p["input_ids"] and p["n_inputs"] == 5


# ------------------------------------------------------------------ tier fallback
class TestFallback:
    def test_three_tier12_inputs_used(self):
        rows = [obs_row(p, provider=p, tier=t, launch_price=v, price_date="2026-03-02")
                for p, t, v in (("A", 1, 10), ("B", 2, 20), ("C", 1, 30))]
        rows.append(obs_row("L", provider="L", tier=3, launch_price=99))
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        assert p["tier_pool"] == "1-2" and p["tier_best"] == 1 and p["value_raw"] == 20

    def test_fewer_than_three_tier12_falls_back_to_tier3(self):
        rows = [obs_row("A", provider="A", tier=1, launch_price=10, price_date="2026-03-02"),
                obs_row("B", provider="B", tier=2, launch_price=20, price_date="2026-03-02"),
                obs_row("L", provider="L", tier=3, launch_price=99)]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        assert p["tier_pool"] == "3" and p["input_ids"] == ["L"]

    def test_tier3_latest_per_provider(self):
        rows = [obs_row("old", provider="A", launch_price=15, price_date="2022-04-01"),
                obs_row("new", provider="A", launch_price=19, price_date="2025-02-01"),
                obs_row("other", provider="B", launch_price=7.5, price_date="2024-06-23")]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        assert sorted(p["input_ids"]) == ["new", "other"] and p["value_raw"] == pytest.approx(13.25)

    def test_withdrawn_price_stops_contributing(self):
        rows = [obs_row("old", provider="A", launch_price=15, price_date="2022-04-01"),
                obs_row("new", provider="A", launch_price=19, price_date="2025-02-01", valid_to="2026-09-01")]
        assert compute_print(load(rows), D(2026, 8, 31), usd, CALC)["input_ids"] == ["new"]
        assert compute_print(load(rows), D(2026, 9, 7), usd, CALC) is None   # does not revert to the older price

    def test_falls_to_tier4_when_no_tier3(self):
        rows = [obs_row("x", provider="X", tier=4, launch_price=5)]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        assert p["tier_pool"] == "4"

    def test_future_prices_ignored(self):
        rows = [obs_row("f", price_date="2026-06-01")]
        assert compute_print(load(rows), D(2026, 3, 9), usd, CALC) is None


# ------------------------------------------------------------------ insufficient data
class TestInsufficientData:
    def test_carry_forward_and_flag(self):
        # input goes stale-excluded (not withdrawn): last value carried, flagged insufficient_data
        rows = [obs_row("A", provider="A", launch_price=10_000_000, price_date="2024-01-01")]
        recs = run_series(load(rows), mondays(D(2023, 12, 25), D(2026, 1, 12)), usd, CALC, 500_000)
        by = {r["date"]: r for r in recs}
        assert by[D(2023, 12, 25)]["status"] == "insufficient_data" and by[D(2023, 12, 25)]["value"] is None
        assert by[D(2024, 1, 1)]["status"] == "ok" and by[D(2024, 1, 1)]["value"] == 10_000_000
        cf = by[D(2026, 1, 12)]
        assert cf["status"] == "insufficient_data" and cf["value"] == 10_000_000
        assert cf["carried_from"] == D(2025, 12, 29) and cf["n_inputs"] == 0

    def test_withdrawn_price_is_not_carried_forward(self):
        rows = [obs_row("A", provider="A", launch_price=10_000_000, price_date="2026-01-05", valid_to="2026-02-02")]
        recs = run_series(load(rows), mondays(D(2026, 1, 5), D(2026, 2, 16)), usd, CALC, 500_000)
        by = {r["date"]: r for r in recs}
        assert by[D(2026, 1, 26)]["value"] == 10_000_000
        w = by[D(2026, 2, 16)]
        assert w["value"] is None and w["carried_from"] is None and "withdrawn_not_carried" in w["flags"]

    def test_single_tier1_with_no_lower_tier_prints_low_n(self):
        # v0.2: no tier 3/4 exists -> print from the 1-2 available tier 1-2 inputs, flagged low_n
        rows = [obs_row("g", tier=1, government="Y", price_date="2026-03-02")]
        recs = run_series(load(rows), [D(2026, 3, 9)], usd, CALC, 500_000)
        assert recs[0]["status"] == "ok" and recs[0]["value"] == 10_000_000
        assert "low_n" in recs[0]["flags"] and recs[0]["tier_pool"] == "1-2"

    def test_low_n_not_used_when_tier3_exists(self):
        rows = [obs_row("g", tier=1, provider="A", launch_price=50, price_date="2026-03-02"),
                obs_row("l", tier=3, provider="B", launch_price=10)]
        p = compute_print(load(rows), D(2026, 3, 9), usd, CALC)
        assert p["tier_pool"] == "3" and "low_n" not in p["flags"]

    def test_low_n_switch_off_restores_v01(self):
        rows = [obs_row("g", tier=1, price_date="2026-03-02")]
        assert compute_print(load(rows), D(2026, 3, 9), usd, {**CALC, "low_n_fallback": False}) is None


# ------------------------------------------------------------------ rounding
def test_rounding_steps():
    assert round_to(13_250_000, 500_000) == 13_500_000
    assert round_to(13_240_000, 500_000) == 13_000_000
    assert round_to(6_449.9, 100) == 6_400
    assert round_to(6_450, 100) == 6_500
    assert round_to(None, 100) is None


# ------------------------------------------------------------------ v0.2: staleness
class TestStaleness:
    def test_stale_after_12_months_unseen(self):
        rows = [obs_row("a", price_date="2024-01-01")]
        p = compute_print(load(rows), D(2025, 3, 3), usd, CALC)
        assert p["input_ids"] == ["a"] and "stale" in p["flags"] and p["stale_ids"] == ["a"]

    def test_excluded_after_24_months_unseen(self):
        rows = [obs_row("a", price_date="2024-01-01")]
        assert compute_print(load(rows), D(2026, 1, 5), usd, CALC) is None

    def test_age_measured_from_last_confirmation(self):
        rows = [obs_row("a", price_date="2024-01-01", seen_dates="2025-06-01", last_confirmed="")]
        p = compute_print(load(rows), D(2026, 1, 5), usd, CALC)
        assert p["input_ids"] == ["a"] and "stale" not in p["flags"]

    def test_confirmation_after_print_date_does_not_count(self):
        # point-in-time: a confirmation in 2026 can't refresh a 2025 print
        rows = [obs_row("a", price_date="2022-01-03", last_confirmed="2026-11-27")]
        assert compute_print(load(rows), D(2025, 1, 6), usd, CALC) is None

    def test_carry_forward_after_exclusion(self):
        rows = [obs_row("a", price_date="2023-01-02")]
        recs = run_series(load(rows), [D(2023, 1, 2), D(2025, 1, 6)], usd, CALC, 500_000)
        assert recs[1]["status"] == "insufficient_data" and recs[1]["value"] == 10_000_000


# ------------------------------------------------------------------ v0.2: capacity basis
def test_reusable_capacity_used_for_bands():
    veh = VEH + [{"vehicle": "F9", "provider": "S", "leo_capacity_kg": "22800", "reusable_leo_capacity_kg": "17500"}]
    o, = [x for x in load_observations(CFG, FX_FIXTURE, rows=[obs_row("f", vehicle="F9", launch_price=70_000_000)],
                                       vehicles=veh)]
    assert o.series == "DED-M" and o.usd["usd_per_kg_capacity"] == pytest.approx(4000)
    o2, = load([obs_row("b", vehicle="BIG")])                               # no reusable figure -> published
    assert o2.series is None


# ------------------------------------------------------------------ v0.2: contributor flag
def test_lt4_contributors_always_flagged():
    p = compute_print(load([obs_row("a")]), D(2026, 3, 9), usd, CALC)
    assert "lt4_contributors" in p["flags"]


# ------------------------------------------------------------------ v0.2: composite rebasing
def test_composite_rebased_to_first_full_week():
    rows = [obs_row("ss", service="rideshare", orbit="SSO", launch_price="", per_kg_price=5000, price_date="2026-01-05"),
            obs_row("mi", service="rideshare", orbit="MID", launch_price="", per_kg_price=6000, price_date="2026-01-19"),
            obs_row("ds", launch_price=10_000_000, price_date="2026-01-05"),
            obs_row("dm", vehicle="M", launch_price=50_000_000, price_date="2026-01-05"),
            obs_row("dm2", vehicle="M", launch_price=60_000_000, price_date="2026-02-02")]
    cfg = {**CFG, "composite": {**CFG["composite"], "base_week": "auto"}}
    res = compute(cfg, as_of=D(2026, 2, 9), rows=rows, vehicles=VEH, fx=FX_FIXTURE, cpi=CPI([]), util=Utilisation([]))
    assert res["base_date"] == D(2026, 1, 19)
    comp = {c["date"]: c for c in res["composite"]}
    assert comp[D(2026, 1, 12)]["value"] is None and comp[D(2026, 1, 12)]["status"] == "before_base"
    assert comp[D(2026, 1, 19)]["value"] == 100.0
    # DED-M +20% with weight 0.25 -> 105.0
    assert comp[D(2026, 2, 2)]["value"] == 105.0


# ------------------------------------------------------------------ v0.2: confidentiality
class TestConfidentiality:
    def _res(self, n_private):
        pub = [obs_row("pub", tier=3, provider="L", launch_price=5_000_000)]
        priv = [obs_row(f"CONF-{i}", tier=2, provider=f"C{i}", launch_price=10_000_000 + i, price_date="2026-03-02")
                for i in range(n_private)]
        from lpi.normalise import load_observations as lo
        obs = lo(CFG, FX_FIXTURE, rows=pub, vehicles=VEH, private=priv)
        return obs

    def test_private_rows_marked(self):
        obs = self._res(3)
        assert [o.confidential for o in obs] == [False, True, True, True]

    def test_suppressed_with_too_few_private_contributors(self, monkeypatch):
        import lpi.index as ix
        priv = [obs_row(f"CONF-{i}", tier=2, provider=f"C{i}", launch_price=20_000_000, price_date="2026-03-02")
                for i in range(2)]
        monkeypatch.setattr(ix, "load_observations",
                            lambda cfg, fx, rows=None, vehicles=None: load_observations(cfg, fx, rows=rows, vehicles=vehicles, private=priv))
        res = ix.compute(CFG, as_of=D(2026, 6, 15), rows=[], vehicles=VEH, fx=FX_FIXTURE, cpi=CPI([]), util=Utilisation([]))
        recs = {r["date"]: r for r in res["results"]["DED-S"]["usd_per_launch"]}
        r = recs[D(2026, 3, 9)]
        assert r["status"] == "suppressed_confidential" and r["value"] is None
        # weeks after the window would carry the withheld value: they are withheld too
        late = recs[D(2026, 6, 15)]
        assert late["carried_from"] == D(2026, 5, 25) and late["status"] == "suppressed_confidential"
        assert late["value"] is None

    def test_published_with_three_private_contributors_and_ids_masked(self, monkeypatch, tmp_path):
        import lpi.index as ix
        priv = [obs_row(f"CONF-{i}", tier=2, provider=f"C{i}", launch_price=v, price_date="2026-03-02")
                for i, v in enumerate((10_000_000, 11_000_000, 12_000_000))]
        monkeypatch.setattr(ix, "load_observations",
                            lambda cfg, fx, rows=None, vehicles=None: load_observations(cfg, fx, rows=rows, vehicles=vehicles, private=priv))
        monkeypatch.setattr(ix, "OUT", tmp_path)
        res = ix.compute(CFG, as_of=D(2026, 3, 9), rows=[], vehicles=VEH, fx=FX_FIXTURE, cpi=CPI([]), util=Utilisation([]))
        r = res["results"]["DED-S"]["usd_per_launch"][-1]
        assert r["status"] == "ok" and r["value"] == 11_000_000 and r["tier_pool"] == "1-2"
        ix.write_outputs(CFG, res)
        text = "".join(f.read_text() for f in tmp_path.iterdir())
        assert "CONF-" not in text and "confidential" in text


# ------------------------------------------------------------------ v0.3: composite reweighting
def test_composite_drops_segment_carried_over_13_weeks():
    rows = [obs_row("ss", service="rideshare", orbit="SSO", launch_price="", per_kg_price=5000, price_date="2026-01-05"),
            obs_row("ss2", service="rideshare", orbit="SSO", launch_price="", per_kg_price=6000, price_date="2026-02-02"),
            obs_row("mi", service="rideshare", orbit="MID", launch_price="", per_kg_price=6000, price_date="2026-01-05"),
            obs_row("dm", vehicle="M", launch_price=50_000_000, price_date="2026-01-05"),
            # DED-S: one price, withdrawn after 2 weeks -> no value -> drops out at once
            obs_row("ds", launch_price=10_000_000, price_date="2026-01-05", valid_to="2026-01-19")]
    cfg = {**CFG, "composite": {**CFG["composite"], "base_week": "auto"}}
    res = compute(cfg, as_of=D(2026, 2, 9), rows=rows, vehicles=VEH, fx=FX_FIXTURE, cpi=CPI([]), util=Utilisation([]))
    comp = {c["date"]: c for c in res["composite"]}
    assert comp[D(2026, 1, 5)]["value"] == 100.0 and comp[D(2026, 1, 5)]["flags"] == ""
    c = comp[D(2026, 2, 2)]
    assert "reweighted" in c["flags"] and c["live_segments"] == "RS-SSO RS-MID DED-M"
    # RS-SSO 120, RS-MID 100, DED-M 100 reweighted equally -> 106.7
    assert c["value"] == 106.7


def test_composite_keeps_carried_segment_up_to_13_weeks_then_drops():
    rows = [obs_row("ss", service="rideshare", orbit="SSO", launch_price="", per_kg_price=5000, price_date="2024-01-01"),
            obs_row("ss2", service="rideshare", orbit="SSO", launch_price="", per_kg_price=5000, price_date="2026-01-05"),
            obs_row("mi", service="rideshare", orbit="MID", launch_price="", per_kg_price=6000, price_date="2024-01-01",
                    seen_dates="2025-01-01"),
            obs_row("ds", launch_price=10_000_000, price_date="2024-01-01", seen_dates="2026-01-05"),
            obs_row("dm", vehicle="M", launch_price=50_000_000, price_date="2024-01-01", seen_dates="2026-01-05")]
    cfg = {**CFG, "composite": {**CFG["composite"], "base_week": "auto"}}
    res = compute(cfg, as_of=D(2027, 6, 7), rows=rows, vehicles=VEH, fx=FX_FIXTURE, cpi=CPI([]), util=Utilisation([]))
    comp = {c["date"]: c for c in res["composite"]}
    # RS-MID last seen 2025-01-01 -> excluded after 2027-01-01 -> carried from 2026-12-28
    assert "RS-MID" in comp[D(2027, 3, 29)]["live_segments"]          # 13 weeks carried: still live
    assert "RS-MID" not in comp[D(2027, 4, 5)]["live_segments"]       # 14 weeks: dropped
    assert "reweighted" in comp[D(2027, 4, 5)]["flags"]


# ------------------------------------------------------------------ v0.4: chain-linking
from lpi.calc import chain_link


class TestChainLink:
    def test_unit_link_matched_price_change(self):
        link, m, e, x = chain_link({"A": (10, 1)}, {"A": (12, 1)}, 0.25)
        assert link == pytest.approx(1.2) and m == {"A"} and not e and not x

    def test_unit_entry_does_not_move(self):
        link, m, e, x = chain_link({"A": (10, 1)}, {"A": (10, 1), "B": (30, 1)}, 0.25)
        assert link == 1.0 and e == {"B"}

    def test_unit_swap_is_no_move(self):
        link, m, e, x = chain_link({"A": (10, 1)}, {"B": (5, 1)}, 0.25)
        assert link == 1.0 and e == {"B"} and x == {"A"} and not m


def _seg_rows(extra):
    """Four segments printing from 2026-01-05 (base), plus DED-S rows supplied by the test."""
    base = [obs_row("ss", provider="S", service="rideshare", orbit="SSO", launch_price="", per_kg_price=5000, price_date="2026-01-05"),
            obs_row("mi", provider="S", service="rideshare", orbit="MID", launch_price="", per_kg_price=6000, price_date="2026-01-05"),
            obs_row("dm", provider="S", vehicle="M", launch_price=50_000_000, price_date="2026-01-05")]
    return base + extra


def _run(rows, as_of):
    cfg = {**CFG, "composite": {**CFG["composite"], "base_week": "auto"}}
    res = compute(cfg, as_of=as_of, rows=rows, vehicles=VEH, fx=FX_FIXTURE, cpi=CPI([]), util=Utilisation([]))
    seg = {r["date"]: r for r in res["results"]["DED-S"]["usd_per_launch"]}
    comp = {c["date"]: c for c in res["composite"]}
    return res, seg, comp


class TestChainedIndex:
    def test_entry_keeps_level_but_moves_usd_print(self):
        rows = _seg_rows([obs_row("a", provider="Firefly", vehicle="V", launch_price=15_000_000, price_date="2026-01-05"),
                          obs_row("e", provider="RocketLab", vehicle="V", launch_price=7_500_000, price_date="2026-01-19")])
        res, seg, comp = _run(rows, D(2026, 1, 26))
        assert seg[D(2026, 1, 12)]["index_level"] == 100.0
        assert seg[D(2026, 1, 19)]["value"] == 11_500_000           # USD print = market median (11.25 -> 11.5)
        assert seg[D(2026, 1, 19)]["index_level"] == 100.0          # entry: no move
        assert comp[D(2026, 1, 19)]["value"] == 100.0
        ev = [c for c in res["changes"] if c["series"] == "DED-S"]
        assert ev[0]["entered"] == "RocketLab (V)" and ev[0]["exited"] == ""

    def test_exit_keeps_level(self):
        rows = _seg_rows([obs_row("a", provider="Firefly", vehicle="V", launch_price=15_000_000, price_date="2026-01-05",
                                  valid_to="2026-01-26"),
                          obs_row("e", provider="RocketLab", vehicle="V", launch_price=7_500_000, price_date="2026-01-05")])
        res, seg, comp = _run(rows, D(2026, 2, 2))
        assert seg[D(2026, 1, 26)]["value"] == 7_500_000            # Firefly gone from the USD print
        assert seg[D(2026, 1, 26)]["index_level"] == 100.0          # exit: no move
        ev = [c for c in res["changes"] if c["series"] == "DED-S"][0]
        assert ev["exited"] == "Firefly (V)" and ev["date"] == D(2026, 1, 26)

    def test_provider_swap_no_move_then_matched_change_moves(self):
        rows = _seg_rows([obs_row("a", provider="Firefly", vehicle="V", launch_price=15_000_000, price_date="2026-01-05",
                                  valid_to="2026-01-19"),
                          obs_row("e", provider="RocketLab", vehicle="V", launch_price=8_000_000, price_date="2026-01-19"),
                          obs_row("e2", provider="RocketLab", vehicle="V", launch_price=10_000_000, price_date="2026-02-02")])
        res, seg, comp = _run(rows, D(2026, 2, 9))
        assert seg[D(2026, 1, 19)]["value"] == 8_000_000 and seg[D(2026, 1, 19)]["index_level"] == 100.0
        assert comp[D(2026, 1, 19)]["value"] == 100.0               # swap: composite no jump either
        assert seg[D(2026, 2, 2)]["index_level"] == 125.0           # same provider 8 -> 10: +25%
        assert comp[D(2026, 2, 2)]["value"] == pytest.approx(106.2)  # 0.25 x 25% = 6.25% -> 106.2

    def test_carried_weeks_hold_level(self):
        rows = _seg_rows([obs_row("a", provider="Firefly", vehicle="V", launch_price=15_000_000, price_date="2024-01-01",
                                  seen_dates="2026-01-05")])
        res, seg, comp = _run(rows, D(2026, 1, 12))
        assert seg[D(2026, 1, 12)]["index_level"] == 100.0

    def test_composite_segment_drop_and_rejoin_are_no_move(self):
        # DED-S: price withdrawn 2026-01-19 (drops out), new provider at a different price 2026-02-02 (rejoins)
        rows = _seg_rows([obs_row("a", provider="Firefly", vehicle="V", launch_price=15_000_000, price_date="2026-01-05",
                                  valid_to="2026-01-19"),
                          obs_row("e", provider="RocketLab", vehicle="V", launch_price=5_000_000, price_date="2026-02-02")])
        res, seg, comp = _run(rows, D(2026, 2, 9))
        assert "reweighted" in comp[D(2026, 1, 19)]["flags"] and comp[D(2026, 1, 19)]["value"] == 100.0
        assert comp[D(2026, 2, 2)]["value"] == 100.0 and comp[D(2026, 2, 2)]["flags"] == ""
        ev = [c for c in res["changes"] if c["series"] == "HLI-COMP"]
        assert [(e["exited"], e["entered"]) for e in ev] == [("DED-S", ""), ("", "DED-S")]


def test_reentry_after_expiry_is_no_move():
    """v0.4.1: a provider whose price expired (segment carried) and returns at a new price re-enters: no move."""
    rows = _seg_rows([obs_row("a", provider="RocketLab", vehicle="V", launch_price=10_000_000, price_date="2024-01-01",
                              seen_dates="2026-01-05"),
                      obs_row("b", provider="RocketLab", vehicle="V", launch_price=13_000_000, price_date="2028-03-06")])
    res, seg, comp = _run(rows, D(2028, 3, 13))
    gone = seg[D(2028, 1, 10)]                                       # last seen 2026-01-05 + 24 months -> carried
    assert gone["status"] == "insufficient_data" and gone["index_level"] == 100.0
    back = seg[D(2028, 3, 6)]
    assert back["status"] == "ok" and back["value"] == 13_000_000
    assert back["index_level"] == 100.0                              # not +30%
    ev = [(c["date"], c["exited"], c["entered"]) for c in res["changes"] if c["series"] == "DED-S"]
    assert ev == [(D(2028, 1, 10), "RocketLab (V)", ""), (D(2028, 3, 6), "", "RocketLab (V)")]
