"""Sudachi-based misreading patcher for VOICEVOX synthesis text.

VOICEVOX (OpenJTalk) sometimes mis-splits or mis-reads kanji compounds that
the manual ``voicevox_word_replace.txt`` dictionary cannot keep up with
(e.g. 乱高下 -> ランダカクダリ).  This module compares the ``kana`` field of
the ``audio_query`` response against SudachiPy ``SplitMode.C`` readings and
rewrites *only the kanji tokens whose reading clearly disagrees* into
hiragana, then lets the caller re-query once.  Kanji that already read
correctly stay kanji, so VOICEVOX keeps its natural accent.

Fail-open by contract: missing ``sudachipy``/``sudachidict_core``, tokenizer
init failure, or any internal error returns the input text unchanged.  This
module never raises into the synthesis path and never performs I/O beyond
the lazy dictionary load.
"""
from __future__ import annotations

import re
from typing import Optional

# Kana kept for reading comparison; everything else (AquesTalk accents,
# '/', '_', '、', '？', latin, digits) is dropped.
_KANA_RE = re.compile(r"[ぁ-んァ-ヶー]")
_KANJI_RE = re.compile(r"[㐀-䶿一-鿿々〆ヵヶ]")

# Long-vowel folds applied identically to both sides so オウ/オー and
# エイ/エー compare equal.  Second mora collapses onto the first; a stray
# ー is dropped afterwards.
_LONG_VOWEL_PAIRS = frozenset(
    "おお こお そお とお のお ほお もお よお ろお ごお ぞお どお ぼお ぽお "
    "おう こう そう とう のう ほう もう よう ろう ごう ぞう どう ぼう ぽう "
    "くう すう つう ゆう "
    "ええ けえ せえ てえ ねえ へえ めえ れえ げえ ぜえ でえ べえ ぺえ いい "
    "えい けい せい てい ねい へい めい れい げい ぜい でい べい ぺい "
    "ゅう ょう".split()
)

# Particle kana whose surface spelling differs from pronunciation; relaxed
# only when the Sudachi token itself is a particle.
_PARTICLE_EQUIV = str.maketrans({"は": "わ", "へ": "え", "を": "お"})


def _kata_to_hira(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        out.append(chr(code - 0x60) if 0x30A1 <= code <= 0x30F6 else ch)
    return "".join(out)


def _fold_long_vowels(kana: str) -> str:
    chars = list(kana)
    i = 0
    while i < len(chars) - 1:
        pair = chars[i] + chars[i + 1]
        if pair in _LONG_VOWEL_PAIRS:
            del chars[i + 1]
            continue
        i += 1
    return "".join(chars)


def _normalize_kana(raw: str, *, particle: bool = False) -> str:
    """AquesTalk kana -> comparable hiragana skeleton (no accents/breaks)."""
    kept = "".join(_KANA_RE.findall(raw or ""))
    kept = _kata_to_hira(kept).replace("ー", "")
    kept = _fold_long_vowels(kept)
    if particle:
        kept = kept.translate(_PARTICLE_EQUIV)
    return kept


def _has_kanji(surface: str) -> bool:
    return bool(_KANJI_RE.search(surface or ""))


_tokenizer = None
_tokenizer_failed = False


def _get_tokenizer():
    """Lazily build the Sudachi C-mode tokenizer; None when unavailable."""
    global _tokenizer, _tokenizer_failed
    if _tokenizer is not None or _tokenizer_failed:
        return _tokenizer
    try:
        from sudachipy import Dictionary, SplitMode  # noqa: F401
        dictionary = Dictionary()
        _tokenizer = dictionary.create()
    except Exception:
        _tokenizer_failed = True
        _tokenizer = None
    return _tokenizer


def _tokens(text: str):
    tokenizer = _get_tokenizer()
    if tokenizer is None:
        return []
    try:
        from sudachipy import SplitMode
        return list(tokenizer.tokenize(text, SplitMode.C))
    except Exception:
        return []


def _expected_reading(token) -> tuple[str, bool]:
    """(normalized expected kana, is_particle) for one Sudachi token."""
    try:
        reading = token.reading_form() or ""
    except Exception:
        reading = ""
    try:
        pos = token.part_of_speech() or ()
        particle = bool(pos) and str(pos[0]).startswith("助詞")
    except Exception:
        particle = False
    return _normalize_kana(reading, particle=particle), particle


def _slice_matches(kana: str, pos: int, expected: str, particle: bool) -> int:
    """Return end offset when ``kana[pos:pos+len(expected)]`` equals expected."""
    if not expected:
        return pos
    end = pos + len(expected)
    if end > len(kana):
        return -1
    if _normalize_kana(kana[pos:end], particle=particle) == expected:
        return end
    return -1


def patch_misread_kanji(text: str, voicevox_kana: str) -> str:
    """Return ``text`` with clearly-misread kanji tokens in hiragana.

    ``voicevox_kana`` is the AquesTalk-style ``kana`` field of an
    ``audio_query`` response.  Tokens whose Sudachi reading cannot be found
    at the aligned position (with a small resync window) are treated as
    misreadings; everything else is left untouched.  Returns the original
    ``text`` when Sudachi is unavailable or no mismatch is found.
    """
    try:
        if not isinstance(text, str) or not text.strip():
            return text
        if not isinstance(voicevox_kana, str) or not voicevox_kana.strip():
            return text
        tokens = _tokens(text)
        if not tokens:
            return text
        # First pass uses the non-particle normalization for the whole stream;
        # particle tokens re-check their slice with the relaxed mapping, so a
        # single global kana string cannot carry per-token flags.  We compare
        # slices through _slice_matches which normalizes the slice itself.
        kana = _normalize_kana(voicevox_kana)
        pos = 0
        misread = []  # (begin, end, hiragana_reading)
        pending = []  # (index, expected, particle, token)
        for index, token in enumerate(tokens):
            expected, particle = _expected_reading(token)
            surface = token.surface()
            if not expected:
                # Punctuation/symbols contribute no kana.
                continue
            matched = -1
            for delta in range(0, 7):
                matched = _slice_matches(kana, pos + delta, expected, particle)
                if matched >= 0:
                    pos = matched
                    break
            if matched < 0:
                pending.append((index, expected, particle, token))
                # Resync: find where the NEXT readable token starts so the
                # misread span is consumed whole instead of drifting.
                nxt_expected = ""
                nxt_particle = False
                for j in range(index + 1, len(tokens)):
                    e2, p2 = _expected_reading(tokens[j])
                    if e2:
                        nxt_expected, nxt_particle = e2, p2
                        break
                resync = -1
                if nxt_expected:
                    for q in range(pos + 1, min(pos + 14, len(kana) + 1)):
                        if _slice_matches(kana, q, nxt_expected, nxt_particle) >= 0:
                            resync = q
                            break
                pos = resync if resync >= 0 else pos + len(expected)
                continue
            # Token matched; flush nothing (pending tokens already recorded).
        for index, expected, particle, token in pending:
            surface = token.surface()
            if not _has_kanji(surface):
                continue
            try:
                reading = token.reading_form() or ""
            except Exception:
                continue
            hira = _kata_to_hira(reading)
            if not hira or hira == surface:
                continue
            misread.append((token.begin(), token.end(), hira))
        if not misread:
            return text
        out = []
        cursor = 0
        for begin, end, hira in sorted(misread):
            out.append(text[cursor:begin])
            out.append(hira)
            cursor = end
        out.append(text[cursor:])
        return "".join(out)
    except Exception:
        return text
