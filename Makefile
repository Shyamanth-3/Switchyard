.PHONY: setup models test lint eval eval-data sources spike mcp mcp-http api demo docker
setup:
	uv sync --locked
models:
	uv run docling-tools models download layout tableformer rapidocr --rapidocr-backend-lang onnxruntime:ch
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
mcp-http:
	uv run python -m interfaces.mcp_server.server --transport streamable-http
api:
	uv run uvicorn --factory interfaces.api.main:create_app
demo: api
docker:
	docker compose up --build
