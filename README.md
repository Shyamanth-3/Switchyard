# Switchyard

Switchyard is a set of procurement specialists for Kaya AI Track 03. It extracts atomic
requirements from CSI specifications, checks vendor submittals against those requirements,
and compares bids on a common scope. The browser and MCP call the same Python service.
Results carry source quotes, confidence, suggested actions, and specific review prompts.

## Run

Copy `.env.example` to `.env`. Set `GEMINI_API_KEY` to use the example's primary model.
Set `GROQ_API_KEY` to use its fallback, or clear `LLM_FALLBACK_MODELS`.
The UI, ingestion and result retrieval are available before a provider key is configured.

**Docker**. With Docker Desktop or Docker Engine running, use `docker compose up --build`.
The image downloads layout, table and OCR weights during the build and checks model loading with
networking disabled. The image uses CPU builds of the locked PyTorch versions.
Compose keeps originals, parser caches, traces and JSON run results in
a local named volume. LLM calls still require network access.

**uv on Windows, macOS or Linux**. Use Python 3.11 and [uv](https://docs.astral.sh/uv/).
To set up the environment file, use `Copy-Item .env.example .env` in PowerShell or
`cp .env.example .env` in a POSIX shell. Run the setup and model download once:

```sh
uv sync --locked
uv run docling-tools models download layout tableformer rapidocr --rapidocr-backend-lang onnxruntime:ch
```

Then start the app with `uv run uvicorn --factory interfaces.api.main:create_app` or `make api`.
Both Docker and uv serve the browser at <http://localhost:8000/> and Swagger at
<http://localhost:8000/docs>.

For a browser smoke test, upload `data/demo_project/project_alpha_spec.pdf` and
`evals/dev/02-wrong-rating/submittal.pdf`. Add `bid_a.pdf` and `bid_b.xlsx` from the
same eval case and enter a submittal vendor ID to run the full package. Start with the
actions and warnings above the findings table.

## MCP client setup

Connect using Streamable HTTP at `http://localhost:8000/mcp`. Use `make mcp-http` for
the standalone server on port 8001.

For a client that launches a stdio server, replace the directory in this example with the
absolute path to this checkout. Use the absolute path to `uv` if your client does not inherit
the shell's PATH.

```json
{
  "mcpServers": {
    "switchyard": {
      "command": "uv",
      "args": ["--directory", "C:/path/to/Switchyard", "run", "python", "-m", "interfaces.mcp_server.server"]
    }
  }
}
```

The tools are `ingest_documents`, `extract_requirements`, `check_submittal_compliance`,
`level_bids`, `get_finding_evidence` and `review_package`. Use the same project ID across calls.
Submit inline text in either transport. Stdio also accepts paths on the server machine.
For HTTP binary uploads, call `POST /documents/upload` and use the returned IDs.
The package tool accepts registered IDs and runs requirements, compliance and bid leveling.
On startup, Docling loads model weights. The first parse can wait for that initialization.

Tool results include JSON `structuredContent` and a text copy for older clients. Request
failures carry a code, retryability and a trace ID. `isError` is true for a Failure envelope.
The SDK handles malformed MCP messages at the protocol level. The HTTP API returns envelopes
for document operations and streams successful downloads as files.

## Models and environment

The example uses `gemini/gemini-3.1-flash-lite` for structured extraction with
`groq/openai/gpt-oss-120b` as a fallback. To swap models, set `LLM_MODEL` to your provider's
LiteLLM model ID and configure its key. Docling uses Heron layout, TableFormer table
structure recognition and RapidOCR with ONNX Runtime. PyMuPDF handles digital PDF text and tables.

| Variables | Purpose |
|---|---|
| `LLM_MODEL`, `LLM_FALLBACK_MODELS` | Primary and comma-separated fallback LiteLLM model IDs |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `LLM_API_KEY`, `LLM_API_BASE` | Provider keys, optional generic key and custom base URL |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_VALIDATION_RETRIES` | Timeouts and request/response retry budgets |
| `LLM_REQUESTS_PER_MINUTE`, `LLM_REQUESTS_PER_DAY`, `COMPLIANCE_BATCH_SIZE` | Optional local quota caps and compliance batch size |
| `LLM_CACHE_ENABLED`, `LLM_CACHE_DIR` | Reuse validated extraction responses. Disable for final evals |
| `FILES_DIR`, `CACHE_DIR`, `TRACES_DIR` | Original files and metadata, parser cache, and trace locations |
| `DOCLING_CACHE_DIR` | Optional Docling cache root. Models are stored in its `models/` subdirectory |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | Optional trace exporter settings |

Successful runs are saved in `data/runs/<run_id>.json`. Run the local interface on loopback
with a single app process.

## Commands

| Make target | Plain command for Windows and other platforms |
|---|---|
| `make setup` | `uv sync --locked` |
| `make models` | `uv run docling-tools models download layout tableformer rapidocr --rapidocr-backend-lang onnxruntime:ch` |
| `make api`, `make demo` | `uv run uvicorn --factory interfaces.api.main:create_app` |
| `make mcp` | `uv run python -m interfaces.mcp_server.server` |
| `make mcp-http` | `uv run python -m interfaces.mcp_server.server --transport streamable-http` |
| `make docker` | `docker compose up --build` |
| `make test` | `uv run pytest` |
| `make lint` | `uv run ruff check .` |
| `make sources` | `uv run python scripts/fetch_sources.py` |
| `make eval-data` | `uv run python -m evals.generators` |
| `make eval` | `uv run python -m evals.run_eval` |

## Current limitations

- Compliance and bid leveling have separate integration branches. Their current stubs return
  explicit abstentions with human-review prompts.
- The Excel links appear when report writers produce files. PDF page highlights also depend on
  the report lane. Clarification drafts and delivery-risk analysis are pending.
- The browser checks one submittal vendor at a time. MCP and the package API accept multiple
  vendor groups. Human decisions are recorded separately from the original automated findings.
- Word's automatic paragraph numbers and Excel currency symbols supplied only by cell
  formatting can be lost during parsing. OCR citations require human review.
- **Table labels without numbers:** a value under a word label such as "Mechanical" or
  "Electrical" is not matched to that label.
- **A row cut by a page break:** joined tables are linked across pages, but one row split in half
  is not put back together.
- **"AWG 102"-style values:** when a wire size and a number run together, ingest does not decide
  which is which. A reviewer checks it.
- **Word/HTML timeout:** a Word or HTML parse stops waiting after 180 s, but the stuck parse keeps
  running in the background until it finishes.
- **Docling concurrency:** Word/HTML parsing runs outside the parser lock, so a timed-out parse can
  overlap the next Docling parse, which is not thread-safe.

## Data and evaluation

The tuning set uses the public UFGS 26 23 00 guide spec and the Siemens Type WL datasheet.
The Project Alpha spec selects guide-spec options for the demo. Generated bids and
submittals contain seeded issues with labeled outcomes. The switchboard spec is held out.
[Source inventory](data/sources/SOURCES.md) · [Dataset notes](docs/DATASET.md)

- Cost and latency per run · TODO
- Evaluation results, coverage, and citation accuracy · TODO
