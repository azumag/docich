"""Context-aware Japanese reading normalization for VOICEVOX synthesis.

VOICEVOX misreads Japanese homographs (同形異音語) such as 札 (ふだ/さつ).
This module rewrites the *synthesis* text only — subtitle/CC text and comment
logs keep the original kanji.  stdlib-only, no network access.

``normalize_for_speech`` applies, in order:

  a. Fixed dictionary — built-in compounds merged with operator-supplied
     word-replace pairs (``config/voicevox_word_replace.txt`` files, TAB
     separated).  Longest match first; earlier pair lists win on duplicate
     keys so a repo-local dictionary overrides the submodule one.
  b. Context regex rules — co-occurrence patterns (``円札``, ``札を数え`` …)
     plus a conservative set of unambiguous homograph phrases.
  c. Per-occurrence resolution of remaining 札 via prefix/suffix heuristics,
     then an optional ``context_label`` default (card/game labels -> ふだ,
     market/trading labels -> さつ).  Still-unresolved occurrences are left
     for VOICEVOX unless an optional ``resolver`` callback is supplied —
     the hook for a future external-LLM reading resolver.  Default is None,
     so nothing external is ever contacted.

With ``reading_rules`` (default on) two more layers run:

  a'. Right after (a): ASCII dictionary keys also match case-insensitively
      (say_enqueue.sh lowercases the text), bounded by non-alphanumerics.
  d.  Last: reading naturalisation — quotes/ellipses become 、, a few math
      symbols, a small table of number + counter readings and single Latin
      letters.  URLs, paths, versions, times, dates and hashes are masked
      first so none of the rules can touch them.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from pathlib import Path
from typing import Callable, Iterable


# ---------------------------------------------------------------------------
# Layer (a): fixed / compound dictionary
# ---------------------------------------------------------------------------

# Built-in compounds whose reading VOICEVOX gets wrong or whose 札 needs a
# reading pinned before context rules run.  Operator dictionaries merged on
# top take precedence over these entries.
BUILTIN_READINGS: tuple[tuple[str, str], ...] = (
    # --- 札 = ふだ (cards, tags, tags/labels) ---
    ("切り札", "きりふだ"),
    ("手札", "てふだ"),
    ("山札", "やまふだ"),
    ("名前札", "なまえふだ"),
    ("名札", "なふだ"),
    ("値札", "ねふだ"),
    ("木札", "きふだ"),
    ("立て札", "たてふだ"),
    ("絵札", "えふだ"),
    ("花札", "はなふだ"),
    ("札止め", "ふだどめ"),
    # --- 札 = さつ (banknotes, bids, ticket gates) ---
    # Note: [数詞]円札 / 万札 are deliberately NOT listed here — a shorter
    # entry like 千円札 would substring-match inside 四千円札.  They are
    # resolved by the context layer instead.
    ("お札", "おさつ"),
    ("札束", "さつたば"),
    ("新札", "しんさつ"),
    ("旧札", "きゅうさつ"),
    ("偽札", "ぎさつ"),
    ("入札", "にゅうさつ"),
    ("落札", "らくさつ"),
    ("改札", "かいさつ"),
    ("開札", "かいさつ"),
    ("検札", "けんさつ"),
    ("発札", "はつさつ"),
    ("札幌", "さっぽろ"),
)


def load_replacement_pairs(path: "Path | None") -> list[tuple[str, str]]:
    """Read TAB-separated ``from<TAB>to`` entries (行頭 # はコメント)."""

    if path is None:
        return []
    pairs: list[tuple[str, str]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" in stripped:
            from_word, to_word = stripped.split("\t", 1)
            if from_word and not from_word.startswith("#"):
                pairs.append((from_word, to_word))
    return pairs


def merge_replacement_pairs(
    *pair_lists: Iterable[tuple[str, str]],
) -> list[tuple[str, str]]:
    """Merge pair lists; earlier lists win on duplicate ``from`` keys.

    The result is sorted by descending ``from`` length so longer compounds
    are replaced before their prefixes (地政学的 before 地政学).
    """

    merged: dict[str, str] = {}
    for pairs in pair_lists:
        for from_word, to_word in pairs:
            merged.setdefault(from_word, to_word)
    return sorted(merged.items(), key=lambda kv: len(kv[0]), reverse=True)


def apply_replacements(text: str, pairs: Iterable[tuple[str, str]]) -> str:
    for from_word, to_word in pairs:
        if from_word:
            text = text.replace(from_word, to_word)
    return text


# ---------------------------------------------------------------------------
# Layer (a'): ASCII keys, case-insensitive
# ---------------------------------------------------------------------------

_ASCII_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .+\-]*")


@functools.lru_cache(maxsize=512)
def _casefold_pattern(key: str) -> "re.Pattern[str] | None":
    if not _ASCII_KEY_RE.fullmatch(key) or not re.search(r"[A-Za-z]", key):
        return None
    return re.compile(
        r"(?<![A-Za-z0-9])" + re.escape(key) + r"(?![A-Za-z0-9])", re.IGNORECASE
    )


def apply_ascii_casefold_replacements(
    text: str, pairs: Iterable[tuple[str, str]]
) -> str:
    """Apply ASCII dictionary keys whatever their case, on word boundaries."""

    for from_word, to_word in pairs:
        pattern = _casefold_pattern(from_word)
        if pattern is not None:
            # A callable keeps backslashes in ``to_word`` literal.
            text = pattern.sub(lambda _m: to_word, text)
    return text


# ---------------------------------------------------------------------------
# Layer (b): context regex rules
# ---------------------------------------------------------------------------

# Unambiguous homograph phrases -> kana.  Only patterns whose reading is
# fixed regardless of broader context are listed; genuinely ambiguous bare
# forms (一日, 一時, 人気, 辛い, 市場, 空, 間, 角, 方) are deliberately left
# to layer (c) / VOICEVOX.
HOMOPHONE_PHRASES: tuple[tuple[str, str], ...] = (
    # 一日: duration readings only (date ついたち stays kanji for VOICEVOX)
    ("一日中", "いちにちじゅう"),
    ("一日も", "いちにちも"),
    # 一時: いちじ compounds only
    ("一時停止", "いちじていし"),
    ("一時的", "いちじてき"),
    # 上手: the うまい/うまく readings are the common misreads
    ("上手い", "うまい"),
    ("上手く", "うまく"),
    # 辛い compounds (bare 辛い stays ambiguous: からい/つらい)
    ("激辛", "げきから"),
    ("辛口", "からくち"),
    ("辛抱", "しんぼう"),
    # 人気 compounds (bare 人気 can be ひとけ in 人け readings)
    # 大人気 is だいにんき except 大人気ない/なく/なさ (おとなげない):
    # the guard lives in _REGEX_RULES below.
    ("超人気", "ちょうにんき"),
    ("人気者", "にんきもの"),
    # 空 compounds and sky readings
    ("空っぽ", "からっぽ"),
    ("空港", "くうこう"),
    ("空気", "くうき"),
    ("空腹", "くうふく"),
    ("空手", "からて"),
    # 間 compounds (bare 間 stays ambiguous)
    ("人間", "にんげん"),
    ("瞬間", "しゅんかん"),
    ("時間", "じかん"),
    ("世間", "せけん"),
    ("間もなく", "まもなく"),
    ("仲間", "なかま"),
    ("隙間", "すきま"),
    ("手間", "てま"),
    # 角 compounds (bare 角 stays ambiguous: かど/かく/つの)
    ("三角", "さんかく"),
    ("四角", "しかく"),
    ("角度", "かくど"),
    ("直角", "ちょっかく"),
    # 手 compounds
    ("歌い手", "うたいて"),
    ("歌手", "かしゅ"),
    ("選手", "せんしゅ"),
    ("運転手", "うんてんしゅ"),
    # misc frequent misreads
    ("大丈夫", "だいじょうぶ"),
    ("為替", "かわせ"),
    ("相場", "そうば"),
)

# Rules needing a guard the plain-replace list cannot express.
_REGEX_RULES: tuple[tuple["re.Pattern[str]", str], ...] = (
    # docich#6103: 大人気 is だいにんき, but 大人気ない/なく/なさ is
    # おとなげない — a plain replace would corrupt those.
    # docich#6129: the negative forms (なかった/なければ/なかろう) and the
    # nominal なさ all read おとなげない.
    (re.compile(r"大人気(?!な(?:[いく]|かっ|けれ|かろ|さ))"), "だいにんき"),
    # docich#6103: 下手 is へた only in confident adjectival shapes.
    # 下手人 (げにん) / 下手に出る・下手に回る (したて) / 下手投げ (したて) /
    # 下手側・下手から (しもて) all keep their own reading.
    # docich#6129: 下手物 (げてもの) / 下手出し・下手ひねり (したて) /
    # 下手寄り (しもて) keep their readings too.
    (re.compile(r"(?<!の)下手(?!人|に出|に回|投げ|から|側|打|物|出し|ひねり|寄)"), "へた"),
    # の下手 is しもて (川の下手) unless it is the adjective (料理の下手な人).
    # docich#6129: 川の下手で / 舞台の下手だ・です is the place noun しもて,
    # so only the adjectival and abusive shapes convert.
    (re.compile(r"(?<=の)下手(な|くそ|すぎ)"), r"へた\1"),
    # Standalone 空 + particle reads そら — but only when 空 is not the tail
    # of a kanji compound (夜空/上空/大空/青空/星空/晴空/真空 would corrupt).
    # docich#6103: 空になる/空にする/空を切る are から/くう, never そら.
    (re.compile(r"(?<![一-龯々])空を(?!切)"), "そらを"),
    (re.compile(r"(?<![一-龯々])空が(?!ら)"), "そらが"),
    # docich#6129: 空にされる/空にできる/空にせよ are から, never そら.
    (re.compile(r"(?<![一-龯々])空に(?!な|し|す|さ|せ|でき)"), "そらに"),
)

# [数詞]+円札 not covered by the fixed dictionary (四千円札, 二万円札, ...).
_YEN_SATSU_RE = re.compile(
    r"([0-9０-９一二三四五六七八九十百千万億]+)円札"
)


def _apply_context_rules(text: str) -> str:
    for phrase, reading in HOMOPHONE_PHRASES:
        if phrase in text:
            text = text.replace(phrase, reading)
    for pattern, reading in _REGEX_RULES:
        text = pattern.sub(reading, text)
    text = _YEN_SATSU_RE.sub(r"\1円さつ", text)
    return text


# ---------------------------------------------------------------------------
# Layer (c): per-occurrence 札 resolution + context defaults
# ---------------------------------------------------------------------------

# Compounds where 札 is read ふだ, keyed on the characters immediately before
# it (checked longest-first via endswith tuples below).
_FUDA_PREFIXES = ("立て", "切り", "手", "山", "名", "値", "木", "絵", "花")
# Compounds where 札 is read さつ.
_SATSU_PREFIXES = ("入", "落", "改", "開", "検", "発", "新", "旧", "偽", "お", "万")

# を + optional counter (1枚/三枚/数の…) + verb stem.  崩 covers 崩す/崩し,
# 数 covers 数える/数え, 払/渡 cover all inflections.
_COUNTER_GAP = r"[0-9０-９一二三四五六七八九十百千万億枚の]{0,6}?"
_SATSU_AFTER_VERB_RE = re.compile(
    r"^を" + _COUNTER_GAP + r"(?:数|崩|払|渡|しま|両替)"
)
_FUDA_AFTER_VERB_RE = re.compile(
    r"^を" + _COUNTER_GAP + r"(?:引|切|買|使|出|温存|めく)"
)
_FUDA_AFTER_STATE_RE = re.compile(r"^が(?:強|残|無|出|足り|切)")
_SATSU_COUNT_RE = re.compile(r"[0-9０-９一二三四五六七八九十百千万億]+枚の$")

# Labels that make an otherwise-unresolved standalone 札 read ふだ.
_FUDA_CONTEXT_KEYS = ("hanjuku", "twica", "card", "trump", "hanafuda", "game")
# Labels that make it read さつ.
_SATSU_CONTEXT_KEYS = ("market", "trading", "fx", "crypto", "stock", "為替", "相場")

# Suffixes after 札 that force a reading regardless of prefix.
_SATSU_SUFFIXES = ("束",)          # 札束
_FUDA_SUFFIXES = ("止め", "所")     # 札止め, 札所(ふだどころ)
_PROTECTED_SUFFIXES = ("幌",)       # 札幌 — place name, never rewrite


def _protected(post: str) -> bool:
    return post.startswith(_PROTECTED_SUFFIXES)

ReadingResolver = Callable[[str, "str | None"], "str | None"]
"""resolver(window, context_label) -> kana reading for the 札 or None.

``window`` is the surrounding text (~±12 chars) with the target 札 still in
kanji.  Return a hiragana reading (e.g. ``"ふだ"``) to substitute, or None to
leave the character for VOICEVOX.  Called at most once per distinct window.
"""


def _札_reading(pre: str, post: str) -> "str | None":
    """Decide ふだ/さつ/None(leave) for one 札 occurrence.

    ``pre`` is up to 6 chars before 札, ``post`` up to 8 chars after.
    Callers must check ``_protected(post)`` first — protected occurrences
    (札幌) bypass this function entirely so context defaults cannot touch them.
    """

    # [数詞]+枚の札 -> ふだ (e.g. 五枚の札)
    if _SATSU_COUNT_RE.search(pre):
        return "ふだ"
    # ...円札 -> さつ (一万円札, 千円札; bare 円札 too)
    if pre.endswith("円"):
        return "さつ"
    # Compound prefixes: ふだ first, then さつ (the sets are disjoint).
    if pre.endswith(_FUDA_PREFIXES):
        return "ふだ"
    if pre.endswith(_SATSU_PREFIXES):
        return "さつ"
    # Suffix compounds.
    if post.startswith(_SATSU_SUFFIXES):
        return "さつ"
    if post.startswith(_FUDA_SUFFIXES):
        return "ふだ"
    # Co-occurrence verb/state patterns.
    if _SATSU_AFTER_VERB_RE.match(post):
        return "さつ"
    if _FUDA_AFTER_VERB_RE.match(post) or _FUDA_AFTER_STATE_RE.match(post):
        return "ふだ"
    return None


def _context_default(context_label: "str | None") -> "str | None":
    label = (context_label or "").lower()
    if not label:
        return None
    if any(key in label for key in _FUDA_CONTEXT_KEYS):
        return "ふだ"
    if any(key in label for key in _SATSU_CONTEXT_KEYS):
        return "さつ"
    return None


def _resolve_fuda(
    text: str,
    *,
    context_label: "str | None",
    resolver: "ReadingResolver | None",
) -> str:
    """Rewrite remaining 札 chars whose reading can be pinned down."""

    default = _context_default(context_label)
    cache: dict[str, "str | None"] = {}
    out: list[str] = []
    pos = 0
    for match in re.finditer("札", text):
        start, end = match.start(), match.end()
        pre = text[max(0, start - 6) : start]
        post = text[end : end + 8]
        if _protected(post):
            out.append(text[pos:end])
            pos = end
            continue
        reading = _札_reading(pre, post)
        if reading is None and default is not None:
            reading = default
        if reading is None and resolver is not None:
            window = text[max(0, start - 12) : min(len(text), end + 12)]
            if window not in cache:
                cache[window] = resolver(window, context_label)
            reading = cache[window]
        out.append(text[pos:start])
        out.append(reading if reading else "札")
        pos = end
    if not out:
        return text
    out.append(text[pos:])
    return "".join(out)


# ---------------------------------------------------------------------------
# Layer (d): reading naturalisation
# ---------------------------------------------------------------------------

# Protected spans are swapped for private-use characters (no ASCII, digits or
# Japanese inside, so no rule below can match them).
_MASK_OPEN = "\ue000"
_MASK_CLOSE = "\ue001"
_MASK_INDEX_BASE = 0xE100
_PRIVATE_USE_RE = re.compile("[\ue000-\uf8ff]")

_PATH_RE = re.compile(r"(?:~|\.{1,2})?/[\w./-]+", re.ASCII)
_PROTECTED_RES: tuple["re.Pattern[str]", ...] = (
    re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE),
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.ASCII),
    _PATH_RE,  # only when it contains a letter, so 3/4 is not a path
    re.compile(r"v?\d+(?:\.\d+){2,}|(?<![A-Za-z])v\d+(?:\.\d+)*"),
    re.compile(r"\d{1,2}:\d{2}(?::\d{2})?"),
    re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}/\d{1,2}"),
    re.compile(r"[0-9a-f]{7,}"),
)


