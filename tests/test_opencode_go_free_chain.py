"""OpenCode Go の無料枠 2 種の扱いを固定する。

`longcat-2.5-preview-free` と `space-bunny-free` は、シェル系の共通チェーンに入れず
（オーナー決定 2026-12-12）、docich の TOML チェーンにも入れない（オーナー決定 2026-12-14）。
WebUI の表示用既定 (`defaults.json`) は `config.sh` の既定に合わせ、mimo-v2.6 の 2 種と
あわせて含めない。

無料モデルのうち `beam-contributor` だけは amd の直後に置く（オーナー指示 2026-12-30）。

組み込みの 1 日 backoff は、生成物の `config/games/hanjuku-speedrun.toml` がこの 2 種を
持っている間だけ残す。
"""
from pathlib import Path
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.llm.backoff import model_backoff_seconds
from docich.llm.policy import parse_agents, resolve_toml_chain
from docich import webui

FREE_GO = ("opencode-go:longcat-2.5-preview-free", "opencode-go:space-bunny-free")

# Zen 側の muse-spark contributor-free 2 種は上流で廃止され成功しないため、
# WebUI 既定・ライブプロファイルのチェーンに含めない。
DEPRECATED_ZEN_FREE = (
    "opencode:muse-spark-1.3-contributor-free",
    "opencode:muse-spark-1.2-contributor-free",
)

WEBUI_CHAINS = (
    "AI_COMMON_AGENTS",
    "MODEL_IMPROVE_LIST",
    "PEAK_HOURS_AGENT_PREFERENCE",
)


def _raws(chain: str) -> list[str]:
    return [spec.raw for spec in parse_agents(webui.DEFAULTS[chain])]


def _load_toml(rel: str) -> dict:
    with (ROOT / rel).open("rb") as fp:
        return tomllib.load(fp)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


SHELL_EXCLUDED = (
    FREE_GO
    + DEPRECATED_ZEN_FREE
    + ("opencode:mimo-v2.6-flash-free", "opencode-go:mimo-v2.6-flash")
)


def test_webui_chain_defaults_exclude_models_kept_out_of_shell_chain():
    # WebUI の「実効値」は .env が無いとき defaults.json を表示するため、
    # シェル系チェーンに入れないモデルを既定に置くと画面と実際がずれる。
    for chain in WEBUI_CHAINS:
        raws = _raws(chain)
        assert raws, chain
        assert len(raws) == len(set(raws)), f"{chain} に重複がある"
        for agent in SHELL_EXCLUDED:
            assert agent not in raws, f"{chain} に {agent} がある"


def test_free_go_models_have_daily_backoff_in_defaults():
    # TOML チェーンから外した後も、生成物の hanjuku-speedrun.toml が再生成されるまで
    # この 2 種は呼ばれ得るので、1 日 backoff を維持する。
    env = {"AI_BACKOFF_SEC_ITEMS": webui.DEFAULTS["AI_BACKOFF_SEC_ITEMS"]}
    for agent in FREE_GO:
        spec = parse_agents(agent, env)[0]
        assert model_backoff_seconds(spec, "RADIO", env, now=0) == 86400
        # Native docich jobs do not inherit WebUI DEFAULTS, so the dispatcher
        # itself must retain the safe free-tier default when the env key is absent.
        assert model_backoff_seconds(spec, "RADIO", {}, now=0) == 86400

    # The built-in default is scoped to OpenCode Go; a same-suffix model on
    # another provider keeps the normal RADIO fallback unless explicitly configured.
    other_provider = parse_agents("opencode:space-bunny-free")[0]
    assert model_backoff_seconds(other_provider, "RADIO", {}, now=0) == 18000


def test_dotenv_values_override_webui_defaults():
    chain_override = "opencode-go:deepseek-v4.1-flash"
    backoff_override = "longcat-2.5-preview-free:300"
    assert webui._effective_value(
        "AI_COMMON_AGENTS", {"AI_COMMON_AGENTS": chain_override}
    ) == chain_override
    assert webui._effective_value(
        "MODEL_IMPROVE_LIST", {"MODEL_IMPROVE_LIST": chain_override}
    ) == chain_override
    assert webui._effective_value(
        "AI_BACKOFF_SEC_ITEMS", {"AI_BACKOFF_SEC_ITEMS": backoff_override}
    ) == backoff_override

    spec = parse_agents(FREE_GO[0])[0]
    assert model_backoff_seconds(
        spec, "RADIO", {"AI_BACKOFF_SEC_ITEMS": backoff_override}, now=0
    ) == 300


