import pytest

from procurement_core.ingest.csi import Line, build_blocks, number_heading, remove_notes
from procurement_core.ingest.normalize import normalize_text, strip_footnotes, strip_marks
from procurement_core.ingest.text_input import parse_text

STARS = "*" * 74


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" a \t b\r\n c\u00a0d ", "a b\nc d"),
        ("switch-\n gear", "switchgear"),
        ("3-\nphase", "3-phase"),
        ("5\u201310 \u2212 \u2014", "5-10 - -"),
        ("e\ufb03cient \ufb01t", "efficient fit"),
        ("soft\u00adhyphen\u200b", "softhyphen"),
        ("100\u2461 kA", "100 kA"),
        ("100\u00b2 kA", "100 kA"),
        ("2 x10\u00b3 A", "2 x10\u00b3 A"),
        ("mm\u00b2", "mm\u00b2"),
        ("\u2460 Maximum", "\u2460 Maximum"),
    ],
)
def test_normalize(raw, expected):
    assert normalize_text(raw) == expected


def test_footnote_letters_need_proof():
    assert strip_footnotes("100b", {"b"}) == ("100", ["b"])
    assert strip_footnotes("100 c kA", {"c"}) == ("100 kA", ["c"])
    assert strip_footnotes("100a 40c Type 2B") == ("100a 40c Type 2B", [])
    assert strip_footnotes("100\u2461\u2462")[1] == ["\u2461", "\u2462"]


def test_marks_on_known_words():
    marks = [("F", "a"), ("(508)", "a"), ("100", "b")]
    assert strip_marks("F a", marks) == ("F", ["a"])
    assert strip_marks("20.00 (508) a", marks) == ("20.00 (508)", ["a"])
    assert strip_marks("1100b 100 c", marks) == ("1100b 100 c", [])


def test_notes_removed_across_pages_and_brackets():
    text = ["1.1   KEEP", f"] {STARS}", "NOTE: Choose", "SECTION 26 23 00  Page 3", "more", STARS]
    out = remove_notes([Line(t) for t in [*text, "body"]])
    assert [x.text for x in out] == ["1.1   KEEP", "]", "SECTION 26 23 00  Page 3", "body"]


def test_unclosed_note_does_not_eat_the_spec():
    text = [STARS, "NOTE: one", "2.1   PRODUCTS", "100 kA", STARS, "NOTE: two", STARS, "end"]
    assert [x.text for x in remove_notes([Line(t) for t in text])] == [
        "2.1   PRODUCTS",
        "100 kA",
        "end",
    ]


def test_sections():
    lines = ["PART 2   PRODUCTS", "2.2   SWITCHGEAR", "[2.2.1   Ratings", "a.  65 kA", "b.  480 V"]
    lines += ["2.1   Earlier Paragraph", "3.5   Other Part"]
    blocks = build_blocks([Line(t) for t in lines])
    assert [b.section_number for b in blocks] == [None, "2.2", "2.2.1", "2.2.1", "2.2.1"]
    assert blocks[3].section_path == "PART 2 PRODUCTS > 2.2 SWITCHGEAR > 2.2.1 Ratings"
    assert [b.paragraph_index for b in blocks] == list(range(5))
    assert number_heading("2.2 kV of insulation") is None
    assert number_heading("2.5 Feet from the wall") is None


def test_plain_text():
    blocks = parse_text("Price: 5 USD\nnet 30\n\nExcludes freight.").blocks
    assert [b.text for b in blocks] == ["Price: 5 USD\nnet 30", "Excludes freight."]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("PART 2   PRODUCTS\n\n2.1   BUS\n", "PART 2 PRODUCTS\n\n2.1 BUS\n"),
        ("see the non-\na. item", "see the non-\na. item"),
        ("ends with low-\n2.2.1 Ratings", "ends with low-\n2.2.1 Ratings"),
        ("5-\n10 A", "5-10 A"),
        ("(a)  one\n(b)  two", "(a) one\n(b) two"),
    ],
)
def test_line_breaks_stay(raw, expected):
    assert normalize_text(raw) == expected