def _mask_protected(text: str) -> tuple[str, list[str]]:
    spans: list[str] = []
    for pattern in _PROTECTED_RES:
        def hide(match: "re.Match[str]", pattern=pattern) -> str:
            value = match.group(0)
            if pattern is _PATH_RE and not re.search(r"[A-Za-z_]", value):
                return value
            spans.append(value)
            return _MASK_OPEN + chr(_MASK_INDEX_BASE + len(spans) - 1) + _MASK_CLOSE

        text = pattern.sub(hide, text)
    return text, spans


def _unmask(text: str, spans: list[str]) -> str:
    return re.sub(
        _MASK_OPEN + "(.)" + _MASK_CLOSE,
        lambda m: spans[ord(m.group(1)) - _MASK_INDEX_BASE],
        text,
    )


_D = "[0-9０-９]"
_GAP = "[ \t　]*"


def _between_digits(symbol: str) -> "re.Pattern[str]":
    return re.compile(f"(?<={_D}){_GAP}{symbol}{_GAP}(?={_D})")


_SYMBOL_RULES: tuple[tuple["re.Pattern[str]", str], ...] = (
    (re.compile("[「」『』【】]"), "、"),
    # An ellipsis in front of ！？ is left alone (…!! already reads fine and
    # turning it into 、 would just drop it).
    (re.compile(r"(?:[…‥]|\.{3,})+(?![…‥.!！?？])"), "、"),
    (_between_digits("＋"), "たす"),
    (re.compile(f"(?<={_D})[＋+](?!{_GAP}{_D})"), "プラス"),
    (_between_digits("[−－]"), "ひく"),
    (_between_digits("[×✕]"), "かける"),
    (re.compile("÷"), "わる"),
    (re.compile("＝"), "イコール"),
    (_between_digits("="), "イコール"),
)