def test_free_go_model_follows_amd_in_direct_default():
    for rel in ("config/docich.toml", "config/docich.soren-live.toml"):
        chain = _load_toml(rel)["llm"]["chains"]["direct_default"]
        assert [spec.raw for spec in parse_agents(chain)][:3] == [
            "amd-api:DeepSeek-V4.1-Flash",
            "opencode-go-api:beam-contributor",
            "opencode-go-api:muse-ember-1.1",
        ], rel


def test_live_profile_chains_exclude_free_go_models():
    profile = _load_toml("config/docich.soren-live.toml")
    assert profile["retro_corner"]["improve_agents"] == ""
    # 読み手のない retro 側は削除した。PAPER 側は DOCICH_PAPER_IMPROVE_DIRECT_ENABLED=1
    # のとき空だと例外になるので残す。
    assert "improve_direct_agents" not in profile["retro_corner"]
    assert "improve_direct_agents" in profile["paper_corner"]
    chains = {
        "paper_corner.script_agents": resolve_toml_chain(
            profile, profile["paper_corner"]["script_agents"]),
        "paper_corner.improve_agents": resolve_toml_chain(
            profile, profile["paper_corner"]["improve_agents"]),
        "paper_corner.direct_script_agents": resolve_toml_chain(
            profile, profile["paper_corner"]["direct_script_agents"]),
        "paper_corner.improve_direct_agents": resolve_toml_chain(
            profile, profile["paper_corner"]["improve_direct_agents"]),
        "tsuitate_corner.review_agents": resolve_toml_chain(
            profile, profile["tsuitate_corner"]["review_agents"]),
        "jiji_news_corner.script_agents": resolve_toml_chain(
            profile, profile["jiji_news_corner"]["script_agents"]),
        "trpg_corner.generation_agents": resolve_toml_chain(
            profile, profile["trpg_corner"]["generation_agents"]),
    }
    for name, raw in profile["llm"]["chains"].items():
        chains[f"llm.chains.{name}"] = raw
    game = _load_toml("config/games/hanjuku-hero.toml")
    chains["hanjuku.chart_adjust.agents"] = resolve_toml_chain(
        profile, game["hanjuku"]["chart_adjust"]["agents"])
    chains["hanjuku.chart_adjust.direct_agents"] = resolve_toml_chain(
        profile, game["hanjuku"]["chart_adjust"]["direct_agents"])
    chains["hanjuku.periodic_commentary.agents"] = resolve_toml_chain(
        profile, game["hanjuku"]["periodic_commentary"]["agents"])

    for name, raw in chains.items():
        raws = [spec.raw for spec in parse_agents(raw)]
        assert raws, f"{name} が空"
        assert len(raws) == len(set(raws)), f"{name} に重複がある"
        for agent in FREE_GO + DEPRECATED_ZEN_FREE:
            assert agent not in raws, f"{name} に {agent} がある"


def test_webui_priority_default_excludes_deprecated_zen_muse_free():
    priority = webui.DEFAULTS["PEAK_HOURS_PRIORITY_AGENT"]
    for agent in DEPRECATED_ZEN_FREE:
        assert agent != priority
        assert "contributor-free" not in priority


def test_webui_chain_defaults_exclude_vercel_temporarily():
    # Vercel枠は一旦既定から外す（2026-12-15決定）。dispatch/backoff実装と
    # envでの再有効化経路は残るが、既定チェーンには入れない。
    for chain in ("AI_COMMON_AGENTS", "PEAK_HOURS_AGENT_PREFERENCE"):
        raws = _raws(chain)
        assert all(not raw.startswith("vercel:") for raw in raws), chain
        assert raws[:3] == [
            "amd:DeepSeek-V4.1-Flash",
            "opencode-go:beam-contributor",
            "opencode-go:muse-ember-1.1",
        ], chain
    assert webui.DEFAULTS["PEAK_HOURS_PRIORITY_AGENT"] == "amd:DeepSeek-V4.1-Flash"


def test_config_toml_values_do_not_reintroduce_free_go_models():
    # 生成物（手編集禁止）で、再生成されるまで旧チェーンが残る。
    pending_regeneration = {"config/games/hanjuku-speedrun.toml"}
    paths = sorted((ROOT / "config").rglob("*.toml"))
    assert paths
    for path in paths:
        rel = path.relative_to(ROOT).as_posix()
        if rel in pending_regeneration:
            continue
        for value in _strings(_load_toml(rel)):
            for name in (
                "longcat",
                "space-bunny",
                "muse-spark-1.3-contributor-free",
                "muse-spark-1.2-contributor-free",
            ):
                assert name not in value, f"{rel} に {name} がある"
