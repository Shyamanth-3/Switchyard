# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13.12 AS uv
FROM python:3.11-slim

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    DOCLING_CACHE_DIR=/opt/docling \
    LITELLM_OFFLINE_MODE=True \
    HF_HUB_DISABLE_TELEMETRY=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 libgl1 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Keep the lockfile's torch versions and use their CPU wheels for the local demo.
RUN --mount=type=cache,target=/root/.cache/uv python - <<'PY'
import subprocess
import tomllib
from pathlib import Path

packages = tomllib.loads(Path("uv.lock").read_text())["package"]
torch = {"torch", "torchvision"}
sync = ["uv", "sync", "--locked", "--no-default-groups", "--no-install-project"]
cpu_wheels = []
for package in packages:
    name = package["name"]
    if name in torch:
        cpu_wheels.append(f"{name}=={package['version']}+cpu")
    if name in torch | {"triton"} or name.startswith(("nvidia-", "cuda-")):
        sync.extend(["--no-install-package", name])
subprocess.run(sync, check=True)
subprocess.run([
    "uv", "pip", "install", "--no-deps",
    "--index-url", "https://download.pytorch.org/whl/cpu", *cpu_wheels,
], check=True)
PY
RUN docling-tools models download layout tableformer rapidocr \
    --rapidocr-backend-lang onnxruntime:ch --output-dir /opt/docling/models

ENV HF_HUB_OFFLINE=1
COPY procurement_core ./procurement_core
COPY interfaces ./interfaces
# Swagger UI assets are fetched at build time so /docs works in an offline browser.
RUN python -c "from pathlib import Path; from urllib.request import urlretrieve; d = Path('interfaces/api/static/swagger'); d.mkdir(); base = 'https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.32.5/'; [urlretrieve(base + f, d / f) for f in ('swagger-ui-bundle.js', 'swagger-ui.css')]"
RUN --network=none python -c "from procurement_core.ingest.docling_parser import load_models; load_models()"

EXPOSE 8000
CMD ["uvicorn", "--factory", "interfaces.api.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
