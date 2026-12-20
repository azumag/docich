"""Narrow adapters from paper notifications to existing Soren viewer queues."""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from ..comment_queue import comment_queue_dir
from ..config import ConfigError, GlobalConfig, load_game
from ..meriken_voice import resolve_meriken_speaker
from ..overlay_queue import append_event, regenerate_overlay
from .narration_style import strip_leading_preamble


class SorenOutputError(RuntimeError):
    """Raised when an existing Soren viewer-output queue cannot accept output."""


class HanjukuTerminalPendingError(SorenOutputError):
    """A validated earlier recap must enter the shared queue before new audio."""


def clean_generation_model_metadata(value: object) -> str:
    """Return bounded chain-agent metadata for speech sidecars, or empty."""
    if not isinstance(value, str) or len(value) > 128:
        return ""
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value) else ""


# Every scheduled/manual/operator PAPER corner is hosted by Meriken.
# Ordinary trading notifications retain the shared worker's default voice.
PAPER_PERSONA_CHUKA = "chuka"
PAPER_PERSONA_MERIKEN = "meriken"

# Common rotation keys do not identify their corner. PAPER's owner supplies
# that identity explicitly; legacy paper-corner keys remain supported.
def _is_paper_corner_delivery(event_id: str, *, corner_owner: str = "") -> bool:
    scope = str(event_id or "").split(":", 1)[0]
    return corner_owner == "paper" or scope == "paper-corner" or scope.startswith("paper-corner-")


def pick_paper_persona(event_id: str, *, corner_owner: str = "") -> str:
    """Keep PAPER on Meriken regardless of run date, scope, segment or retry."""
    return PAPER_PERSONA_MERIKEN if _is_paper_corner_delivery(event_id, corner_owner=corner_owner) else PAPER_PERSONA_CHUKA


_PAPER_CORNER_INTRO = "PAPER・暗号資産コーナーです。"
_LEGACY_PAPER_CORNER_INTRO = "PAPER・暗号資産の模擬売買コーナーです。"
_PAPER_CORNER_CHATTER = (
    "ここからは数字だけでなく、BOTが何を待っているのかも見ていきます。売買回数を増やすこと自体が目的ではなく、条件がそろわない時に何もしないのも立派な判断です。チャートが動いていても、勢い・平均からの乖離・資金上限などが噛み合わなければ見送ります。むしろ、何もしていない時間に理由が説明できるかがBOTの健全性を見るポイントです。",
    "短い値動きはかなり賑やかに見えますが、数秒の上下だけで飛びつくと往復ビンタになりやすいところです。画面のローソク足では細かな揺れを楽しみつつ、売買ロジック側は別の時間軸で条件を確認します。表示が細かくなっても、BOTまでせっかちにするわけではありません。この距離感は意外と大事です。",
    "BTC/JPYのような大型ペアでも、いつも取引するとは限りません。今のBOTは銘柄の知名度で買うのではなく、一定以上のモメンタムや平均からの乖離などを待ちます。大きな銘柄ほど値動きが比較的落ち着く時間もあり、条件未達なら普通に素通りします。『有名だから買う』をやらないのは、機械らしいところですね。",
    "PAPERでも手数料やスリッページを無視すると、細かい利益を積み上げる戦略ほど成績が実態より良く見えてしまいます。今回から模擬約定には取引コストを織り込み、画面に出る損益もコスト込みで見る前提にします。数十円の差でも、回数が増えれば効いてくるので、ここは地味ですが重要な現実寄せです。",
    "途中経過で利益が出ていても、一回の当たりだけでは戦略が良くなったとは言えません。逆に含み損があっても、決めた損切りや保有時間のルールの中なら即失敗とも限りません。いま見たいのは、エントリーした理由と、その後の値動きが噛み合っているかです。結果だけで後付けの物語を作らないように見ていきます。",
    "そろそろ終盤です。最後は勝った負けただけでなく、見送りが多すぎなかったか、特定銘柄へ偏らなかったか、コストを払っても残る優位性があったかを次の改善材料にします。何も起きなかった時間もデータです。派手な売買がなくても、次に変えるべき点が一つ見つかれば、この30分には十分意味があります。",
)


def _paper_corner_speech_text(text: str, event_id: str, *, corner_owner: str = "") -> str:
    """Keep the programme intro one-shot and add bounded between-segment talk.

    Paper-corner reports are durable and delivered every five minutes.  The
    original report text intentionally remains unchanged for the overlay; only
    speech is adapted here.  This keeps retry/dedupe semantics intact while
    preventing the programme title from being spoken on every periodic report.
    """
    body = str(text).strip()
    key = str(event_id or "")
    if not _is_paper_corner_delivery(key, corner_owner=corner_owner):
        return body
    parts = key.split(":")
    suffix = parts[-1]
    if suffix != "opening":
        for intro in (_PAPER_CORNER_INTRO, _LEGACY_PAPER_CORNER_INTRO):
            if body.startswith(intro):
                body = body[len(intro):].lstrip()
                break
    # Preamble removal is generation-side too (corner_script.parse_*), but a
    # durable/replayed text or a model that ignores the prompt must still not
    # open with 「結論からお伝えしますと、」 on air.
    body = strip_leading_preamble(body)
    # Only the direct timed report ids are paper-corner:<date>:<slot>.
    # Script ids are paper-corner:<date>:script:<n> and already contain
    # substantial narration, so do not append the periodic chatter to them.
    if len(parts) == 3 and suffix.isdigit():
        chatter = _PAPER_CORNER_CHATTER[int(suffix) % len(_PAPER_CORNER_CHATTER)]
        body = f"{body} {chatter}".strip()
    return body


