# Launch Price Index — Methodology v0.1

*Status: v0.1, published 27 November 2026. Administrator: Launch Price Index, London. Parameters live in
[`config/methodology.yaml`](https://github.com/1xollie/launch-price-index/blob/main/config/methodology.yaml);
the code that implements each rule is linked in [Implementation](#implementation).*

[TOC]

## 1. Purpose and scope

The Launch Price Index (LPI) is an independent weekly benchmark of the price of space launch services.
It measures **the launch service alone, to the vehicle's standard insertion orbit, in US dollars**.

Excluded from every price: deployers and dispensers, broker margin, last-mile or orbital transfer,
insurance, rebooking fees, extra mass beyond the stated reference, and taxes.

## 2. Segments

| Code | Segment | Definition |
|---|---|---|
| RS-SSO | Rideshare to sun-synchronous orbit | Rideshare to SSO, ~500–600 km |
| RS-MID | Rideshare to mid-inclination LEO | Rideshare to ~45° LEO |
| DED-S | Dedicated small launch | Vehicles with LEO capacity up to 2,000 kg |
| DED-M | Dedicated medium launch | Vehicles with LEO capacity above 2,000 kg and up to 20,000 kg |
| LPI-COMP | Composite | Fixed-weight composite of the four segments, 100 = January 2021 |

Dedicated vehicles are assigned to a segment by their **published LEO capacity**, recorded with its
source in `data/vehicles.csv`. Rideshare observations are assigned by the orbit the provider sells.

There is **no conversion between orbits**: a price for one orbit is never used for another.

**Government purchases** form a separate series per segment (e.g. `DED-M-GOV`), computed with the same
rules, and never enter the commercial segments or the composite.

## 3. Data tiers

| Tier | Meaning |
|---|---|
| 1 | Executed contract |
| 2 | Firm quote |
| 3 | Published list price |
| 4 | Documented expert assessment with written reasoning |

Each print uses the highest tier available (see §6, step 4) and publishes the tier it used and how
many inputs and contributors produced it. **A list price is never presented as a transaction price.**

### 3.1 Admissibility (how the tier definitions are applied)

These clarify the definitions above; they don't add new rules.

- **Tier 3** requires a price published by the provider, or a price explicitly attributed to the provider
  (for example, quoted from its CEO), stated as its current price. Future-tense targets for vehicles not
  yet sold ("we will be able to offer…") are not list prices.
- **Tier 4** requires written reasoning. A journalist's unattributed figure ("typically priced at around…")
  meets neither tier 3 nor tier 4 and is excluded.
- A **range** is not a price. Taking its midpoint would be an estimate, so ranges are excluded.
- A source contradicted by a primary source for the same date is excluded, and both are recorded.
- A published price that the provider later **removes** is closed (`valid_to`): from that date the
  provider's latest captured value is "no published price", and it stops contributing.
- Excluded observations stay in the ledger with the reason, and are shown on the sources page.

## 4. Sourcing rules

1. Every observation stores its source URL, its capture date and an archived snapshot (Wayback Machine).
   Weekly scraper captures also store a local text snapshot and its SHA-256 hash in the repository.
2. No price is ever invented, interpolated or estimated. If it can't be sourced, it is left out and listed as a gap.
3. Every published value records its data tier and its number of inputs.

Each observation records the **price date** (the date the price was set) and how that date is known
(`price_date_basis`), plus the intended launch date where known. When a contract date is not disclosed, the price date is the
earliest public disclosure. For a price seen only in archived copies of a page, the price date is the first
archived capture showing it, and the note records the previous capture that did not.

## 5. Normalisation

- **Currency.** Converted to USD at the ECB euro reference rate on the price date. On a day with no
  ECB fixing (weekend or TARGET holiday), the most recent earlier fixing is used, up to 7 days back.
  The rate and its date are stored with the observation.
- **Rideshare.** The price for a 100 kg reference payload, plus 50 kg and 300 kg, derived from the
  provider's block-plus-per-kg pricing and expressed as USD/kg:
  - mass within the block: price = block price;
  - mass above the block: price = block price + (mass − block mass) × per-kg rate;
  - pure per-kg tariff: price = mass × rate;
  - if the extra-mass rate is not published, the price above the block is **not available** (never assumed).
- **Dedicated.** USD per launch, plus USD/kg at full published LEO capacity and USD/kg at **typical utilisation**,
  which is the rolling median payload mass actually flown on that vehicle. That median is taken over successful orbital launches
  in the 365 days before the print date, from GCAT's `OrbPay` field, and needs at least 3 launches.
- **Bundles.** Multi-launch bundles are split evenly per launch unless the source says otherwise, and flagged.
- **Real series.** Each nominal value is also published in January-2021 US dollars using US CPI-U
  (all items, not seasonally adjusted). Until the CPI for a print's month is published, the real value is
  shown as "awaiting CPI" rather than projected.

## 6. Calculation (per segment, weekly)

Prints are dated each Monday and use only observations whose price date is on or before that Monday.

1. **Inputs.** Tier 1–2 inputs come from a 13-week window ending on the print date; inputs in the latest 4 weeks
   carry double weight. Tier 3 inputs are the latest captured value per provider. Tier 4 is treated like tier 3.
2. **Aggregation.** Each contributor's (weighted) median is taken first. Then the weighted median across contributors is taken,
   with each contributor weighted by the sum of its input weights and **capped at 25%** of the total. Excess weight
   is redistributed pro rata to uncapped contributors.
   *With fewer than four contributors no allocation can respect a 25% cap; the closest feasible
   allocation, equal weights, is used and the case is flagged when it changes the result.*
   If the cumulative weight reaches exactly half at a value, the weighted median is the mean of that value and the next.
3. **Outliers.** Inputs further than 3 × MAD from the median of the print's inputs are flagged for review.
   They are **never removed automatically**.
4. **Fallback.** If there are fewer than 3 tier 1–2 inputs, the print falls back to tier 3, then tier 4.
   If no tier has an input, the last value is carried forward and marked `insufficient_data`.
5. **Rounding.** Rideshare values are rounded to the nearest 100 USD/kg. Dedicated values are rounded to the nearest USD 0.5M per launch,
   and dedicated USD/kg measures to the nearest 100 USD/kg.

Every measure (50/100/300 kg, per launch, per kg) is computed with the same steps.

## 7. Composite {#composite}

LPI-COMP is the fixed-weight average of the four segment indices. Each segment index is its headline
print divided by the mean of its January 2021 weekly prints, × 100. Weights for v0 are **equal (25% each)
and provisional**.

A segment with no sourced January 2021 value has no base and can't be rebased. Until one is sourced, the
composite is the weight-renormalised average of the segments that have a base, and is labelled **partial** with
the segments it includes. Carried-forward segment values are included and labelled as such.

## 8. Backfill

Weekly prints run from the first Monday of 2019. Prints dated before the first live run (30 November 2026)
are labelled **reconstructed**, with the tier used. They are rebuilt from archived copies of provider pages and
price lists, using the same rules as live prints.

## 9. Weekly process

Every Monday at 07:00 UTC (and on demand), an automated run:

1. refreshes ECB rates, US CPI and the GCAT launch log;
2. reads the providers' public price pages (currently SpaceX's rideshare estimator and Firefly's Alpha user's guide):
   - an unchanged price is confirmed;
   - a changed price is added as a new dated tier 3 observation and queued for review;
   - a removed price is closed;
3. requests Wayback snapshots for any observation without one;
4. recomputes every print from the full ledger and republishes the site.

If a scraper fails, it is flagged on the site and the previous value stands. Nothing is guessed.

## 10. Corrections

- Anyone can report an error via the site's GitHub repository (issue) or by email to the administrator.
- The administrator checks the source and archived copy. A confirmed correction is made in the ledger,
  never by overriding a print.
- Because every print is recomputed from the ledger, a correction restates all affected prints. Material
  restatements are listed in the changelog with the date, the observations affected, and the before/after values
  of the latest print.
- Observations are never deleted. A wrong row is set to `excluded` with the reason, so the history stays auditable.

## 11. Conflicts of interest

Any future marketplace or brokering activity by the administrator will be kept separate from the index and
disclosed publicly. The administrator never trades on its own account.

## 12. Limitations (v0.1)

- Most segments currently rest on a single provider's list price; see the gaps on the sources page.
- List prices may differ from what customers actually pay.
- Weights are provisional.

## Implementation {#implementation}

| Rule | Code |
|---|---|
| Normalisation, segments, FX | `lpi/normalise.py` |
| Weekly calculation, cap, outliers, fallback, rounding | `lpi/calc.py` |
| Series, real values, composite | `lpi/index.py` |
| Scrapers | `lpi/scrape.py` |
| Tests | `tests/` |

## Changelog

| Version | Date | Change |
|---|---|---|
| 0.1 | 2026-11-27 | First publication. Segments, tiers, normalisation, calculation, composite and backfill as specified at launch; admissibility clarifications (§3.1); corrections process; conflicts policy. |
