# Switchyard — Final Architecture (Round 1)

> Kaya AI Grand Challenge · Track 03 (Vertical Agents) · Students division
> Working name: **Switchyard**, a suite of procurement specialist agents that Amber can call.
> Round 1 deadline: **Sunday, December 6, 2026**. Status: architecture frozen on Dec 3.

---

## 1. Scope

| Specialist | Priority | Rule |
|---|---|---|
| Requirement extraction (from spec sections) | **Must** | Shared by every other specialist |
| Spec & Submittal Compliance | **Must**, flagship | Gets about 50% of build time |
| Bid Leveling | **Must** | Uses the scope checklist from requirement extraction |
| Delivery Risk | **Conditional** | Ships only if it passes its own eval by the evening of Dec 5. If not, it goes on the Round 2 roadmap |

**Tuning domain:** 480 V low-voltage switchgear (UFGS 26 23 00).
**Design target:** any spec in the CSI three-part format (Part 1 General / Part 2 Products / Part 3 Execution). Nothing is hard-coded to switchgear.
**Held-out test:** UFGS 26 24 13 Switchboards, never opened during development.

---

## 2. Non-negotiable rules (copy into CLAUDE.md)

1. **The LLM extracts; code decides.** No LLM ever decides pass or fail on a technical value. Validators do.
2. **Errors are about the request. Findings are about the documents.**
   `deviates`, `missing`, `not_comparable` and `insufficient_data` are all *successful* results. An error means the agent could not do its job at all.
3. **Every claim has verified evidence.** A quote must exist in the parsed document text (after normalization), or it is dropped and confidence is lowered.
4. **Confidence comes from evidence signals, never from the model rating itself.**
5. **Never invent** vendors, model numbers, prices, plug values, lead times or standard equivalences.
6. **When unsure, hand off to a human and say exactly what to check and where.**
7. **No built-in answers.** It must work on documents it has never seen.
8. **One core, thin interfaces.** MCP and FastAPI only call the application service. No business logic lives in either interface.
9. **Every specialist is callable on its own.** The full workflow is optional.

---

## 3. Tech stack

| Layer | Choice | Notes |
|---|---|---|
| Language and env | Python 3.11+, `uv` | Pin exact versions in `pyproject.toml` on day one |
| Schemas | Pydantic v2 | Shared across the whole suite |
| Ingestion | **Docling** | PDF (incl. OCR), DOCX, XLSX, HTML; tables; page and bounding-box provenance; HybridChunker |
| PDF rendering and highlights | PyMuPDF | Draws evidence highlights from Docling bounding boxes |
| LLM access | LiteLLM | Structured outputs, retries, cost per call, provider switch |
| Retrieval | `rank-bm25` + concept dictionary + metadata filters | Embeddings only if evals show BM25 misses evidence. No reranker in Round 1 |
| Units | `pint` | Inside `validators/units.py` |
| Risk math | `numpy` | Monte Carlo for P50/P90 (conditional) |
| Workflow | LangGraph | Only in `workflow/`: chaining and human-review interrupt. SQLite checkpointer |
| Business DB | SQLAlchemy + SQLite (default) | `DATABASE_URL` switches to Postgres. Postgres is an optional compose profile |
| Files | Local filesystem | Originals, parse cache, reports |
| Agent interface | Official MCP Python SDK (v2) | Check current docs: the old `mcp.server.fastmcp` import path is gone in v2 |
| Web interface | FastAPI + one static HTML page | Upload, results, highlight viewer, downloads |
| Reports | openpyxl | Excel exports for the comparison sheet and compliance matrix |
| Tests and evals | pytest + custom eval script | No Ragas |
| Observability | JSONL traces (tokens, cost, latency) | Langfuse optional via env var, off by default |
| Run | Docker + docker-compose | Docling models baked into the image at build time |

**Deferred to Round 2:** Postgres as default, MinIO, Langfuse as default, embeddings and reranker (unless evals justify them), Granite Docling VLM, private deployment on open-weight models, Product Discovery, conductor agent.

---

## 4. Architecture

