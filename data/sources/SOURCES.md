# Sources

Checked 2026-12-03. Run `uv run python scripts/fetch_sources.py` to download the files marked
"script" into `data/sources/downloads/` (not committed).

| File | Publisher | URL | Get it by | In Git |
|---|---|---|---|---|
| `UFGS 26 23 00.pdf` (Feb 2024) | US DoD, via WBDG | https://www.wbdg.org/FFC/DOD/UFGS/UFGS%2026%2023%2000.pdf | committed | yes, US government document |
| `s12-switchgear.pdf` (Type WL, low voltage) | Siemens Canada | https://assets.new.siemens.com/siemens/assets/api/uuid:bd47425b-6eb3-4f6f-a8f1-e3b2c96f9dd1/s12-switchgear.pdf | script | no, copyrighted |

The Siemens and UFGS links were checked by SHA-256 against the local copies.
The held-out spec (UFGS 26 24 13) is deliberately not listed for download yet.
