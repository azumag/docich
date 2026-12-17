import json
from pathlib import Path
import sys
import time
import uuid
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.adapters import make_coordinator_adapter, jiji_news_program, program
from docich.adapters.base import AdapterError
from docich.game_switch import RuntimeSpec
from docich.naming import runtime_names


def _global(tmp_path):
    config = tmp_path / "docich.toml"
    config.write_text('[jiji_news_corner]\nscript_agents="fixture-chain"\n', encoding="utf-8")
    return SimpleNamespace(
        state_dir=tmp_path / "run",
        config_path=config,
        display=SimpleNamespace(
            name=":98", width=1280, height=720,
            viewport_x=0, viewport_y=90,
            viewport_width=960, viewport_height=540,
        ),
    )


def _spec(tmp_path, *, generation=4, runtime_id="g4-a1b2c3d4"):
    names = runtime_names(generation)
    return RuntimeSpec(
        game="jiji-news-view", adapter="program", generation=generation,
        runtime_id=runtime_id, lease_id=str(uuid.uuid4()),
        runtime_dir=tmp_path / "run" / "runtimes" / runtime_id,
        game_window=names.game_window, agent_window=names.agent_window,
        adapter_session=names.adapter_session,
    )


def _payload():
    slides = []
    for idx in range(5):
        slides.append({
            "slide_index": idx,
            "kind": "digest" if idx == 0 else ("closing" if idx == 4 else "deep_dive"),
            "badge": "速報",
            "title": f"スライド{idx}",
            "topic": "重要政策",
            "bullets": ["事実", "背景", "注目点"],
            "highlight": "核心",
            "sources": ["速報アーカイブ"],
            "speech_text": f"スライド{idx}を読み上げます。",
        })
    return {
        "ok": True,
        "schema": "jiji-news-briefing/v1",
        "corner": "jiji-news",
        "title": "時事ニュースコーナー",
        "generated_at": "2026-12-10T04:00:00Z",
        "window_seconds": 86400,
        "generation_source": "fallback",
        "archive_ids": ["id1"],
        "slides": slides,
        "slide_count": 5,
        "active_slide_index": 0,
    }


def test_jiji_news_view_factory_uses_generation_owned_loopback_full_frame(tmp_path, monkeypatch):
    g = _global(tmp_path)
    spec = _spec(tmp_path)
    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")

    adapter = make_coordinator_adapter(g, spec)

    assert isinstance(adapter, jiji_news_program.JijiNewsProgramViewAdapter)
    assert adapter.requires_round_boundary is False
    assert adapter._game_command() == [
        sys.executable, "-m", "docich.jiji_news_view",
        "--payload-file", str(g.state_dir / "jiji-news" / "jiji_news_payload.json"),
        "--port", "8813",
        "--runtime-id", spec.runtime_id,
        "--generation", str(spec.generation),
        "--lease-id", spec.lease_id,
    ]
    viewer = adapter._viewer_command()
    assert viewer[0] == sys.executable
    assert viewer[viewer.index("--x") + 1] == "0"
    assert viewer[viewer.index("--y") + 1] == "0"
    assert viewer[viewer.index("--width") + 1] == "1280"
    assert viewer[viewer.index("--height") + 1] == "720"
    assert "--app=http://127.0.0.1:8813/broadcast" in viewer
    assert "--window-size=1280,720" in viewer
    assert "--lang=ja-JP" in viewer and "--disable-translate" in viewer


def test_jiji_news_viewer_command_without_full_dimensions_uses_shared_viewport(tmp_path, monkeypatch):
    g = _global(tmp_path)
    g.display.width = 0
    g.display.height = 0
    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    adapter = make_coordinator_adapter(g, _spec(tmp_path))

    viewer = adapter._viewer_command()

    assert viewer[0] == sys.executable
    assert viewer[viewer.index("--x") + 1] == "0"
    assert viewer[viewer.index("--y") + 1] == "90"
    assert viewer[viewer.index("--width") + 1] == "960"
    assert viewer[viewer.index("--height") + 1] == "540"
    assert "--window-size=960,540" in viewer


def test_jiji_news_viewer_command_without_viewport_uses_plain_browser_command(tmp_path, monkeypatch):
    g = _global(tmp_path)
    g.display.width = 0
    g.display.height = 0
    g.display.viewport_width = 0
    g.display.viewport_height = 0
    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    adapter = make_coordinator_adapter(g, _spec(tmp_path))

    viewer = adapter._viewer_command()

    assert viewer[0] == "/usr/bin/chromium"
    assert "--x" not in viewer
    assert "--window-size=960,540" in viewer


def test_jiji_news_preflight_writes_generated_payload_without_marking_covered(tmp_path, monkeypatch):
    g = _global(tmp_path)
    adapter = make_coordinator_adapter(g, _spec(tmp_path))
    calls = {}
    monkeypatch.setattr(jiji_news_program, "generate_briefing", lambda *_args, **kwargs: calls.update(kwargs) or _payload())
    monkeypatch.setattr(jiji_news_program.ProgramViewAdapter, "preflight", lambda *_args, **_kwargs: None)

    adapter.preflight(time.monotonic() + 5, None)

    path = g.state_dir / "jiji-news" / "jiji_news_payload.json"
    assert json.loads(path.read_text())["archive_ids"] == ["id1"]
    assert calls["script_agents"] == "fixture-chain"
    assert calls["mark_covered"] is False
    assert callable(calls["material_collector"])