```
        Web UI (FastAPI)                     Amber (MCP client)
              │                                     │
              ▼                                     ▼
      interfaces/api                        interfaces/mcp_server
              │                                     │
              └──────────────┬──────────────────────┘
                             ▼
                  service/app_service.py        ◄── the ONLY entry point
                 ┌───────────┴────────────┐
                 ▼                        ▼
   Single-specialist calls        workflow/ (LangGraph)
                 │                 chain + human-review interrupt
                 └───────────┬────────────┘   │
                             ▼                ▼
                       specialists/     checkpoints.db (workflow state)
                 compliance · bid_leveling · delivery_risk
                 requirements_extractor
                             │
          ┌──────────────────┼──────────────────────┐
          ▼                  ▼                      ▼
     retrieval/         validators/            evidence/
  BM25 + concepts     numeric · units ·     verify quotes ·
  + metadata filters  standards ·           confidence scoring
          │           commercial · schedule
          ▼
     ingest/ (Docling + hash cache + normalization)
          │
          ▼
     storage/ ──► business DB (SQLite/Postgres)  +  local file store
                                                 
     llm/ (LiteLLM)  ·  observability/ (JSONL traces)  ·  reports/ (Excel, summary, emails, highlights)
```

**Two separate kinds of storage:**
- **Business records** (projects, documents, requirements, bids, findings, evidence, runs, review decisions) live in our own tables.
- **Workflow state** lives in LangGraph's checkpointer (`checkpoints.db`).
- A checkpoint is never a substitute for the business database.

---

## 5. Folder structure

