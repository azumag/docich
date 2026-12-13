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
# ー is dropped afterwards.  Generate the table from the kana rows so the
# rows omitted from the original table (ア/カ/…, ウ/フ/グ/…, イ/キ/シ/…) cannot drift out of sync.
_LONG_VOWEL_FIRST_CHARS = {
    "あ": "あかさたなはまやらわがざだばぱぁゃゎ",
    "い": "いきしちにひみりゐぎじぢびぴぃ",
    "う": "うくすつぬふむゆるぐずづぶぷゅぅゔ",
    "え": "えけせてねへめれゑげぜでべぺぇ",
    "お": "おこそとのほもよろをごぞどぼぽぉょ",
}
_KANA_VOWEL = {
    first: vowel
    for vowel, first_chars in _LONG_VOWEL_FIRST_CHARS.items()
    for first in first_chars
}


def _build_long_vowel_pairs() -> frozenset[str]:
    pairs = set()
    for vowel, first_chars in _LONG_VOWEL_FIRST_CHARS.items():
        for first in first_chars:
            pairs.add(first + vowel)
            if vowel == "え":
                pairs.add(first + "い")
            elif vowel == "お":
                pairs.add(first + "う")
    return frozenset(pairs)


_LONG_VOWEL_PAIRS = _build_long_vowel_pairs()

# Particle kana whose surface spelling differs from pronunciation; relaxed
# only when the Sudachi token itself is a particle.
_PARTICLE_EQUIV = str.maketrans({"は": "わ", "へ": "え", "を": "お"})
_YOTSUGANA_EQUIV = str.maketrans({"ぢ": "じ", "づ": "ず"})
_ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]")
_RESYNC_DELTA_LIMIT = 6
_ALNUM_RESYNC_DELTA_LIMIT = 32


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


def _raw_kana(raw: str) -> str:
    """Kana-only hiragana skeleton; long vowels stay explicit for matching."""
    kept = "".join(_KANA_RE.findall(raw or ""))
    return _kata_to_hira(kept).translate(_YOTSUGANA_EQUIV)


def _normalize_kana(raw: str, *, particle: bool = False) -> str:
    """AquesTalk kana -> comparable hiragana skeleton (no accents/breaks)."""
    kept = _raw_kana(raw).replace("ー", "")
    kept = _fold_long_vowels(kept)
    if particle:
        kept = kept.translate(_PARTICLE_EQUIV)
    return kept


def _long_vowel_continuations(first: str) -> frozenset[str]:
    vowel = _KANA_VOWEL.get(first)
    if vowel is None:
        return frozenset()
    continuations = {vowel}
    if vowel == "え":
        continuations.add("い")
    elif vowel == "お":
        continuations.add("う")
    return frozenset(continuations)


def _compare_char(ch: str, particle: bool) -> str:
    return ch.translate(_PARTICLE_EQUIV) if particle else ch


def _reading_match_end(kana: str, pos: int, expected: str, particle: bool) -> int:
    """Match one token reading without folding vowels across its boundary.

    ``kana`` and ``expected`` are raw kana skeletons.  A long-vowel pair inside
    the token may be written either as that pair or as ``first + ー``; because
    the token end is decided while matching, a same-vowel pair across two
    tokens (for example ``が`` + ``上がる``) is never folded together.
    """
    i = 0
    j = pos
    while i < len(expected):
        if j >= len(kana):
            return -1
        first = expected[i]
        if _compare_char(first, particle) != _compare_char(kana[j], particle):
            return -1
        expected_next = expected[i + 1] if i + 1 < len(expected) else ""
        kana_next = kana[j + 1] if j + 1 < len(kana) else ""
        continuations = _long_vowel_continuations(first)
        if expected_next and kana_next:
            expected_long = expected_next == "ー" or expected_next in continuations
            kana_long = kana_next == "ー" or kana_next in continuations
            if expected_long and kana_long:
                i += 2
                j += 2
                continue
        i += 1
        j += 1
    return j


def _has_kanji(surface: str) -> bool:
    return bool(_KANJI_RE.search(surface or ""))


_tokenizer = None
_tokenizer_failed = False
_tokenizer_error = ""  # why initialisation failed, e.g. "ModuleNotFoundError: ..."


def _get_tokenizer():
    """Lazily build the Sudachi C-mode tokenizer; None when unavailable."""
    global _tokenizer, _tokenizer_failed, _tokenizer_error
    if _tokenizer is not None or _tokenizer_failed:
        return _tokenizer
    try:
        from sudachipy import Dictionary, SplitMode  # noqa: F401
        dictionary = Dictionary()
        _tokenizer = dictionary.create()
    except Exception as exc:
        _tokenizer_failed = True
        _tokenizer = None
        _tokenizer_error = f"{type(exc).__name__}: {exc}"[:200]
    return _tokenizer


def _installed_version() -> str:
    try:
        from importlib.metadata import version

        return (
            f"sudachipy={version('sudachipy')} "
            f"dict={version('sudachidict-core')}"
        )
    except Exception:
        return ""


