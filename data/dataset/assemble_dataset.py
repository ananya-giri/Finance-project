#!/usr/bin/env python3
"""Reassemble FinIntel dataset files from base64 chunks and verify hashes."""
import base64
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "restored"
OUT.mkdir(exist_ok=True)
manifest = json.loads((ROOT / "dataset_manifest.json").read_text())
for name, meta in manifest.items():
    encoded = b"".join((ROOT / "chunks" / chunk).read_bytes().strip() for chunk in meta["chunks"])
    data = base64.b64decode(encoded)
    digest = hashlib.sha256(data).hexdigest()
    if digest != meta["sha256"] or len(data) != meta["bytes"]:
        raise SystemExit(f"Hash/size mismatch for {name}: {digest}")
    (OUT / name).write_bytes(data)
    print(f"restored {name} ({len(data)} bytes, sha256 verified)")
