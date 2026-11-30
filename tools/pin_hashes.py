"""Writes requirements.txt: the pinned versions with the SHA-256 of every file PyPI has for them.

    python tools/pin_hashes.py cffi==2.1.1 cryptography==50.0.2 ... > requirements.txt
"""
import json
import sys
import urllib.request

print("# pinned with tools/pin_hashes.py; install with: pip install --require-hashes -r requirements.txt")
for spec in sys.argv[1:]:
    name, version = spec.split("==")
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as r:
        data = json.load(r)
    hashes = sorted({u["digests"]["sha256"] for u in data["urls"]})
    print(f"{name}=={version} \\")
    print(" \\\n".join(f"    --hash=sha256:{h}" for h in hashes))