```
switchyard/
├── README.md                     # setup, one-command run, models, cost/latency per run, data sources
├── ARCHITECTURE.md               # this file
├── CLAUDE.md                     # rules + build phases for Claude Code
├── pyproject.toml                # pinned versions
├── uv.lock
├── .env.example                  # LLM key, model names, DATABASE_URL, LANGFUSE_* (optional)
├── Dockerfile                    # bakes Docling models into the image
├── docker-compose.yml            # app (default) + postgres (optional profile)
├── Makefile                      # make setup | demo | eval | test | mcp | api
│
├── procurement_core/
│   ├── config.py                 # pydantic-settings
│   │
│   ├── schemas/
│   │   ├── common.py             # Evidence, Confidence, Warning, ErrorCode, Success[T]/Failure envelopes
│   │   ├── documents.py          # DocumentRecord, DocumentType, ParsedPage, ParsedTable
│   │   ├── requirements.py       # Requirement, RequirementKind, MeasurementBasis
│   │   ├── findings.py           # ComplianceFinding, FindingStatus, ReviewHint
│   │   ├── bids.py               # Bid, ScopeItem, Exclusion, Condition, LeveledComparison, AwardRecommendation
│   │   └── risk.py               # RiskItem, ArrivalForecast (P50/P90), Assumption
│   │
│   ├── ingest/
│   │   ├── docling_parser.py     # Docling → pages, text blocks, tables, bboxes, section paths
│   │   ├── tabular.py            # xlsx/csv bid sheets
│   │   ├── text_input.py         # pasted emails / plain text
│   │   ├── normalize.py          # whitespace, hyphenation, ligatures, unicode dashes
│   │   └── cache.py              # key = (sha256, parser_version, parser_config_hash)
│   │
│   ├── retrieval/
│   │   ├── bm25_index.py
│   │   ├── concepts.py           # query expansion
│   │   ├── concepts.yaml         # terms marked `equivalent` or `related_not_equivalent`
│   │   └── filters.py            # document_type, vendor_id, document_id, section path
│   │
│   ├── llm/
│   │   ├── client.py             # LiteLLM wrapper: structured output, retries, timeouts, cost
│   │   └── prompts/              # versioned prompt files
│   │
│   ├── validators/
│   │   ├── base.py               # ValidationResult: pass | fail | not_comparable | insufficient_data
│   │   ├── numeric.py            # min/max/range/tolerance comparisons
│   │   ├── units.py              # pint normalization, AC/DC, voltage basis, duration basis
│   │   ├── standards.py          # exact match or human review; no guessed equivalences
│   │   ├── standards.yaml        # hand-curated, each entry with a source
│   │   ├── commercial.py         # price validity, freight terms, payment terms, exclusions
│   │   └── schedule.py           # date math, lead-time clock start (ARO vs after approved submittals)
│   │
│   ├── evidence/
│   │   ├── verify.py             # quote exists in normalized parsed text → verified flag
│   │   └── confidence.py         # evidence signals → score + needs_human_review
│   │
│   ├── specialists/
│   │   ├── requirements_extractor/
│   │   │   └── pipeline.py       # spec → atomic Requirements (kind, value, unit, basis, citation)
│   │   ├── compliance/
│   │   │   ├── pipeline.py       # per requirement: retrieve → LLM proposes → verify → validate → score
│   │   │   └── completeness.py   # submittal vs the spec's own §1.4 Submittals list
│   │   ├── bid_leveling/
│   │   │   ├── extract.py        # price, scope, exclusions, conditions, alternates, validity, lead time
│   │   │   ├── level.py          # common-scope matrix; unpriced gaps flagged, never invented
│   │   │   └── recommend.py      # award recommendation + reasons + confidence
│   │   └── delivery_risk/        # CONDITIONAL
│   │       ├── forecast.py       # Monte Carlo P50/P90; every parameter is a labeled assumption
│   │       └── rank.py           # float vs need-by, ranking, suggested action
│   │
│   ├── service/
│   │   └── app_service.py        # the only API that interfaces call
│   │
│   ├── workflow/
│   │   ├── state.py
│   │   ├── nodes.py              # thin wrappers around app_service calls
│   │   └── graph.py              # level → compliance → (resubmittal?) → risk → human review
│   │
│   ├── storage/
│   │   ├── db.py                 # SQLAlchemy engine from DATABASE_URL
│   │   ├── models.py             # tables (see §6)
│   │   ├── repositories.py
│   │   └── files.py              # local file store
│   │
│   ├── reports/
│   │   ├── excel.py              # leveling sheet + compliance matrix
│   │   ├── summary.py            # "what to do now" summary
│   │   ├── emails.py             # DRAFT clarification emails (never sent)
│   │   └── highlight.py          # PyMuPDF page images with evidence highlighted
│   │
│   └── observability/
│       └── tracing.py            # JSONL per run: tool, model, tokens, cost, latency, trace_id
│
├── interfaces/
│   ├── mcp_server/
│   │   ├── server.py
│   │   └── tools.py              # thin: validate input → app_service → envelope
│   └── api/
│       ├── main.py
│       ├── routes/               # projects, documents, compliance, bids, risk, workflow, reports
│       └── static/index.html     # upload, results, highlight viewer, downloads
│
├── evals/
│   ├── dev/                      # switchgear tuning cases
│   ├── datasets/
│   │   ├── heldout/              # switchboards, untouched until the end
│   │   └── blind/                # cases written by someone who hasn't seen the code
│   ├── generators/               # synthetic submittals and bids with seeded issues + ground truth JSON
│   ├── run_eval.py               # prints metrics table (§13)
│   └── results/
│
├── data/
│   ├── sources/                  # public PDFs + SOURCES.md (URL, date, license)
│   ├── demo_project/             # "Project Alpha" demo inputs
│   ├── cache/                    # gitignored
│   └── files/                    # gitignored
│
├── tests/
│   ├── unit/                     # validators, normalize, verify, confidence, envelopes
│   ├── integration/              # pipelines on small fixtures
│   └── contract/                 # MCP tool input/output schemas
│
└── docs/
    ├── DATASET.md                # how every dataset was built
    └── COST_LATENCY.md           # measured cost and time per run, per model
```

---

## 6. Data layer

### Document record (per project)
`document_id, project_id, vendor_id (nullable), document_type (spec | submittal | bid | schedule | other), sha256, filename, version, revision_label, supersedes_document_id, page_count, parser_version, ingested_at`

### Parse cache (shared across projects)
Key: `(sha256, parser_version, parser_config_hash)`. The same file in two projects gives two document records but only one Docling run.

### Business tables
`projects, vendors, documents, requirements, bids, bid_scope_items, findings, evidence, runs (cost, tokens, latency, trace_id), review_decisions`

- Findings always reference `document_id` (and therefore version). A finding from Rev A is never shown as current once Rev B exists.

### Workflow state
LangGraph SQLite checkpointer in a separate file: `checkpoints.db`.

---

## 7. Core schemas (shape)

