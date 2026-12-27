"""Bounded, auditable scenario generation for the participatory TRPG corner.

Untrusted model output never becomes game state directly. Every candidate is
normalized by :func:`trpg_corner.validate_scenario` and then checked as a
finite scene graph. Generated scenarios are staged by the rotation request id,
so retries and replacement runtimes reuse one immutable story instead of
asking the model again.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import tempfile
from typing import Any, Mapping

from . import trpg_corner as core
from .ai_generate import AiError, run_prompt

GENERATION_LABEL = "CORNER:trpg-scenario"
GENERATION_TIMEOUT_S = 15
GENERATION_OVERALL_TIMEOUT_S = 20.0
DEFAULT_DURATION_MINUTES = 12
MAX_PATH_SCENES = 3
# The ballot opens after the scene is read out, bounded by SCENE_MAX_SECONDS.
# The prompt asks for 160 characters; a little overshoot is still readable.
MAX_SCENE_CHARS = 200
SCENE_SECONDS = (core.SCENE_MAX_SECONDS + core.MAX_VOTE_WINDOW_DEFAULT
                 + core.CLOSE_GRACE_SECONDS + core.RESOLVE_SECONDS)
REVEAL_SECONDS = core.REVEAL_MAX_SECONDS
RESTORE_RESERVE_SECONDS = 30
HISTORY_FILE = "trpg_scenario_history.jsonl"
HISTORY_LOCK = ".trpg_scenario_history.lock"
HISTORY_LIMIT = 100
STAGE_DIR = "staged_scenarios"
MAX_STAGE_FILES = 32
PROGRAM_STATE_FILENAME = "trpg_corner_state.json"
MAX_GENERATED_OUTPUT_BYTES = core.MAX_BYTES
MAX_STAGE_BYTES = core.MAX_BYTES + 64 * 1024
MAX_HISTORY_BYTES = 2 * 1024 * 1024


def generation_agents(settings: Mapping[str, Any], env: Mapping[str, str] | None = None) -> str:
    """Resolve the existing operator model chain without inventing providers."""

    env = os.environ if env is None else env
    if "generation_agents" in settings:
        value = settings.get("generation_agents")
        if not isinstance(value, str):
            raise core.TrpgCornerError("trpg generation_agents must be a string")
        return value.strip()
    return (env.get("TRPG_GENERATION_AGENTS", "").strip()
            or env.get("RADIO_AGENTS", "").strip()
            or env.get("AI_COMMON_AGENTS", "").strip())


def _seed(request_id: str) -> str:
    return hashlib.sha256(request_id.encode("utf-8")).hexdigest()


def _canonical_bytes(story: Mapping[str, Any]) -> bytes:
    return json.dumps(story, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def scenario_hash(story: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_bytes(story)).hexdigest()


def _reject_controls(value: Any) -> None:
    if isinstance(value, str):
        if any(ord(ch) < 0x20 and ch not in "\n\t" for ch in value):
            raise core.TrpgCornerError("generated trpg scenario contains control characters")
    elif isinstance(value, list):
        for item in value:
            _reject_controls(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            _reject_controls(key)
            _reject_controls(item)


def validate_generated_scenario(raw: Any, *, duration_minutes: int = DEFAULT_DURATION_MINUTES) -> dict:
    """Validate shape plus graph termination for an untrusted generated story."""

    story = core.validate_scenario(raw)
    if story["duration_minutes"] != duration_minutes:
        raise core.TrpgCornerError("generated trpg duration does not match the slot")
    if story.get("climax") is None:
        raise core.TrpgCornerError("generated trpg scenario requires a climax")
    _reject_controls(story)
    if any(len(scene["text"]) > MAX_SCENE_CHARS for scene in story["scenes"]):
        raise core.TrpgCornerError("generated trpg scene is too long to read out")

    by_id = {scene["id"]: scene for scene in story["scenes"]}
    reachable: set[str] = set()
    visiting: set[str] = set()
    memo: dict[str, int] = {}

    def visit(scene_id: str) -> int:
        if scene_id in visiting:
            raise core.TrpgCornerError("generated trpg scenario contains a scene cycle")
        if scene_id in memo:
            return memo[scene_id]
        visiting.add(scene_id)
        reachable.add(scene_id)
        child_depths = []
        for target in by_id[scene_id]["next"].values():
            if target is not None:
                child_depths.append(visit(target))
        visiting.remove(scene_id)
        depth = 1 + (max(child_depths) if child_depths else 0)
        memo[scene_id] = depth
        return depth

    longest = visit(story["first_scene"])
    if reachable != set(by_id):
        raise core.TrpgCornerError("generated trpg scenario contains unreachable scenes")
    if longest > MAX_PATH_SCENES:
        raise core.TrpgCornerError("generated trpg scenario path is too long")

    climax_seconds = int(story["climax"]["window_seconds"]) + core.CLOSE_GRACE_SECONDS
    estimated = longest * SCENE_SECONDS + climax_seconds + REVEAL_SECONDS
    if estimated > duration_minutes * 60 - RESTORE_RESERVE_SECONDS:
        raise core.TrpgCornerError("generated trpg scenario cannot finish inside the slot budget")
    return story


# The fallback is audience-facing, so every case states the concrete records
# and the exact mismatch instead of using abstract mystery boilerplate.
_FALLBACK_CASES = [
    {
        "title": "閉鎖研究棟の停電",
        "suspects": ["主任研究員", "警備責任者", "設備技師"],
        "trick": "非常電源の時刻記録",
        "opening": "閉鎖研究棟の停電。警備日誌は23:10に『非常電源 復旧』、設備計測は23:18まで『電圧0』を記録している。8分の食い違いがある。最初に何を確かめる？",
        "first_choices": ["復旧時刻の記録を照合する", "非常電源を操作できた人物を洗う"],
        "middle": "非常電源は警備室と設備室の両方から操作でき、主任研究員は『23時台は実験室にいた』と証言している。次はどちらから詰める？",
        "middle_choices": ["関係者の証言を比較する", "設備室の操作履歴を調べる"],
        "final": "設備計測には23:10の復旧操作がなく、警備日誌の説明と両立しない。最後の確認を選んで推理へ進む。",
        "final_choices": ["警備室の開錠履歴を確認する", "設備室の操作履歴を確認する"],
    },
    {
        "title": "夜行列車の消えた荷物",
        "suspects": ["車掌", "旅行作家", "行商人"],
        "trick": "連結部の通過記録",
        "opening": "夜行列車で荷物が消えた。車掌の巡回表は2:10に『3号車連結部 通過なし』、センサー記録は2:12に『3号車連結部 1回通過』。2分の食い違いがある。最初に何を確かめる？",
        "first_choices": ["通過時刻の記録を照合する", "連結部へ行けた人物を洗う"],
        "middle": "連結部のセンサーはドア開閉に反応するが、車掌は2時台の巡回表をあとから書き写したと話している。次はどちらから詰める？",
        "middle_choices": ["巡回表の証言を比較する", "センサーと車内の移動経路を照合する"],
        "final": "巡回表の写しだけが2:12の通過を記録しておらず、原本の説明と両立しない。原本と写し、移動経路のどちらを確かめて推理へ進む？",
        "final_choices": ["巡回表の原本と写しを比べる", "2時台の車内移動を並べる"],
    },
    {
        "title": "山荘の壊れた無線",
        "suspects": ["管理人", "登山家", "気象観測員"],
        "trick": "予備電池の交換記録",
        "opening": "山荘で無線が壊れた。管理人の点検簿は18:40に『予備電池あり』、気象観測員の作業メモは18:30に『予備電池は空』。10分の間に説明が食い違う。最初に何を確かめる？",
        "first_choices": ["予備電池の有無を確認する", "電池に触れられた人物を洗う"],
        "middle": "予備電池は無線室と観測小屋に1本ずつあり、登山家は18時台に山道へ出たと証言している。次はどちらから詰める？",
        "middle_choices": ["関係者の証言を比較する", "電池の製造番号を調べる"],
        "final": "点検簿には交換済みとあるが、無線室の電池は製造番号が記録と違う。最後の確認を選んで推理へ進む。",
        "final_choices": ["電池の製造番号を確認する", "18時台の山道と小屋の動きを確認する"],
    },
    {
        "title": "博物館の消えた展示品",
        "suspects": ["学芸員", "修復師", "夜間警備員"],
        "trick": "収蔵庫の温度ログ",
        "opening": "博物館で展示品が消えた。入退室記録は21:05に『修復師だけ退出』、温度ログは21:03から21:09まで『扉開放を示す急上昇』。退出後も開いていたように見える。最初に何を確かめる？",
        "first_choices": ["退出時刻と温度ログを照合する", "収蔵庫へ入れた人物を洗う"],
        "middle": "温度ログは扉が90秒以上開くと上がり、学芸員は21時台は別室で撮影していたと証言している。次はどちらから詰める？",
        "middle_choices": ["関係者の証言を比較する", "扉の開閉記録を調べる"],
        "final": "夜間警備員の巡回メモは21:00に『収蔵庫 閉』とあるが、温度はその後も上昇している。記録と証言が両立しない。最後の確認を選んで推理へ進む。",
        "final_choices": ["巡回メモの時刻を確認する", "扉の開閉記録を確認する"],
    },
]


def deterministic_scenario(seed: str, *, duration_minutes: int = DEFAULT_DURATION_MINUTES) -> dict:
    """Create a varied but fully deterministic fallback from a request seed."""

    rng = random.Random(int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16], 16))
    case = rng.choice(_FALLBACK_CASES)
    title = case["title"]
    suspects = case["suspects"]
    trick = case["trick"]
    answer = rng.choice(suspects)
    scene_templates = [
        ("s1", case["opening"], case["first_choices"], {"1": "s2", "2": "s2"}),
        ("s2", case["middle"], case["middle_choices"], {"1": "s3", "2": "s3"}),
        ("s3", case["final"], case["final_choices"], {"1": None, "2": None}),
    ]
    raw = {
        "id": f"auto-{seed[:16]}",
        "title": title,
        "genre": "both",
        "duration_minutes": duration_minutes,
        "scenes": [
            {"id": sid, "text": text, "choices": choices, "next": nxt}
            for sid, text, choices, nxt in scene_templates
        ],
        "climax": {
            "suspects": suspects,
            "answer": answer,
            "trick": trick,
            "window_seconds": core.MAX_ACCUSE_WINDOW_DEFAULT,
        },
    }
    return validate_generated_scenario(raw, duration_minutes=duration_minutes)


def preview_scenario(settings: Mapping[str, Any], *, duration_minutes: int = DEFAULT_DURATION_MINUTES,
                     env: Mapping[str, str] | None = None) -> dict:
    """Cheap eligibility/preflight proof; never invokes a model."""

    generation_agents(settings, env)
    return deterministic_scenario("eligibility-preview", duration_minutes=duration_minutes)


def _prompt(seed: str, duration_minutes: int) -> str:
    return f"""あなたは配信向け参加型TRPG/短編ミステリーのシナリオ生成器です。
