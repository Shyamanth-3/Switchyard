.PHONY: setup test lint eval eval-data sources spike mcp api demo
setup:
	uv sync --locked
test:
	uv run pytest
lint:
	uv run ruff check .
eval:
	uv run --group eval python -m evals.run_eval
eval-data:
	uv run --group eval python -m evals.generators
sources:
	uv run python scripts/fetch_sources.py
spike:
	uv run python scripts/docling_spike.py "data/sources/UFGS 26 23 00.pdf"
mcp:
	uv run python -m interfaces.mcp_server.server
api:
	uv run uvicorn --factory interfaces.api.main:create_app
demo: api