def _apply_symbol_rules(text: str) -> str:
    for pattern, reading in _SYMBOL_RULES:
        text = pattern.sub(reading, text)
    return text


_ONES = ("", "いち", "に", "さん", "よん", "ご", "ろく", "なな", "はち", "きゅう")
_HUNDREDS = {1: "ひゃく", 3: "さんびゃく", 6: "ろっぴゃく", 8: "はっぴゃく"}
_THOUSANDS = {1: "せん", 3: "さんぜん", 8: "はっせん"}
_SOKUON = (
    ("いち", "いっ"),
    ("ろく", "ろっ"),
    ("はち", "はっ"),
    ("じゅう", "じゅっ"),
    ("ひゃく", "ひゃっ"),
    ("びゃく", "びゃっ"),
    ("ぴゃく", "ぴゃっ"),
)
_ZENKAKU_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")


def _int_to_kana(n: int) -> "str | None":
    """Kana for 0..9999; None (leave the digits alone) outside that."""

    if not 0 <= n <= 9999:
        return None
    if n == 0:
        return "ゼロ"
    thousands, rest = divmod(n, 1000)
    hundreds, rest = divmod(rest, 100)
    tens, ones = divmod(rest, 10)
    out = ""
    if thousands:
        out += _THOUSANDS.get(thousands, _ONES[thousands] + "せん")
    if hundreds:
        out += _HUNDREDS.get(hundreds, _ONES[hundreds] + "ひゃく")
    if tens:
        out += ("" if tens == 1 else _ONES[tens]) + "じゅう"
    return out + _ONES[ones]


