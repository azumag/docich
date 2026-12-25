"""ラジオはゲームをプレイしながら流すため、ゲームを止める前提の言い回しを許さない。"""
from __future__ import annotations

from pathlib import Path
import shlex
import subprocess

from docich import jiji_news_briefing as briefing
from docich.onair_text import sanitize_onair_text


ROOT = Path(__file__).resolve().parents[1]


def _run_bash(script: str, stdin: str = "") -> str:
    result = subprocess.run(
        ["bash", "-c", script],
        input=stdin,
        text=True,
        capture_output=True,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_onair_sanitizer_drops_game_stop_sentences_and_keeps_content():
    assert sanitize_onair_text(
        "ゲームの手を止めて聞いてください。今日はいい天気です。"
    ) == "今日はいい天気です。"
    assert sanitize_onair_text(
        "こんにちは。ゲームの手を止めて、今日のニュースです。では始めます。"
    ) == "こんにちは。では始めます。"
    assert sanitize_onair_text(
        "ゲームを一旦止めてお伝えします。政府が方針を発表しました。"
    ) == "政府が方針を発表しました。"
    assert sanitize_onair_text(
        "ゲームの手を休めて、どうぞ。"
    ) == ""
    # ゲームを止めない文や、ニュース本文の「手を止める」は消さない。
    assert sanitize_onair_text(
        "ゲームの手を止めずにプレイを続けます。職人が手を止めて空を見上げました。"
    ) == "ゲームの手を止めずにプレイを続けます。職人が手を止めて空を見上げました。"


def test_shell_onair_sanitizer_matches_the_python_sanitizer():
    text = "ゲームの手を止めて聞いてください。今日はいい天気です。"
    script = (
        f"source {shlex.quote(str(ROOT / 'scripts/radio/radio_engine.sh'))}\n"
        "_sanitize_onair_text"
    )
    assert _run_bash(script, text) == sanitize_onair_text(text)


def test_radio_prompts_forbid_game_stop_phrasing_while_playing():
    script = (
        f"source {shlex.quote(str(ROOT / 'scripts/radio/radio_persona.sh'))}\n"
        "_radio_host_mode() { printf '%s' main; }\n"
        "_radio_output_rules 100 200\n"
        "printf '\\n===PERSONA===\\n'\n"
        "_radio_persona_block\n"
    )
    output = _run_bash(script)
    assert "ゲームをプレイしながら" in output
    assert "ゲームの手を止めて" in output
    assert "ゲームを止めるよう求めない" in output


def test_jiji_briefing_speech_also_drops_game_stop_phrasing():
    assert briefing.sanitize_speech_text(
        "ゲームの手を止めて聞いてください。政府が方針を発表しました。"
    ) == "政府が方針を発表しました。"
    prompt = briefing.build_llm_prompt([{
        "id": "id1",
        "ts": "2026-12-10T03:00:00Z",
        "headline": "政府が方針を発表",
        "summary": "政策の要点。",
        "body": "政府が方針を発表しました。",
        "urls": ["https://example.com/news/1"],
    }])
    assert "ゲームの手を止めて" in prompt


def _radio_rules(env_prefix: str = "") -> str:
    return _run_bash(
        f"source {shlex.quote(str(ROOT / 'scripts/radio/radio_persona.sh'))}\n"
        "_radio_host_mode() { printf '%s' main; }\n"
        f"{env_prefix} _radio_output_rules 100 200\n"
    )


def test_radio_rules_require_connected_talk_by_default():
    rules = _radio_rules()
    assert "【最重要・話の流れ】" in rules
    assert "つなぐために理由や結果を作らないこと" in rules
    # 制御マーカーと出力構造の指示より前に置く。
    assert rules.index("【最重要・話の流れ】") < rules.index("【出力構造】")


def test_radio_flow_rule_can_be_disabled_without_changing_other_rules():
    rules = _radio_rules()
    disabled = _radio_rules("RADIO_FLOW_RULE_ENABLED=0")
    assert "【最重要・話の流れ】" not in disabled
    removed = [line for line in rules.splitlines() if line not in disabled.splitlines()]
    assert removed[0].startswith("- 【最重要・話の流れ】")
    assert [line for line in rules.splitlines() if line not in removed] == disabled.splitlines()
