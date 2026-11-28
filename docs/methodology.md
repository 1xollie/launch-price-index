# Hohmann Launch Index — Methodology v0.4.1

*Status: v0.4.1, published 28 November 2026 (supersedes v0.1–v0.4). Administrator: Hohmann, London. Parameters live in
[`config/methodology.yaml`](https://github.com/1xollie/launch-price-index/blob/main/config/methodology.yaml);
the code that implements each rule is linked in [Implementation](#implementation).*

[TOC]

## 1. Purpose and scope

The Hohmann Launch Index (HLI) is an independent weekly benchmark of the price of space launch services.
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
| HLI-COMP | Composite | Fixed-weight composite of the four segments, 100 = week of 14 August 2023 (§7) |

Dedicated vehicles are assigned to a segment by their **reusable LEO capacity where one exists**, otherwise by
their published LEO capacity. Both figures are recorded with their source in `data/vehicles.csv`. The same
capacity is used for "USD/kg at full LEO capacity". The band limits are unchanged. Rideshare observations are
assigned by the orbit the provider sells.

*Falcon 9:* SpaceX publishes only an expendable figure (22,800 kg). Its reusable capacity, 17,500 kg, comes from a
**third-party source**: Payload Research (8 January 2025), "max capacity of 17.5 tons to LEO in a reusable
configuration". Cross-check: GCAT shows Falcon 9 regularly flying 17.8–18.9 t to LEO with booster recovery, so the
DED-M assignment does not depend on the exact figure. A provider-published figure would replace it.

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

These clarify the definitions above. They were approved by the administrator in v0.2.

- **Tier 3** requires a price published by the provider, or a price explicitly attributed to the provider
  (for example, quoted from its CEO), stated as its current price. Future-tense targets for vehicles not
  yet sold ("we will be able to offer…") are not list prices.
- **Tier 4** requires written reasoning. A journalist's unattributed figure ("typically priced at around…")
  meets neither tier 3 nor tier 4 and is excluded.
- A **range** is not a price. Taking its midpoint would be an estimate, so ranges are excluded.
- A source contradicted by a primary source for the same date is excluded, and both are recorded.
- A published price that the provider later **removes** is closed (`valid_to`): from that date the
  provider's latest captured value is "no published price", and it stops contributing.
- Third-party aggregator pages (e.g. launch databases) are treated like press: admissible only where they attribute
  the figure to the provider.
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

Each observation also records every date the price was **seen as current**: the price date, later archived captures
of the provider's page or price list that still show it (`seen_dates`), and weekly scraper confirmations
(`last_confirmed`). Re-archiving an old article does not count as seeing the price again. Ages (§6) are measured from
the latest of these dates on or before the print date, so a 2026 confirmation cannot refresh a 2025 print.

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
   A tier 3/4 price not seen as current for more than **12 months** is flagged `stale` but still counts. After
   **24 months** unseen, it no longer counts.
2. **Aggregation.** Each contributor's (weighted) median is taken first. Then the weighted median across contributors is taken,
   with each contributor weighted by the sum of its input weights and **capped at 25%** of the total. Excess weight
   is redistributed pro rata to uncapped contributors.
   With fewer than four contributors no allocation can respect a 25% cap. Contributors are then **weighted
   equally**, and the print is flagged `lt4_contributors`.
   If the cumulative weight reaches exactly half at a value, the weighted median is the mean of that value and the next.
3. **Outliers.** Inputs further than 3 × MAD from the median of the print's inputs are flagged for review.
   They are **never removed automatically**.
4. **Fallback.** If there are fewer than 3 tier 1–2 inputs, the print falls back to tier 3, then tier 4.
   If neither exists, the print uses the available tier 1–2 inputs and is flagged `low_n`.
   If no tier has an input, the last value is carried forward and marked `insufficient_data`, **except** when
   any input of that last print has since been withdrawn by its provider. A withdrawn price is never carried forward;
   the segment then has no value (`withdrawn_not_carried`).
5. **Rounding.** Rideshare values are rounded to the nearest 100 USD/kg. Dedicated values are rounded to the nearest USD 0.5M per launch,
   and dedicated USD/kg measures to the nearest 100 USD/kg.

Every measure (50/100/300 kg, per launch, per kg) is computed with the same steps.

### 6.6 Segment index levels (chain-linked)

The USD print above is the segment's **current market price**, and changes whenever the set of providers changes.
The **segment index level** measures price change only. It is 100 in the composite base week (§7) and is
chain-linked week to week on **matched providers**, meaning those contributing in both weeks:

- link = segment aggregate (contributor medians, weighted median, this week's capped weights) over the matched
  providers this week ÷ the same aggregate over the same providers last week;
- level this week = level last week × link;
- a provider **entering or exiting** doesn't move the level. With no matched provider the link is 1. Each entry or exit
  is logged as a **composition change** and shown on the segment page;
- in carried-forward weeks, and weeks with no value, the level is held. Because no input qualifies in those weeks,
  every provider has **exited** (its price expired or was withdrawn). The next print is a re-entry and a no-move link,
  even if the returning provider is the same.

The real index level is the nominal level deflated by US CPI relative to the base week's month.

## 7. Composite {#composite}

HLI-COMP is the fixed-weight average of the four segment indices. Weights for v0 are **equal (25% each)
and provisional**. Each segment index is its headline print divided by its print in the **base week**, × 100.

The base week is the **first week in which all four segments print** (status ok): the week of **14 August 2023**.
It is pinned in the configuration so that later backfill can't silently move it. Moving it is a restatement and
is logged in the changelog. Before the base week the composite is not published.

From the base week on, a segment is **live** if it printed this week or has been carried forward for at most
13 weeks. A segment with no value, or carried forward for more than 13 weeks, drops out, and the composite is
flagged **`reweighted`** with the list of live segments.

The composite is **chain-linked**: each week it moves by the fixed-weight average of the segment index links
(§6.6), taken over segments live in both weeks, with weights renormalised over those segments. A segment dropping out
or rejoining is therefore a **no-move link**, not a jump. Changes are logged on the index page. The real composite
is the nominal composite deflated by US CPI relative to the base week's month.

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

## 10. Confidential contributor data

Executed contracts and firm quotes supplied in confidence are stored only in a separate **private repository**,
never in the public repository or its history. The weekly job reads them with a read-only key. Only
aggregated prints are published:

- individual values, contributors and observation ids are never published; they appear only as a count of
  confidential inputs;
- a print that uses confidential inputs from fewer than **3 distinct contributors** is withheld
  (`suppressed_confidential`), and so are weeks that would carry such a print forward;
- confidential documents are kept in the private repository as the archived copy and are never sent to the
  Wayback Machine;
- the public price form accepts only publicly disclosed information. Firm quotes are rejected there.

## 11. Corrections

- Anyone can report an error via the site's GitHub repository (issue) or by email to the administrator.
- The administrator checks the source and archived copy. A confirmed correction is made in the ledger,
  never by overriding a print.
- Because every print is recomputed from the ledger, a correction restates all affected prints. Material
  restatements are listed in the changelog with the date, the observations affected, and the before/after values
  of the latest print.
- Observations are never deleted. A wrong row is set to `excluded` with the reason, so the history stays auditable.

## 12. Conflicts of interest

Any future marketplace or brokering activity by the administrator will be kept separate from the index and
disclosed publicly. The administrator never trades on its own account.

## 13. Limitations (v0.2)

- Every segment currently has fewer than four contributors, and most rest on one provider's list price; see the gaps on the sources page.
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
| 0.4.1 | 2026-11-28 | **Renamed.** The Launch Price Index (LPI) is now the Hohmann Launch Index (HLI), administered by Hohmann; the composite code `LPI-COMP` is now `HLI-COMP`. The §2 table said the composite was 100 in January 2021, which v0.2 had already replaced; it now gives the base week stated in §7. No rule, parameter, print or index level changes. |
| 0.4.1 | 2026-11-28 | **Fix: re-entry after expiry is a no-move link** (§6.6). Previously, a segment returning from carried weeks was linked to its last print, so SpaceX's return to RS-MID on 30 Nov 2026 would have booked $5,500→$7,000 (+27%) in one week. Now the provider is logged as exiting when its price expires (RS-MID: SpaceX exited 2025-08-11) and re-entering when it returns. No published value or index level changes in the restated history. |
| 0.4 | 2026-11-27 | **Chain-linked segment index levels** (§6.6). Segment indices move only on price changes of providers present in both weeks; entries and exits are no-move links, logged as composition changes. Segment USD prints are unchanged. |
| 0.4 | 2026-11-27 | **Chain-linked composite** (§7). The composite chains segment index links over segments live in both weeks, so segments dropping out or rejoining are no-move links. Real index levels: the nominal level deflated by CPI. |
| 0.4 | 2026-11-27 | **Restatement.** The composite and segment index history is recomputed. Logged composition changes: DED-S, Rocket Lab (Electron) entered 2024-06-24 and Firefly Aerospace (Alpha) exited 2026-09-07; DED-M, Rocket Lab (Neutron) entered 2026-11-09; composite, RS-MID dropped out 2025-11-10. Latest print (23 Nov 2026), v0.3 → v0.4: composite 97.1 → 116.7 (reweighted; RS-SSO 127.3, DED-S 122.2, DED-M 110.4). USD prints unchanged. |
| 0.3 | 2026-11-27 | **Withdrawn prices are not carried forward** (§6.4). Fixes v0.2, under which DED-S carried Firefly's withdrawn $19M after September 2026. |
| 0.3 | 2026-11-27 | **Composite reweighting** (§7). A segment with no value, or carried forward for more than 13 weeks, drops out; weights are renormalised across live segments and the print is flagged `reweighted`. History restated: the composite is reweighted from 10 Nov 2025 (RS-MID carried for more than 13 weeks). |
| 0.3 | 2026-11-27 | **Falcon 9 reusable capacity source**: Payload Research (third party), with GCAT flown masses as cross-check (§2). The figure is unchanged at 17,500 kg. |
| 0.3 | 2026-11-27 | **Site:** the fewer-than-four-contributors flag is shown once per segment page, not on every print. |
| 0.3 | 2026-11-27 | **Ledger.** Added Electron $8.5M (tier 3): Rocket Lab CFO, Q1 2026 earnings call (7 May 2026), "average commercial backlog around $8.5 million". Rocket Lab's Q1 2026 10-Q "revenue per launch $9.3 million" is recorded but excluded: it averages all launch contracts, including suborbital HASTE and government missions. |
| 0.3 | 2026-11-27 | **Restatement.** Latest print (23 Nov 2026), v0.2 → v0.3: DED-S $19.0M carried (withdrawn Alpha price) → $8.5M ok (Electron); composite 115.4 → 97.1, reweighted across RS-SSO, DED-S and DED-M. Other segments unchanged. |
| 0.2 | 2026-11-27 | **Capacity basis.** Dedicated vehicles are banded by reusable LEO capacity where one exists (§2); bands unchanged. Falcon 9 (17,500 kg reusable, administrator decision) moves into DED-M, adding its 2020–2026 list prices to that segment. |
| 0.2 | 2026-11-27 | **Low-n fallback.** With no tier 3/4 input, print from the available tier 1–2 inputs, flagged `low_n` (§6.4). Government series now print for the 13 weeks after each contract. |
| 0.2 | 2026-11-27 | **Fewer than four contributors.** Equal weights, now always flagged `lt4_contributors` (§6.2). |
| 0.2 | 2026-11-27 | **Staleness.** A tier 3/4 price unseen for over 12 months is flagged `stale`; over 24 months it no longer counts. Measured from the last date seen as current (§4, §6.1). |
| 0.2 | 2026-11-27 | **Composite base.** Rebased from January 2021 to the first week all four segments print (week of 14 August 2023), pinned. The "partial" composite and its label are removed (§7). |
| 0.2 | 2026-11-27 | **Admissibility.** The §3.1 interpretations are approved, and aggregator pages are added to the same attribution test. |
| 0.2 | 2026-11-27 | **Confidential data.** Private store, disclosure controls and the public-form restriction (§10). |
| 0.2 | 2026-11-27 | **Ledger.** Falcon 9 2026 price ($74M) re-sourced to Spaceflight Now quoting SpaceX's website (tier 3 under §3.1); the Motley Fool report is kept as corroboration only. The Bandwagon-5 price on nextspaceflight.com ($300k for 50 kg) is captured and excluded (unattributed aggregator text, contradicted the same day by SpaceX's estimator). `seen_dates` added from archived captures. |
| 0.2 | 2026-11-27 | **Restatement.** All prints were recomputed. Latest print (23 Nov 2026) before → after: composite 70.0 (partial, RS-SSO only, Jan 2021 = 100) → 115.4 (base week 14 Aug 2023); RS-MID $5,500/kg ok → $5,500/kg carried (stale input excluded after Aug 2025); DED-S $7.5M → $19.0M carried (Electron price unseen for over 24 months; Alpha price withdrawn Sep 2026); DED-M $70.0M → $72.0M (Falcon 9 added). |
| 0.1 | 2026-11-27 | First publication. Segments, tiers, normalisation, calculation, composite and backfill as specified at launch; admissibility clarifications (§3.1); corrections process; conflicts policy. |