def _sokuon(kana: str) -> str:
    """Geminate the final sound before か/た-row counters (いち -> いっ)."""

    for plain, doubled in _SOKUON:
        if kana.endswith(plain):
            return kana[: -len(plain)] + doubled
    return kana


def _number_kana(digits: str) -> "str | None":
    digits = digits.translate(_ZENKAKU_DIGITS)
    if len(digits) > 1 and digits.startswith("0"):
        return None
    return _int_to_kana(int(digits))


def _counted(match: "re.Match[str]", suffix: str, prefix: str = "") -> "str | None":
    kana = _number_kana(match.group(1))
    return None if kana is None else prefix + _sokuon(kana) + suffix


def _fraction(match: "re.Match[str]") -> "str | None":
    whole, part = _number_kana(match.group(1)), _number_kana(match.group(2))
    return None if whole is None or part is None else f"{whole}ぶんの{part}"


def _decimal_times(match: "re.Match[str]") -> "str | None":
    whole = _number_kana(match.group(1))
    if whole is None:
        return None
    # 1/8/10 geminate before てん (いってん); 6 and 100 do not (ろくてん, ひゃくてん).
    if whole.endswith(("いち", "はち", "じゅう")):
        whole = _sokuon(whole)
    tail = "".join(
        _int_to_kana(int(d)) for d in match.group(2).translate(_ZENKAKU_DIGITS)
    )
    return f"{whole}てん{tail}ばい"


