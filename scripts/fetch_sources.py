"""Download the public source PDFs that cannot be committed."""

import hashlib
import sys
import urllib.request
from pathlib import Path

DEST = Path(__file__).resolve().parents[1] / "data" / "sources" / "downloads"
# filename: (url, sha256). Keep in step with data/sources/SOURCES.md.
SOURCES = {
    "s12-switchgear.pdf": (
        "https://assets.new.siemens.com/siemens/assets/api/"
        "uuid:bd47425b-6eb3-4f6f-a8f1-e3b2c96f9dd1/s12-switchgear.pdf",
        "e6b0abbf8ab56563a678d1456852c47cc1f8c3dbc9baa74010fe2e689a11b5e8",
    ),
}


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    failed = False
    for name, (url, expected) in SOURCES.items():
        target = DEST / name
        try:
            if target.exists():
                data = target.read_bytes()
            else:
                request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(request, timeout=90) as response:
                    data = response.read()
        except OSError as error:
            print(f"FAILED {name}: {error}")
            failed = True
            continue
        if hashlib.sha256(data).hexdigest() != expected:
            print(f"FAILED {name}: checksum differs; the publisher may have changed the file")
            failed = True
            continue
        if not target.exists():
            target.write_bytes(data)
        print(f"OK {name}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
