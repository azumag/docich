"""Canonical, flat production corner catalog (execution belongs to adapters)."""
from __future__ import annotations

from dataclasses import dataclass
import tomllib

from .naming import validate_game_name


class CornerCatalogError(ValueError):
    pass


# Adapters that were retired from the catalog. An older persisted config may
# still list one (for example chart-659); load_catalog ignores those rows so
# rotation startup and tests do not fail on the removed adapter.
RETIRED_ADAPTERS = frozenset({"chart"})
RETIRED_CORNER_IDS = frozenset({"chart-659"})


@dataclass(frozen=True)
class Corner:
    id: str
    adapter: str
    game: str
    enabled: bool = True
    paused: bool = False
    live_eligible: bool = False
    # None inherits retro_corner.target_matches (legacy default: 3).
    target_matches: int | None = None
    # Weather is an opt-in bounded program. Its duration is an upper bound;
    # the published forecast's own freshness expiry can end it earlier.
    duration_minutes: int | None = None
    # Speech stays opt-in independently of the visual weather corner.
    audio_enabled: bool = False
    # Selected execution only; no background fetch timer.
    fetch_on_start: bool = False
    # Manual queue only: visible/operable from the owner UI, never auto-selected.
    manual_only: bool = False
    # text_game only: concrete CLI subgames inside one parent corner, and
    # optional per-subgame match-target overrides. Appended to preserve the
    # positional constructor shape of the existing catalog row type.
    games: tuple[str, ...] = ()
    target_matches_by_game: dict[str, int] | None = None
    # newcorner only: the master env flag may start this prepared corner in
    # production rotation. Unprepared rows stay registered but ineligible.
    production_enabled: bool = False
    # Scheduler-only length tier. After a normal completion the next corner
    # waits for the tier-specific post-corner gap configured below.
    duration_class: str = "medium"


# Dispatch policies. "interval" keeps a fixed cadence: `interval_minutes` when
# configured, otherwise the 24h/N cadence. "queue" fires the next eligible
# corner as soon as the shared slot is free (cooldown-limited).
SCHEDULE_MODES = ("interval", "queue")
DEFAULT_COOLDOWN_HOURS = 24.0
MAX_COOLDOWN_HOURS = 24 * 30
# A fixed interval replaces the 24h/N target. One minute .. 24 hours keeps the
# value a cadence rather than a hidden second cooldown.
MIN_INTERVAL_MINUTES = 1.0
MAX_INTERVAL_MINUTES = 24 * 60.0
# Owner-facing corner length tiers. Medium and long default to the configured
# interval (30 minutes in production), while short defaults to half of it.
# Keeping long separate lets operations tune long-form corners without another
# schema change.
DURATION_CLASSES = ("very_short", "short", "medium", "long")


# A prediction in flight delays the announced corner; the rotation holds the
# due slot instead of spending its normal wait and expiring it. The bound is a
# safety valve for a stuck prediction, not a second cooldown.
DEFAULT_PREDICTION_HOLD_WAIT_MINUTES = 90
MAX_PREDICTION_HOLD_WAIT_MINUTES = 180
# After a corner, a short window lets the prediction worker start before the
# rotation promises a clock again. 0 disables the handoff.
DEFAULT_PREDICTION_HANDOFF_SECONDS = 180
MAX_PREDICTION_HANDOFF_SECONDS = 900


