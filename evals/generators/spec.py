"""Resolve the local guide specification using a reviewed, source-bound edit list."""

import hashlib
import re
from pathlib import Path

import pymupdf


def source_body(source: Path) -> str:
    with pymupdf.open(source) as pdf:
        text = "\n".join(
            re.sub(r"SECTION 26 23 00  Page \d+\s*", "", page.get_text()) for page in pdf
        )
    text = re.sub(r"\*{10,}\s*NOTE:.*?\*{10,}", "", text, flags=re.S)
    return text[
        text.index("PART 1   GENERAL", text.index("-- End of Section Table of Contents --")) :
    ]


def bracket_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    depth = 0
    start = 0
    for i, char in enumerate(text):
        if char == "[":
            if depth == 0:
                start = i
            depth += 1
        elif char == "]":
            depth -= 1
            if depth < 0:
                raise ValueError("Unbalanced source brackets")
            if depth == 0:
                spans.append((start, i + 1))
    if depth:
        raise ValueError("Unbalanced source brackets")
    return spans


def build_spec(source: Path, choices: dict, destination: Path) -> str:
    if hashlib.sha256(source.read_bytes()).hexdigest() != choices["source_sha256"]:
        raise ValueError("Source changed: review spec choices before regenerating")
    text = source_body(source)
    spans = bracket_spans(text)
    edits = choices["bracket_choices"]
    if len(spans) != len(edits):
        raise ValueError("Choice count does not match source")
    for (start, end), edit in reversed(list(zip(spans, edits, strict=True))):
        if text[start:end] != edit["source"]:
            raise ValueError("Choice text does not match source")
        text = text[:start] + edit["selected"] + text[end:]
    for edit in choices["project_edits"]:
        if text.count(edit["source"]) != 1:
            raise ValueError(f"Project edit must match once: {edit['reason']}")
        text = text.replace(edit["source"], edit["selected"])
    if re.search(r"[\[\]]|_{3,}|NOTE:", text):
        raise ValueError("Unresolved guide-spec content")
    text = (
        "Project Alpha - 480 V Data Center\n"
        "Project specification - synthetic demonstration only\n\n" + text
    )
    text = re.sub(r"\n{3,}", "\n\n", text)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "project_alpha_spec.txt").write_text(text, encoding="utf-8")
    log = [
        "# Project Alpha specification choices",
        "",
        "## Needs review",
        "",
        *[f"- {item}" for item in choices["needs_review"]],
        "",
        "## Provenance and authority",
        "",
        f"Local source: `data/sources/UFGS 26 23 00.pdf`; SHA-256 `{choices['source_sha256']}`.",
        "The user confirmed the electrical/construction/feature profile and authorized consistent",
        "administrative choices, with uncertain choices recorded for later review.",
        "All spec-writer NOTE blocks and the source table of contents are removed.",
        "Unbracketed source requirements remain except for the explicit edits below.",
        "No held-out source or manufacturer PDF was opened or used.",
        "",
        "## Bracket choices (source order, zero-based IDs)",
        "",
        "An empty selection deletes the option, including every nested option inside it.",
        "For retained nested groups the selected text records the complete resolved result.",
        "",
    ]
    for i, edit in enumerate(edits):
        original = " ".join(edit["source"].split())
        selected = " ".join(edit["selected"].split()) or "DELETE (including nested options)"
        log.extend(
            [f"### Choice {i}", "", f"Source: `{original}`", "", f"Selection: {selected}", ""]
        )
    log.extend(["## Project edits, including SYNTHETIC additions", ""])
    for edit in choices["project_edits"]:
        log.extend(
            [
                f"### {edit['reason']}",
                "",
                "Before:",
                "",
                edit["source"],
                "",
                "After:",
                "",
                edit["selected"],
                "",
            ]
        )
    (destination / "spec_choices.md").write_text("\n".join(log), encoding="utf-8")
    return text