def _centimetres(match: "re.Match[str]") -> "str | None":
    kana = _number_kana(match.group(1))
    if kana is None:
        return None
    # 1/8/10 geminate before サ行 (いっセンチ); 6 and 100 do not.
    if kana.endswith(("いち", "はち", "じゅう")):
        kana = _sokuon(kana)
    return kana + "センチ"


# Not part of a longer, signed, decimal or comma-grouped number.
_PRE = r"(?<![0-9０-９.,．，+＋\-−－])"
_POST = r"(?![0-9０-９.,．，])"
_N = f"({_D}+)"

# Only counters VOICEVOX has been seen to misread; anything else (枚, 度, 組 …)
# is left alone.  (pattern, builder, sample input, sample output)
_NUMBER_RULES = (
    (re.compile(f"毎分{_N}回転"), lambda m: _counted(m, "かいてん", "まいふん"),
     "毎分90回転", "まいふんきゅうじゅっかいてん"),
    (re.compile(f"{_PRE}{_N}回転"), lambda m: _counted(m, "かいてん"),
     "100回転", "ひゃっかいてん"),
    (re.compile(f"{_PRE}{_N}分の{_N}{_POST}"), _fraction,
     "3分の1", "さんぶんのいち"),
    (re.compile(f"{_PRE}{_N}[.．]{_N}倍"), _decimal_times,
     "1.5倍", "いってんごばい"),
    (re.compile(f"平均[0０]{_POST}"), lambda m: "平均ゼロ",
     "平均0", "平均ゼロ"),
    (re.compile(f"{_PRE}{_N}センチ"), _centimetres,
     "12センチ", "じゅうにセンチ"),
)


