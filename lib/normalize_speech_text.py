#!/usr/bin/env python3
"""読み上げ直前のテキスト正規化。

適用する変換（この順）:
  1. ``--country-names`` 指定時だけ、ゲーム内のピースtype参照
     （T15 / type 15 / Type-15 / タイプ15 等）を国名へ置換する。
  2. アルファベットを全て小文字へ（日本語・カタカナ・漢字は不変）。

国名変換はゲーム由来の本文だけが明示的に有効化する。汎用読み上げで
T-34 や Type 2 diabetes のような別分野の表記を誤変換してはならない。

使い方:
    normalize_speech_text.py [--country-names] <file>  # その場で書き換え
    normalize_speech_text.py [--country-names]         # stdin -> stdout
"""
import importlib.util
import os
from pathlib import Path
import re
import sys

_TYPE_COUNTRY = None


def _get_type_country():
    global _TYPE_COUNTRY
    if _TYPE_COUNTRY is not None:
        return _TYPE_COUNTRY
    soren_root = Path(os.environ.get("SOREN_ROOT") or os.getcwd())
    candidate = soren_root / "lib" / "country_names.py"
    if candidate.is_file():
        spec = importlib.util.spec_from_file_location("soren_country_names", candidate)
        if spec is not None and spec.loader is not None:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            names = getattr(mod, "COUNTRY_NAMES", None)
            if isinstance(names, dict):
                _TYPE_COUNTRY = names
                return _TYPE_COUNTRY
    try:
        from lib.country_names import COUNTRY_NAMES
    except ModuleNotFoundError:
        from country_names import COUNTRY_NAMES
    _TYPE_COUNTRY = COUNTRY_NAMES
    return _TYPE_COUNTRY

# "T15" / "type 15" / "Type-15" / "タイプ15" 等にマッチ。
#   (?<![A-Za-z]) : 直前が英字なら除外（prototype15 等の誤爆防止）
#   (?!\d|[A-Za-z_]|\.[\dA-Za-z_]): 小数・ASCII識別子の先頭だけを誤置換しない
_TYPE_RE = re.compile(
    r'(?<![A-Za-z])(?:[Tt]ype|[Tt]|タイプ)\s*-?\s*(\d{1,2})'
    r'(?!\d|[A-Za-z_]|\.[\dA-Za-z_])'
)
_TYPE_PAIR_RE = re.compile(
    r'(?<![A-Za-z])(?:[Tt]ype|[Tt]|タイプ)\s*-?\s*(\d{1,2})'
    r'\s*/\s*(\d{1,2})(?!\d|[A-Za-z_]|\.[\dA-Za-z_])'
)
_TYPE_COUNT_RE = re.compile(
    r'(?<![A-Za-z])(?:[Tt]ype|[Tt]|タイプ)\s*-?\s*(\d{1,2})'
    r'\s*(?:[xX×*])\s*(\d+)(?!\d|[A-Za-z_])'
)
_BEST_TYPE_KEY_RE = re.compile(
    r'(?<![A-Za-z])(?:max_piece|max|best_max|best|source_best)_type'
    r'\s*[:=]\s*(\d{1,2})(?!\d|[A-Za-z_])',
    re.IGNORECASE,
)
_HIGH_TYPE_COUNTS_LABEL_RE = re.compile(
    r'(?<![A-Za-z])high_type_counts\s*[:=]\s*', re.IGNORECASE
)
_REASON_TYPE_TOKEN_RE = re.compile(
    r'(?<![A-Za-z0-9])[Tt](1[0-6]|[1-9])(?=_|$)'
)
_STAGE_TARGET_KEY_RE = re.compile(
    r'(?<![A-Za-z])(?:stage_target|target_type)\s*[:=]\s*'
    r'(\d{1,2})(?!\d|[A-Za-z_])',
    re.IGNORECASE,
)


def _replace_type(m):
    # 17以降はゲームの国段階ではない。戦車名などを壊さないよう原文を保つ。
    return _get_type_country().get(int(m.group(1)), m.group(0))


def _replace_type_pair(m):
    table = _get_type_country()
    left = table.get(int(m.group(1)))
    right = table.get(int(m.group(2)))
    return f"{left}・{right}" if left and right else m.group(0)


def _replace_type_count(m):
    name = _get_type_country().get(int(m.group(1)))
    return f"{name}{m.group(2)}個" if name else m.group(0)


def _replace_best_type_key(m):
    name = _get_type_country().get(int(m.group(1)))
    return f"最高国={name}" if name else m.group(0)


def _replace_stage_target_key(m):
    name = _get_type_country().get(int(m.group(1)))
    return f"対象国={name}" if name else m.group(0)


def _replace_reason_type_token(m):
    return _get_type_country().get(int(m.group(1)), m.group(0))


def replace_country_references(text):
    """Replace internal country-stage references without changing other text."""
    _get_type_country()
    text = str(text or "")
    text = _BEST_TYPE_KEY_RE.sub(_replace_best_type_key, text)
    text = _STAGE_TARGET_KEY_RE.sub(_replace_stage_target_key, text)
    text = _HIGH_TYPE_COUNTS_LABEL_RE.sub("終盤の国別個数=", text)
    text = _TYPE_PAIR_RE.sub(_replace_type_pair, text)
    text = _TYPE_COUNT_RE.sub(_replace_type_count, text)
    text = _TYPE_RE.sub(_replace_type, text)
    return _REASON_TYPE_TOKEN_RE.sub(_replace_reason_type_token, text)


def normalize(text, *, replace_countries=False):
    if replace_countries:
        text = replace_country_references(text)
    # アルファベットは全て小文字に（日本語は str.lower() で不変）
    text = text.lower()
    return text


def main():
    args = sys.argv[1:]
    replace_countries = False
    if args and args[0] == "--country-names":
        replace_countries = True
        args = args[1:]
    if len(args) > 1:
        raise SystemExit(
            "usage: normalize_speech_text.py [--country-names] [file]"
        )
    if args:
        path = args[0]
        with open(path, encoding='utf-8') as f:
            text = f.read()
        out = normalize(text, replace_countries=replace_countries)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(out)
    else:
        sys.stdout.write(
            normalize(sys.stdin.read(), replace_countries=replace_countries)
        )


if __name__ == '__main__':
    main()
