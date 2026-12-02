# CONTEXT.md — Kaya AI Grand Challenge: project handoff

> Read this first, then `ARCHITECTURE.md`. This note summarizes every decision made in planning (Dec 3, 2026) so a coding agent can continue without the original chat.
> **Agent rule: if anything here is unclear or conflicts with ARCHITECTURE.md, ask the user before assuming.**

---

## 1. The hackathon

- **Event:** Kaya AI "The Grand Challenge: Dawn of Superintelligence", India Hackathon Edition 2.
- **Organizer:** Kaya AI, a construction supply-chain platform. Its main agent is **Amber**, a procurement agent that coordinates work and hands each job to the best specialist agent.
- **Division:** Students (ranked separately, $1,500 prize).
- **Round 1 deadline:** **Sunday, December 6, 2026.** The exact time and timezone still need checking on the portal. Top 10 are announced Dec 12. The finale is in Mumbai.
- **Round 1 submission:**
  1. Track and challenge, plus division
  2. Repo link with a README (setup and how to run)
  3. Demo video, max 5 minutes, realistic example end to end
  4. Pitch deck, 8–10 slides
  5. Team names and affiliations
- **The original brief** should be saved in the repo as `docs/HACKATHON_BRIEF.md` (the user has the text file).

### Judging (Round 1)
The Kaya team and Edition 1's winners **run each agent themselves on their own realistic examples.**

| Criterion | Weight | Meaning |
|---|---|---|
| Accuracy | 40% | Gets the job right on realistic, unseen examples |
| Customer value | 30% | A procurement manager would use it tomorrow, as a product |
| Trustworthiness | 20% | Sources cited, sensible confidence, nothing made up |
| Build quality | 10% | Easy to run, cost and speed per run stated, code quality |

> "An agent that says 'not sure, check with a human' scores better than one that confidently gives a wrong answer."

### Mandatory for every entry
- Structured output (JSON), not only free text
- Callable as an **MCP server**
- A source for every answer (document, page, row, website)
- A confidence score, with handoff to a human when unsure
- Never make things up: invented vendors, products, model numbers or sources are heavily penalized
- No built-in answers: must work on new inputs
- README plus simple setup; name the models used, with rough cost and response time per run
- Track 03: shared data formats across the suite, so one specialist's output feeds the next

---

## 2. Decision: Track 03 — Vertical Agents (Amber sub-agents)

**Why Track 03:**
- It's the only track where accuracy can be proven with numbers (precision/recall on labeled cases), which matches the 40% accuracy weight and the fact that judges test on unseen inputs.
- Well-defined inputs and outputs, public data available, and MCP fits naturally.
- Procurement is Kaya's core business.
- Track 01's own example (a 480 V switchgear package for "Project Alpha") needs exactly the specialists we're building, so the Round 2 story writes itself (add a conductor).

**Rejected:**
- **Track 01 (AGI / "Devin for construction"):** too broad for 3 days, needs mocks everywhere, hard to prove "handles jobs it wasn't built for," and agent loops can break the demo.
- **Track 02 (Contextual Intelligence):** no fixed problem, needs a hand-built site dataset (photos, recordings, drawings), fragile vision demos, and we have no job-site domain knowledge.

---

## 3. What we're building: "Switchyard" (working name)

A suite of procurement specialists for data-center equipment, tuned on 480 V low-voltage switchgear but designed for **any CSI three-part spec**.

| Specialist | Status |
|---|---|
| Requirement extraction (spec → atomic requirements) | Must |
| **Spec & Submittal Compliance** (flagship, about 50% of effort) | Must |
| **Bid Leveling** | Must |
| Delivery Risk (P50/P90 vs need-by date) | **Conditional:** ships only if it passes its eval by the evening of Dec 5 |

**Explicitly NOT building in Round 1:** Product Discovery, Vendor Discovery, Vendor Pre-qualification (web-dependent and high hallucination risk), and Private Deployment (Round 2).

### Demo story (Project Alpha)
1. Bid Leveling recommends Vendor B, whose lead time is "40 weeks *after approved submittals*."
2. Compliance finds Vendor B's submittal shows 65 kA against the spec's 100 kA, so it deviates and must be resubmitted.
3. Delivery Risk adds a resubmittal review cycle, and P90 now misses the energization date.
4. A human gets an escalation with every source cited.

