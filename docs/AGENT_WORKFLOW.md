# AGENT_WORKFLOW.md — Using Claude Code + Codex together in Orca

> How to split the Switchyard build across two coding agents running in parallel Orca worktrees, without them breaking each other's work.

---

## 1. The core idea

Orca runs each agent in its **own git worktree**, meaning its own folder and branch. So the agents never edit the same files at the same time. You are the **tech lead and merger**: you assign lanes, review diffs in Orca, and merge to `main`.

**Three rules make this work:**

1. **Contracts first, in sequence.** Schemas, envelopes, config and folder layout are built *once* on `main` before any parallel work starts. Both agents then build against the same frozen contracts.
2. **Folder ownership.** Each lane owns specific folders. An agent never edits another lane's folders. If it needs a schema change, it **stops and asks you**.
3. **Small merges, often.** Merge each lane to `main` at least twice a day, and have every other lane rebase afterwards. `main` must always run.

**Don't run more than 2–3 agents at once.** Your review time is the bottleneck, not the agents.

---

## 2. Who does what

| | Claude Code | Codex | You |
|---|---|---|---|
| Strength used | Multi-file reasoning, LLM pipelines, integration | Well-specified, bounded modules; tests; UI; infra | Domain judgment, data, review, final decisions |
| Owns | `ingest/`, `evidence/`, `retrieval/`, `llm/`, `specialists/`, `service/`, `workflow/` | `validators/` (+tests), `evals/`, `storage/`, `reports/`, `interfaces/`, Docker/Makefile/README | `schemas/` changes (approve), `standards.yaml`, `concepts.yaml`, `data/sources/`, go/no-go calls, video, deck |

**Cross-review:** every lane's diff is reviewed by the *other* agent before merging (prompt in §6). Neither agent grades its own work.

---

## 3. Shared instruction files (set up in Phase 0)

- **`AGENTS.md`**: the single source of truth for rules (Codex reads this file).
- **`CLAUDE.md`**: contains `@AGENTS.md` (Claude Code imports the file) plus anything Claude-specific.
- Both point to `CONTEXT.md` and `ARCHITECTURE.md`.

Edit the rules in one place, and both agents follow the same ones.

---

## 4. Lane plan

### Phase 0: contracts (sequential, Claude Code on `main`, ~2–3 h, Dec 3)
Scaffold, pinned `pyproject.toml`, `AGENTS.md` + `CLAUDE.md`, all of `schemas/` (incl. envelopes and error codes), `config.py`, empty module stubs with signatures, and the Docling spike script.
**Gate:** you review the schemas carefully. After merging, `schemas/` is frozen unless you approve a change.

### Wave 1 (Dec 3 afternoon → night), in parallel
| Lane | Agent | Branch | Task |
|---|---|---|---|
| CC-1 | Claude Code | `lane/ingest` | `ingest/` (Docling parser, tabular, text input, normalize, cache) + `evidence/verify.py` |
| CX-1 | Codex | `lane/evals-data` | `evals/generators/` (synthetic submittals and bids with seeded issues + ground-truth JSON) + `run_eval.py` skeleton |
| CX-2 | Codex | `lane/validators` | `validators/` numeric, units, schedule, commercial, standards loader + thorough unit tests |

### Wave 2 (Dec 4)
| Lane | Agent | Branch | Task |
|---|---|---|---|
| CC-2 | Claude Code | `lane/requirements` | `llm/client.py`, `retrieval/`, `specialists/requirements_extractor/` |
| CC-3 | Claude Code | `lane/compliance` | `specialists/compliance/` + `evidence/confidence.py`; first eval numbers |
| CX-3 | Codex | `lane/storage-reports` | `storage/` + `reports/` (Excel, PyMuPDF highlights, **template-based** draft emails, summary) |

### Wave 3 (Dec 5)
| Lane | Agent | Branch | Task |
|---|---|---|---|
| CC-4 | Claude Code | `lane/bids` | `specialists/bid_leveling/` |
| CC-5 | Claude Code | `lane/service-workflow` | `service/app_service.py`, `workflow/`, `specialists/delivery_risk/` (conditional) |
| CX-4 | Codex | `lane/interfaces` | `interfaces/mcp_server/`, `interfaces/api/` + static UI (built against the service interface from Phase 0) |
| CX-5 | Codex | `lane/ship` | Dockerfile (bake Docling models), compose, Makefile, README draft, `docs/COST_LATENCY.md` |

### One-time fan-out (optional, once the eval harness works)
For the hardest prompt (the requirement extractor or the compliance judge), give the *same task* to both agents in separate worktrees. Run `make eval` on both and merge whichever scores better. Don't do this more than once; it doubles your review load.

---

## 5. Your own tasks (agents can't do these)

- [ ] Save the brief as `docs/HACKATHON_BRIEF.md`; add `CONTEXT.md` and `ARCHITECTURE.md` to the repo root
- [ ] Decide the open questions (CONTEXT.md §9) **before** Phase 0
- [ ] Domain cram (~2 h): UFGS 26 23 00 Part 2 + §1.4; one switchgear datasheet; bid-leveling terms
- [ ] Download sources into `data/sources/` and fill in `SOURCES.md`; **don't open the held-out switchboard spec in detail**
- [ ] Hand-curate `standards.yaml` and review `concepts.yaml` (each entry with a source)
- [ ] Ask a friend to write 5+ blind test cases
- [ ] Review every diff in Orca; merge; resolve conflicts
- [ ] Delivery Risk go/no-go, evening of Dec 5
- [ ] Video and deck on Dec 6

Watch Orca's usage panel. When one agent is close to its limit, give review or test tasks to the other one.

---

## 6. Prompts

### 6.1 Phase 0 kickoff (Claude Code, on `main`)