def rotation_config(g) -> dict:
    if not getattr(g, "config_path", None) or not g.config_path.is_file():
        return {}
    raw = tomllib.loads(g.config_path.read_text()).get("corner_rotation", {})
    if not isinstance(raw, dict) or type(raw.get("enabled", False)) is not bool:
        raise CornerCatalogError("invalid corner_rotation configuration")
    mode = raw.get("schedule_mode", "interval")
    if mode not in SCHEDULE_MODES:
        raise CornerCatalogError("corner_rotation.schedule_mode must be 'interval' or 'queue'")
    cooldown = raw.get("cooldown_hours", DEFAULT_COOLDOWN_HOURS)
    if (type(cooldown) not in (int, float) or isinstance(cooldown, bool)
            or not 0 < float(cooldown) <= MAX_COOLDOWN_HOURS):
        raise CornerCatalogError("corner_rotation.cooldown_hours must be a positive number")
    interval = raw.get("interval_minutes")
    if interval is not None and (
            type(interval) not in (int, float) or isinstance(interval, bool)
            or not MIN_INTERVAL_MINUTES <= float(interval) <= MAX_INTERVAL_MINUTES):
        raise CornerCatalogError(
            "corner_rotation.interval_minutes must be a number of minutes between "
            f"{MIN_INTERVAL_MINUTES:g} and {MAX_INTERVAL_MINUTES:g}"
        )
    for duration_class in DURATION_CLASSES:
        key = f"{duration_class}_gap_minutes"
        if key not in raw:
            continue
        gap = raw[key]
        if (type(gap) not in (int, float) or isinstance(gap, bool)
                or not 0 < float(gap) <= MAX_INTERVAL_MINUTES):
            raise CornerCatalogError(
                f"corner_rotation.{key} must be a positive number of minutes up to "
                f"{MAX_INTERVAL_MINUTES:g}"
            )
    hold_wait = raw.get("prediction_hold_wait_minutes", DEFAULT_PREDICTION_HOLD_WAIT_MINUTES)
    if (type(hold_wait) is not int or isinstance(hold_wait, bool)
            or not 0 <= hold_wait <= MAX_PREDICTION_HOLD_WAIT_MINUTES):
        raise CornerCatalogError(
            "corner_rotation.prediction_hold_wait_minutes must be an integer 0-"
            f"{MAX_PREDICTION_HOLD_WAIT_MINUTES}"
        )
    handoff = raw.get("prediction_handoff_seconds", DEFAULT_PREDICTION_HANDOFF_SECONDS)
    if (type(handoff) is not int or isinstance(handoff, bool)
            or not 0 <= handoff <= MAX_PREDICTION_HANDOFF_SECONDS):
        raise CornerCatalogError(
            "corner_rotation.prediction_handoff_seconds must be an integer 0-"
            f"{MAX_PREDICTION_HANDOFF_SECONDS}"
        )
    return raw


def rotation_enabled(g) -> bool:
    return rotation_config(g).get("enabled", False)


def schedule_mode(g) -> str:
    return rotation_config(g).get("schedule_mode", "interval")


def cooldown_seconds(g) -> float:
    return float(rotation_config(g).get("cooldown_hours", DEFAULT_COOLDOWN_HOURS)) * 3600.0


def configured_interval_seconds(g) -> float | None:
    """Fixed interval-mode cadence, or None to keep the 24h/N target."""

    interval = rotation_config(g).get("interval_minutes")
    return None if interval is None else float(interval) * 60.0


def configured_post_corner_gap_seconds(g, duration_class: str) -> float | None:
    """Explicit post-completion gap, or None for the interval-derived default."""

    if duration_class not in DURATION_CLASSES:
        raise CornerCatalogError("unknown corner duration class")
    minutes = rotation_config(g).get(f"{duration_class}_gap_minutes")
    return None if minutes is None else float(minutes) * 60.0


def prediction_hold_wait_seconds(g) -> float:
    """How long a due corner waits for an in-flight prediction before fallback."""

    return float(rotation_config(g).get(
        "prediction_hold_wait_minutes", DEFAULT_PREDICTION_HOLD_WAIT_MINUTES)) * 60.0


def prediction_handoff_seconds(g) -> float:
    """Short post-corner window where the next prediction starts first."""

    return float(rotation_config(g).get(
        "prediction_handoff_seconds", DEFAULT_PREDICTION_HANDOFF_SECONDS))


def corner_has_game(corner, game):
    """True when a catalog row owns ``game`` directly or as a nested subgame."""

    if corner.game == game:
        return True
    if corner.adapter in {"text_game", "kenbun"}:
        return game in corner.games
    return False


def corner_game_matcher(g):
    """Return ``(corner_id, game) -> bool`` backed by the configured catalog."""

    def owns(corner_id: str, game: str) -> bool:
        return any(corner.id == corner_id and corner_has_game(corner, game)
                   for corner in load_catalog(g))

    return owns