---

## 4. Core principles (non-negotiable)

1. **The LLM extracts; code decides.** Validators decide pass or fail, never the LLM.
2. **Errors are about the request. Findings are about the documents.** `deviates`, `missing`, `not_comparable` and `insufficient_data` are successful results. An error means the agent couldn't do the job at all.
3. **Every quote is verified** against the normalized parsed text, or it's dropped.
4. **Confidence comes from evidence signals,** never from the model rating itself.
5. **Never invent** vendors, models, prices, plug values, lead times or standard equivalences.
6. **When unsure,** set `needs_human_review` with a specific `review_hint` (what to check, where).
7. **No hard-coded answers or domain.** Switchgear is the tuning set only.
8. **One core, thin interfaces:** MCP and FastAPI call only `service/app_service.py`.
9. **Each specialist is callable on its own;** the full workflow is optional.
10. **The test for any addition:** does it raise accuracy or trust on the judges' examples, or does it just look like production? If it only looks like production, it waits for Round 2.

---

## 5. Key technical decisions (with reasons)

| Topic | Decision | Reason / rejected alternative |
|---|---|---|
| Stack | Python, FastAPI, official MCP Python SDK (v2), Pydantic v2 | MCP is mandatory. **The v2 SDK removed the `mcp.server.fastmcp` import path, so use the current docs** |
| LangGraph | **Only** in `workflow/` (chaining specialists plus human-review interrupt, SQLite checkpointer) | Not inside specialist logic, and no LangChain chains or loaders. If it causes trouble, swap `workflow/` for a plain Python function. Use in Round 1 depends on the user's hands-on experience (open decision) |
| Ingestion | **Docling**, with PyMuPDF for rendering highlights | Page and bounding-box provenance, tables, OCR, DOCX/XLSX, offline after model download. **Bake models into the Docker image.** Cache by `(sha256, parser_version, parser_config_hash)`. Use the standard pipeline, not the Granite VLM, in Round 1. Don't make `docling-mcp` the product |
| Rejected: Unlimited OCR (Baidu) | Not used | Needs a GPU (about 8.5 GB VRAM), is a model rather than a pipeline, and specs and datasheets are mostly digital PDFs anyway. Possible Round 2 fallback |
| Validators | First-class module: numeric, units, standards, commercial, schedule. **Four outcomes:** pass / fail / not_comparable / insufficient_data | Handles measurement basis (voltage, duration, AC/DC, test standard). `standards.yaml` is hand-curated with a source per entry. No guessed equivalences |
| Retrieval | BM25 + concept dictionary (`equivalent` vs `related_not_equivalent`) + metadata filters | Embeddings only if evals show BM25 misses evidence. No reranker in Round 1. Example: SCCR / short-time withstand / Icw are related but **not** interchangeable |
| LLM access | LiteLLM | Structured outputs, retries, cost per call. Provider still open |
| Storage | SQLAlchemy + SQLite by default, `DATABASE_URL` for Postgres (optional compose profile); local file store | Business records kept separate from the LangGraph checkpoint DB. Postgres, MinIO and Langfuse deferred to Round 2 |
| Document identity | `document_id, project_id, vendor_id, document_type, sha256, filename, version, revision_label, supersedes_document_id, page_count, parser_version, ingested_at` | Findings reference `document_id`, so Rev A findings are never shown as current |
| Errors | `Success[T]` / `Failure` envelope (discriminated on `success`), `warnings` for partial results | Error codes: UNSUPPORTED_FORMAT, PARSE_FAILED, PAGE_UNREADABLE (usually a warning), INSUFFICIENT_EVIDENCE (whole request only), INVALID_INPUT, RESOURCE_NOT_FOUND, LLM_UNAVAILABLE and TIMEOUT (retryable) |
| Evals | pytest + custom `run_eval.py` | No Ragas. Langfuse optional and off by default; JSONL traces by default |
| Run | `docker compose up` plus `make` targets | Judges must be able to run it on their own machines |

### MCP tools
`ingest_documents`, `extract_requirements`, `check_submittal_compliance`, `level_bids`, `analyze_delivery_risk` (conditional), `get_finding_evidence`, `review_package`