def _safe_is_dir(path: Path) -> bool:
    """Python 3.12 raises ``PermissionError`` from ``is_dir`` on EACCES.

    A non-runtime host can have an unreadable ``/home/ubuntu/soren``; that is
    "not the soren root", not a fatal config error.
    """
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def resolve_soren_root(g: GlobalConfig) -> Path:
    raw = (g.webui.soren_root or "").strip()
    if raw:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = g.repo_root / candidate
        return candidate.resolve()
    try:
        game = load_game(g, "sorengame")
        soren_raw = game.raw.get("soren", {}) if isinstance(game.raw, dict) else {}
        runtime_raw = soren_raw.get("root", "") if isinstance(soren_raw, dict) else ""
        if isinstance(runtime_raw, str) and runtime_raw.strip():
            runtime = Path(runtime_raw.strip()).expanduser()
            if not runtime.is_absolute():
                runtime = g.repo_root / runtime
            runtime = runtime.resolve()
            if _safe_is_dir(runtime):
                return runtime
    except ConfigError:
        pass
    candidate = g.repo_root / "games" / "soviet_now"
    if _safe_is_file(candidate / "eloop_lib.sh"):
        return candidate.resolve()
    cwd = Path.cwd()
    if _safe_is_file(cwd / "eloop_lib.sh"):
        return cwd.resolve()
    return candidate.resolve()


def send_overlay(g: GlobalConfig, payload: dict[str, object]) -> None:
    root = resolve_soren_root(g)
    try:
        # Keep queue mutation and HTML regeneration separately observable. If a
        # process dies after the queue write, exact-event dedupe makes retry safe.
        append_event(root, payload, strict=True, regenerate=False)
        if not regenerate_overlay(root):
            raise SorenOutputError("Soren overlay regeneration failed")
    except SorenOutputError:
        raise
    except Exception as exc:
        raise SorenOutputError("Soren overlay queue delivery failed") from exc


def _retry_pending_hanjuku_terminal(g: GlobalConfig, *, exclude_key: str = "") -> None:
    """Drain validated terminal recaps before publishing later audio.

    Both corners share the Soren outbox, so a pending recap of either family
    member blocks later audio.  The original runs first and behaves exactly as
    before; a speedrun failure other than "still pending" never blocks it.
    """
    from ..hanjuku_family import FAMILY, ORIGINAL, module

    for game in (ORIGINAL, *sorted(FAMILY - {ORIGINAL})):
        if game == ORIGINAL:
            drained = module(game, "hanjuku_narration").retry_pending_terminal_deliveries(
                g, exclude_key=exclude_key)
        else:
            try:
                drained = module(game, "hanjuku_narration").retry_pending_terminal_deliveries(
                    g, exclude_key=exclude_key)
            except Exception:  # noqa: BLE001 - the original corner must keep its audio
                logging.getLogger(__name__).warning(
                    "%s terminal recap retry failed", game, exc_info=True)
                continue
        if not drained:
            raise HanjukuTerminalPendingError(
                "A prior Hanjuku terminal recap is still pending in the audio outbox"
            )


def enqueue_paper_corner_speech(g: GlobalConfig, text: str, *, event_id: str = "",
                                generation_model: str = "") -> None:
    """PAPER-owned delivery, including the shared rotation namespace."""
    enqueue_speech(g, text, event_id=event_id, corner_owner="paper",
                   generation_model=generation_model)


def enqueue_speech(g: GlobalConfig, text: str, *, event_id: str = "", corner_owner: str = "",
                   generation_model: str = "") -> None:
    # Reuse the same production Soren comment-audio queue used by Web UI.  The
    # paper event id is a durable sink-side dedupe key so a crash after enqueue
    # but before notification ACK cannot cause a later replay.
    _retry_pending_hanjuku_terminal(g)
    speech_text = _paper_corner_speech_text(text, event_id, corner_owner=corner_owner)
    root = resolve_soren_root(g)
    speaker = ""
    if pick_paper_persona(event_id, corner_owner=corner_owner) == PAPER_PERSONA_MERIKEN:
        speaker = resolve_meriken_speaker(g, root)
    try:
        from .. import webui
        model_kwargs = {"generation_model": generation_model} if generation_model else {}
        result = webui._enqueue_audio_text(
            root, speech_text, "crypto_paper", speaker=speaker, delivery_key=event_id,
            **model_kwargs,
        )
    except Exception as exc:
        raise SorenOutputError("Soren audio queue delivery failed") from exc
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise SorenOutputError("Soren audio queue rejected notification")


