"""Install the pinned Linux x86_64 uv binary from its PyPI wheel."""

import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path


VERSION = "0.12.17"


def main():
    with urllib.request.urlopen(f"https://pypi.org/pypi/uv/{VERSION}/json", timeout=30) as resp:
        release = json.load(resp)
    wheels = [entry for entry in release["urls"] if entry["filename"].endswith(
        ("manylinux_2_17_x86_64.manylinux2014_x86_64.whl", "manylinux_2_17_x86_64.whl")
    )]
    if len(wheels) != 1:
        raise RuntimeError("Expected one manylinux x86_64 wheel")
    wheel, = wheels
    with urllib.request.urlopen(wheel["url"], timeout=60) as resp:
        data = resp.read()
    if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
        raise RuntimeError("uv wheel SHA-256 mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        path, = (name for name in archive.namelist() if name.endswith(".data/scripts/uv"))
        output = Path(sys.argv[1])
        with output.open("xb") as f:
            f.write(archive.read(path))
        output.chmod(0o755)


if __name__ == "__main__":
    main()
