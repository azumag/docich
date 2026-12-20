"""TOML chain preset references shared by split config files."""

from __future__ import annotations

import tomllib
from pathlib import Path

from .policy import resolve_toml_chain


def load_chain_document(config_path) -> dict:
    """Read the parent TOML document containing ``[llm.chains]``.

    A missing/unreadable parent is an empty document: literal chains still
    work, while ``@name`` references fail closed in ``resolve_chain_reference``.
    """
    if not config_path:
        return {}
    try:
        with Path(config_path).open('rb') as stream:
            doc = tomllib.load(stream)
    except Exception:
        return {}
    return doc if isinstance(doc, dict) else {}


def resolve_chain_reference(chain_doc, value) -> tuple[object, bool]:
    """Resolve one configured chain.

    Returns ``(chain, broken_reference)``. Literal chains pass through. An
    undefined ``@name`` resolves to an empty chain and marks the reference
    broken so callers can disable only that generation path rather than fall
    back to an unintended legacy chain.
    """
    if not isinstance(value, str):
        return value, False
    text = value.strip()
    if not text.startswith('@'):
        return text, False
    try:
        return resolve_toml_chain(chain_doc or {}, text), False
    except ValueError:
        return '', True
