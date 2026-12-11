"""Display text and speech text kept apart (docs/common_parts_tts_c4.md).

A ``SpeechLine`` carries the text shown as a caption and, optionally, a
``tts_text`` spelling of the *same content* tuned for VOICEVOX.  The two are
paired sentence by sentence; when they do not line up, ``tts_text`` is dropped
and the display text is read, so captions and voice never say different things.

Not meant for corners whose overlay text is deliberately different from the
narration (summary on screen, full story in voice).

stdlib-only; ``speech`` is imported inside the functions that synthesize.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import wave

from .onair_text import normalize_literal_escapes

TERMINALS = "。！？!?"
TEXT_LOG_NAME = "voicevox_text.log"
TEXT_LOG_MAX_BYTES = 256 * 1024
PLAYLIST_NAME = "playlist.txt"
CAPTIONS_NAME = "captions.txt"

_CLOSERS = "」』）)】"
# A sentence with its terminal marks (and the brackets closing it), or bare marks.
_SENTENCE_RE = re.compile(r"[^。！？!?]+(?:[。！？!?]+[」』）)】]*)?|[。！？!?]+[」』）)】]*")
_TERMINAL_KINDS = {"。": "。", "？": "？", "?": "？", "！": "！", "!": "！"}
_RATIO_MIN, _RATIO_MAX = 1 / 3, 4.0


@dataclass(frozen=True)
class SpeechLine:
    text: str                    # shown (captions / CC / overlay)
    tts_text: str | None = None  # spoken; None or blank means "speak ``text``"


@dataclass(frozen=True)
class PairResult:
    pairs: list[tuple[str, str]]  # (display sentence, speech sentence)
    aligned: bool                 # False: tts_text was thrown away
    reason: str                   # "", no_tts, count_mismatch, terminal_mismatch, length_ratio


def split_terminal_sentences(text: str) -> list[str]:
    """Split on newlines and 。！？!?, keeping the marks.  Drops empty pieces."""

    out: list[str] = []
    for line in text.splitlines():
        for match in _SENTENCE_RE.finditer(line):
            sentence = match.group(0).strip()
            if sentence.strip(TERMINALS + _CLOSERS):
                out.append(sentence)
    return out


def align_display_to_speech(display: str, tts: str) -> list[tuple[str, str]] | None:
    """Pair sentence by sentence; None when the sentence counts differ."""

    shown = split_terminal_sentences(display)
    spoken = split_terminal_sentences(tts)
    if len(shown) != len(spoken):
        return None
    return list(zip(shown, spoken))


def _terminal_kind(sentence: str) -> str:
    stripped = sentence.rstrip(_CLOSERS)
    return _TERMINAL_KINDS.get(stripped[-1:], "")


def pair_lines(line: SpeechLine) -> PairResult:
    text = normalize_literal_escapes(line.text)
    shown_only = [(s, s) for s in split_terminal_sentences(text)]
    tts = normalize_literal_escapes(line.tts_text or "")
    if not tts.strip():
        return PairResult(shown_only, True, "no_tts")
    pairs = align_display_to_speech(text, tts)
    if pairs is None:
        return PairResult(shown_only, False, "count_mismatch")
    for shown, spoken in pairs:
        if _terminal_kind(shown) != _terminal_kind(spoken):
            return PairResult(shown_only, False, "terminal_mismatch")
        if not _RATIO_MIN <= len(spoken) / len(shown) <= _RATIO_MAX:
            return PairResult(shown_only, False, "length_ratio")
    return PairResult(pairs, True, "")


def load_speech_lines(path: Path) -> list[SpeechLine]:
    """Read ``[line, ...]``, ``{"lines": [...]}`` or ``{"scenes": [{"lines": [...]}]}``.

    A line is ``{"text": str, "tts_text": str?}``.  Raises ``SpeechError``.
    """

    from .speech import SpeechError

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SpeechError(f"台本 JSON を読めません: {path}: {exc}") from exc

    items: object = data
    if isinstance(data, dict):
        if "lines" in data:
            items = data["lines"]
        elif isinstance(data.get("scenes"), list):
            items = []
            for scene in data["scenes"]:
                if not isinstance(scene, dict) or not isinstance(scene.get("lines"), list):
                    raise SpeechError('台本 JSON の scenes[] には "lines" 配列が必要です')
                items.extend(scene["lines"])
    if not isinstance(items, list):
        raise SpeechError('台本 JSON は配列、{"lines": []}、{"scenes": []} のいずれかです')

    lines: list[SpeechLine] = []
    for number, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise SpeechError(f"台本の {number} 行目がオブジェクトではありません")
        text, tts = item.get("text"), item.get("tts_text")
        if not isinstance(text, str) or not text.strip():
            raise SpeechError(f"台本の {number} 行目に text がありません")
        if tts is not None and not isinstance(tts, str):
            raise SpeechError(f"台本の {number} 行目の tts_text が文字列ではありません")
        lines.append(SpeechLine(text, tts))
    if not lines:
        raise SpeechError("台本に行がありません")
    return lines


def _caption(sentence: str) -> str:
    return normalize_literal_escapes(sentence).replace("\r", " ").replace("\n", " ").strip()


def render_line_playlist(
    lines: list[SpeechLine], out_dir: Path, config
) -> tuple[Path, Path, list[PairResult]]:
    """One WAV per sentence pair, plus playlist.txt and captions.txt.

    The two files have the same number of lines, as ``say_enqueue.sh
    --wav-playlist --caption-chunks`` requires.  On any failure the WAVs made
    so far are removed and ``SpeechError`` is raised.
    """

    from . import speech

    results = [pair_lines(line) for line in lines]
    pairs = [pair for result in results for pair in result.pairs]
    if not pairs:
        raise speech.SpeechError("テキストが空です")
    for number, result in enumerate(results, start=1):
        if not result.aligned:
            speech._append_state_log(
                config,
                TEXT_LOG_NAME,
                TEXT_LOG_MAX_BYTES,
                f"TTS-MISMATCH {result.reason} line={number} | "
                f"{_caption(lines[number - 1].text)}"[:200],
            )

    out_dir = Path(out_dir).resolve()
    playlist = out_dir / PLAYLIST_NAME
    captions = out_dir / CAPTIONS_NAME
    made: list[Path] = []
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        playlist.unlink(missing_ok=True)
        captions.unlink(missing_ok=True)
        for index, (_shown, spoken) in enumerate(pairs):
            wav = out_dir / f"line_{index:03d}.wav"
            made.append(wav)
            speech.synthesize(spoken, wav, config)
        made += [playlist, captions]
        playlist.write_text("".join(f"{wav}\n" for wav in made[: len(pairs)]), encoding="utf-8")
        captions.write_text(
            "".join(f"{_caption(shown)}\n" for shown, _spoken in pairs), encoding="utf-8"
        )
    except (speech.SpeechError, OSError, ValueError, wave.Error) as exc:
        for file in made:
            file.unlink(missing_ok=True)
        raise speech.SpeechError(str(exc)) from exc
    return playlist, captions, results
