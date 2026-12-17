#!/usr/bin/env python3
"""Extract the artifacts a gate or Sandbox run printed into its log: every
    =====HWB-EXPORT-BEGIN <name> ... base64 tar.gz ... =====HWB-EXPORT-END
block, in order. The launcher writes its own progress lines into the same stream while the block is being written, even
in the middle of the base64 line, so each block is cleaned first: terminal colour codes, and the launcher's lines
(`tangle: ...`, `beelink-gate...: ...`), which base64 cannot contain a colon. usage: unpack-export.py <log> <dest>
Prints each block's name, byte count and sha256.
"""
import base64, hashlib, io, re, sys, tarfile
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
LAUNCHER_LINE = re.compile(r"(?:tangle|beelink-gate)[A-Za-z-]*:[^\n]*\n")


def blocks(text: str):
    """(name, bytes) of every export block in the log."""
    for part in text.split("=====HWB-EXPORT-BEGIN ")[1:]:
        if "=====HWB-EXPORT-END" not in part:
            continue
        head, body = part.split("\n", 1)
        body = body.split("=====HWB-EXPORT-END", 1)[0]
        clean = re.sub(r"\s+", "", LAUNCHER_LINE.sub("", ANSI.sub("", body)))
        yield head.strip(), base64.b64decode(clean + "=" * (-len(clean) % 4))


def main():
    text = Path(sys.argv[1]).read_text(errors="replace")
    dest = Path(sys.argv[2])
    dest.mkdir(parents=True, exist_ok=True)
    for name, data in blocks(text):
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            t.extractall(dest, filter="data")
        print(f"extracted {name}: {len(data)} bytes sha256 {hashlib.sha256(data).hexdigest()} to {dest}")


if __name__ == "__main__":
    main()
