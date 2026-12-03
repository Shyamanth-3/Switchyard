# Project Alpha development dataset

Lane CX-1 builds fictional, reproducible fixtures for development, not engineering
design or actual procurement. The held-out switchboard spec and manufacturer PDFs
were not opened. No confidential documents or external LLM calls were used.

## Regenerate from a clean checkout

Run from the repository root with uv and the checked-in source PDF:

```powershell
uv sync --frozen --group eval
uv run --frozen --group eval python -m evals.generators
uv run --frozen --group eval python -m evals.run_eval
uv run --frozen --group eval pytest evals -q
uv run --frozen --group eval ruff check evals
```

The generator command produces all 17 dev cases, the manifest, and the Project
Alpha specification in one invocation. It needs no network after uv has installed
the locked dependencies. `--parameters path/to/cases.json` selects another case
parameter file. Output remains in `evals/dev/`; the manifest, rather than a directory
glob, determines the evaluated cases. Existing unrelated files are not deleted.
No Makefile change was made because it is outside this lane's authorized scope.

The only approved dependency change is `reportlab` in dependency group `eval`,
added with `uv add --group eval reportlab`, plus its lockfile entries. Merge that
dependency change first. `openpyxl` was already a runtime dependency; pytest and
ruff remain existing dev dependencies. Global Python packages are not used by
these commands.

## Specification provenance and choices

`data/sources/UFGS 26 23 00.pdf` is the local government guide specification listed
in `data/sources/SOURCES.md`. `data/demo_project/spec_parameters.json` binds its
edits to the source SHA-256 and exact bracket text. Regeneration fails if either
changes; it never silently reuses offsets against a new edition.

The generator removes the original table of contents and every star-delimited
spec-writer NOTE block. It resolves 182 outer bracket groups, recording the full
source and selected replacement for each, including all nested alternatives.
Deleting an outer group deletes every nested option. All remaining text is retained
except the separately recorded project edits. No brackets or blank-value underscores
may survive. The full three-part specification is delivered as TXT and PDF.

The user confirmed: 480Y/277 V, three-phase, four-wire, 60 Hz; 3200 A bus; 100 kA
SCCR; indoor NEMA Type 1; Type 2B arc-resistant construction with ducted plenum;
silver-plated copper bus; drawout low-voltage power circuit breakers; remote racking;
arc-flash maintenance switch; digital metering; Modbus TCP; no seismic qualification;
service entrance; designer-supplied settings; main ground-fault protection
and suitability-for-service-equipment labeling. The sensing implementation was an
authorized consistent choice and remains listed for review.

**SYNTHETIC addition:** paragraph 2.2.1-g requires 100 kA short-time withstand at
480 V AC, 60 Hz, for 0.5 seconds. This is not a UFGS requirement. Its requirement
text explicitly says SYNTHETIC, each case includes it in
`synthetic_requirement_ids`, and the duration-mismatch case supplies 1 second.
The user approved this exact synthetic basis.

`data/demo_project/spec_choices.md` records every bracket selection and project
edit. Its leading **Needs review** list includes discretionary choices, absent
drawings/studies, administrative assumptions, and the synthetic addition. These
are fixture choices awaiting user review, not verified facts about a real project.
The source's references to other specification sections do not imply those sections
were supplied. Reference editions are preserved from the supplied PDF.

## Case construction and labels

`evals/generators/cases.json` supplies synthetic prices and issue parameters.
ReportLab writes searchable PDF submittals and Vendor A bids; openpyxl writes
Vendor B XLSX bids. Vendors are explicitly fictional (`Vendor A Electric` and
`Vendor B Electric`); no model numbers are used. Prices are synthetic test values,
not quotations or market estimates. No allowances, replacement prices, standards
equivalences, or lead times are inferred.

Each case has `submittal.pdf`, `bid_a.pdf`, `bid_b.xlsx`, `input.json`, and
`ground_truth.json`. A separate `design_tests.pdf` attachment is generated except
in cases 14 and 16. That attachment is explicitly a fictional presence-test document,
not a valid test certificate. The submitted package is exactly the manifest's files.