### Customer-value features (worth 30%)
- A "what to do now" summary at the top of every result
- Excel exports (leveling sheet, compliance matrix)
- **Draft** clarification emails to vendors for each exclusion or deviation, never sent
- Side-by-side spec and submittal pages with evidence highlighted (from Docling bounding boxes via PyMuPDF)
- A simple upload UI (FastAPI plus one static HTML page)

---

## 6. Data

- **Public:** UFGS 26 23 00 Low-Voltage Switchgear (Feb 2024) and UFGS 26 24 13 Switchboards from WBDG (US government guide specs); public manufacturer datasheets (Eaton, Siemens, Schneider). Record every URL in `data/sources/SOURCES.md`.
- **Synthetic:** bids and submittals generated with **seeded issues** and ground-truth JSON (`evals/generators/`), documented in `docs/DATASET.md`.
- **No confidential client data.**

### Eval plan
- `dev/`: switchgear tuning set.
- `heldout/`: **switchboards, untouched until final testing.** It's shown live in the video to prove there are no built-in answers.
- `blind/`: 5+ cases written by someone who hasn't seen the code.
- **Nasty cases:** exclusions in footnotes; "or approved equal"; kA / kAIC / "65,000 A"; values as ranges; tables split across pages; separately priced alternates; scope silently omitted; different voltage or duration basis; scanned pages.
- **Metrics:** per-status precision and recall, **accuracy on answered items + coverage**, invented-citation rate (target 0), cost and latency per run.

---

## 7. Domain cheat sheet

- **Spec / specification:** the engineer's requirements document, in CSI three-part format: Part 1 General (incl. §1.4 Submittals), Part 2 Products (most technical requirements), Part 3 Execution.
- **Bid:** a vendor's price and scope offer. Watch for **exclusions**, **qualifications/conditions**, **alternates**, **allowances**, price validity, and freight terms (e.g. FOB factory).
- **Bid leveling:** normalizing bids onto a common scope so they can be compared fairly.
- **Submittal:** the vendor's datasheets, drawings and test reports for what it will deliver, checked against the spec. A rejection means resubmittal, which adds a review cycle.
- **Lead time:** manufacturing plus delivery time. Note when the clock starts: **ARO** (after receipt of order) vs **after approved submittals**.
- **Switchgear vs switchboard:** different equipment classes and standards (e.g. UL 1558 for switchgear, UL 891 for switchboards; ANSI C37.20.1). Don't treat them as interchangeable.

---

## 8. Timeline (today: Dec 3)

| Day | Focus |
|---|---|
| **Dec 3** | Domain cram (~2h); download sources; **Docling spike** (time it, check tables and page numbers); freeze schemas and envelopes; scaffold; ingest + cache; synthetic data generator |
| **Dec 4** | Validators + quote verifier; requirement extraction; Compliance end to end; first eval numbers; Bid Leveling v1 |
| **Dec 5** | Harden Bid Leveling; service layer, MCP, API, UI, reports; workflow; Delivery Risk go/no-go in the evening; held-out run; README, Docker, cost/latency |
| **Dec 6** | **Code freeze by noon**; video + deck; submit hours early |

**Video (5 min):** 0:30 problem → 3:00 live chain from an MCP client and the UI → 1:00 eval table + unseen switchboard spec → 0:30 Amber fit and Round 2.
**Deck (9 slides):** Problem · User · Suite and hand-offs · Demo flow · Anti-hallucination design · Eval results · Architecture/MCP · Cost and latency · Round 2 roadmap.

---

## 9. Open decisions (ask the user)

- [ ] LLM provider and model (based on available credits)
- [ ] LangGraph in Round 1, or a plain Python workflow (depends on hands-on experience)
- [ ] Team size and owner per module
- [ ] Delivery Risk go/no-go (evening of Dec 5)
- [ ] Exact submission time and timezone

---

## 10. Things that will lose this hackathon

- A chatbot wrapper that "summarizes PDFs"
- Breadth over depth: shipping a weak agent that judges then test
- One invented model number, vendor or citation in the demo
- An LLM deciding technical pass or fail
- A setup that doesn't run on a judge's machine (GPU needs, runtime model downloads, missing env vars)
- Treating a deviation as an error
- Hard-coding the demo documents
- Spending hours evaluating new tools; **the stack is frozen**
