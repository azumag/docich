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