| Case | Seeded challenge | Expected target result |
|---|---|---|
| 01 | Same-basis control | Scored requirements comply; scope included |
| 02 | 65 kA assembly SCCR | deviates |
| 03 | SCCR stated at 600 V | not_comparable |
| 04 | SYNTHETIC short-time rating stated at 1 s | not_comparable |
| 05 | Remote-racking feature not stated | missing, with pages searched |
| 06 | Remote racking excluded in footnote | excluded; unpriced scope gap |
| 07 | Breaker interrupting rating stated as 65 kAIC | deviates |
| 08 | Breaker rating stated as 65,000 A | deviates |
| 09 | Assembly rating range 65–85 kA | deviates |
| 10 | Assembly rating range 100–120 kA | complies |
| 11 | Equipment table continued onto a second page | complies; join continuation |
| 12 | Remote racking silently omitted from bids | not_mentioned; unpriced gap |
| 13 | Remote racking a USD 5000 alternate | priced_separately; add once to total |
| 14 | Required design-test attachment absent | missing, with package pages searched |
| 15 | SCCR voltage basis unstated | insufficient_data |
| 16 | Low SCCR, footnote exclusion, absent attachment, split table | All issues labeled |
| 17 | Assembly rating range 65–120 kA crosses the 100 kA minimum | insufficient_data |

Each case scores **eight atomic requirements**, with paragraph-derived IDs, and
three commercial scope items for each of two bids. This is a deliberately scoped
gold set, not exhaustive extraction ground truth for the full UFGS-derived spec.
`input.scored_requirement_ids` identifies the scored subset without exposing labels.
The control case is compliant within that subset; it is not a claim that the short
synthetic submittal satisfies every clause of the full specification. Requirement
extraction reports matched, missed and unscored counts; full precision/recall is not claimed.
All seeded changes are recorded in `seeds`, including non-deviation layout controls.

Ground truth wraps unchanged application models: `RequirementSet`,
`ComplianceReport`, `LeveledComparison`, `DocumentRecord`, and `ParsedDocument`.
Packaging models live only in `evals/models.py`; application schemas are untouched.
Fixture arithmetic decides numeric outcomes. Qualitative gold labels use the
schema's `llm_verified_quote` representation with human review required; this field
name does not mean an LLM generated the labels. Missing findings cite searched
pages, never fabricated absence quotations. Scope omissions carry no bid quotation.
Award recommendations abstain pending full technical review. Confidence 1 on gold
annotations reflects deterministic fixture facts and verified quote locations,
not an LLM confidence rating or a prediction-quality estimate.

Assembly SCCR, breaker interrupting rating, and short-time withstand are distinct
terms. Unit normalization in the breaker fixture does not equate kAIC to assembly
SCCR or to withstand. An entire range below the minimum fails; an entire range
meeting the minimum passes; a crossing range abstains. Voltage/duration mismatches
are not_comparable even when an engineer might investigate a stronger rating.
The fixture arithmetic is not the production validator implementation.

## Citation verification and repeatability

Generated PDFs are reopened with PyMuPDF and workbooks with openpyxl. Every quote
must occur after whitespace/line-hyphen normalization at every supplied page,
paragraph, and table locator. PDF pages are one-based. XLSX evidence names the
sheet and zero-based table cell. Ground-truth generation fails on any unverifiable
quote. SHA-256 document records describe the written artifacts.

The citation reference is a lightweight independent eval readback, not production
ingestion. Production submittals/bids must still follow the Docling routing contract;
PDF specs use PyMuPDF and workbooks use the tabular reader. No Docling accuracy or
OCR claim follows from these tests. The runner reopens the actual files when scoring
citations, rather than trusting `verified` or cached reference text. ReportLab's
invariant mode and normalized XLSX ZIP timestamps make regenerated bytes repeatable
under the locked environment. Tests inspect both the artifacts and nested labels;
representative pages are rendered for visual QA.

## Requirement ID rules