def _apply_number_rules(text: str) -> str:
    for pattern, builder, _sample_in, _sample_out in _NUMBER_RULES:
        def replace(match: "re.Match[str]", builder=builder) -> str:
            reading = builder(match)
            return match.group(0) if reading is None else reading

        text = pattern.sub(replace, text)
    return text


_LETTER_KANA = {
    "a": "エー", "b": "ビー", "c": "シー", "d": "ディー", "e": "イー", "f": "エフ",
    "g": "ジー", "h": "エイチ", "i": "アイ", "j": "ジェー", "k": "ケー", "l": "エル",
    "m": "エム", "n": "エヌ", "o": "オー", "p": "ピー", "q": "キュー", "r": "アール",
    "s": "エス", "t": "ティー", "u": "ユー", "v": "ブイ", "w": "ダブリュー",
    "x": "エックス", "y": "ワイ", "z": "ゼット",
}
_LETTERS = "A-Za-zＡ-Ｚａ-ｚ"
_LETTER_RE = re.compile(f"[{_LETTERS}]")
_JAPANESE_RE = re.compile("[ぁ-んァ-ヶー一-龯々]")
# +/# after the letter keeps C++ / C# as written.
_SINGLE_LETTER_RE = re.compile(
    f"(?<![{_LETTERS}0-9０-９'’])([{_LETTERS}])(?![{_LETTERS}0-9０-９'’+＋#])"
)


