#!/usr/bin/env python3
"""Detect a frozen game area on the live stream from public thumbnails.

docich#7784: the soviet game board froze for over ninety minutes while the
sidebar clock, telemetry graphs and audio meters kept animating, so any
whole-frame change measurement never fired and a viewer report was the first
signal.  This probe is the external black-box detector for that failure mode
(docich#7785): it never touches the VM, the encoder or any credential.  It
reads the public, credential-less Twitch preview thumbnail (the same object a
viewer's browser loads), crops the central game area — excluding the top stat
bar, the right telemetry rail, the bottom ticker and the always-animated
LIVE STATUS / BGM meter strips — and measures how much of it actually moved
since the previous run.

The measurement is an epsilon-filtered changed-pixel fraction: video
compression noise shifts nearly every pixel of a frozen frame by a few levels,
so a raw diff never reaches zero, but almost no pixel of a frozen frame moves
by more than twenty levels.  Real content — gameplay, typewriter text, even a
slowly advancing dialogue — moves contiguous regions far beyond that.  A frame
pair is ``frozen`` when under ``FROZEN_FRACTION`` of the crop's pixels changed.

A second single-frame detector covers the harder failure seen in docich#8991:
the game video can disappear behind the overlay's centred waiting panel while
the rest of the broadcast stays live.  Motion comparison eventually notices
that as a frozen frame, but far too late.  The geometric black-waiting check
requires two independent samples spanning ten minutes, so normal corner
handoff waits do not alert while a viewer-visible dead video path does.

The Twitch CDN caches each thumbnail object for ``max-age=300``, so frames
inside one five-minute window are byte-identical and sampling faster is
pointless; the workflow runs every twenty minutes and always compares across
runs.  State (the previous crop and the streak) is a small JSON file carried
between runs by the workflow cache.  The probe keeps exactly one deduplicated
Issue open while the frozen streak is both long enough in count and in wall
time, and closes it as soon as motion is measured again.  Every failure —
offline stream, unreachable CDN, unparsable image, missing state — fails
closed: nothing is filed, nothing is closed, the streak is left untouched.

Only fixed fields are published: the measured fraction, the streak length,
ages, crop geometry and run links.  No frame content, paths or credentials.

Exit codes: 0 evaluated, inputs unavailable (an offline stream is a normal
state, and a red workflow run must never alert on it), or nothing to do;
3 a bounded Issue mutation failed.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import io
import json
import subprocess
import sys
from typing import Callable, Sequence

sys.path.insert(0, "src")
sys.path.insert(0, ".")

ALERT_TITLE = "[stream] 配信ゲーム領域の凍結アラート"
DEFAULT_CHANNEL = "dociai"
DEFAULT_SERVER = "https://github.com"

# The crop is proportional so resolution changes in the thumbnail do not move
# it.  Measured on the 1280x720 composite (2026-12-23): the right telemetry
# rail starts at x~968/1280=0.756, the top stat bar ends at y~78/720=0.108,
# the nation-icon row and the audio-reactive BGM meter live below
# y~540/720=0.75.  Everything inside the box is game content in every corner
# layout; everything always-animated sits outside it.
CROP = (0.0, 0.11, 0.75, 0.75)      # left, top, right, bottom as fractions
SAMPLE_SIZE = (320, 168)            # downscale: smoothing also suppresses noise
EPSILON = 20                        # compression noise stays well under this
# Calibrated on the real stream, docich#7784 (2026-12-23): distinct frames of
# the genuinely frozen game measure exactly 0.0 (a pixel-static encoder input
# converges; compression noise never reaches epsilon).  A lone blinking cursor
# already measures ~0.0014, one small text line ~0.01, real gameplay far more.
# The threshold sits far above the frozen floor and far below any live content.
FROZEN_FRACTION = 0.0005            # a live game area never moves this little
REQUIRED_STREAK = 2                 # consecutive frozen comparisons before filing
REQUIRED_MINUTES = 40.0             # ... and the streak must span at least this
# A corner whose video window died is replaced by the overlay's centred
# "waiting" panel over an otherwise pixel-black game area.  That is not a
# legitimate static game screen, so it needs a much shorter confirmation than
# the conservative frozen-motion detector: two independent samples spanning
# ten minutes.  Normal corner handoff waits are shorter than this; a wait that
# is not is already viewer-visible failure even when the encoder is healthy.
REQUIRED_BLANK_STREAK = 2
REQUIRED_BLANK_MINUTES = 10.0
MAX_GAP_MINUTES = 120.0             # older baselines are stale: reset instead
# The CDN caches each thumbnail for max-age=300, so two samples inside one
# five-minute window are the same object: byte-identical even when the game
# is live, measuring a spurious frozen 0.0.  Comparisons closer than this
# are meaningless, so they are skipped entirely - streak and baseline both
# untouched - instead of feeding the frozen streak.  (docich#7785: the
# chain-triggered probe can fire minutes apart during merge activity.)
MIN_GAP_MINUTES = 6.0               # one full CDN cache window plus margin
THUMBNAIL = "https://static-cdn.jtvnw.net/previews-ttv/live_user_{channel}-1280x720.jpg"

EXIT_OK = 0
EXIT_UNAVAILABLE = 0  # unavailable inputs are not a workflow failure
EXIT_PUBLISH_FAILED = 3

Runner = Callable[[Sequence[str]], str]


def fetch_thumbnail(channel: str, *, urlopen, timeout: int = 15) -> bytes | None:
    """The current preview thumbnail bytes, or None when unreachable."""

    import re
    import urllib.request
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", channel or ""):
        return None
    request = urllib.request.Request(
        THUMBNAIL.format(channel=channel),
        headers={"User-Agent": "docich-stream-visual-probe"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # type: ignore[operator]
            body = response.read()
    except Exception:
        return None
    return body or None


def crop_sample(image_bytes: bytes, crop=CROP, size=SAMPLE_SIZE):
    """The grayscale, downscaled game-area sample, or None when unparsable."""

    try:
        from PIL import Image
        image = Image.open(io.BytesIO(image_bytes)).convert("L")
        width, height = image.size
        box = (int(crop[0] * width), int(crop[1] * height),
               int(crop[2] * width), int(crop[3] * height))
        return image.crop(box).resize(size)
    except Exception:
        return None


def sample_bytes(image) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def changed_fraction(previous: bytes, current: bytes, epsilon: int = EPSILON) -> float | None:
    """Fraction of pixels whose level moved by more than ``epsilon``.

    Compression noise on a frozen frame shifts pixels by a handful of levels;
    the epsilon filter drops all of it, so a frozen pair measures near zero
    while real motion — even a few lines of typewriter text — measures orders
    of magnitude higher.
    """

    try:
        from PIL import Image, ImageChops
        older = Image.open(io.BytesIO(previous))
        newer = Image.open(io.BytesIO(current))
        if older.size != newer.size:
            return None
        diff = ImageChops.difference(older, newer)
        histogram = diff.histogram()
        total = older.size[0] * older.size[1]
        moved = sum(histogram[epsilon + 1:])
        return moved / total if total else None
    except Exception:
        return None


def waiting_black_frame(sample) -> tuple[bool, int, int]:
    """Whether the downscaled crop is the overlay's black waiting presentation.

    Returns ``(matched, band_rows, outside_bright)``.  The detector is
    deliberately geometric rather than OCR: in the failure mode measured on
    2026-12-31 the centred waiting panel occupied a broad horizontal band at
    roughly 55-67% of the game crop, while every pixel outside that band and
    the panel frame was uniform black.  Terminal games can also be dark, but
    any visible glyph produces bright pixels outside the waiting band, and a
    genuine map never forms the broad rectangular band signature.  The small
    numeric tuple is safe to persist/log; no image content or text is kept.
    """

    try:
        width, height = sample.size
        pixels = sample.load()
    except Exception:
        return (False, 0, 0)
    band_top = int(height * 0.55)
    band_bottom = min(height, int(height * 0.67) + 1)
    band_left = int(width * 0.04)
    band_right = int(width * 0.96)
    strong_rows = 0
    for y in range(band_top, band_bottom):
        values = [pixels[x, y] for x in range(band_left, band_right)]
        if values and sum(value > 10 for value in values) / len(values) >= 0.55:
            strong_rows += 1
    outside_bright = 0
    outside_rows = list(range(4, max(4, band_top)))
    outside_rows.extend(range(min(height, band_bottom), max(min(height, band_bottom), height - 4)))
    for y in outside_rows:
        for x in range(4, width - 4):
            if pixels[x, y] > 30:
                outside_bright += 1
    # Eight rows is about three broadcast pixels vertically after the fixed
    # downscale.  Twenty bright pixels is far below even one anti-aliased
    # terminal glyph cluster, while compression over the true black surround
    # measured zero outside the waiting panel.
    return (strong_rows >= 8 and outside_bright <= 20, strong_rows, outside_bright)


def evaluate_blank(streak: int, first_blank_at: str | None, blank: bool,
                   now: dt.datetime) -> tuple[int, str | None, bool]:
    """Advance the black waiting streak and return whether it may alert."""

    if blank:
        streak += 1
        if first_blank_at is None:
            first_blank_at = now.isoformat()
    else:
        streak, first_blank_at = 0, None
    span = 0.0
    if first_blank_at is not None:
        try:
            span = (now - parse_time(first_blank_at)).total_seconds() / 60.0
        except ValueError:
            span = 0.0
    alerting = streak >= REQUIRED_BLANK_STREAK and span >= REQUIRED_BLANK_MINUTES
    return streak, first_blank_at, alerting


def parse_time(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def evaluate(streak: int, first_frozen_at: str | None, frozen: bool,
             now: dt.datetime) -> tuple[int, str | None, bool]:
    """The next streak state, and whether the alert condition holds.

    The alert needs both a consecutive frozen count and a minimum wall-clock
    span, so a lucky pair of quiet frames can never file by itself.
    """

    if frozen:
        streak += 1
        if first_frozen_at is None:
            first_frozen_at = now.isoformat()
    else:
        streak, first_frozen_at = 0, None
    span = 0.0
    if first_frozen_at is not None:
        try:
            span = (now - parse_time(first_frozen_at)).total_seconds() / 60.0
        except ValueError:
            span = 0.0
    alerting = streak >= REQUIRED_STREAK and span >= REQUIRED_MINUTES
    return streak, first_frozen_at, alerting


def load_state(path) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path, state: dict) -> None:
    import os
    parent = os.path.dirname(os.path.abspath(str(path)))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle)


class QueryError(Exception):
    pass


def real_runner(argv: Sequence[str]) -> str:
    completed = subprocess.run(
        ["gh", *argv], capture_output=True, text=True, timeout=60, check=False)
    if completed.returncode != 0:
        raise QueryError("gh query failed")
    return completed.stdout


def open_alert_number(runner: Runner, repo: str) -> int | None:
    out = runner(["issue", "list", "--repo", repo, "--state", "open",
                  "--search", f'"{ALERT_TITLE}" in:title', "--limit", "10",
                  "--json", "number,title", "--jq",
                  f".[] | select(.title == {json.dumps(ALERT_TITLE)}) | .number"])
    for line in out.splitlines():
        line = line.strip()
        if line:
            if not line.isdigit():
                raise QueryError("unexpected alert issue list shape")
            return int(line)
    return None


def render_body(*, server: str, repo: str, run_id: str, fraction: float | None,
                streak: int, first_frozen_at: str | None,
                blank_streak: int = 0, first_blank_at: str | None = None,
                blank_alerting: bool = False) -> str:
    measured = f"{fraction:.5f}" if fraction is not None else "unknown"
    headline = (
        "配信は live ですがゲーム領域が黒画面の待機表示のままです。"
        if blank_alerting
        else "配信は live ですがゲーム領域の映像が凍結しています。"
    )
    return "\n".join((
        headline,
        "",
        f"- 変化画素率: {measured} (閾値 {FROZEN_FRACTION})",
        f"- 連続凍結検出: {streak} 回 / 開始: {first_frozen_at or 'unknown'}",
        f"- 黒画面待機検出: {blank_streak} 回 / 開始: {first_blank_at or 'unknown'}",
        f"- 検出 run: {server}/{repo}/actions/runs/{run_id}",
        "",
        "サイドバーの時計・グラフや BGM メーターが動いていてもゲーム領域だけが",
        "停止する障害 (docich#7784) を、公開プレビュー画像の黒箱観測で検出しています",
        "(docich#7785)。黒画面の待機表示が続く場合も同じIssueで追跡し、",
        "ゲーム領域の動きが戻るとこの Issue は自動で close されます。",
    ))


def sync_issue(runner: Runner, *, repo: str, server: str, run_id: str,
               alerting: bool, motion_seen: bool, fraction: float | None,
               streak: int, first_frozen_at: str | None,
               blank_streak: int = 0, first_blank_at: str | None = None,
               blank_alerting: bool = False,
               log: Callable[[str], None] = print) -> int:
    try:
        number = open_alert_number(runner, repo)
    except QueryError:
        log("alert lookup unavailable; issue state left unchanged")
        return EXIT_OK
    try:
        if alerting:
            body = render_body(server=server, repo=repo, run_id=run_id,
                               fraction=fraction, streak=streak,
                               first_frozen_at=first_frozen_at,
                               blank_streak=blank_streak,
                               first_blank_at=first_blank_at,
                               blank_alerting=blank_alerting)
            if number is None:
                runner(["issue", "create", "--repo", repo,
                        "--title", ALERT_TITLE, "--body", body])
                log("frozen game area alert filed")
            else:
                runner(["issue", "comment", str(number), "--repo", repo,
                        "--body", body])
                log(f"frozen game area alert refreshed on #{number}")
        elif number is not None and motion_seen:
            runner(["issue", "close", str(number), "--repo", repo,
                    "--comment", "ゲーム領域の動きを確認したため自動で close します。"])
            log(f"motion measured again; alert #{number} closed")
    except QueryError:
        log("alert issue mutation failed")
        return EXIT_PUBLISH_FAILED
    return EXIT_OK


def run(argv=None, *, runner: Runner | None = None, urlopen=None,
        log: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--server", default=DEFAULT_SERVER)
    parser.add_argument("--run-id", default="0")
    parser.add_argument("--channel", default=DEFAULT_CHANNEL)
    parser.add_argument("--state-file", required=True)
    parser.add_argument("--now", default=None)
    args = parser.parse_args(argv)

    import urllib.request
    opener = urlopen or urllib.request.urlopen
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)

    from docich.stream_external_probes import twitch_channel_is_live
    live = twitch_channel_is_live(args.channel, urlopen=opener)
    if live is not True:
        log(f"channel not verifiably live (probe={live}); state untouched")
        return EXIT_UNAVAILABLE

    thumbnail = fetch_thumbnail(args.channel, urlopen=opener)
    if thumbnail is None:
        log("thumbnail unavailable; state untouched")
        return EXIT_UNAVAILABLE
    sample = crop_sample(thumbnail)
    if sample is None:
        log("thumbnail unparsable; state untouched")
        return EXIT_UNAVAILABLE

    state = load_state(args.state_file)
    streak = int(state.get("streak") or 0)
    first_frozen_at = state.get("first_frozen_at")
    blank, blank_rows, blank_outside_bright = waiting_black_frame(sample)
    blank_streak = int(state.get("blank_streak") or 0)
    first_blank_at = state.get("first_blank_at")
    fraction = None
    frozen = False
    motion_seen = False
    frozen_alerting = False

    previous = state.get("sample")
    previous_at = state.get("at")
    compared = False
    continuous_blank_evidence = False
    if previous and previous_at:
        try:
            gap = (now - parse_time(previous_at)).total_seconds() / 60.0
        except ValueError:
            gap = None
        if gap is not None and 0 <= gap < MIN_GAP_MINUTES:
            log(f"gap {gap:.1f}m is inside one CDN cache window; "
                "comparison skipped, streak and baseline untouched")
            return EXIT_UNAVAILABLE
        if gap is not None and 0 <= gap <= MAX_GAP_MINUTES:
            continuous_blank_evidence = True
            fraction = changed_fraction(base64.b64decode(previous), sample_bytes(sample))
            if fraction is not None:
                compared = True
                frozen = fraction < FROZEN_FRACTION
                motion_seen = not frozen
                streak, first_frozen_at, frozen_alerting = evaluate(
                    streak, first_frozen_at, frozen, now)
    if not continuous_blank_evidence:
        # Blank waiting evidence is independent only across consecutive probe
        # times.  A stale, future, missing or unparsable baseline must not join
        # two transient rotation screens into one long blackout incident.
        blank_streak, first_blank_at = 0, None
    blank_streak, first_blank_at, blank_alerting = evaluate_blank(
        blank_streak, first_blank_at, blank, now)
    if not compared:
        # No usable baseline (first run, stale or unparsable): reset the streak
        # and treat this frame purely as the next baseline.
        streak, first_frozen_at, frozen_alerting = 0, None, False

    alerting = frozen_alerting or blank_alerting
    save_state(args.state_file, {
        "version": 1,
        "sample": base64.b64encode(sample_bytes(sample)).decode("ascii"),
        "at": now.isoformat(),
        "streak": streak,
        "first_frozen_at": first_frozen_at,
        "fraction": fraction,
        "blank_streak": blank_streak,
        "first_blank_at": first_blank_at,
        "blank_rows": blank_rows,
        "blank_outside_bright": blank_outside_bright,
    })
    log(f"fraction={fraction} frozen={frozen} streak={streak} "
        f"blank={blank} blank_streak={blank_streak} alerting={alerting}")

    return sync_issue(runner or real_runner, repo=args.repo, server=args.server,
                      run_id=args.run_id, alerting=alerting,
                      motion_seen=motion_seen and not blank and not alerting,
                      fraction=fraction, streak=streak,
                      first_frozen_at=first_frozen_at,
                      blank_streak=blank_streak,
                      first_blank_at=first_blank_at,
                      blank_alerting=blank_alerting, log=log)


if __name__ == "__main__":
    sys.exit(run())
