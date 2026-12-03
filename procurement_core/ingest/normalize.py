"""Text normalization shared by parsing and quote checks."""

import re

_CHARS = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\u00ad": None,
        "\u200b": None,
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-"),
        **dict.fromkeys("\u2018\u2019", "'"),
        **dict.fromkeys("\u201c\u201d", '"'),
    }
)


def normalize_text(text: str) -> str:
    """Fix whitespace, line-break hyphens, ligatures and unicode dashes."""
    # ponytail: also joins real compounds split at a hyphen; CC-1 may refine this.
    text = re.sub(r"(?<=[a-z])-[ \t]*\r?\n\s*(?=[a-z])", "", text.translate(_CHARS))
    return " ".join(text.split())