def enqueue_chat(
    g: GlobalConfig, text: str, *, source: str = "docich", delivery_key: str = "",
) -> None:
    """Post one Twitch chat line via the Soren outbound chat queue.

    Same-VM only: runs ``enqueue_chat_message`` from lib/outbound_queue.sh
    with the Soren root as cwd so its relative queue/pause paths resolve.
    Chat-paused or duplicate-suppressed posts are sink-side no-ops (rc=0).
    An optional delivery key distinguishes equal passages without changing the
    source category, mirror exclusion rules, or visible text.
    """
    import subprocess

    if not text or not text.strip():
        raise SorenOutputError("empty chat text")
    root = resolve_soren_root(g)
    command = [
        "bash", "-c", 'source lib/outbound_queue.sh && enqueue_chat_message "$0" "$1"',
        text, source,
    ]
    if delivery_key:
        command[2] = 'source lib/outbound_queue.sh && enqueue_chat_message "$0" "$1" 5 "$2"'
        command.append(delivery_key)
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            text=True,
            capture_output=True,
            timeout=30.0,
            check=False,
        )
    except Exception as exc:
        raise SorenOutputError("Soren chat queue delivery failed") from exc
    if proc.returncode != 0:
        raise SorenOutputError(
            f"Soren chat queue rejected notification: {(proc.stderr or '').strip()[:200]}"
        )


def enqueue_audio_text(
    g: GlobalConfig, text: str, *, context: str = "soren91", speaker: str = "",
    runtime_fence: dict | None = None, dedup_scope: str = "",
    generation_model: str = "",
) -> None:
    """Enqueue one TTS line into the Soren audio queue with an explicit speaker.

    Used so the Soren91 (Meriken) corner speaks in the Meriken voice rather
    than the default host speaker.  Same-VM only; paused/duplicate-suppressed
    enqueues are sink-side no-ops (rc=0).

    ``runtime_fence`` binds the line to one live game-switch runtime so a
    stopped or superseded run cannot still be heard.  ``dedup_scope`` narrows
    the same-text suppression to one runtime occurrence, so a legitimate
    repeat in a later scene or a later run is spoken instead of dropped.
    """
    import subprocess

    if not text or not text.strip():
        raise SorenOutputError("empty audio text")
    if generation_model and clean_generation_model_metadata(generation_model) != generation_model:
        raise SorenOutputError("invalid generation model metadata")
    _retry_pending_hanjuku_terminal(g)
    root = resolve_soren_root(g)
    command = ["bash", "-c",
               'source lib/outbound_queue.sh && enqueue_audio_text "$0" "$1" "$2"',
               text, context, str(speaker)]
    if runtime_fence is not None:
        command[2] = 'source lib/outbound_queue.sh && enqueue_audio_text "$0" "$1" "$2" "$3"'
        command.append(json.dumps(runtime_fence, separators=(",", ":")))
    if dedup_scope:
        if runtime_fence is None:
            command[2] = 'source lib/outbound_queue.sh && enqueue_audio_text "$0" "$1" "$2" "" "$3"'
        else:
            command[2] = 'source lib/outbound_queue.sh && enqueue_audio_text "$0" "$1" "$2" "$3" "$4"'
        command.append(str(dedup_scope))
    try:
        env = os.environ.copy()
        # Share the reader's resolved queue without sourcing the whole .env.
        env["COMMENT_QUEUE_DIR"] = str(comment_queue_dir(root))
        if generation_model:
            env["COMMENT_AUDIO_GENERATION_MODEL"] = generation_model
        else:
            env.pop("COMMENT_AUDIO_GENERATION_MODEL", None)
        proc = subprocess.run(
            command,
            cwd=str(root),
            env=env,
            text=True,
            capture_output=True,
            timeout=30.0,
            check=False,
        )
    except Exception as exc:
        raise SorenOutputError("Soren audio queue delivery failed") from exc
    if proc.returncode != 0:
        raise SorenOutputError(
            f"Soren audio queue rejected notification: {(proc.stderr or '').strip()[:200]}"
        )


def enqueue_hanjuku_terminal(
    g: GlobalConfig, text: str, *, context: str = "hanjuku_terminal",
    speaker: str = "", delivery_key: str,
) -> dict[str, object]:
    """Publish a fixed Hanjuku end recap through the durable shared outbox.

    Ordinary Hanjuku narration remains on the fenced shell queue. The terminal
    snapshot instead gets a run-scoped receipt because its source run may be
    torn down as soon as the recap is queued.
    """
    if context != "hanjuku_terminal" or not delivery_key.startswith("hanjuku-terminal:"):
        raise SorenOutputError("Hanjuku terminal delivery key is invalid")
    _retry_pending_hanjuku_terminal(g, exclude_key=delivery_key)
    root = resolve_soren_root(g)
    try:
        from .. import webui
        result = webui._enqueue_audio_text(
            root, text, "hanjuku_terminal", speaker=speaker,
            delivery_key=delivery_key,
        )
    except Exception as exc:
        raise SorenOutputError("Hanjuku terminal audio queue delivery failed") from exc
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise SorenOutputError("Hanjuku terminal audio queue rejected recap")
    return result