def load_catalog(g) -> tuple[Corner, ...]:
    # Adapter names are an execution API, never a scheduler's selection policy.
    from .corner_adapters import ADAPTERS

    rows = rotation_config(g).get("corners", [])
    if not isinstance(rows, list):
        raise CornerCatalogError("corner_rotation.corners must be an array")
    result = []
    for row in rows:
        if not isinstance(row, dict) or set(row) - {
            "id", "adapter", "game", "enabled", "paused", "live_eligible", "target_matches",
            "games", "target_matches_by_game",
            "duration_minutes", "audio_enabled", "fetch_on_start", "manual_only",
            "production_enabled", "duration_class",
        }:
            raise CornerCatalogError("invalid corner catalog entry")
        row = dict(row)
        if row.get("games") is not None:
            row["games"] = tuple(row["games"]) if isinstance(row["games"], list) else row["games"]
        if row.get("adapter") == "weather":
            # A future config row cannot silently turn this view on just by
            # naming the adapter. Enabling it requires an explicit duration.
            row.setdefault("enabled", False)
            row.setdefault("audio_enabled", False)
        try:
            item = Corner(**row)
            validate_game_name(item.id)
            validate_game_name(item.game)
        except (TypeError, ValueError) as exc:
            raise CornerCatalogError("invalid corner identity") from exc
        if item.duration_class not in DURATION_CLASSES:
            raise CornerCatalogError("invalid corner duration class")
        if item.adapter in RETIRED_ADAPTERS:
            # Retired corner rows in an old config are ignored, never scheduled.
            continue
        if item.adapter not in ADAPTERS:
            raise CornerCatalogError("unsupported corner adapter")
        if item.adapter == "text_game":
            if item.id != "text-game" or item.game != "text-game":
                raise CornerCatalogError("text_game requires id=text-game and game=text-game")
            if (not isinstance(item.games, tuple) or not item.games
                    or any(not isinstance(game, str) for game in item.games)
                    or len(set(item.games)) != len(item.games)):
                raise CornerCatalogError("text_game games must be a non-empty unique list")
            try:
                for game in item.games:
                    validate_game_name(game)
            except ValueError as exc:
                raise CornerCatalogError("invalid text_game subgame name") from exc
            if item.target_matches_by_game is not None:
                if not isinstance(item.target_matches_by_game, dict):
                    raise CornerCatalogError("target_matches_by_game must be a table")
                for game, target in item.target_matches_by_game.items():
                    if (game not in item.games or type(target) is not int
                            or not 1 <= target <= 100):
                        raise CornerCatalogError(
                            "target_matches_by_game keys must be text_game games with integer values 1-100"
                        )
        elif item.adapter == "kenbun":
            if item.target_matches_by_game is not None:
                raise CornerCatalogError("target_matches_by_game requires text_game adapter")
        elif item.games or item.target_matches_by_game is not None:
            raise CornerCatalogError("games and target_matches_by_game require text_game or kenbun adapter")
        if item.adapter == "weather":
            if (item.id != "weather" or item.game != "weather-view"
                    or item.duration_minutes is not None and (
                        type(item.duration_minutes) is not int
                        or not 1 <= item.duration_minutes <= 14
                    ) or type(item.audio_enabled) is not bool
                    or type(item.fetch_on_start) is not bool
                    or item.enabled and item.duration_minutes is None):
                raise CornerCatalogError(
                    "weather requires id=weather, game=weather-view, boolean audio_enabled/fetch_on_start, and duration_minutes 1-14 when enabled"
                )
        elif item.adapter == "tsuitate":
            # One remote beta match. The corner is bounded by the Worker's own
            # match bound, so there is no display duration; speech (the corner
            # introduction and the 感想戦) is the only optional setting.
            if item.id != "tsuitate" or item.game != "tsuitate-view":
                raise CornerCatalogError(
                    "tsuitate requires id=tsuitate and game=tsuitate-view"
                )
            if type(item.audio_enabled) is not bool:
                raise CornerCatalogError("tsuitate accepts only a boolean audio_enabled")
            if item.duration_minutes is not None or item.fetch_on_start:
                raise CornerCatalogError("tsuitate does not accept weather-only settings")
        elif item.adapter == "yoso":
            # Read-only leaderboard view. The duration is an optional upper bound
            # (1-14 minutes, same ceiling as weather); the catalog row decides
            # whether it is auto-selected or manual-only. Speech is a separate
            # opt-in because it reads viewer display names aloud.
            if item.id != "yosou-oh" or item.game != "yosou-view":
                raise CornerCatalogError("yoso requires id=yosou-oh and game=yosou-view")
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "yoso accepts only a boolean audio_enabled (fetch_on_start requires weather)"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("yosou duration_minutes must be an integer 1-14")
        elif item.adapter == "watch_streak":
            # Read-only 連続視聴ランキング view. Same shape as yoso/doushi:
            # optional 1-14 minute ceiling, boolean audio opt-in (unused for
            # now), no weather-only settings.
            if item.id != "watch-streak" or item.game != "watch-streak-view":
                raise CornerCatalogError(
                    "watch_streak requires id=watch-streak and game=watch-streak-view"
                )
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "watch_streak accepts only a boolean audio_enabled (fetch_on_start requires weather)"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("watch_streak duration_minutes must be an integer 1-14")
        elif item.adapter == "doushi":
            # Auto-rotation-enabled 同志カード大賞 view (design §5).
            # Same shape as yoso: an optional 1-14 minute ceiling, a boolean
            # speech opt-in, and no weather-only settings.
            if item.id != "doushi-card" or item.game != "doushi-view":
                raise CornerCatalogError("doushi requires id=doushi-card and game=doushi-view")
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "doushi accepts only a boolean audio_enabled (fetch_on_start requires weather)"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("doushi duration_minutes must be an integer 1-14")
        elif item.adapter == "puyo":
            # 連鎖パズル対戦 offline self-play view (Issue #698).
            # audio/fetch/live settings are out of scope for this adapter.
            if item.id != "puyo-corner" or item.game != "puyo-view":
                raise CornerCatalogError("puyo requires id=puyo-corner and game=puyo-view")
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "puyo accepts only a boolean audio_enabled (fetch_on_start requires weather)"
                )
            if item.live_eligible is not False:
                raise CornerCatalogError("puyo requires live_eligible = false")
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("puyo duration_minutes must be an integer 1-14")
        elif item.adapter == "trpg":
            # Participatory TRPG / murder-mystery view (Issue #684, PR-3).
            # Automatic rotation stays disabled; audio is the separate opt-in.
            if item.id != "trpg-corner" or item.game != "trpg-view":
                raise CornerCatalogError(
                    "trpg requires id=trpg-corner and game=trpg-view"
                )
            if item.fetch_on_start:
                raise CornerCatalogError(
                    "trpg accepts no fetch_on_start"
                )
            if type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "trpg accepts only a boolean audio_enabled"
                )
            if item.live_eligible is not False:
                raise CornerCatalogError("trpg requires live_eligible = false")
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("trpg duration_minutes must be an integer 1-14")
        elif item.adapter == "mystery":
            # Participatory AI探偵ミステリー: one deterministic case per slot.
            # The duration is the whole-case budget (1-45 minutes; the manager's
            # session reserve keeps the reveal + restore inside it) and speech
            # is a separate opt-in. No weather-only settings. The manager
            # enforces the same bound, so a future config change cannot widen
            # it without this file's review.
            if item.id != "mystery" or item.game != "mystery-view":
                raise CornerCatalogError("mystery requires id=mystery and game=mystery-view")
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "mystery accepts only a boolean audio_enabled (fetch_on_start requires weather)"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 45):
                raise CornerCatalogError("mystery duration_minutes must be an integer 1-45")
        elif item.adapter == "lawsim":
            # Auto-rotation-enabled 共産主義法律シミュレーター view (#697, 2026-10-18
            # owner approval). Same shape as doushi minus speech: narration/TTS is
            # not wired, so audio_enabled must stay false and weather-only
            # settings are rejected.
            if item.id != "communist-law-simulator" or item.game != "lawsim-view":
                raise CornerCatalogError(
                    "lawsim requires id=communist-law-simulator and game=lawsim-view"
                )
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "lawsim accepts no fetch_on_start; audio_enabled is a boolean opt-in (speech wired via lawsim_narration)"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("lawsim duration_minutes must be an integer 1-14")
        elif item.adapter == "jiji_news":
            # 時事ニュースコーナー: soviet_now の速報アーカイブを使う bounded
            # fullscreen briefing. 1-14分、音声は boolean opt-in。
            if item.id != "jiji-news" or item.game != "jiji-news-view":
                raise CornerCatalogError("jiji_news requires id=jiji-news and game=jiji-news-view")
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "jiji_news accepts no fetch_on_start; audio_enabled is a boolean opt-in"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("jiji_news duration_minutes must be an integer 1-14")
        elif item.adapter == "ai_civ_observer":
            # The observer uses the shared new-corner lifecycle, but its
            # passive MoYoGarden snapshot/diff pipeline is distinct.
            if item.id != "ai-civilization-observer" or item.game != "ai-civilization-observer-view":
                raise CornerCatalogError(
                    "ai_civ_observer requires id=ai-civilization-observer and game=ai-civilization-observer-view"
                )
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "ai_civ_observer accepts no fetch_on_start; audio_enabled is a boolean opt-in"
                )
            if type(item.duration_minutes) is not int or not 1 <= item.duration_minutes <= 14:
                raise CornerCatalogError("ai_civ_observer duration_minutes must be an integer 1-14")
        elif item.adapter == "research_paper":
            # Research-paper uses the shared new-corner lifecycle, but its
            # paper-specific discovery/primary/draft pipeline is distinct.
            if item.id != "research-paper" or item.game != "research-paper-view":
                raise CornerCatalogError(
                    "research_paper requires id=research-paper and game=research-paper-view"
                )
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "research_paper accepts no fetch_on_start; audio_enabled is a boolean opt-in"
                )
            if type(item.duration_minutes) is not int or not 1 <= item.duration_minutes <= 14:
                raise CornerCatalogError("research_paper duration_minutes must be an integer 1-14")
        elif item.adapter == "kenbun":
            # One 見聞コーナー parent. Its nested entries are the reviewed
            # generic new_corner_runtime topics, addressed by their view names
            # so existing manual pins such as geography-world-view remain valid.
            # Automatic rotation sees only the parent; the adapter selects the
            # concrete topic deterministically for each request, exactly like
            # text-game selects one CLI subgame.
            from .new_corner_runtime import CORNER_SPECS
            from .new_corner_view import view_name_for
            if item.id != "kenbun" or item.game != "kenbun":
                raise CornerCatalogError("kenbun requires id=kenbun and game=kenbun")
            valid = {view_name_for(corner_id) for corner_id in CORNER_SPECS}
            if (not isinstance(item.games, tuple) or not item.games
                    or any(not isinstance(game, str) or game not in valid for game in item.games)
                    or len(set(item.games)) != len(item.games)):
                raise CornerCatalogError("kenbun games must be unique new-corner view names")
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "kenbun accepts no fetch_on_start; audio_enabled is a boolean opt-in"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("kenbun duration_minutes must be an integer 1-14")
        elif item.adapter == "newcorner":
            # data-driven production adapter for every new_corner_runtime
            # corner (#5584): the catalog id selects CORNER_SPECS and the game
            # is the derived <id>-view. The production path is gated by
            # DOCICH_NEW_CORNER_ENABLED (default OFF); while off the adapter
            # is ineligible and rotation is unchanged. fetch_on_start is
            # rejected — verified material collection lives in the program
            # adapter's fail-closed preflight, not a fetch timer. Speech stays
            # a boolean opt-in for a future narration step.
            from .new_corner_runtime import CORNER_SPECS
            from .new_corner_view import view_name_for
            if item.id not in CORNER_SPECS or item.game != view_name_for(item.id):
                raise CornerCatalogError(
                    "newcorner requires a CORNER_SPECS id and game=<id>-view"
                )
            if item.fetch_on_start or type(item.audio_enabled) is not bool:
                raise CornerCatalogError(
                    "newcorner accepts no fetch_on_start; audio_enabled is a boolean opt-in"
                )
            if item.duration_minutes is not None and (
                    type(item.duration_minutes) is not int
                    or not 1 <= item.duration_minutes <= 14):
                raise CornerCatalogError("newcorner duration_minutes must be an integer 1-14")
        elif item.duration_minutes is not None or item.audio_enabled or item.fetch_on_start:
            raise CornerCatalogError("duration_minutes, audio_enabled and fetch_on_start require weather adapter")
        if item.target_matches is not None and (
            item.adapter not in {"game", "text_game"} or type(item.target_matches) is not int
            or not 1 <= item.target_matches <= 100
        ):
            raise CornerCatalogError("target_matches requires game/text_game adapter and integer 1-100")
        if item.production_enabled and item.adapter not in {"newcorner", "kenbun"}:
            raise CornerCatalogError("production_enabled requires the newcorner or kenbun adapter")
        if any(type(value) is not bool for value in
               (item.enabled, item.paused, item.live_eligible, item.manual_only,
                item.production_enabled)) or item.live_eligible:
            raise CornerCatalogError("corners must remain live_eligible=false")
        result.append(item)
    if len({c.id for c in result}) != len(result) or len({c.game for c in result}) != len(result):
        raise CornerCatalogError("duplicate corner id or game")
    corner_games = {c.game for c in result}
    nested = [game for c in result if c.adapter in {"text_game", "kenbun"} for game in c.games]
    if len(set(nested)) != len(nested) or any(game in corner_games for game in nested):
        raise CornerCatalogError("nested corner games must not duplicate corner games")
    return tuple(result)
