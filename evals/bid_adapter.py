"""Bid leveling adapter: `python -m evals.bid_adapter` scores bid scope on the dev cases.

Temporary path: ingest + the bid_leveling specialist directly, because app_service.level_bids is
not built yet. Switch to the service when it lands. Gold is never read here.
"""

import json
import sys

from evals.models import EvalInput, Prediction
from evals.run_eval import ROOT, evaluate
from procurement_core.ingest.router import IngestError, parse_document
from procurement_core.llm.client import LLMClient
from procurement_core.schemas.common import ErrorDetail, Failure, Success
from procurement_core.schemas.documents import DocumentType
from procurement_core.schemas.service import LevelBidsRequest
from procurement_core.specialists.bid_leveling.pipeline import level_bids

TOTALS = {"cost_usd": 0.0, "cost_known": True, "input_tokens": 0, "output_tokens": 0}


class CountingLLM(LLMClient):
    """Counts real requests, including retries; a cache hit counts zero."""

    requests = 0

    def complete(self, **kwargs):
        response = super().complete(**kwargs)
        if not isinstance(response, Failure):
            CountingLLM.requests += response.requests_used
        return response


def run_specialists(request: EvalInput) -> Success[Prediction] | Failure:
    records = {d.document_id: d for d in request.documents}
    documents = []
    for document_id in request.bid_document_ids:
        try:
            parsed, _, _ = parse_document(ROOT / request.files[document_id], DocumentType.BID)
        except IngestError as e:
            detail = ErrorDetail(code=e.code, message=str(e), trace_id=request.case_id)
            return Failure(error=detail)
        documents.append((records[document_id], parsed))
    before = CountingLLM.requests
    leveling = LevelBidsRequest(
        project_id=request.project_id,
        bid_document_ids=request.bid_document_ids,
        scope=request.scope,
    )
    result = level_bids(documents, CountingLLM(), leveling)
    if isinstance(result, Failure):
        return result
    comparison, _ = result
    stats = comparison.stats
    TOTALS["input_tokens"] += stats.input_tokens
    TOTALS["output_tokens"] += stats.output_tokens
    if stats.cost_usd is None:
        TOTALS["cost_known"] = False
    else:
        TOTALS["cost_usd"] += stats.cost_usd
    # The fixtures name bids after the vendor letter: vendor-a -> bid-a.
    cells = [
        c.model_copy(update={"bid_id": "bid-" + c.bid_id.removeprefix("vendor-")})
        for c in comparison.cells
    ]
    return Success(data=Prediction(cells=cells, llm_requests=CountingLLM.requests - before))


def main() -> int:
    manifest = ROOT / "evals/dev/manifest.json"
    cases = json.loads(manifest.read_text(encoding="utf-8"))["cases"]
    metrics = evaluate([manifest.parent / c for c in cases], run_specialists)
    report = {
        key: metrics[key]
        for key in (
            "cases",
            "bid_scope",
            "bid_unpriced_gaps",
            "invented_citation_rate",
            "invented_citations",
            "citations_checked",
            "llm_requests_used",
            "latency_seconds",
            "failures",
        )
    }
    report["cost_usd"] = TOTALS["cost_usd"] if TOTALS["cost_known"] else None
    report["tokens"] = {k: TOTALS[k] for k in ("input_tokens", "output_tokens")}
    print(json.dumps(report, indent=2, default=str))
    return 1 if metrics["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