次の制約をすべて満たすJSONオブジェクトだけを返してください。Markdownや説明文は禁止です。

- seed: {seed}
- duration_minutes: {duration_minutes}
- 日本語。実在人物・個人情報・差別扇動・露骨な性表現・過度な残虐表現は使わない。
- id, title, genre, duration_minutes, scenes, climax を持つ。
- genre は \"trpg\", \"murder_mystery\", \"both\" のいずれか。
- scenes は2〜3個。各sceneは id, text, choices, next を持つ。
- choices は2〜4個。nextは選択肢番号の文字列をキーに、後続scene idまたはnullを値にする。
- scene graphは循環禁止、全sceneが先頭sceneから到達可能、全分岐が3scene以内に終了する。
- climaxは suspects(2〜6個), answer, trick, window_seconds を持つ。answerはsuspectsの一つ。
- window_secondsは90〜120。
- 各scene textは朗読するので160文字以内。choicesは20文字以内、suspectsは12文字以内の呼び名にする。
- 視聴者が選択肢投票と最後の推理を楽しめるが、正解を途中のscene textで明言しない。
- 各scene textは、何が起きたか・どの記録や証言が・どう食い違うかを、時刻・場所・物証名などの具体情報で説明する。
- 「複数の説明が食い違う」「記録が残っている」「矛盾がある」などの抽象句だけで済ませない。食い違う2つの内容を視聴者が読み取れるようにする。
- 最後のsceneでは、残っている矛盾を具体的に整理してから推理フェーズへ進む。
- duration_minutes は必ず {duration_minutes}。
"""


def _private_dir(g) -> Path:
    path = Path(g.state_dir) / "trpg"
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _stage_dir(g) -> Path:
    path = _private_dir(g) / STAGE_DIR
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _stage_path(g, request_id: str) -> Path:
    if not isinstance(request_id, str) or not request_id or any(ch not in "0123456789abcdef-" for ch in request_id):
        raise core.TrpgCornerError("trpg scenario request id is invalid")
    return _stage_dir(g) / f"{request_id}.json"


def _atomic_private_bytes(path: Path, encoded: bytes, *, max_bytes: int) -> None:
    if len(encoded) > max_bytes:
        raise core.TrpgCornerError("private trpg scenario data is too large")
    fd, tmp_name = tempfile.mkstemp(prefix=".trpg-", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _atomic_private_json(path: Path, value: Mapping[str, Any]) -> None:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    _atomic_private_bytes(path, encoded, max_bytes=MAX_STAGE_BYTES)


def _record_history(g, metadata: Mapping[str, Any], story: Mapping[str, Any]) -> None:
    directory = _private_dir(g)
    history = directory / HISTORY_FILE
    lock_path = directory / HISTORY_LOCK
    row = {**metadata, "scenario": story}
    encoded_row = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    try:
        with lock_path.open("a", encoding="utf-8") as lock:
            os.chmod(lock_path, 0o600)
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            lines = []
            if history.exists():
                if history.stat().st_size > MAX_HISTORY_BYTES:
                    raise core.TrpgCornerError("trpg scenario audit is too large")
                lines = history.read_text(encoding="utf-8").splitlines()[-(HISTORY_LIMIT - 1):]
            lines.append(encoded_row)
            encoded = ("\n".join(lines) + "\n").encode("utf-8")
            _atomic_private_bytes(history, encoded, max_bytes=MAX_HISTORY_BYTES)
    except OSError as exc:
        raise core.TrpgCornerError("trpg scenario audit write failed") from exc


def _gc_stages(g, *, keep_request_id: str) -> None:
    files = sorted(_stage_dir(g).glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    kept = 0
    for path in files:
        if path.name == f"{keep_request_id}.json" or kept < MAX_STAGE_FILES - 1:
            kept += 1
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _load_stage(g, request_id: str, *, duration_minutes: int) -> tuple[dict, dict]:
    path = _stage_path(g, request_id)
    if path.stat().st_size > MAX_STAGE_BYTES:
        raise core.TrpgCornerError("staged trpg scenario is too large")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(raw, dict) or raw.get("schema") != 1
            or raw.get("request_id") != request_id
            or raw.get("duration_minutes") != duration_minutes
            or not isinstance(raw.get("metadata"), dict)):
        raise core.TrpgCornerError("staged trpg scenario metadata is invalid")
    story = validate_generated_scenario(raw.get("scenario"), duration_minutes=duration_minutes)
    metadata = dict(raw["metadata"])
    if metadata.get("scenario_sha256") != scenario_hash(story):
        raise core.TrpgCornerError("staged trpg scenario hash is invalid")
    return story, metadata


def _current_request_id(g) -> str:
    state_path = Path(g.state_dir) / PROGRAM_STATE_FILENAME
    if state_path.stat().st_size > MAX_STAGE_BYTES:
        raise core.TrpgCornerError("trpg program state is too large")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    request_id = state.get("rotation_request_id") if isinstance(state, dict) else None
    if (not isinstance(request_id, str)
            or state.get("status") not in {"starting", "active", "restoring"}):
        raise core.TrpgCornerError("trpg program has no scenario owner")
    return request_id


def _resolve_request_id(g, owner) -> str:
    if isinstance(owner, str):
        return owner
    try:
        return _current_request_id(g)
    except FileNotFoundError:
        # Direct adapter/unit fixtures do not have a rotation owner. The lease
        # is still a validated UUID-like runtime identity and isolates staging.
        lease = getattr(owner, "lease_id", None)
        if not isinstance(lease, str) or not lease:
            raise core.TrpgCornerError("trpg scenario owner is unavailable") from None
        return lease


def _generate_candidate(g, request_id: str, settings: Mapping[str, Any], *, duration_minutes: int,
                        generator, env: Mapping[str, str] | None) -> tuple[dict, dict]:
    seed = _seed(request_id)
    agents = generation_agents(settings, env)
    story = None
    source = "procedural-fallback"
    status = "fallback"
    failure = "no-agents" if not agents else ""

    if agents:
        effective_env = dict(os.environ if env is None else env)
        effective_env["DOCICH_ALLOW_REAL_AI"] = "1"
        try:
            result = generator(
                g,
                label=GENERATION_LABEL,
                agents=agents,
                prompt_text=_prompt(seed, duration_minutes),
                timeout=GENERATION_TIMEOUT_S,
                timeout_sec=GENERATION_OVERALL_TIMEOUT_S,
                env=effective_env,
            )
            if not result.ok:
                raise AiError(result.failure_kind or result.detail or "trpg scenario generation failed")
            if (not isinstance(result.output, str)
                    or len(result.output.encode("utf-8")) > MAX_GENERATED_OUTPUT_BYTES):
                raise core.TrpgCornerError("generated trpg scenario output is too large")
            candidate = json.loads(result.output)
            story = validate_generated_scenario(candidate, duration_minutes=duration_minutes)
            source = result.last_agent or "ai"
            status = "generated"
            failure = ""
        except (AiError, ValueError, TypeError, RuntimeError, OSError) as exc:
            failure = type(exc).__name__

    if story is None:
        story = deterministic_scenario(seed, duration_minutes=duration_minutes)

    metadata = {
        "schema": 1,
        "seed": seed,
        "request_id": request_id,
        "source": source,
        "status": status,
        "failure": failure,
        "scenario_sha256": scenario_hash(story),
    }
    return story, metadata


def _slot_minutes(g) -> int:
    """The running slot's own duration; the stage is validated against it."""
    try:
        state = json.loads((Path(g.state_dir) / PROGRAM_STATE_FILENAME).read_text(encoding="utf-8"))
        value = state.get("duration_minutes")
    except (OSError, ValueError, AttributeError):
        return DEFAULT_DURATION_MINUTES
    return value if type(value) is int and value > 0 else DEFAULT_DURATION_MINUTES