```python
class Evidence(BaseModel):
    document_id: str
    page: int | None  # at least one of page, table_ref, paragraph_ref is required
    paragraph_ref: ParagraphRef | None  # section number + paragraph index
    bbox: BBox | None
    section_path: str | None
    table_ref: TableRef | None  # table id + row/col + column_headers + pages for tabular values
    quote: str
    verified: bool  # quote found in normalized parsed text
    used_ocr: bool  # quote was read by OCR; false by default


class ValidationResult(BaseModel):
    outcome: Literal["pass", "fail", "not_comparable", "insufficient_data"]
    reason: str  # e.g. "rating stated at 600 V, spec basis is 480 V"
    required: str | None
    provided: str | None


class ComplianceFinding(BaseModel):
    requirement_id: str
    status: Literal["complies", "deviates", "missing", "not_comparable", "insufficient_data"]
    spec_evidence: Evidence
    submittal_evidence: list[Evidence]
    validation: ValidationResult | None
    confidence: float
    needs_human_review: bool
    review_hint: str | None  # exactly what a human should check, and where
```

### Source and review rules
- Every `Requirement` has confidence and review fields.
- Every `Evidence` has at least one locator: page, table_ref or paragraph_ref. The quote must exist at every locator given.
- PDF content goes in `ParsedDocument.pages`. Word, Excel and plain text go in its `blocks` and `tables`.
- An award recommendation needs evidence, unless it makes no pick.
- "What to do now" items hold no evidence. They reference finding IDs, or `result_refs` for bids, risks, awards, scope items and requirements.
- A delivery risk needs evidence or a labeled assumption. Outputs must show `user_assumption` as "User assumption".
- In `pages_searched`, a missing page number means the whole page-less document was searched.
- A requirement may inherit voltage, frequency or duration only from its own parent paragraph, never another section. `inherited_basis` names the field and cites the source. Validators treat an inherited value as stated.
- Any finding with `used_ocr` evidence must set `needs_human_review`.
- `TableRef.pages` lists every page a joined table spans, in order.

### Table conflicts and footnotes
- When two extractors read different values from one table cell, add a `TABLE_EXTRACTION_CONFLICT` warning. It is a warning, never a failure.
- Its `details` (all strings) hold `document_id`, `page`, `table_ref`, `value_a`, `value_b`, `source_a` and `source_b`.
- `footnote_markers` on `TableCell` and `TextBlock` lists the footnote marks attached to the text.
- `column_headers` on `TableRef` lists the headers above the cited cell.
- These fields are optional and empty by default.

### Envelopes (every tool, every endpoint)
```python
class ErrorCode(str, Enum):
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    PARSE_FAILED = "PARSE_FAILED"
    PAGE_UNREADABLE = "PAGE_UNREADABLE"  # usually a warning, not an error
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"  # whole request unanswerable only
    INVALID_INPUT = "INVALID_INPUT"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"  # retryable
    TIMEOUT = "TIMEOUT"  # retryable
    TABLE_EXTRACTION_CONFLICT = "TABLE_EXTRACTION_CONFLICT"  # warning only


class Success(BaseModel, Generic[T]):
    success: Literal[True] = True
    data: T
    warnings: list[Warning] = []  # e.g. PAGE_UNREADABLE with affected_requirement_ids


class Failure(BaseModel):
    success: Literal[False] = False
    error: ErrorDetail  # code, message, retryable, details, trace_id
```
Discriminated union on `success`. A deviation is **never** an error.

---

## 8. Specialist pipelines

### 8.0 Parser routing
Route by document type and file format:
- **Digital PDF, any type (specs, datasheets, submittals, bids):** PyMuPDF text and tables. A datasheet is stored with type `submittal`.
- **Spec sections:** regex on CSI numbering (`PART n`, `n.n`, `n.n.n`). Skip the table of contents. Look for tables only on pages with upright ruled lines.
- **Word file:** Docling.
- **CSV or XLSX, any type:** tabular reader.
- **PDF page with little or no text (a scan):** Docling with OCR, for every document type.

**Second opinion.** The compliance pipeline calls `docling_parser.second_opinion(path, page)` only for pages that hold evidence for a finding. It runs Docling in accurate mode, one page at a time, cached by `(sha256, page, parser_config)`. Docling never runs on whole PDFs by default.

