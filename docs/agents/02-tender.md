# Agent 2 — Tender Intelligence & Response

Watches public procurement, scores each tender against what the client can
actually deliver, and says which ones to bid — and, more valuably, which not to.

## Deterministic first

`scoring.py` runs before any model call and owns the decision. The model is
given the computed result and asked to explain and frame it. If the model's
recommendation contradicts a disqualifier, the rule wins and a
`recommendation.overridden` audit row is written.

## Preference points

Implements the Preferential Procurement Regulations price formula:

```
Ps = MaxPricePoints × (1 − (Pt − Pmin) / Pmin)
```

in `Decimal`, at 80/20 or 90/10 selected against the regulated rand threshold.
Verified: a bid 10% above the lowest scores 72.00 under 80/20 and 81.00 under
90/10. Points floor at zero — a wildly overpriced bid simply loses, and a
negative score reads as a bug.

**Specific goal points are the subtle part.** Under the 2022 Regulations each
organ of state sets its own specific goals, so a B-BBEE level is no longer a
reliable proxy. The agent therefore:

1. uses `stated_goal_points` when the client has read them off SBD6.1, and marks
   the result **not** estimated; otherwise
2. falls back to the legacy B-BBEE table and marks the result **estimated**,
   with a `basis` string telling the client to check SBD6.1.

Never present an estimated figure as a prediction. The lowest acceptable tender
price is unknown until opening, so every pricing output carries that caveat.

## CIDB eligibility

Compares designations — a held `6CE` against a required `5CE` — rather than
gazetted rand thresholds that go stale between amendments. That is also how the
check works in practice.

Three states, not two:

| Result | Meaning |
|---|---|
| `True` | Grade and class both clear |
| `False` | Wrong class, or grade too low |
| `None` | **Cannot verify** — unreadable or absent on either side |

The third state matters. "We could not check" and "you do not qualify" are
different answers: conflating them either loses a client a bid they were
entitled to, or wastes a week on one they were not. A Potentially Emerging
contractor one grade below returns `None` with `pe_uplift_possible`, because the
uplift may apply on a qualifying project and that is the buyer's call.

## Fit scoring

100 points across category match, capability, geography, value fit, time to
prepare and track record, with per-tenant weights.

**Disqualifiers are separate from the score** and force it to zero:

- The tender has already closed.
- A compulsory briefing has already taken place.
- No CSD registration on file.
- Tax Compliance Status not confirmed.
- CIDB grading insufficient for the class of works.

A tender that closed yesterday is not "low fit" — it is unavailable, and saying
so plainly is what stops a client wasting a day.

Decision thresholds: `bid` at 70+, `no_bid` below 40, `review` between.

## Response drafting

The drafting prompt forbids inventing project references, staff qualifications,
plant, certifications or financial figures. Missing facts become
`[INSERT: ...]` placeholders and are listed in `evidence_needed`. Every
assumption goes in `assumptions` for the client to verify.

This is not caution. The bid declarations the client signs are checked, and a
fabricated reference is fraud.

Output is always a first draft for a human bid manager. It is never submission-ready.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/tenders/ingest` | Idempotent upsert, assesses by default |
| POST | `/v1/tenders/{id}/assess` | Re-assess, optionally with document text |
| GET | `/v1/tenders/pipeline` | Open, assessed tenders worth attention |
| POST | `/v1/tenders/{id}/pricing` | Preference-point scenario — pure arithmetic, no model call |
| POST | `/v1/tenders/{id}/draft` | Draft the narrative sections |

## Ruleset maintenance

`app/data/tender_rules.yaml` holds the preference systems, the legacy B-BBEE
table, CIDB classes, SBD forms and the supporting-document checklist. It carries
a review date.

**Review procedure**, at each release and whenever procurement regulations
change:

1. Check the current Preferential Procurement Regulations for the rand
   threshold separating 80/20 from 90/10, and for any change to the price
   formula.
2. Confirm the SBD form list against a current national tender pack, and note
   that municipalities issue MBD equivalents.
3. Confirm the CIDB class-of-works designations.
4. Update the `Last reviewed` date and record what was checked against.

Never change a figure from memory.

## Open item

The tender source is not settled. See `docs/integrations.md` — do not ship this
agent to a paying client on an unlicensed scrape. It is a commercial decision,
not an engineering one.
