#!/usr/bin/env python3
"""Extract the artifacts tools/gate-host.sh printed into a gate log. usage: unpack-export.py <log> <dest>"""
import base64, io, sys, tarfile
from pathlib import Path
text = Path(sys.argv[1]).read_text(errors="replace")
b = text.index("=====HWB-EXPORT-BEGIN")
payload = text[b:].split("\n", 2)[1]
dest = Path(sys.argv[2]); dest.mkdir(parents=True, exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(base64.b64decode(payload)), mode="r:gz") as t:
    t.extractall(dest, filter="data")
print("extracted to", dest)