**Cross-check.** `crosscheck.find_conflicts()` compares the value, row label and column headers. Any disagreement emits `TABLE_EXTRACTION_CONFLICT`, and the finding gets `needs_human_review = true`.

**NOTE blocks** in specs are removed at ingest from blocks and page text.

**Footnote marks** are removed from text and recorded as a flag on the cell or block. Circled digits and Unicode superscripts are found by character; letters such as the `b` in `100b` only when the PDF sets them in raised type, because `100 a` may be a unit. Units code must never read a mark as a unit.

**Several values in one cell** (`100 100 85`) stay as they are, with line breaks. Ingest does not split them. `tables.cell_values()` returns each value with its own `table_ref`, whose `column_headers` include conditions from another cell of the same row, such as `508VAC`. Values and conditions are paired only when there are equally many. Otherwise all the conditions are joined with ` | `, and a human must choose.

**Tables split across pages** are linked by `continues_table_id`. Each part stays on its own page, and a part with no headers uses the earlier part's. Tables link when the second says "continued", or when they meet at the page edges with matching columns and headers.

**OCR evidence** always needs human review.

Load Docling models once per process, at API or MCP server startup, never per request.
The parse cache key is unchanged. The config hash must include the route and the OCR setting.

### 8.1 Requirement extraction
Spec → sections (§8.0) → atomic requirements, focusing on Part 2 (Products) and §1.4 (Submittals).
Each requirement has a `kind` (numeric with unit / standard reference / feature present / document required / commercial / qualitative), a value, a unit, a **measurement basis** (voltage, duration, AC/DC, test standard) and a citation.

### 8.2 Compliance
For each requirement:
1. Retrieve candidates (BM25 + concept expansion + filters: this vendor, document type submittal).
2. The LLM proposes a value and a verbatim quote (structured output).
3. `evidence/verify.py` checks that the quote exists. If it doesn't, drop it, retry with wider retrieval, or abstain.
4. A validator decides pass / fail / not_comparable / insufficient_data.
5. `confidence.py` scores the finding and sets `needs_human_review` and `review_hint`.
6. No evidence found anywhere → status `missing`, listing the pages searched.

Plus `completeness.py`: check required submittal documents against the spec's §1.4.

### 8.3 Bid leveling
Extract from each bid: base price, scope items, exclusions, conditions/qualifications, alternates, price validity, freight terms, stated lead time **and when its clock starts** (ARO vs after approved submittals).
Build the matrix on the common scope (from requirement extraction plus a user checklist). A missing scope item is either priced from a **user-supplied** number or flagged as an **unpriced gap**. Output an award recommendation with reasons and confidence.

### 8.4 Delivery risk (conditional)
Inputs: need-by date (schedule), lead time and clock-start basis (bids), submittal status (compliance), review cycle length (user assumption).
Monte Carlo gives P50/P90 arrival, float against need-by, a ranking and a suggested action. Every distribution parameter is a labeled assumption unless it has a citation.

---

## 9. Retrieval

- **BM25** over Docling chunks, which keep their section paths.
- **Concept dictionary** (`concepts.yaml`) for query expansion. Each relation is `equivalent` or `related_not_equivalent`. Related terms widen the search, but the validator still checks the measurement basis before anything can pass.
- **Metadata filters:** document_type, vendor_id, document_id, section path.
- **Embeddings:** added only if `run_eval.py` shows BM25 missing evidence.
- **No reranker** in Round 1. The LLM judge chooses from the top-k results.

---

## 10. Confidence

Signals:
- the quote was verified on both sides
- the validator reached a deterministic pass or fail
- units and basis parsed cleanly
- two independent extraction passes agree
- retrieval score margin
- page parse quality (OCR or not, warnings)

Thresholds are tuned on `evals/dev`. The goal is **high accuracy on answered items**: when in doubt, `needs_human_review = true` with a specific `review_hint`. Weights are published in the README.

---

## 11. Workflow (LangGraph)

```
ingest → extract_requirements → level_bids → [award] → check_compliance
     → (deviation found? → add resubmittal cycle) → analyze_delivery_risk
     → (any needs_human_review? → interrupt → resume with review_decisions)
     → package_report
```
- Nodes only call `app_service`.
- If LangGraph causes trouble, replace `workflow/` with a plain Python function. Nothing else changes.