def test_jiji_news_preflight_fails_closed_without_uncovered_archive(tmp_path, monkeypatch):
    g = _global(tmp_path)
    adapter = make_coordinator_adapter(g, _spec(tmp_path))
    monkeypatch.setattr(jiji_news_program, "generate_briefing", lambda *_args, **_kwargs: {"ok": False})
    monkeypatch.setattr(jiji_news_program.ProgramViewAdapter, "preflight", lambda *_args, **_kwargs: pytest.fail("must not start"))

    with pytest.raises(AdapterError, match="未解説アーカイブ"):
        adapter.preflight(time.monotonic() + 5, None)
    assert not (g.state_dir / "jiji-news" / "jiji_news_payload.json").exists()


def _global_with(tmp_path, toml_text):
    g = _global(tmp_path)
    g.config_path.write_text(toml_text, encoding="utf-8")
    return g


def test_jiji_news_preflight_grants_the_real_ai_gate_only_for_a_configured_chain(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCICH_ALLOW_REAL_AI", raising=False)
    calls = []
    monkeypatch.setattr(jiji_news_program, "generate_briefing",
                        lambda *_args, **kwargs: calls.append(kwargs) or _payload())
    monkeypatch.setattr(jiji_news_program.ProgramViewAdapter, "preflight", lambda *_args, **_kwargs: None)

    make_coordinator_adapter(_global(tmp_path), _spec(tmp_path)).preflight(time.monotonic() + 5, None)
    assert calls[-1]["env"]["DOCICH_ALLOW_REAL_AI"] == "1"

    empty = _global_with(tmp_path, '[jiji_news_corner]\nscript_agents=""\n')
    make_coordinator_adapter(empty, _spec(tmp_path)).preflight(time.monotonic() + 5, None)
    assert calls[-1]["script_agents"] == "" and calls[-1]["env"] is None


def test_jiji_news_script_agents_resolve_presets_and_fail_closed(tmp_path):
    preset = _global_with(tmp_path, '[llm.chains]\nd = "amd-api:m,cloudflare-api:cf/x"\n'
                                    '[jiji_news_corner]\nscript_agents="@d"\n')
    assert jiji_news_program.script_agents_for(preset) == "amd-api:m,cloudflare-api:cf/x"
    broken = _global_with(tmp_path, '[jiji_news_corner]\nscript_agents="@missing"\n')
    assert jiji_news_program.script_agents_for(broken) == ""


def test_jiji_news_adapter_declares_a_preflight_cap_the_coordinator_honours(tmp_path):
    from docich import game_switch
    from docich.jiji_news_briefing import LLM_TOTAL_TIMEOUT_S

    adapter = make_coordinator_adapter(_global(tmp_path), _spec(tmp_path))
    assert game_switch.adapter_preflight_timeout(adapter, 60.0) == jiji_news_program.PREFLIGHT_TIMEOUT_S
    # Room for the LLM chain plus the web research (2 topics x 12 s) and a margin.
    assert jiji_news_program.PREFLIGHT_TIMEOUT_S >= LLM_TOTAL_TIMEOUT_S + 2 * 12 + 30
    assert jiji_news_program.PREFLIGHT_TIMEOUT_S <= game_switch.MAX_ADAPTER_PREFLIGHT_TIMEOUT_S
    assert jiji_news_program.PREFLIGHT_TIMEOUT_S < game_switch.DEFAULT_REQUEST_TIMEOUT_S


@pytest.mark.parametrize("value,expected", [
    (None, 60.0), (90, 90.0), (360.0, 360.0), (0, 60.0), (-1, 60.0), (481.0, 60.0),
    (float("inf"), 60.0), (float("nan"), 60.0), (True, 60.0), ("360", 60.0),
])
def test_adapter_preflight_timeout_accepts_only_a_bounded_number(value, expected):
    from docich import game_switch

    adapter = SimpleNamespace() if value is None else SimpleNamespace(preflight_timeout_s=value)
    assert game_switch.adapter_preflight_timeout(adapter, 60.0) == expected


def test_jiji_news_preflight_never_writes_after_a_cancelled_step(tmp_path, monkeypatch):
    import threading
    from docich.game_switch import DeadlineExceededError

    cancel = threading.Event()

    def slow_generation(*_args, **_kwargs):
        cancel.set()  # the coordinator timed the step out meanwhile
        return _payload()

    monkeypatch.setattr(jiji_news_program, "generate_briefing", slow_generation)
    monkeypatch.setattr(jiji_news_program.ProgramViewAdapter, "preflight",
                        lambda *_args, **_kwargs: pytest.fail("must not start"))
    g = _global(tmp_path)
    with pytest.raises(DeadlineExceededError):
        make_coordinator_adapter(g, _spec(tmp_path)).preflight(time.monotonic() + 5, cancel)
    assert not (g.state_dir / "jiji-news" / "jiji_news_payload.json").exists()


def test_jiji_news_preflight_propagates_deadline_and_cancel_to_generation(tmp_path, monkeypatch):
    import threading

    g = _global(tmp_path)
    adapter = make_coordinator_adapter(g, _spec(tmp_path))
    calls = {}
    monkeypatch.setattr(jiji_news_program, "generate_briefing", lambda *_args, **kwargs: calls.update(kwargs) or _payload())
    monkeypatch.setattr(jiji_news_program.ProgramViewAdapter, "preflight", lambda *_args, **_kwargs: None)
    cancel = threading.Event()
    deadline = time.monotonic() + 5

    adapter.preflight(deadline, cancel)

    # The generation must see the coordinator's budget so a rolled-back
    # switch can abort the expensive chain instead of discarding the output
    # after it completes (#7293).
    assert calls["deadline"] == deadline
    assert calls["cancel"] is cancel