- Lettered paragraph, one requirement: `<para>-<letter>`, e.g. `2.2.3-a`.
- Lettered paragraph, several: `<para>-<letter>-<n>`, n from 1 in text order, e.g. `2.2.3-a-1`.
- Unlettered paragraph: `<para>`, or `<para>-<n>` when it holds several.
- Required-document item (e.g. the §1.4 submittal list): `<section>-<code>-<slug>`, e.g.
  `1.4-sd06-switchgear-design-tests`. `code` is the submittal code in lowercase. With no code, omit
  it and its hyphen. `slug` is the item title in lowercase ASCII; each run of non-alphanumeric
  characters becomes one `-`; trim it and cut at a word boundary to at most 60 characters. A
  duplicate slug in the same section gets `-2`, `-3` in text order.

## Requirement matching

- Both quotes are normalized: lowercase, single spaces, unified dashes and ligatures (ingest
  `normalize_text`), and no thousands commas.
- An extracted requirement is a candidate when its ID equals the key ID or starts with the key ID
  plus `-`.
- Overlap is the number of shared distinct words / distinct words in the shorter quote. It must be
  at least 0.6.
- If the key has a scored value, its number and unit must appear in the candidate quote. Units are
  converted (`100,000 A` = `100 kA` = `100 kAIC`), and up to three words may sit between them.
- Matching is one-to-one, highest overlap first. Ties: exact ID, then lower part number.
- An unmatched key is `missed`. Any other extracted requirement is `unscored`, never a false
  positive. Counts are reported per case and overall.
- When an adapter returns requirements, each finding is scored under its requirement's matched key.
  Findings for unscored requirements are left out.

## Evaluation adapter and metric definitions

The default `evals.stubs:run_specialists` calls three explicit abstention stubs:
requirement extraction, compliance, and bid leveling. It makes zero LLM requests.
The stubs return `Success[Prediction]` with empty outputs; they never read gold.
To integrate a specialist, supply a synchronous `module:function` adapter:

```powershell
uv run --frozen --group eval python -m evals.run_eval --adapter my_adapter:run_specialists
```

The adapter receives only `EvalInput` (paths relative to the repository root,
document metadata, submitted IDs, scored requirement IDs, and common scope).
It returns `Success[Prediction] | Failure`. Real adapters call only
`service/app_service.py`; no production specialist code is changed here. Return
findings for the scored subset and cells keyed by bid ID and scope-item ID. Report
the actual number of LLM requests, including retries. Numeric and commercial
verdicts must still come from production validators.

- Per-status precision is TP / emitted status count; recall is TP / gold status count.
  Unreturned items are false negatives, unexpected targets false positives, and duplicate
  targets are rejected. Genuine not_comparable and insufficient_data results are successful
  findings and have their own precision/recall.
- Accuracy on answered items excludes not_comparable/insufficient_data for compliance,
  and unclear for bid scope. Unknown answered targets count as wrong. Coverage is
  the fraction of gold items receiving an answered status. These abstention definitions
  are explicit; per-status scores still evaluate whether abstention itself was correct.
- Invented-citation rate is failed independent quote/location checks / supplied citations
  across requirements, findings, and scope cells. It measures supplied citations, not the
  completeness of all expected citations. No supplied citations yields null, not a claimed 0%.
- Zero denominators yield JSON null. Stub coverage is 0; accuracy and citation rate are
  null. The default runner therefore reports no specialist accuracy claim.
- LLM requests used are adapter-reported and 0 for stubs. A Failure is recorded separately,
  leaves its gold items uncovered, and causes exit code 1. The aggregate request count is
  null if a failure prevents complete accounting. Latency includes local eval overhead.

The oracle test feeds gold back only inside pytest to verify scoring arithmetic and
citation checking. It is not an exposed adapter or an accuracy benchmark.

## Limits and handoff

This lane does not implement real specialists, production validators, service adapters,
OCR/scanned fixtures, blind cases, held-out evaluation, delivery-risk fixtures, or a
complete requirement extraction answer key. There are no pending schema requests.
The user should review the choices listed at the top of `spec_choices.md`.
Other lanes should integrate via the unchanged schemas and service boundary, and
preserve the distinction between synthetic duration requirements and source UFGS text.
