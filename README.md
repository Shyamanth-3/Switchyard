# Switchyard

Procurement agents that check vendor submittals against a spec and compare bids, with a source
for every answer.

**Status:** Phase 0. The shared data formats are done; the agents are not built yet.

## Setup

Needs Python 3.11 and [uv](https://docs.astral.sh/uv/).

1. `uv sync --locked`
2. Copy `.env.example` to `.env`.
3. Set `LLM_MODEL` and `GEMINI_API_KEY` (free from Google AI Studio). For another provider, set
   `LLM_API_KEY` instead.

`LLM_MODEL` takes any LiteLLM model name. Two examples:

| Provider | `LLM_MODEL` | Note |
|---|---|---|
| Gemini (default choice) | `gemini/<model-name>` | Free tier has request limits; set yours in `.env` |
| Anthropic | `anthropic/claude-haiku-5-5` | Alternative; put the key in `LLM_API_KEY` |

Neither has been tested with Switchyard yet.

## Commands

| Make | Plain command | Works now |
|---|---|---|
| `make setup` | `uv sync --locked` | yes |
| `make test` | `uv run pytest` | yes |
| `make lint` | `uv run ruff check .` | yes |
| `make sources` | `uv run python scripts/fetch_sources.py` | yes |
| none | `uv run docling-tools models download layout tableformer` | yes; run before the spike |
| `make spike` | `uv run python scripts/docling_spike.py "data/sources/UFGS 26 23 00.pdf"` | yes |
| `make eval` | `uv run python -m evals.run_eval` | no |
| `make eval-data` | `uv run python -m evals.generators` | no |
| `make mcp` | `uv run python -m interfaces.mcp_server.server` | no |
| `make api`, `make demo` | `uv run uvicorn --factory interfaces.api.main:create_app` | no |

Sources are listed in [SOURCES.md](data/sources/SOURCES.md).

## Known limitations

- **Word files:** automatic paragraph numbers are lost. Numbers typed as text are kept.
- **Excel files:** a currency symbol that comes only from cell formatting is lost. The amount is kept.
- **Table labels without numbers:** a value under a word label such as "Mechanical" or
  "Electrical" is not matched to that label.
- **A row cut by a page break:** joined tables are linked across pages, but one row split in half
  is not put back together.
- **"AWG 102"-style values:** when a wire size and a number run together, ingest does not decide
  which is which. A reviewer checks it.
