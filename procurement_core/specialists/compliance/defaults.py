"""Project measurement defaults read from the spec's own system-voltage statement."""

import re
from dataclasses import dataclass

from procurement_core.schemas.documents import ParsedDocument
from procurement_core.schemas.requirements import MeasurementBasis

# A wye system voltage such as "480Y/277 V" names the distribution system, not one rating.
_SYSTEM = re.compile(r"(?<![\d.])(\d{3,5})Y/\d{2,5}\s*(?:V|volts?)\b", re.I)
_HERTZ = re.compile(r"(?<![\d.])(\d{2,3})\s*(?:Hz|hertz)\b", re.I)


@dataclass(frozen=True)
class ProjectDefaults:
    basis: MeasurementBasis
    source: str  # where the spec states it, for review hints


def from_spec(spec: ParsedDocument) -> ProjectDefaults | None:
    """Return the one system voltage (and frequency stated with it), or None if not exactly one.

    Two different system voltages mean the spec covers several systems, so nothing is assumed.
    """
    places = [(p.page, line) for p in spec.pages for line in p.normalized_text.splitlines()]
    places += [(None, line) for b in spec.blocks for line in b.text.splitlines()]
    found = [(page, line, float(m)) for page, line in places for m in _SYSTEM.findall(line)]
    if len({volts for *_, volts in found}) != 1:
        return None
    page, line, volts = found[0]
    hertz = {float(h) for _, text, _ in found for h in _HERTZ.findall(text)}
    where = f"spec page {page}" if page else "the spec"
    return ProjectDefaults(
        basis=MeasurementBasis(
            voltage_v=volts, frequency_hz=hertz.pop() if len(hertz) == 1 else None
        ),
        source=f"{where}: '{' '.join(line.split())[:120]}'",
    )