def status(*, load: bool = True) -> dict:
    """Whether the Sudachi patcher can run in this process.

    ``{"state": "ok"|"missing"|"init_failed"|"not_loaded", "reason", "version"}``.
    With ``load=True`` the dictionary is loaded first (the only I/O besides
    reading package metadata).
    """

    if load:
        _get_tokenizer()
    if _tokenizer is not None:
        return {"state": "ok", "reason": "", "version": _installed_version()}
    if _tokenizer_failed:
        missing = _tokenizer_error.startswith(("ModuleNotFoundError:", "ImportError:"))
        return {
            "state": "missing" if missing else "init_failed",
            "reason": _tokenizer_error,
            "version": "",
        }
    return {"state": "not_loaded", "reason": "", "version": ""}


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
    """(raw expected kana, is_particle) for one Sudachi token."""
    try:
        reading = token.reading_form() or ""
    except Exception:
        reading = ""
    try:
        pos = token.part_of_speech() or ()
        particle = bool(pos) and str(pos[0]).startswith("助詞")
    except Exception:
        particle = False
    return _raw_kana(reading), particle


def _next_expected_reading(tokens, index: int) -> tuple[str, bool, bool]:
    """(expected kana, is_particle, crossed_alnum) of the next readable token.

    ``crossed_alnum`` is True when at least one skipped token between
    ``index`` and that readable token has an ASCII alnum surface, meaning
    VOICEVOX may have spelled the alnum out into far more kana than the
    ordinary resync window covers.
    """
    crossed_alnum = False
    for j in range(index + 1, len(tokens)):
        expected, particle = _expected_reading(tokens[j])
        if expected:
            return expected, particle, crossed_alnum
        try:
            surface = tokens[j].surface() or ""
        except Exception:
            surface = ""
        if _ASCII_ALNUM_RE.search(surface):
            crossed_alnum = True
    return "", False, crossed_alnum


def _reading_occurs(kana: str, pos: int, expected: str, particle: bool) -> bool:
    """True when ``expected`` matches anywhere in ``kana`` from ``pos`` on."""
    for q in range(pos, len(kana) + 1):
        if _slice_matches(kana, q, expected, particle) >= 0:
            return True
    return False


def _slice_matches(kana: str, pos: int, expected: str, particle: bool) -> int:
    """Return the raw-kana end offset when a token reading matches at ``pos``."""
    if not expected:
        return pos
    return _reading_match_end(kana, pos, expected, particle)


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
        # Keep the stream in raw kana.  Folding it globally could merge a
        # vowel across a token boundary; _slice_matches applies long-vowel and
        # particle equivalence only inside the token currently being aligned.
        kana = _raw_kana(voicevox_kana)
        pos = 0
        misread = []  # (begin, end, hiragana_reading)
        pending = []  # (index, expected, particle, token)
        alnum_expansion_ahead = False
        for index, token in enumerate(tokens):
            expected, particle = _expected_reading(token)
            surface = token.surface()
            if not expected:
                # Punctuation/symbols contribute no kana.  ASCII letters and
                # digits do contribute kana in VOICEVOX, but Sudachi often has
                # no kana reading for them; allow the next readable token a
                # wider one-shot resync window instead of losing alignment.
                if _ASCII_ALNUM_RE.search(surface or ""):
                    alnum_expansion_ahead = True
                continue
            delta_limit = (
                _ALNUM_RESYNC_DELTA_LIMIT if alnum_expansion_ahead else _RESYNC_DELTA_LIMIT
            )
            wide_sync = alnum_expansion_ahead
            alnum_expansion_ahead = False
            matches = []
            for delta in range(0, delta_limit + 1):
                end = _slice_matches(kana, pos + delta, expected, particle)
                if end >= 0:
                    matches.append(end)
            matched = -1
            if matches:
                if wide_sync:
                    nxt_expected, nxt_particle, crossed_alnum = (
                        _next_expected_reading(tokens, index)
                    )
                    if nxt_expected:
                        next_limit = (
                            _ALNUM_RESYNC_DELTA_LIMIT
                            if crossed_alnum
                            else _RESYNC_DELTA_LIMIT
                        )
                        confirmed = []
                        for candidate_end in matches:
                            for next_delta in range(0, next_limit + 1):
                                if _slice_matches(
                                    kana,
                                    candidate_end + next_delta,
                                    nxt_expected,
                                    nxt_particle,
                                ) >= 0:
                                    confirmed.append(candidate_end)
                                    break
                        if confirmed:
                            matched = confirmed[0]
                        elif (
                            len(matches) == 1
                            and len(expected) >= 2
                            and nxt_expected != expected
                            and not _reading_occurs(
                                kana, matches[0], nxt_expected, nxt_particle
                            )
                        ):
                            # The next readable token's reading appears nowhere
                            # in the remaining kana, so it is itself misread and
                            # cannot confirm or veto this candidate.
                            matched = matches[0]
                    else:
                        matched = matches[0]
                else:
                    matched = matches[0]
                if matched >= 0:
                    pos = matched
            if matched < 0:
                pending.append((index, expected, particle, token))
                # Resync: find where the NEXT readable token starts so the
                # misread span is consumed whole instead of drifting.
                nxt_expected, nxt_particle, crossed_alnum = _next_expected_reading(tokens, index)
                resync = -1
                if nxt_expected:
                    if wide_sync or crossed_alnum:
                        resync_end = pos + _ALNUM_RESYNC_DELTA_LIMIT + 1
                    else:
                        resync_end = pos + 14
                    for q in range(pos + 1, min(resync_end, len(kana) + 1)):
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
