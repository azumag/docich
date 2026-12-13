#!/usr/bin/env python3
"""Sync chain defaults from the canonical module and publish the manifest.

The three owned chains (``OWNED_KEYS`` in
``src/docich/llm/chain_defaults.py``) are the source of truth; this script
rewrites just those values in ``defaults.json`` when they drift, then
regenerates ``manifest.json`` and validates the resources through
``ResourceLoader`` (which publishes the manifest for WebUI startup
validation).  Non-owned keys in ``defaults.json`` are left untouched.
``--check`` verifies the canonical sync and the manifest without writing
anything and without importing ``webui``.
"""

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docich.llm.chain_defaults import CHAIN_DEFAULTS, OWNED_KEYS, validate_chain_defaults
from docich.webui_resources_loader import ResourceLoader


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate json key: {key}")
        result[key] = value
    return result


def load_defaults(path):
    """Load defaults.json preserving key order; reject duplicate keys."""

    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_object)


def find_chain_mismatches(data, canonical):
    """Return owned keys whose value differs from the canonical chain default."""

    if not isinstance(data, Mapping) or not isinstance(canonical, Mapping):
        return list(OWNED_KEYS)
    return [key for key in OWNED_KEYS if data.get(key) != canonical.get(key)]


def serialize_defaults(data):
    """Serialize defaults.json deterministically (indent=2, trailing LF)."""

    return (json.dumps(data, indent=2) + "\n").encode("utf-8")


def _atomic_replace(path, content: bytes):
    fd, temp_name = tempfile.mkstemp(prefix=".defaults.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        try:
            os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
        except OSError:
            pass
        os.replace(temp, path)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    # argv=None means "no arguments" for programmatic callers (e.g. tests
    # calling main(root=tmp) under pytest); the CLI entry point below passes
    # sys.argv[1:] explicitly.
    args = parser.parse_args([] if argv is None else argv)
    resources = Path(root) / "src/docich/webui_resources"
    defaults_path = resources / "defaults.json"
    target = resources / "manifest.json"

    validate_chain_defaults()

    if args.check:
        data: Mapping[str, object] = load_defaults(defaults_path)
        mismatches = find_chain_mismatches(data, CHAIN_DEFAULTS)
        if mismatches:
            parser.error(
                "chain defaults out of sync: "
                + ",".join(mismatches)
                + "; run python3 ops/build_webui_resources.py"
            )
        manifest = {"schema": 1, "files": {
            name: hashlib.sha256((resources / name).read_bytes()).hexdigest()
            for name in ("index.html", "defaults.json")
        }}
        content = json.dumps(manifest, indent=2) + "\n"
        if target.read_text(encoding="utf-8") != content:
            parser.error("resource manifest is stale")
    else:
        # webui startup validates this manifest against the backend's allowlist.
        # Restore both files if the edited resources are invalid.
        previous_manifest = target.read_bytes()
        previous_defaults = defaults_path.read_bytes()
        try:
            data = load_defaults(defaults_path)
            mismatches = find_chain_mismatches(data, CHAIN_DEFAULTS)
            if mismatches:
                updated = dict(data)
                for key in mismatches:
                    updated[key] = CHAIN_DEFAULTS[key]
                _atomic_replace(defaults_path, serialize_defaults(updated))
            manifest = {"schema": 1, "files": {
                name: hashlib.sha256((resources / name).read_bytes()).hexdigest()
                for name in ("index.html", "defaults.json")
            }}
            content = json.dumps(manifest, indent=2) + "\n"
            target.write_text(content, encoding="utf-8")
            from docich import webui
            ResourceLoader(resources, webui.WEBUI_ALLOWLIST, webui._validate_value)
        except Exception:
            target.write_bytes(previous_manifest)
            defaults_path.write_bytes(previous_defaults)
            raise
    print("webui resource manifest: ok")


if __name__ == "__main__":
    main(sys.argv[1:])