**Demo story (Project Alpha):** Bid leveling picks Vendor B (lead time 40 weeks *after approved submittals*) → compliance finds 65 kA vs the required 100 kA, so the submittal must be resubmitted → the risk agent adds a review cycle and P90 misses energization → a human is warned, with every source cited.

---

## 12. Interfaces

### MCP tools
| Tool | Purpose |
|---|---|
| `ingest_documents` | Upload or register files → document IDs (cached) |
| `extract_requirements` | Spec document ID → requirements |
| `check_submittal_compliance` | Spec + submittal IDs → findings |
| `level_bids` | Bid IDs + scope, optionally need-by date, required freight and payment terms, order and approval dates → leveled comparison + recommendation |
| `analyze_delivery_risk` | Items + schedule → ranked risk (conditional) |
| `get_finding_evidence` | Finding ID → full evidence and page references |
| `review_package` | Full workflow run → combined result + pending human reviews |

Every tool has validated inputs, a structured output (`Success[T] | Failure`) and documented error codes. Decide once whether failures also set MCP's `isError` flag, and apply it consistently.

### FastAPI
- `POST /projects`, `POST /documents`
- `POST /compliance`, `POST /bids/level`, `POST /risk`, `POST /workflow/review-package`
- `POST /runs/{id}/review-decisions`
- `GET /findings/{id}/evidence`, `GET /documents/{id}/pages/{n}/highlight`
- `GET /runs/{id}/report.xlsx`
- Static UI at `/`, auto API docs at `/docs`

### Customer-value outputs
- A "what to do now" summary at the top of every result
- Excel exports: the leveling sheet and the compliance matrix
- **Draft** clarification emails for each exclusion or deviation (never sent)
- Side-by-side spec and submittal pages with evidence highlighted

---

## 13. Evaluation

**Datasets**
- `evals/dev/`: switchgear. Real public spec and datasheets plus generated submittals and bids with **seeded issues** and ground-truth JSON.
- `evals/datasets/heldout/`: switchboards (UFGS 26 24 13), untouched until final testing.
- `evals/datasets/blind/`: 5+ cases written by someone who hasn't seen the code.

**Nasty cases to include:** exclusions in fine print or footnotes; "or approved equal"; unit variants (kA / kAIC / "65,000 A"); values given as ranges; tables split across pages; separately priced alternates; scope silently omitted; a different voltage or duration basis; scanned pages.

**Metrics (`make eval`)**
- Per-status precision and recall
- **Accuracy on answered items** and **coverage**
- **Invented-citation rate** (target 0)
- Cost and latency per run

---

## 14. Run and deploy

- `docker compose up` gives the API, UI and MCP server (HTTP); `make mcp` runs it over stdio for local clients
- Docling models downloaded at image build time; runs offline after that, except for LLM calls
- SQLite by default; `docker compose --profile postgres up` for Postgres
- `.env.example` documents every variable; one LLM key is enough
- README states the models used, cost and time per run, and data sources

---

## 15. Data sources and provenance
- UFGS 26 23 00 Low-Voltage Switchgear and UFGS 26 24 13 Switchboards (WBDG, public)
- Public manufacturer datasheets (listed with URLs in `data/sources/SOURCES.md`)
- Synthetic bids and submittals produced by `evals/generators/`, documented in `docs/DATASET.md`
- No confidential client data

---

## 16. Round 2 roadmap
- Conductor agent orchestrating the suite, with long-running checkpoints on Postgres
- Product Discovery triggered by compliance deviations
- Private deployment: open-weight models served locally, fully offline, with an accuracy comparison against the cloud version
- Embeddings and reranker if evals justify them; Granite Docling VLM for difficult scans
- Langfuse, MinIO, Postgres as defaults

---

## 17. Open decisions
- [ ] LLM provider and model (whichever has credits) → record cost and latency
- [ ] LangGraph in Round 1, or a plain Python workflow (depends on hands-on experience)
- [ ] Team size and owner per module
- [ ] Delivery Risk go/no-go: evening of Dec 5, based on eval
- [ ] Confirm the exact submission time and timezone on the portal