def generate_scenario(g, owner, settings: Mapping[str, Any], *, duration_minutes: int | None = None,
                      generator=run_prompt, env: Mapping[str, str] | None = None) -> tuple[dict, dict]:
    """Return the one staged scenario owned by this rotation request."""

    if duration_minutes is None:
        duration_minutes = _slot_minutes(g)
    request_id = _resolve_request_id(g, owner)
    try:
        return _load_stage(g, request_id, duration_minutes=duration_minutes)
    except FileNotFoundError:
        pass
    story, metadata = _generate_candidate(
        g, request_id, settings, duration_minutes=duration_minutes,
        generator=generator, env=env,
    )
    _record_history(g, metadata, story)
    stage = {
        "schema": 1,
        "request_id": request_id,
        "duration_minutes": duration_minutes,
        "metadata": metadata,
        "scenario": story,
    }
    _atomic_private_json(_stage_path(g, request_id), stage)
    _gc_stages(g, keep_request_id=request_id)
    return story, metadata


def ensure_staged_scenario(g, request_id: str, settings: Mapping[str, Any], *, duration_minutes: int = DEFAULT_DURATION_MINUTES,
                           generator=run_prompt, env: Mapping[str, str] | None = None) -> tuple[dict, dict]:
    """Explicit pre-switch entry point for the lifecycle owner."""

    return generate_scenario(
        g, request_id, settings, duration_minutes=duration_minutes,
        generator=generator, env=env,
    )


def staged_scenario_for_current_request(g, *, duration_minutes: int = DEFAULT_DURATION_MINUTES) -> tuple[dict, dict]:
    request_id = _current_request_id(g)
    return _load_stage(g, request_id, duration_minutes=duration_minutes)