```
You are starting the Switchyard project for the Kaya AI Grand Challenge (Track 03).

Read these first, fully: CONTEXT.md, ARCHITECTURE.md, docs/HACKATHON_BRIEF.md, AGENT_WORKFLOW.md.

Before writing any code:
1. Summarize your understanding of the project in 10 lines or fewer.
2. Ask me every clarifying question you have, including the open decisions in CONTEXT.md §9 that I haven't answered. Do not assume answers to anything that isn't stated in these files; ask me.

After I answer, do Phase 0 only (AGENT_WORKFLOW.md §4):
- Create AGENTS.md (shared rules for Claude Code and Codex: the 10 core principles from CONTEXT.md §4, the folder-ownership table, branch/merge rules, "ask before assuming," and a definition of done) and CLAUDE.md that imports it with @AGENTS.md.
- Scaffold the full folder tree from ARCHITECTURE.md §5 with stub modules that have typed signatures and docstrings but no logic.
- pyproject.toml with exact pinned versions (uv). Check the current MCP Python SDK v2 docs for import paths; the old mcp.server.fastmcp path is gone.
- Implement all of procurement_core/schemas/ completely (ARCHITECTURE.md §6–7), including the Success[T]/Failure envelopes, Warning, ErrorCode, and DocumentRecord.
- Define the service interface (method signatures only) in service/app_service.py so the interfaces lane can build against it.
- config.py with pydantic-settings and .env.example.
- scripts/docling_spike.py: convert one PDF, print page count, tables found, a sample of elements with page numbers and bounding boxes, and elapsed seconds.
- Unit tests for the schemas and envelopes.

Definition of done: `uv run pytest` passes, `ruff` is clean, and the tree matches ARCHITECTURE.md. Then stop and give me a summary of every file created and any deviations from ARCHITECTURE.md, with reasons.
```

### 6.2 Lane prompt template (for either agent)

```
You are working on lane <LANE-ID> in your own git worktree on branch <branch>.

Read first: AGENTS.md, CONTEXT.md, ARCHITECTURE.md (especially §<sections>).

Scope: you may only create or edit files under: <folders>. Do not modify procurement_core/schemas/. If you believe a schema change is needed, stop and tell me why instead of making it.

Task: <task description>

Constraints:
- Follow every rule in AGENTS.md. In particular: the LLM extracts, code decides; findings are never errors; never invent values or sources.
- If any requirement is ambiguous or missing from the docs, ask me before assuming.

Definition of done:
- <specific checks>
- `uv run pytest` passes for your folders; ruff is clean.
- Finish with a short summary: what you built, what you couldn't do, open questions, and anything other lanes need to know.
```

### 6.3 First-wave lane tasks (paste into the template)

**CC-1 (Claude Code): `ingest/` + `evidence/verify.py`** — ARCHITECTURE.md §5, §6, §8.2 step 3
Docling parser producing pages, text blocks, tables (with row/column references), bounding boxes and section paths. Tabular reader for xlsx/csv bids; plain-text/email input. `normalize.py` (whitespace, hyphenated line breaks, ligatures, unicode dashes). Parse cache keyed by (sha256, parser_version, parser_config_hash). Unreadable pages become a PAGE_UNREADABLE warning, never a crash. `verify.py` checks that a quote exists in the normalized text of a given document and page.
*Done when:* it runs on the UFGS 26 23 00 PDF and one datasheet; tests cover normalization edge cases and quote verification (true and false cases); the second run on the same file hits the cache.

**CX-1 (Codex): synthetic eval data** — ARCHITECTURE.md §13, CONTEXT.md §6
Generators that produce submittal PDFs and bid documents (PDF and xlsx) from a parameter file, with **seeded issues** (wrong rating, different voltage basis, missing feature, exclusion in a footnote, unit variants, value ranges, a table split across pages, an omitted scope item, a separately priced alternate), plus a ground-truth JSON per case matching the schemas. `run_eval.py` skeleton that loads cases and prints per-status precision and recall, accuracy on answered items, coverage, and invented-citation rate (the specialist calls can be stubbed for now).
*Done when:* `make eval-data` generates at least 12 dev cases; every seeded issue is recorded in the ground truth; `docs/DATASET.md` explains how it was built.

**CX-2 (Codex): `validators/`** — ARCHITECTURE.md §5, §7 (ValidationResult), CONTEXT.md §5
numeric (min, max, range, tolerance), units (pint; kA / kAIC / "65,000 A"; AC/DC; voltage and duration basis → `not_comparable` when the basis differs), schedule (date math; ARO vs after approved submittals), commercial (price validity, freight terms), and a standards loader that only returns a match on an exact or curated entry, otherwise `insufficient_data` with a reason. Every function returns ValidationResult with one of the four outcomes and a plain-English reason.
*Done when:* there are at least 40 unit tests, including tricky basis mismatches; no function ever returns pass or fail when the basis differs.

### 6.4 Cross-review prompt (other agent, before merge)

```
Review the diff on branch <branch> against main. Read AGENTS.md first.

Report, in order of severity:
1. Violations of the core principles (LLM deciding pass/fail, findings returned as errors, unverified quotes, invented values, hard-coded demo data).
2. Bugs and missing edge cases, with the exact file and line.
3. Edits outside the lane's allowed folders.
4. Missing tests.

Do not change any code. List the findings only.
```

Then give the findings to the lane's owner agent to fix, and merge only after that.

---

## 7. Merge checklist

- [ ] Cross-review findings fixed
- [ ] `uv run pytest` passes on the merged result
- [ ] `make eval` runs (once it exists) and the numbers didn't drop
- [ ] No edits to `schemas/` without your approval
- [ ] Other active lanes told to rebase onto `main`
