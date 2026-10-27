"""Download the benchmark specs once into benchmarks/spec_cache/ (git-ignored) and
record source URL, sha256 and size in benchmarks/spec_cache/MANIFEST.json (committed).

Uses ToolForge's own safe fetcher (public hosts only, bounded redirects/size/time).
A spec already in the cache is not downloaded again; its hash is re-checked against the
manifest. Failures are recorded, not fatal: the benchmark uses what is available.

    python -m scripts.fetch_specs [--refresh]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from toolforge.netsafe import fetch_text  # noqa: E402

SPECS = ROOT / "benchmarks" / "specs.json"
CACHE = ROOT / "benchmarks" / "spec_cache"
MANIFEST = CACHE / "MANIFEST.json"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}


def cached_path(name: str) -> Path:
    return CACHE / f"{name}.spec"


def fetch_all(refresh: bool = False) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest()
    for entry in json.loads(SPECS.read_text(encoding="utf-8"))["specs"]:
        name, url = entry["name"], entry["url"]
        path = cached_path(name)
        rec = manifest.get(name, {})
        if path.exists() and not refresh:
            digest = sha256(path.read_bytes())
            if rec.get("sha256") and rec["sha256"] != digest:
                rec["status"] = "hash_mismatch"
                print(f"{name}: cached file does not match the recorded hash", file=sys.stderr)
            else:
                rec.update(status="ok", sha256=digest, bytes=path.stat().st_size, url=url)
            manifest[name] = rec
            continue
        try:
            text = fetch_text(url)
        except Exception as exc:  # network down, 404, size cap: record and move on
            manifest[name] = {"url": url, "status": "fetch_failed", "error": f"{exc.__class__.__name__}: {str(exc)[:200]}"}
            print(f"{name}: FAILED {exc.__class__.__name__}", file=sys.stderr)
            continue
        data = text.encode("utf-8")
        path.write_bytes(data)
        manifest[name] = {
            "url": url,
            "status": "ok",
            "sha256": sha256(data),
            "bytes": len(data),
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        print(f"{name}: {len(data)} bytes")
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="download again even if cached")
    fetch_all(ap.parse_args().refresh)


if __name__ == "__main__":
    main()