def _apply_single_letter_rule(text: str) -> str:
    """Spell out a lone letter (Dレンジ), but not one inside an English phrase."""

    def replace(match: "re.Match[str]") -> str:
        left = text[: match.start()].rstrip(" \t　")
        right = text[match.end() :].lstrip(" \t　")
        if (left and _LETTER_RE.match(left[-1])) or (right and _LETTER_RE.match(right[0])):
            return match.group(0)
        letter = unicodedata.normalize("NFKC", match.group(1)).lower()
        # A trailing w is chat laughter (草w), not the letter; W杯 still reads.
        if letter == "w" and not _JAPANESE_RE.match(text, match.end()):
            return match.group(0)
        return _LETTER_KANA.get(letter, match.group(0))

    return _SINGLE_LETTER_RE.sub(replace, text)


def _cleanup_commas(text: str) -> str:
    text = re.sub(f"{_GAP}、{_GAP}", "、", text)
    text = re.sub("、{2,}", "、", text)
    text = re.sub("(?m)^、", "", text)
    text = re.sub(r"、(?=[。！？!?」\n]|\Z)", "", text)
    return re.sub("(?<=[。！？!?])、", "", text)


def apply_reading_rules(text: str) -> str:
    """Layer (d).  Text already using private-use characters is left as is."""

    if _PRIVATE_USE_RE.search(text):
        return text
    masked, spans = _mask_protected(text)
    masked = _apply_symbol_rules(masked)
    masked = _apply_number_rules(masked)
    masked = _apply_single_letter_rule(masked)
    masked = _cleanup_commas(masked)
    return _unmask(masked, spans)


def normalize_for_speech(
    text: str,
    *,
    replacements: Iterable[tuple[str, str]] = (),
    context_label: "str | None" = None,
    resolver: "ReadingResolver | None" = None,
    reading_rules: bool = True,
) -> str:
    """Normalize ``text`` for VOICEVOX synthesis without touching display text.

    ``replacements`` are operator dictionary pairs (docich-local first, then
    the soviet_now submodule file); built-in readings are merged underneath
    so operator entries always win.  ``context_label`` (e.g. the
    ``SAY_CONTEXT_LABEL`` value) supplies the layer-(c) default for
    unresolved standalone 札.  ``resolver`` is an optional hook consulted
    only for occurrences nothing else could pin down; it defaults to None
    and performs no I/O.  ``reading_rules=False`` turns layers (a') and (d)
    off.
    """

    if not text:
        return text
    pairs = merge_replacement_pairs(replacements, BUILTIN_READINGS)
    text = apply_replacements(text, pairs)
    if reading_rules:
        text = apply_ascii_casefold_replacements(text, pairs)
    text = _apply_context_rules(text)
    text = _resolve_fuda(text, context_label=context_label, resolver=resolver)
    # Must stay after the 札 layers: they use digits/漢数字 as evidence.
    if reading_rules:
        text = apply_reading_rules(text)
    return text
