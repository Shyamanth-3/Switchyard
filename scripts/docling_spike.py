"""Time Docling on the first pages of a PDF: no OCR, fast tables, local models only.

First run: uv run docling-tools models download layout tableformer
"""

import argparse
import time
from pathlib import Path

PROCESS_START = time.perf_counter()

from docling.datamodel.base_models import InputFormat  # noqa: E402
from docling.datamodel.pipeline_options import (  # noqa: E402
    PdfPipelineOptions,
    TableFormerMode,
    TableStructureOptions,
)
from docling.datamodel.settings import settings  # noqa: E402
from docling.document_converter import DocumentConverter, PdfFormatOption  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument("--sample", type=int, default=15)
    parser.add_argument("--models", type=Path, default=settings.cache_dir / "models")
    args = parser.parse_args()
    if not args.pdf.is_file():
        parser.error(f"file not found: {args.pdf}")
    if not args.models.is_dir():
        parser.error("models missing; run: uv run docling-tools models download layout tableformer")
    print(f"import:  {time.perf_counter() - PROCESS_START:.1f} s", flush=True)

    settings.debug.profile_pipeline_timings = True
    options = PdfPipelineOptions(
        artifacts_path=args.models,
        do_ocr=False,
        table_structure_options=TableStructureOptions(mode=TableFormerMode.FAST),
    )
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )
    start = time.perf_counter()
    converter.initialize_pipeline(InputFormat.PDF)
    print(f"load:    {time.perf_counter() - start:.1f} s", flush=True)

    start = time.perf_counter()
    result = converter.convert(args.pdf, page_range=(1, args.pages))
    elapsed = time.perf_counter() - start
    document = result.document

    print(f"status:  {result.status}")
    print(f"pages:   {len(document.pages)}")
    print(f"tables:  {len(document.tables)}")
    print(f"convert: {elapsed:.1f} s, {elapsed / max(len(document.pages), 1):.2f} s per page")
    print("stages:")
    for name, item in sorted(result.timings.items()):
        print(f"  {name}: {sum(item.times):.2f} s over {item.count}")

    shown = 0
    for item, _level in document.iterate_items():
        if shown >= args.sample:
            break
        if not item.prov:
            continue
        prov, box = item.prov[0], item.prov[0].bbox
        text = " ".join(getattr(item, "text", "").split())[:70]
        line = (
            f"p{prov.page_no} {item.label} [{box.l:.0f},{box.t:.0f},{box.r:.0f},{box.b:.0f}] "
            f"{box.coord_origin.value}: {text}"
        )
        print(line.encode("ascii", "replace").decode())
        shown += 1


if __name__ == "__main__":
    main()
