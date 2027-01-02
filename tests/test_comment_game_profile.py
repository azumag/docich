"""Game-owned comment profile: content, config-driven state and the real launcher."""
from __future__ import annotations

import json
import sqlite3
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.comment import game_profile  # noqa: E402

LAUNCHER = ROOT / "bin" / "docich-comment-profile"
ENABLED = '[hanjuku.chart_adjust]\nenabled = true\nagents = "a:b"\n'


def _config(tmp_path, text):
    path = tmp_path / "hanjuku-hero.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_hanjuku_profile_carries_the_owner_specified_explanation(tmp_path):
    profile = game_profile.build("hanjuku-hero", config=_config(tmp_path, ENABLED))
    text = "\n".join(profile["ops_lines"])
    for needle in ("ヒューリスティック", "動作ログを見て定期的に改善", "保守的", "ハイブリッド",
                   "アルゴリズムへ置き換えられる", "レイテンシ", "半熟BOTの話ではない"):
        assert needle in text, needle
    assert profile["schema"] == 1 and profile["game"] == "hanjuku-hero"


def test_profile_replaces_soviet_slots_without_inventing_screen_facts(tmp_path):
    profile = game_profile.build("hanjuku-hero", config=_config(tmp_path, ENABLED))
    assert profile["ui_memo"] == ""
    state = profile["game_state"]
    assert "半熟英雄" in state
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません" in state
    assert "推測で補わず" in state
    assert "確認できる事実の範囲で自然に答えてください" in state
    assert "情報はこのメモにはありません" not in state
    for old, new in profile["persona_replace"]:
        assert old and new and "ソ連ゲーム" not in new


def test_persona_sentence_to_replace_exists_in_the_main_persona():
    persona = (ROOT / "src/docich/comment/prompts/comment_persona_main.md").read_text(encoding="utf-8")
    assert all(old in persona for old, _ in game_profile.PERSONA_REPLACE)


@pytest.mark.parametrize("config, expected, forbidden", [
    (ENABLED, "LLMの動的判断は有効", "止めていて"),
    ('[hanjuku.chart_adjust]\nenabled = false\nagents = "a:b"\n', "一時的に止めていて", "動的判断は有効"),
    ('[hanjuku.chart_adjust]\nenabled = true\nagents = ""\n', "一時的に止めていて", "動的判断は有効"),
    ('[hanjuku.chart_adjust]\nenabled = true\nagents = "a:b"\ndirect_enabled = true\ndirect_agents = ""\n',
     "一時的に止めていて", "動的判断は有効"),
])
def test_llm_state_follows_the_measured_config(tmp_path, config, expected, forbidden):
    text = "\n".join(game_profile.build("hanjuku-hero", config=_config(tmp_path, config))["ops_lines"])
    assert expected in text and forbidden not in text


@pytest.mark.parametrize("config", [None, "enabled = [broken", '[hanjuku.chart_adjust]\nenabled = "yes"\n'])
def test_llm_state_is_omitted_when_the_config_is_unreadable(tmp_path, config):
    path = tmp_path / "missing.toml" if config is None else _config(tmp_path, config)
    text = "\n".join(game_profile.build("hanjuku-hero", config=path)["ops_lines"])
    assert "ハイブリッド" in text and "いまの状態" not in text


def _write_doushi_state(state_dir):
    runtime_id = "g4-a1b2c3d4"
    runtime_dir = state_dir / "runtimes" / runtime_id
    runtime_dir.mkdir(parents=True)
    (state_dir / "doushi_corner.json").write_text(json.dumps({
        "doushi_runtime_identity": {"game": "doushi-view", "runtime_id": runtime_id,
                                    "generation": 4, "lease_id": "l1"}}), encoding="utf-8")
    (runtime_dir / "doushi_ranking.json").write_text(json.dumps({"payload": {
        "by_count": [{"username": "アリス", "redemption_count": 42}],
        "by_points": [{"username": "ボブ", "total_points": 1200}],
        "popular_cards": [{"card_name": "赤いカード", "actual_count": 30}]}}), encoding="utf-8")


def test_doushi_profile_uses_the_run_ranking_and_replaces_soviet_rules(tmp_path):
    _write_doushi_state(tmp_path)
    profile = game_profile.build("doushi-view", state_dir=tmp_path)
    assert profile is not None and profile["game"] == "doushi-view"
    assert "アリス" in profile["game_state"] and "42枚" in profile["game_state"]
    assert "ボブ" in profile["game_state"] and "1200ポイント" in profile["game_state"]
    assert "赤いカード" in profile["game_state"] and "30枚" in profile["game_state"]
    assert "アリス" in profile["ui_memo"] and "42枚" in profile["ui_memo"]
    assert "ボブ" in profile["ui_memo"] and "1200ポイント" in profile["ui_memo"]
    assert "赤いカード" in profile["ui_memo"] and "30枚" in profile["ui_memo"]
    assert len(profile["ui_memo"]) <= 300
    assert "There is no separate rules memo" in profile["game_rules"]
    assert "ソ連ゲーム" not in profile["game_rules_ja"]
    assert len(profile["game_state"]) <= 600


def test_doushi_chitchat_template_receives_the_measured_ranking_memo(tmp_path):
    _write_doushi_state(tmp_path)
    profile = game_profile.build("doushi-view", state_dir=tmp_path)
    from docich.comment import prompt
    from docich.comment_classifier.heuristic import classify
    assert classify("viewer", "一番人気のカードどれ") == "chitchat"
    rendered = prompt.envsubst(
        prompt.asset("comment_response_chitchat.md"),
        prompt.CATEGORY_TEMPLATE_VARS,
        {"_comment_ui_memo": profile["ui_memo"]},
    )
    assert "アリス" in rendered and "42枚" in rendered
    assert "赤いカード" in rendered and "30枚" in rendered


def test_doushi_profile_strips_prompt_metacharacters(tmp_path):
    _write_doushi_state(tmp_path)
    ranking_path = tmp_path / "runtimes" / "g4-a1b2c3d4" / "doushi_ranking.json"
    ranking = json.loads(ranking_path.read_text(encoding="utf-8"))
    ranking["payload"]["by_count"][0]["username"] = "アリス$`\\<>\x7f"
    ranking_path.write_text(json.dumps(ranking), encoding="utf-8")

    profile = game_profile.build("doushi-view", state_dir=tmp_path)

    assert "アリス" in profile["game_state"]
    assert not any(ch in profile["game_state"] + profile["ui_memo"] for ch in "$`\\<>\x7f")


def test_doushi_profile_falls_back_when_runtime_payload_is_missing(tmp_path):
    profile = game_profile.build("doushi-view", state_dir=tmp_path)
    assert profile is not None
    assert "アリス" not in profile["game_state"]
    assert "推測で補わず" in profile["game_state"]
    assert "確認できる事実の範囲で自然に答えてください" in profile["game_state"]
    assert profile["ui_memo"] == ""


def test_doushi_launcher_emits_the_same_profile_as_the_live_worker(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    _write_doushi_state(state_dir)
    result = _run("doushi-view", cwd=tmp_path, env_extra={"DOCICH_STATE_DIR": str(state_dir)})
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "doushi-view"
    assert "アリス" in profile["game_state"] and "42枚" in profile["game_state"]
    assert "赤いカード" in profile["game_state"]
    assert "アリス" in profile["ui_memo"] and "42枚" in profile["ui_memo"]


def test_toire_profile_replaces_the_text_game_rules_and_carries_the_public_url():
    profile = game_profile.build("toire-go")
    assert profile is not None and profile["game"] == "toire-go"
    url = game_profile.TOIRE_GO_URL
    for key in ("game_state", "ui_memo", "game_rules", "game_rules_ja"):
        assert url in profile[key], key
    assert profile["blurb"] == game_profile.TOIRE_GO_BLURB
    assert "ブラウザ" in profile["game_state"]
    assert "テキストベースゲームです" not in profile["game_state"]
    assert "not a text game" in profile["game_rules"]
    assert "Arrow keys or WASD move" in profile["game_rules"]
    assert "Space jumps" in profile["game_rules"]
    assert "Shift accelerates" in profile["game_rules"]
    assert "矢印キーかWASDで移動" in profile["game_rules_ja"]
    assert "視聴者チャット操作ではない" in profile["game_rules_ja"]
    assert "必ず1回だけ添える" in profile["game_rules_ja"]
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません" in profile["game_state"]
    assert "戦闘" not in profile["game_state"]
    assert any("決定的BOT" in line and "LLMがリアルタイム" in line for line in profile["ops_lines"])
    for key in ("game_state", "ui_memo", "game_rules", "game_rules_ja"):
        assert len(profile[key]) <= 1500
        assert not any(ch in profile[key] for ch in "$`\\<>\x7f")
    assert all(line.startswith("\t") for line in profile["game_rules_ja"].split("\n"))


def test_toire_ops_blurb_is_available_in_native_and_legacy_comment_contexts():
    from docich.comment.sorengame_context import GAME_BLURBS

    # The legacy shell keeps a copy of the ops-context table inside its embedded
    # Python.  The profile supplies the game rules, but the operations memo reads
    # this shorter blurb independently, so both copies must know the browser game.
    assert GAME_BLURBS[game_profile.TOIRE_GO] == game_profile.TOIRE_GO_BLURB
    shell = (ROOT / "scripts" / "comment" / "comment.sh").read_text(encoding="utf-8")
    assert '"toire-go": "トイレへGO(ブラウザゲーム' in shell
    assert game_profile.TOIRE_GO_URL in shell


def test_toire_launcher_emits_the_browser_game_profile():
    result = _run("toire-go", cwd=ROOT)
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "toire-go"
    assert game_profile.TOIRE_GO_URL in profile["game_rules_ja"]
    assert "ブラウザ" in profile["ui_memo"]


@pytest.mark.parametrize("game, needle", [
    ("twenty48", "2048"),
    ("robots", "Robots"),
    ("ninvaders", "NInvaders"),
    ("nethack", "NetHack"),
])
def test_config_intro_profile_replaces_soviet_rules_for_retro_games(game, needle):
    intro = game_profile.configured_game_intro(game)
    assert intro and needle in intro
    profile = game_profile.build(game)
    assert profile is not None and profile["game"] == game
    assert intro.rstrip("。") in profile["game_state"]
    assert intro in profile["game_rules_ja"]
    assert intro in profile["ui_memo"]
    assert profile["blurb"] == intro
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません" in profile["game_state"]
    assert "戦闘" not in profile["game_state"]
    assert "Never explain it with the Soviet game's rules" in profile["game_rules"]
    assert "do not describe it as viewer-controlled" in profile["game_rules"]
    assert "自動操作・視聴者チャット操作の有無を断定しないこと" in profile["game_rules_ja"]
    assert "ソ連ゲームの国・併合・得点のルールで説明しないこと" in profile["game_rules_ja"]
    assert profile["ops_lines"] == []
    for key in ("game_state", "ui_memo", "game_rules", "game_rules_ja"):
        assert len(profile[key]) <= 1500
        assert not any(ch in profile[key] for ch in "$`\\<>\x7f")
    assert all(line.startswith("\t") for line in profile["game_rules_ja"].split("\n"))


def test_config_intro_profile_omits_unsafe_intro_but_stays_non_soviet(tmp_path, monkeypatch):
    monkeypatch.setattr(game_profile, "REPO_GAMES_DIR", tmp_path)
    config = tmp_path / "twenty48.toml"
    bad_docs = [
        '[corner]\nintro = "2048は$含む説明"\n',
        '[corner]\nintro = "2048は<unsafe>な説明"\n',
        '[corner]\nintro = "2048は\\n改行を含む説明"\n',
        '[corner]\nintro = "' + "あ" * (game_profile.CONFIG_GAME_INTRO_LIMIT + 1) + '"\n',
        '[corner]\nintro = 1\n',
        '[corner]\n',
        'not toml',
    ]
    for document in bad_docs:
        config.write_text(document, encoding="utf-8")
        assert game_profile.configured_game_intro("twenty48") == ""
        profile = game_profile.build("twenty48")
        assert profile is not None
        assert "このゲームの基本説明は現在確認できません" in profile["game_state"]
        assert "このゲームの基本説明は現在確認できません" in profile["game_rules_ja"]
        assert "blurb" not in profile
        assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません" in profile["game_state"]
        assert "$含む" not in profile["game_rules_ja"]
        assert "<unsafe>" not in profile["game_rules_ja"]

    config.write_text('[corner]\nintro = "合成の2048説明。"\n', encoding="utf-8")
    assert game_profile.configured_game_intro("twenty48") == "合成の2048説明。"
    assert game_profile.build("twenty48")["game"] == "twenty48"
    assert game_profile.configured_game_intro("../twenty48") == ""
    assert not game_profile.configured_game_entry_exists("../twenty48")
    assert game_profile.build("missing") is None

    link = tmp_path / "ninvaders.toml"
    link.symlink_to(config)
    assert game_profile.configured_game_intro("ninvaders") == ""
    profile = game_profile.build("ninvaders")
    assert profile is not None
    assert "このゲームの基本説明は現在確認できません" in profile["game_state"]


def test_configured_game_without_intro_gets_a_minimal_non_soviet_profile():
    # freedroid has a config entry but no [corner].intro.  That absence must not
    # re-enable the Soviet fallback when the game somehow owns the main screen.
    profile = game_profile.build("freedroid")
    assert profile is not None and profile["game"] == "freedroid"
    assert "このゲームの基本説明は現在確認できません" in profile["game_state"]
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません" in profile["game_state"]


def test_config_profile_includes_a_recent_completed_score(tmp_path):
    scores = tmp_path / "scores"
    scores.mkdir()
    lines = [
        {"ts": time.time() - 120, "game": "twenty48", "score": 1234, "source": "wrapper"},
        {"ts": time.time(), "game": "twenty48", "score": True, "source": "wrapper"},
        {"ts": time.time(), "game": "twenty48", "score": 9999, "source": "test"},
    ]
    (scores / "twenty48.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in lines) + "{partial",
        encoding="utf-8")

    profile = game_profile.build("twenty48", state_dir=tmp_path)

    fact = "直近の完了スコアは1234点（2分前）。"
    assert fact in profile["game_state"]
    assert fact in profile["ui_memo"]
    assert "9999" not in profile["game_state"]


def test_config_profile_omits_a_stale_or_missing_completed_score(tmp_path):
    scores = tmp_path / "scores"
    scores.mkdir()
    stale = time.time() - game_profile._SCORE_FACT_MAX_AGE_S - 1
    (scores / "ninvaders.jsonl").write_text(
        json.dumps({"ts": stale, "game": "ninvaders", "score": 1200, "source": "wrapper"}) + "\n",
        encoding="utf-8")

    profile = game_profile.build("ninvaders", state_dir=tmp_path)
    missing = game_profile.build("moon-buggy", state_dir=tmp_path)

    assert "直近の完了スコア" not in profile["game_state"]
    assert "直近の完了スコア" not in missing["ui_memo"]


def test_completed_score_reader_fails_closed_on_invalid_utf8(tmp_path):
    scores = tmp_path / "scores"
    scores.mkdir()
    (scores / "wumpus.jsonl").write_bytes(b"\xff\n")

    assert game_profile.latest_completed_score_fact("wumpus", tmp_path) == ""


def test_config_intro_launcher_emits_the_retro_game_profile():
    result = _run("twenty48", cwd=ROOT)
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "twenty48"
    assert profile["blurb"] == game_profile.configured_game_intro("twenty48")
    assert "2048はタイルを合体させて2048を目指す" in profile["game_rules_ja"]
    assert "アルメニア" not in profile["game_rules_ja"]


@pytest.mark.parametrize("game, needle", [
    ("weather-view", "天気予報コーナー"),
    ("jiji-news-view", "時事ニュースコーナー"),
    ("information_engineering-view", "情報工学コーナー"),
    ("research-paper-view", "研究論文紹介コーナー"),
])
def test_broadcast_view_profiles_replace_soviet_rules_without_calling_them_games(game, needle):
    profile = game_profile.build(game)
    assert profile is not None and profile["game"] == game
    assert profile["blurb"] == game_profile.VIEW_PROFILE_BLURBS[game]
    assert needle in profile["game_state"]
    assert needle in profile["game_rules_ja"]
    assert "このコーナーの状況ではありません" in profile["game_state"]
    assert "このゲームの状況ではありません" not in profile["game_state"]
    assert "【Current Corner Rules" in profile["game_rules"]
    assert "non-Soviet corner" in profile["game_rules"]
    assert "【現在のコーナーの基本ルール" in profile["game_rules_ja"]
    assert "ソ連ゲームの国・併合・得点のルールで説明しないこと" in profile["game_rules_ja"]
    assert profile["ops_lines"] == []
    for key in ("game_state", "ui_memo", "game_rules", "game_rules_ja"):
        assert len(profile[key]) <= 1500
        assert not any(ch in profile[key] for ch in "$`\\<>\x7f")
    assert all(line.startswith("\t") for line in profile["game_rules_ja"].split("\n"))


def test_view_profile_keys_stay_aligned_with_the_public_viewer_names():
    from docich.stream_category import VIEWER_GAME_NAMES

    for game, blurb in game_profile.VIEW_PROFILE_BLURBS.items():
        # external-video-view is a variable special corner: its public viewer
        # name is only the current example, not a fixed fact the static profile
        # may repeat after the owner changes the corner.
        assert game in ("kenbun", "external-video-view") or game in VIEWER_GAME_NAMES
        if game not in ("kenbun", "external-video-view"):
            assert VIEWER_GAME_NAMES[game] in blurb


def test_information_engineering_launcher_accepts_the_canonical_underscore_game_name():
    result = _run("information_engineering-view", cwd=ROOT)
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "information_engineering-view"
    assert "情報工学コーナー" in profile["game_rules_ja"]
    assert "アルメニア" not in profile["game_rules_ja"]


def test_external_video_profile_points_to_the_dynamic_special_corner_memo():
    profile = game_profile.build("external-video-view")
    assert profile is not None and profile["game"] == "external-video-view"
    assert "特別コーナー" in profile["game_state"]
    assert "コメントUIメモの特別コーナー節を見る" in profile["blurb"]
    assert "画面から分からない仕掛けや数値は創作しない" in profile["blurb"]
    assert "このコーナーの状況ではありません" in profile["game_state"]
    assert "【Current Corner Rules" in profile["game_rules"]
    assert "Fly Me To The Home" not in profile["game_state"]
    for key in ("game_state", "ui_memo", "game_rules", "game_rules_ja"):
        assert len(profile[key]) <= 1500
        assert not any(ch in profile[key] for ch in "$`\\<>\x7f")


def test_external_video_launcher_emits_the_fail_closed_profile():
    result = _run("external-video-view", cwd=ROOT)
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "external-video-view"
    assert "ソ連ゲームの国・併合・得点のルールで説明しないこと" in profile["game_rules_ja"]


@pytest.mark.parametrize("game", [
    "meriken-economics-view",
    "meriken-business-view",
    "math-view",
    "stock-paper-view",
    "fx-paper-view",
    "othello-view",
    "puyo-view",
])
def test_manual_and_synthetic_views_get_fail_closed_profiles(game):
    profile = game_profile.build(game)
    assert profile is not None and profile["game"] == game
    assert profile["blurb"] == game_profile.VIEW_PROFILE_BLURBS[game]
    assert profile["blurb"] in profile["game_state"]
    assert "このコーナーの状況ではありません" in profile["game_state"]
    assert "【Current Corner Rules" in profile["game_rules"]
    assert "ソ連ゲームの国・併合・得点のルールで説明しないこと" in profile["game_rules_ja"]
    for key in ("game_state", "ui_memo", "game_rules", "game_rules_ja"):
        assert len(profile[key]) <= 1500
        assert not any(ch in profile[key] for ch in "$`\\<>\x7f")


def test_every_public_non_soviet_viewer_game_has_a_fail_closed_profile():
    from docich.stream_category import VIEWER_GAME_NAMES

    missing = [
        game for game in sorted(VIEWER_GAME_NAMES)
        if game not in ("sorengame", "soren91") and game_profile.build(game) is None
    ]
    assert missing == []


def test_mystery_profile_uses_the_public_case_payload(tmp_path):
    (tmp_path / "mystery_view.json").write_text(json.dumps({
        "phase": "interrogate",
        "case": {"victim": "評論家・ペン太", "place": "山中のペンション",
                 "suspects": [{"name": "ゴン太", "role": "運転手"}]},
    }), encoding="utf-8")

    profile = game_profile.build("mystery-view", state_dir=tmp_path)

    assert profile is not None
    assert "評論家・ペン太" in profile["game_state"]
    assert "ゴン太（運転手）" in profile["game_state"]
    assert "容疑者尋問" in profile["game_state"]
    assert "評論家・ペン太" in profile["ui_memo"]
    assert "ゴン太（運転手）" in profile["ui_memo"]
    assert len(profile["game_state"]) <= 600
    assert len(profile["ui_memo"]) <= 300


def test_mystery_chitchat_template_receives_the_measured_case_memo(tmp_path):
    (tmp_path / "mystery_view.json").write_text(json.dumps({
        "phase": "interrogate",
        "case": {"victim": "評論家・ペン太", "place": "山中のペンション",
                 "suspects": [{"name": "ゴン太", "role": "運転手"}]},
    }), encoding="utf-8")
    profile = game_profile.build("mystery-view", state_dir=tmp_path)
    from docich.comment import prompt

    rendered = prompt.envsubst(
        prompt.asset("comment_response_chitchat.md"),
        prompt.CATEGORY_TEMPLATE_VARS,
        {"_comment_ui_memo": profile["ui_memo"]},
    )

    assert "評論家・ペン太" in rendered
    assert "ゴン太（運転手）" in rendered


def test_yosou_profile_uses_the_public_leaderboard(tmp_path):
    from docich import prediction_leaderboard as lb

    ledger = lb.new_ledger()
    lb.record(ledger, {"id": "p1", "title": "t", "status": "RESOLVED",
                       "winning_outcome_id": "o1", "ended_at": "2026-11-01T00:00:00Z",
                       "outcomes": [{"id": "o1", "title": "a", "users": 1, "channel_points": 100,
                                     "top_predictors": [{"user_id": "u1", "user_login": "alice",
                                                         "user_name": "Alice429",
                                                         "channel_points_used": 10,
                                                         "channel_points_won": 200}]},
                                    {"id": "o2", "title": "b", "users": 0, "channel_points": 0,
                                     "top_predictors": None}]},
              corner="hanjuku")
    lb.save(tmp_path / lb.FILE, ledger)

    profile = game_profile.build("yosou-view", state_dir=tmp_path)

    assert profile is not None
    assert "確定した予想は1件" in profile["game_state"]
    assert "Alice429" in profile["game_state"]
    assert "確定した予想は1件" in profile["ui_memo"]
    assert "Alice429" in profile["ui_memo"]
    assert len(profile["ui_memo"]) <= 300


def test_watch_streak_profile_uses_the_public_ledger(tmp_path):
    from docich import watch_streak_leaderboard as lb

    lb.save(tmp_path / lb.FILE, lb.new_ledger())

    profile = game_profile.build("watch-streak-view", state_dir=tmp_path)

    assert profile is not None
    assert "記録済みの視聴者は1名" in profile["game_state"]
    assert "nimdavirus" in profile["game_state"]
    assert "50連続視聴" in profile["game_state"]
    assert "記録済みの視聴者は1名" in profile["ui_memo"]
    assert "nimdavirus" in profile["ui_memo"]
    assert "50連続視聴" in profile["ui_memo"]
    assert len(profile["ui_memo"]) <= 300


def test_dynamic_view_profile_strips_prompt_metacharacters(tmp_path):
    (tmp_path / "mystery_view.json").write_text(json.dumps({
        "phase": "interrogate",
        "case": {"victim": "被害者$`\\<>\x7f", "place": "山\n中",
                 "suspects": [{"name": "ゴン太$`\\<>\x7f", "role": "運転手"}]},
    }), encoding="utf-8")

    profile = game_profile.build("mystery-view", state_dir=tmp_path)
    state = profile["game_state"]

    assert "被害者" in state and "ゴン太（運転手）" in state
    assert "被害者" in profile["ui_memo"] and "ゴン太（運転手）" in profile["ui_memo"]
    assert not any(ch in state + profile["ui_memo"] for ch in "$`\\<>\x7f")
    assert "山\n中" not in state


@pytest.mark.parametrize("game", ["mystery-view", "yosou-view"])
def test_dynamic_view_fallback_keeps_the_generic_corner_ui_memo(game, tmp_path):
    profile = game_profile.build(game, state_dir=tmp_path)

    assert profile is not None
    assert profile["ui_memo"].startswith(f"【現在のメイン画面（{game}）】")
    assert "実測" not in profile["ui_memo"]
    assert "事件】" not in profile["ui_memo"]


@pytest.mark.parametrize("game", ["sorengame", "soren91", "", "unknown"])
def test_games_without_a_profile_get_none(game):
    assert game_profile.build(game) is None


def _write_hanjuku_runtime(state_dir, *, active_update=None, run_update=None,
                           bot_update=None, policy_update=None):
    """Write a coherent fresh original-Hanjuku runtime fixture in ``state_dir``."""
    identity = {"game": "hanjuku-hero", "runtime_id": "g2-abcdef12",
                "generation": 2, "lease_id": "lease-1"}
    active = dict(identity)
    if active_update:
        active.update(active_update)
    now = time.time()
    policy = {
        "chapter": 3,
        "month": "2-11",
        "gold": 1234,
        "captured": ["アクス", "ベルン"],
        "stats": {"wins": 4, "losses": 2},
        "battle": {"ally": "ヴィーナス", "enemy": "クイーン",
                   "ally_hp": 82, "enemy_hp": 120},
        "monster_panel": {"ally": "バルーンフィンチ", "ally_hp": 1800,
                          "enemy": "ヒュドラ", "enemy_hp": 1000},
        "monster_menu_choice": "skill1",
        "monster_menu_key": ["ふくらむ", "シャウト", "たまごにもどれ"],
    }
    if policy_update:
        policy.update(policy_update)
    run = {**identity, "observed_at": now, "playing": True}
    if run_update:
        run.update(run_update)
    bot = {"decision_trace": dict(identity), "screen_kind": "monster_menu",
           "policy": policy}
    if bot_update:
        bot.update(bot_update)
    runtime_dir = state_dir / "runtimes" / identity["runtime_id"]
    runtime_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": active}, ensure_ascii=False), encoding="utf-8")
    (runtime_dir / "hanjuku_run.json").write_text(json.dumps(run, ensure_ascii=False),
                                                  encoding="utf-8")
    bot_path = runtime_dir / "hanjuku_bot.json"
    bot_path.write_text(json.dumps(bot, ensure_ascii=False), encoding="utf-8")
    os.utime(bot_path, (now, now))
    return identity, now + 0.1


def _write_hanjuku_decisions(state_dir, identity, rows):
    path = state_dir / "runtimes" / identity["runtime_id"] / "hanjuku_decisions.jsonl"
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def _hanjuku_decision(identity, decision, at, **fields):
    return {"schema": 1, "event": "decision", "decision": decision, "at": at,
            **identity, **fields}


def _assert_hanjuku_fallback(profile):
    fallback = game_profile.build("hanjuku-hero")
    assert profile["game_state"] == fallback["game_state"]
    assert profile["ui_memo"] == ""
    assert "第3話" not in profile["game_state"] and "バルーンフィンチ" not in profile["game_state"]


def test_hanjuku_profile_uses_fresh_measured_runtime_facts(tmp_path):
    _identity, at = _write_hanjuku_runtime(tmp_path)
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    state = profile["game_state"]
    ui_memo = profile["ui_memo"]
    for needle in ("第3話", "2年11月", "資金1234G", "制圧2城", "アクス",
                   "味方「ヴィーナス」(HP82)", "敵「クイーン」(HP120)",
                   "召喚獣戦: 味方「バルーンフィンチ」(HP1800) 対 敵「ヒュドラ」(HP1000)",
                   "選択中の技: ふくらむ", "判定済み4勝2敗"):
        assert needle in state, needle
        assert needle in ui_memo, needle
    assert state.startswith("現在のメイン画面: hanjuku-hero — 半熟英雄(SFCエミュレータ)。")
    assert state.endswith("確認できる事実の範囲で自然に答えること。聞かれていないのに「確認できていません」と前置きしないでください。")
    assert "推測して補わないでください" not in state
    assert ui_memo.startswith("【現在のメイン画面（半熟英雄の実測状況）】")
    assert "ゲームと無関係な話題には無理にゲームを混ぜないが" in ui_memo
    assert "対象を明示しない驚き・感嘆の短いリアクション" in ui_memo
    assert "メモにない細かい数値・勝敗は作らず、確認できる事実の範囲で自然に答えること" in ui_memo
    assert "聞かれていないのに「確認できていません」と前置きしないこと" in ui_memo
    assert len(state) <= 1200 and len(ui_memo) <= 700
    for ch in "$`\\<>\x7f":
        assert ch not in state and ch not in ui_memo


def test_hanjuku_profile_removes_unsafe_characters_from_measured_names(tmp_path):
    unsafe = "クイーン<$`\\\n\x7f"
    _identity, at = _write_hanjuku_runtime(
        tmp_path, policy_update={"battle": {"ally": "ヴィーナス", "enemy": unsafe,
                                            "ally_hp": 82, "enemy_hp": 120}})
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert "敵「クイーン」(HP120)" in profile["game_state"]
    for ch in "$`\\<>\x7f\n":
        assert ch not in profile["game_state"] and ch not in profile["ui_memo"]


def test_hanjuku_launcher_emits_the_same_measured_profile(tmp_path):
    _write_hanjuku_runtime(tmp_path)
    result = _run("hanjuku-hero", cwd=tmp_path, env_extra={"DOCICH_STATE_DIR": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "hanjuku-hero"
    assert "バルーンフィンチ" in profile["game_state"]
    assert "選択中の技: ふくらむ" in profile["ui_memo"]


def test_hanjuku_profile_fails_closed_when_stale(tmp_path):
    _identity, at = _write_hanjuku_runtime(tmp_path)
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at + 31))


def test_hanjuku_profile_fails_closed_when_only_the_bot_record_is_stale(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    bot_path = tmp_path / "runtimes" / identity["runtime_id"] / "hanjuku_bot.json"
    stale = at - 31
    os.utime(bot_path, (stale, stale))
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


@pytest.mark.parametrize("other_game", ["sorengame", "hanjuku-speedrun"])
def test_hanjuku_profile_fails_closed_for_another_active_game(tmp_path, other_game):
    _identity, at = _write_hanjuku_runtime(tmp_path, active_update={"game": other_game})
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


@pytest.mark.parametrize("side", ["run", "bot"])
@pytest.mark.parametrize(("key", "wrong"), [
    ("game", "sorengame"),
    ("runtime_id", "g3-abcdef12"),
    ("generation", 3),
    ("lease_id", "other-lease"),
])
def test_hanjuku_profile_fails_closed_for_identity_mismatch(tmp_path, side, key, wrong):
    identity, _at = _write_hanjuku_runtime(tmp_path)
    name = "hanjuku_run.json" if side == "run" else "hanjuku_bot.json"
    path = tmp_path / "runtimes" / identity["runtime_id"] / name
    data = json.loads(path.read_text(encoding="utf-8"))
    target = data if side == "run" else data["decision_trace"]
    target[key] = wrong
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=time.time()))


@pytest.mark.parametrize("field", ["terminal_reason", "terminal_candidate"])
def test_hanjuku_profile_keeps_a_fresh_game_over_terminal_state(tmp_path, field):
    value = "game_over" if field == "terminal_reason" else True
    _identity, at = _write_hanjuku_runtime(
        tmp_path, run_update={"playing": False, field: value})
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert "直前にゲームオーバー（タイトル画面へ復帰）。" in profile["game_state"]
    assert "直前にゲームオーバー（タイトル画面へ復帰）。" in profile["ui_memo"]
    assert profile["ui_memo"]
    assert "第3話" in profile["game_state"]


@pytest.mark.parametrize(("reason", "needle"), [
    ("game_clear", "クリアエンディングに到達"),
    ("screen_stalled", "画面停滞"),
    ("input_stalled", "入力停滞"),
])
def test_hanjuku_profile_keeps_other_fresh_terminal_states(tmp_path, reason, needle):
    _identity, at = _write_hanjuku_runtime(
        tmp_path, run_update={"playing": False, "terminal_reason": reason})
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert needle in profile["game_state"] and needle in profile["ui_memo"]


def test_hanjuku_profile_fails_closed_for_an_unmapped_terminal_reason(tmp_path):
    _identity, at = _write_hanjuku_runtime(
        tmp_path, run_update={"playing": False, "terminal_reason": "manual_saved_stop"})
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


def test_hanjuku_profile_fails_closed_when_the_terminal_state_is_stale(tmp_path):
    _identity, at = _write_hanjuku_runtime(
        tmp_path, run_update={"playing": False, "terminal_reason": "game_over"})
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at + 31))


@pytest.mark.parametrize("playing", [False, None, 1])
def test_hanjuku_profile_fails_closed_when_not_playing(tmp_path, playing):
    _identity, at = _write_hanjuku_runtime(tmp_path, run_update={"playing": playing})
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


def test_hanjuku_profile_omits_lingering_battle_dict_on_non_combat_screens(tmp_path):
    _identity, at = _write_hanjuku_runtime(
        tmp_path,
        bot_update={"screen_kind": "month_menu"},
        policy_update={"monster_panel": None})
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert "第3話" in profile["game_state"]
    assert "月次コマンド画面。" in profile["game_state"]
    assert "戦闘中" not in profile["game_state"]
    assert "戦闘中" not in profile["ui_memo"]


def test_hanjuku_profile_adds_only_recent_same_runtime_decision_events(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    rows = [
        _hanjuku_decision(identity, "battle_result", at - 120,
                          ally="古い味方", enemy="古い敵", outcome="loss"),
        _hanjuku_decision({**identity, "runtime_id": "g2-abcdef99"}, "battle_result", at - 5,
                          ally="別runtime", enemy="敵", outcome="loss"),
        _hanjuku_decision(identity, "battle_result", at - 10,
                          ally="どうし", enemy="四季王", outcome="loss"),
        _hanjuku_decision(identity, "castle_lost_observed", at - 5, castle="ベルン"),
        _hanjuku_decision(identity, "castle_owned_observed", at - 30, castle="アクス"),
    ]
    _write_hanjuku_decisions(tmp_path, identity, rows)
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    for text in (profile["game_state"], profile["ui_memo"]):
        assert "直前の戦闘: 味方「どうし」が敵「四季王」に敗北。" in text
        assert "直前にベルン城を喪失。" in text
        assert "直前にアクス城を確保。" not in text  # only the newest two events
        assert "古い味方" not in text and "別runtime" not in text


def test_hanjuku_profile_omits_the_start_row_when_the_same_battle_has_a_result(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    rows = [
        _hanjuku_decision(identity, "battle_start", at - 20, ally="どうし", enemy="四季王"),
        _hanjuku_decision(identity, "battle_result", at - 10,
                          ally="どうし", enemy="四季王", outcome="win"),
    ]
    _write_hanjuku_decisions(tmp_path, identity, rows)
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert "直前の戦闘: 味方「どうし」が敵「四季王」に勝利。" in profile["game_state"]
    assert "直前の戦闘開始: 味方「どうし」対敵「四季王」。" not in profile["game_state"]


def test_hanjuku_profile_fails_closed_for_a_broken_or_symlinked_decisions_log(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    path = _write_hanjuku_decisions(tmp_path, identity, [])
    path.write_text('{"event":"decision", broken\n', encoding="utf-8")
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))

    path.unlink()
    target = tmp_path / "decisions-target.jsonl"
    target.write_text("", encoding="utf-8")
    path.symlink_to(target)
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


def test_hanjuku_profile_reads_recent_events_from_rotated_previous_log(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    _write_hanjuku_decisions(tmp_path, identity, [])
    previous = tmp_path / "runtimes" / identity["runtime_id"] / "hanjuku_decisions.previous.jsonl"
    row = _hanjuku_decision(identity, "battle_result", at - 20,
                            ally="どうし", enemy="四季王", outcome="loss")
    previous.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")

    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert "直前の戦闘: 味方「どうし」が敵「四季王」に敗北。" in profile["game_state"]
    assert "直前の戦闘: 味方「どうし」が敵「四季王」に敗北。" in profile["ui_memo"]


def test_hanjuku_profile_ignores_only_a_trailing_unterminated_decision_row(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    row = _hanjuku_decision(identity, "castle_lost_observed", at - 5, castle="ベルン")
    path = tmp_path / "runtimes" / identity["runtime_id"] / "hanjuku_decisions.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n" + '{"event":"decision", broken',
                    encoding="utf-8")

    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert "第3話" in profile["game_state"]
    assert "直前にベルン城を喪失。" in profile["game_state"]


def test_hanjuku_profile_does_not_use_a_valid_unterminated_decision_row(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    row = _hanjuku_decision(identity, "castle_lost_observed", at - 5, castle="ベルン")
    path = tmp_path / "runtimes" / identity["runtime_id"] / "hanjuku_decisions.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")

    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    assert "第3話" in profile["game_state"]
    assert "直前にベルン城を喪失。" not in profile["game_state"]


def test_hanjuku_profile_fails_closed_for_a_symlinked_previous_decisions_log(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    _write_hanjuku_decisions(tmp_path, identity, [])
    target = tmp_path / "previous-target.jsonl"
    target.write_text("", encoding="utf-8")
    previous = tmp_path / "runtimes" / identity["runtime_id"] / "hanjuku_decisions.previous.jsonl"
    previous.symlink_to(target)
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


def test_hanjuku_profile_fails_closed_for_a_symlinked_runtime(tmp_path):
    identity, at = _write_hanjuku_runtime(tmp_path)
    runtime_dir = tmp_path / "runtimes" / identity["runtime_id"]
    real_dir = tmp_path / "real-runtime"
    runtime_dir.rename(real_dir)
    runtime_dir.symlink_to(real_dir, target_is_directory=True)
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


def test_hanjuku_profile_fails_closed_without_any_measured_fact(tmp_path):
    _identity, at = _write_hanjuku_runtime(
        tmp_path,
        bot_update={"screen_kind": "month_menu"},
        policy_update={"chapter": None, "month": None, "gold": None, "captured": None,
                       "stats": None, "battle": None, "monster_panel": None,
                       "monster_menu_choice": None, "monster_menu_key": None})
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


def test_hanjuku_profile_fails_closed_with_screen_phase_but_no_core_fact(tmp_path):
    _identity, at = _write_hanjuku_runtime(
        tmp_path,
        bot_update={"screen_kind": "month_menu"},
        policy_update={"chapter": None, "battle": None, "monster_panel": None,
                       "monster_menu_choice": None, "monster_menu_key": None})
    _assert_hanjuku_fallback(game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at))


def test_hanjuku_chitchat_template_receives_the_measured_screen_memo(tmp_path):
    _identity, at = _write_hanjuku_runtime(tmp_path)
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at)
    from docich.comment import prompt
    from docich.comment_classifier.heuristic import classify
    assert classify("viewer", "バルーンフィンチずっとふくらんでない") == "chitchat"
    rendered = prompt.envsubst(
        prompt.asset("comment_response_chitchat.md"),
        prompt.CATEGORY_TEMPLATE_VARS,
        {"_comment_ui_memo": profile["ui_memo"]},
    )
    assert "バルーンフィンチ" in rendered and "ふくらむ" in rendered
    assert "ヒュドラ" in rendered and "第3話" in rendered


def test_profile_text_has_no_template_or_shell_metacharacters():
    blob = json.dumps(game_profile.build("hanjuku-hero"), ensure_ascii=False)
    for ch in "$`\\<>\x7f":
        assert ch not in json.loads(blob)["game_state"] + "".join(json.loads(blob)["ops_lines"])
    assert len(blob) < 4000


def _run(*args, cwd, env_extra=None):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(env_extra or {})
    return subprocess.run([str(LAUNCHER), *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)


def test_launcher_prints_the_profile_from_any_cwd_and_ignores_a_shadowing_package(tmp_path):
    shadow = tmp_path / "docich"
    shadow.mkdir()
    (shadow / "__init__.py").write_text("raise RuntimeError('shadow package imported')\n")
    result = _run("hanjuku-hero", cwd=tmp_path, env_extra={"PYTHONPATH": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "hanjuku-hero" and profile["ops_lines"]


def test_launcher_reads_dynamic_view_state_from_the_explicit_state_dir(tmp_path):
    (tmp_path / "mystery_view.json").write_text(json.dumps({
        "phase": "deduction",
        "case": {"victim": "評論家・ペン太", "place": "山中のペンション",
                 "suspects": [{"name": "ゴン太", "role": "運転手"}]},
    }), encoding="utf-8")

    result = _run("mystery-view", cwd=ROOT, env_extra={"DOCICH_STATE_DIR": str(tmp_path)})

    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "mystery-view"
    assert "評論家・ペン太" in profile["game_state"]
    assert "推理タイム" in profile["game_state"]
    assert "評論家・ペン太" in profile["ui_memo"]
    assert "ゴン太（運転手）" in profile["ui_memo"]


def test_launcher_prints_nothing_for_an_unsupported_game(tmp_path):
    result = _run("sorengame", cwd=tmp_path)
    assert result.returncode == 0 and result.stdout == ""


def test_launcher_rejects_a_wrong_argument_count(tmp_path):
    assert _run(cwd=tmp_path).returncode == 2
    assert _run("a", "b", cwd=tmp_path).returncode == 2


def test_launcher_reads_the_config_override_for_the_state_line(tmp_path):
    cfg = _config(tmp_path, '[hanjuku.chart_adjust]\nenabled = false\nagents = "a:b"\n')
    result = _run("hanjuku-hero", cwd=tmp_path, env_extra={"DOCICH_HANJUKU_CONFIG_FILE": str(cfg)})
    assert "一時的に止めていて" in json.loads(result.stdout)["ops_lines"][-1]


def test_launcher_is_executable():
    assert os.access(LAUNCHER, os.X_OK)


def test_hanjuku_rules_slot_has_confirmed_basic_rules_without_soviet_rules():
    profile = game_profile.build("hanjuku-hero")
    en, ja = profile["game_rules"], profile["game_rules_ja"]
    for needle in ("realtime simulation RPG", "monthly command phases", "12 chapters",
                   "capture enemy castles", "defeat each chapter's boss", "eggs to summon egg monsters",
                   "trump cards", "reinforcements, purchases, and castle construction",
                   "Never explain it with the Soviet game's rules", "answer naturally within confirmed facts",
                   "do not volunteer system-style uncertainty disclaimers"):
        assert needle in en
    for needle in ("リアルタイム＋月次コマンド制シミュレーションRPG", "全12話構成",
                   "敵城を制圧", "各話のボス撃破", "エッグモンスター召喚", "切り札",
                   "補充・購入・築城", "ソ連ゲームの国・併合・得点のルールで説明しない",
                   "推測で作らず、確認できる事実の範囲で自然に答える", "聞かれていないのに「確認できていません」と前置きしない"):
        assert needle in ja
    assert "no rules memo" not in en and "基本ルールのメモはありません" not in ja
    for text in (en, ja):
        assert len(text) <= 1500  # the shell keeps at most 1500 characters per field
        assert not any(ch in text for ch in "$`\\<>\x7f")
        assert "16" not in text and "アルメニア" not in text and "Armenia" not in text
    assert all(line.startswith("\t") for line in ja.split("\n"))  # same indentation as the template block


def test_speedrun_rules_slot_keeps_the_existing_fail_closed_contract():
    profile = game_profile.build(game_profile.SPEEDRUN)
    en, ja = profile["game_rules"], profile["game_rules_ja"]
    assert "PB is the fastest finished run" in en
    assert "answer naturally within confirmed facts" in en
    assert "do not volunteer system-style uncertainty disclaimers" in en
    assert "区間ベスト" in ja and "メモにないことは推測で作らず" in ja
    assert "聞かれていないのに「確認できていません」と前置きしない" in ja


def test_default_rules_slots_are_the_template_blocks_the_slots_replaced():
    from docich.comment import prompt
    assets = prompt.mode_assets("main")
    assert assets["_comment_game_rules"].startswith("【Main Game Basic Rules (not current Soren91 scores)】")
    assert assets["_comment_game_rules_ja"].startswith("\t【本編ゲームの基本ルール（盤面・併合・物理）】")
    assert prompt.mode_assets("soren91")["_comment_game_rules"] == assets["_comment_game_rules"]
    for name in ("comment_response_game.md", "comment_template.md"):
        text = prompt.asset(name)
        assert "16 countries" not in text and "16種類の国" not in text
    assert prompt.asset("comment_response_game.md").count("${_comment_game_rules}") == 1
    assert prompt.asset("comment_template.md").count("${_comment_game_rules_ja}") == 1


def test_hanjuku_profile_adds_the_ugokazaru_confirmed_memo_from_comment_text():
    profile = game_profile.build(
        "hanjuku-hero", comments_text="viewer: ウゴカザルって何？")
    for field, limit in (("game_state", 1200), ("ui_memo", 700)):
        text = profile[field]
        assert len(text) <= limit <= 1500
        assert "【言及された半熟英雄の確定データ】" in text
        for needle in ("ウゴカザル", "HP120", "威力0", "無力枠", "白兵で対処"):
            assert needle in text, (field, needle)
    assert profile["game_state"].endswith("確認できる事実の範囲で自然に答えてください。")
    assert profile["ui_memo"].endswith("メモにない細かい仕様は推測せず、分かる範囲で自然に答えること。")


def test_hanjuku_profile_uses_live_monster_panel_names_as_extraction_input(tmp_path):
    _identity, at = _write_hanjuku_runtime(tmp_path)
    profile = game_profile.build("hanjuku-hero", state_dir=tmp_path, now=at,
                                 comments_text="viewer: これ何？")
    assert "バルーンフィンチ" in profile["game_state"]
    assert "ふくらむ" in profile["ui_memo"]
    assert len(profile["game_state"]) <= 1200 and len(profile["ui_memo"]) <= 700


def test_hanjuku_profile_does_not_add_a_memo_for_unrelated_chitchat_or_other_games():
    profile = game_profile.build("hanjuku-hero", comments_text="viewer: 今日は楽しいね")
    assert "【言及された半熟英雄の確定データ】" not in profile["game_state"]
    assert profile["ui_memo"] == ""
    assert game_profile.build("sorengame", comments_text="viewer: ウゴカザルって何？") is None


def test_speedrun_profile_accepts_comment_text_for_the_same_glossary():
    profile = game_profile.build(game_profile.SPEEDRUN,
                                 comments_text="viewer: ウゴカザルって何？")
    assert "ウゴカザル" in profile["game_state"]
    assert "HP120" in profile["ui_memo"]
    assert len(profile["game_state"]) <= 1200 and len(profile["ui_memo"]) <= 700


def test_read_comments_file_is_bounded_and_fail_open(tmp_path):
    path = tmp_path / "comments.txt"
    path.write_text("viewer: ウゴカザルって何？\n" + "x" * 70000, encoding="utf-8")
    text = game_profile.read_comments_file(str(path))
    assert len(text.encode("utf-8")) <= game_profile.MAX_COMMENTS_FILE_BYTES
    assert "ウゴカザル" in text
    assert game_profile.read_comments_file(str(tmp_path / "missing.txt")) == ""
    assert game_profile.read_comments_file(str(tmp_path)) == ""


def test_launcher_accepts_an_optional_comments_file_and_bad_paths_fail_open(tmp_path):
    comments = tmp_path / "comments.txt"
    comments.write_text("viewer: ウゴカザルって何？\n", encoding="utf-8")
    state_dir = tmp_path / "empty-state"
    state_dir.mkdir()
    env = {"DOCICH_STATE_DIR": str(state_dir)}
    result = _run("hanjuku-hero", "--comments-file", str(comments), cwd=tmp_path, env_extra=env)
    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert "ウゴカザル" in profile["game_state"]
    assert "HP120" in profile["ui_memo"]

    missing = _run("hanjuku-hero", "--comments-file", str(tmp_path / "missing"),
                   cwd=tmp_path, env_extra=env)
    assert missing.returncode == 0, missing.stderr
    missing_profile = json.loads(missing.stdout)
    assert "ウゴカザル" not in missing_profile["game_state"]
    assert missing_profile["ui_memo"] == ""


def _write_new_corner_runtime(state_dir, *, mutate_record=None, runtime_id="g2-abcdef12",
                              active_game="geography-world-view", corner="geography-world",
                              fixture="geography_world_corner/fixed_geography_example.json"):
    record = json.loads(
        (ROOT / "tests/fixtures" / fixture).read_text(encoding="utf-8"))
    if mutate_record is not None:
        mutate_record(record)
    active = {"game": active_game, "runtime_id": runtime_id,
              "generation": 2, "lease_id": "lease-1"}
    runtime_dir = state_dir / "runtimes" / runtime_id
    runtime_dir.mkdir(parents=True)
    (state_dir / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": active}, ensure_ascii=False), encoding="utf-8")
    (runtime_dir / "new_corner_runtime.json").write_text(json.dumps({
        **active, "corner": corner, "status": "active"},
        ensure_ascii=False), encoding="utf-8")
    (runtime_dir / "new_corner_record.json").write_text(json.dumps({
        "corner": corner, "record": record}, ensure_ascii=False), encoding="utf-8")
    return record


def test_new_corner_profile_uses_the_active_runtime_topic(tmp_path):
    _write_new_corner_runtime(tmp_path)

    profile = game_profile.build("geography-world-view", state_dir=tmp_path)

    assert "放送テーマ: Why Singapore matters" in profile["game_state"]
    assert "冒頭概要: A 30-second summary" in profile["game_state"]
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません" in profile["game_state"]
    assert profile["ui_memo"].startswith("【現在の解説テーマ】放送テーマ: Why Singapore matters")
    assert "このメモに無い細部" in profile["ui_memo"]


def test_new_corner_profile_includes_only_the_active_frame(tmp_path):
    _write_new_corner_runtime(tmp_path)
    runtime_dir = tmp_path / "runtimes" / "g2-abcdef12"
    (runtime_dir / "active_frame.json").write_text(json.dumps({
        "schema_version": 1, "active_frame_index": 2,
        "speaking": True, "updated_at": time.time(),
    }), encoding="utf-8")

    profile = game_profile.build("geography-world-view", state_dir=tmp_path)

    assert "現在のframe: 3/10枚目" in profile["game_state"]
    assert "現在のframe: 3/10枚目" in profile["ui_memo"]
    assert "見出し:" in profile["game_state"]
    assert "内容:" in profile["game_state"]
    assert "未来のframe内容は創作しないこと" in profile["game_state"]


def test_new_corner_profile_omits_a_stale_active_frame(tmp_path):
    _write_new_corner_runtime(tmp_path)
    runtime_dir = tmp_path / "runtimes" / "g2-abcdef12"
    (runtime_dir / "active_frame.json").write_text(json.dumps({
        "schema_version": 1, "active_frame_index": 2,
        "speaking": True, "updated_at": time.time() - 60,
    }), encoding="utf-8")

    profile = game_profile.build("geography-world-view", state_dir=tmp_path)

    assert "放送テーマ: Why Singapore matters" in profile["game_state"]
    assert "現在のframe:" not in profile["game_state"]
    assert "見出し:" not in profile["game_state"]


def test_new_corner_profile_falls_back_when_the_runtime_identity_mismatches(tmp_path):
    _write_new_corner_runtime(tmp_path, active_game="physics-view")

    profile = game_profile.build("geography-world-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（geography-world-view）】")
    assert "Why Singapore matters" not in profile["game_state"]
    assert "放送テーマ:" not in profile["ui_memo"]


def test_new_corner_profile_strips_prompt_metacharacters_from_generated_text(tmp_path):
    def mutate(record):
        topic = record["topic"]
        topic["title"] = "Unsafe $`\\<> title"
        topic["thirtySecondSummary"] = "Safe summary"

    _write_new_corner_runtime(tmp_path, mutate_record=mutate)

    profile = game_profile.build("geography-world-view", state_dir=tmp_path)

    assert "Unsafe  title" in profile["game_state"]
    for char in "$`\\<>":
        assert char not in profile["game_state"]
        assert char not in profile["ui_memo"]


def test_new_corner_profile_includes_the_research_paper_byline(tmp_path):
    _write_new_corner_runtime(
        tmp_path, active_game="research-paper-view", corner="research-paper",
        fixture="research_paper_corner/fixed_paper_example.json")

    profile = game_profile.build("research-paper-view", state_dir=tmp_path)

    assert "放送テーマ: Synthetic Fixture: Cross-Field Observability" in profile["game_state"]
    assert "論文情報: 著者: Fixture Author A" in profile["game_state"]
    assert "プレプリント" in profile["game_state"]
    assert "論文情報:" in profile["ui_memo"] or "放送テーマ:" in profile["ui_memo"]


def test_new_corner_profile_rejects_a_runtime_state_identity_mismatch(tmp_path):
    _write_new_corner_runtime(tmp_path)
    runtime_dir = tmp_path / "runtimes" / "g2-abcdef12"
    state = json.loads((runtime_dir / "new_corner_runtime.json").read_text(encoding="utf-8"))
    state["lease_id"] = "lease-2"
    (runtime_dir / "new_corner_runtime.json").write_text(json.dumps(state), encoding="utf-8")

    profile = game_profile.build("geography-world-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（geography-world-view）】")
    assert "Why Singapore matters" not in profile["game_state"]


def _write_othello_projection_runtime(state_dir, *, age=0.0):
    active = {"game": "othello-view", "runtime_id": "g4-a1b2c3d4",
              "generation": 4, "lease_id": "01234567-89ab-4cde-8123-456789abcdef"}
    (state_dir / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": active}, ensure_ascii=False), encoding="utf-8")
    runtime_dir = state_dir / "runtimes" / active["runtime_id"]
    runtime_dir.mkdir(parents=True)
    projection = {
        "ok": True, **active, "phase": "PLAYING", "turn": "black",
        "movesPlayed": 9, "scores": {"black": 7, "white": 4},
    }
    (runtime_dir / "othello_projection.json").write_text(json.dumps({
        "schema_version": 1, "written_at": time.time() - age,
        "projection": projection}, ensure_ascii=False), encoding="utf-8")
    return active, runtime_dir


def test_othello_profile_uses_the_fresh_view_projection(tmp_path):
    _write_othello_projection_runtime(tmp_path)

    profile = game_profile.build("othello-view", state_dir=tmp_path)

    assert "状態は対局中" in profile["game_state"]
    assert "石数は黒7−白4" in profile["game_state"]
    assert "手番は視聴者（黒）" in profile["game_state"]
    assert "画面に無い着手・読み筋・未来の結果は創作しないこと" in profile["ui_memo"]


def test_othello_profile_includes_a_final_result(tmp_path):
    active, runtime_dir = _write_othello_projection_runtime(tmp_path)
    path = runtime_dir / "othello_projection.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["projection"].update({
        "phase": "FINISHED", "outcome": "viewer_win",
        "result": {"black": 35, "white": 29},
    })
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    profile = game_profile.build("othello-view", state_dir=tmp_path)

    assert "勝敗は視聴者の勝ち" in profile["game_state"]
    assert "最終石数は黒35−白29" in profile["game_state"]


def test_othello_profile_rejects_a_stale_projection(tmp_path):
    _write_othello_projection_runtime(tmp_path, age=30)

    profile = game_profile.build("othello-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（othello-view）】")
    assert "状態は対局中" not in profile["game_state"]


def _write_weather_runtime(state_dir, *, item_index=3, owner_runtime_id="g3-weather01"):
    active = {"game": "weather-view", "runtime_id": owner_runtime_id,
              "generation": 3, "lease_id": "01234567-89ab-4cde-8123-456789abcdef"}
    (state_dir / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": active}, ensure_ascii=False), encoding="utf-8")
    from docich import weather as weather_core
    from test_weather import bundle

    snapshot = state_dir / "weather" / "snapshot.json"
    snapshot.parent.mkdir(parents=True)
    weather_core.write_json(snapshot, bundle())
    (state_dir / "weather_corner.json").write_text(json.dumps({
        "schema_version": 1,
        "status": "active",
        "weather_runtime_identity": active,
        "audio_delivery": {"status": "running", "next_index": item_index},
    }, ensure_ascii=False), encoding="utf-8")
    return active


def test_weather_profile_uses_the_audio_synced_city(tmp_path, monkeypatch):
    from test_weather import NOW

    _write_weather_runtime(tmp_path, item_index=3)
    monkeypatch.setattr(game_profile.time, "time", lambda: NOW)

    profile = game_profile.build("weather-view", state_dir=tmp_path)

    assert "予報日: 9月29日" in profile["game_state"]
    assert "現在の地点: 東京" in profile["game_state"]
    assert "天気: 晴れ 夜 くもり" in profile["game_state"]
    assert "最高21度" in profile["game_state"]
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません" in profile["game_state"]
    assert profile["ui_memo"].startswith("【現在の天気予報】予報日: 9月29日")
    assert "警報" in profile["ui_memo"]


def test_weather_profile_falls_back_when_the_owner_runtime_mismatches(tmp_path, monkeypatch):
    from test_weather import NOW

    _write_weather_runtime(tmp_path, owner_runtime_id="g3-weather01")
    monkeypatch.setattr(game_profile.time, "time", lambda: NOW)
    state = json.loads((tmp_path / "weather_corner.json").read_text(encoding="utf-8"))
    state["weather_runtime_identity"]["runtime_id"] = "g3-other99"
    (tmp_path / "weather_corner.json").write_text(json.dumps(state), encoding="utf-8")

    profile = game_profile.build("weather-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（weather-view）】")
    assert "現在の地点: 東京" not in profile["game_state"]


def _jiji_slide(index, kind, badge, title, topic, highlight):
    return {
        "slide_index": index,
        "kind": kind,
        "badge": badge,
        "title": title,
        "topic": topic,
        "bullets": ["確認済みの事実を整理します", "背景と影響を分けて説明します"],
        "highlight": highlight,
        "sources": ["速報アーカイブ"],
        "speech_text": f"{title}について、確認済みの事実を順に説明します。",
    }


def _write_jiji_runtime(state_dir, *, owner_runtime_id="g4-jiji0001", progress_index=1):
    active = {"game": "jiji-news-view", "runtime_id": owner_runtime_id,
              "generation": 4, "lease_id": "01234567-89ab-4cde-8123-456789abcdef"}
    (state_dir / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": active}, ensure_ascii=False), encoding="utf-8")
    (state_dir / "jiji_news_corner.json").write_text(json.dumps({
        "schema_version": 1,
        "status": "active",
        "jiji_news_runtime_identity": active,
    }, ensure_ascii=False), encoding="utf-8")
    payload_dir = state_dir / "jiji-news"
    payload_dir.mkdir()
    slides = [
        _jiji_slide(0, "digest", "速報", "重要ニュースの概況", "今日の速報", "複数の話題を短く確認します"),
        _jiji_slide(1, "deep_dive", "深掘り", "半導体供給の変化", "供給網の再編", "生産再開の時期が今後の焦点です"),
        _jiji_slide(2, "closing", "まとめ", "全体のまとめ", "今回の話題", "続報を待って判断します"),
    ]
    payload = {
        "schema": "jiji-news-briefing/v1",
        "corner": "jiji-news",
        "ok": True,
        "generated_at": "2027-01-02T00:00:00+00:00",
        "archive_ids": ["fixture-1"],
        "active_slide_index": 0,
        "slides": slides,
    }
    payload_path = payload_dir / "jiji_news_payload.json"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (payload_dir / "jiji_news_progress.json").write_text(json.dumps({
        "active_slide_index": progress_index,
        "speaking": True,
        "updated_at": 1_798_000_000.0,
    }), encoding="utf-8")
    return active


def test_jiji_news_profile_uses_the_active_slide(tmp_path):
    _write_jiji_runtime(tmp_path, progress_index=1)

    profile = game_profile.build("jiji-news-view", state_dir=tmp_path)

    assert "2/3枚目のスライド: 深掘り「半導体供給の変化」" in profile["game_state"]
    assert "テーマ: 供給網の再編" in profile["game_state"]
    assert "要点: 生産再開の時期が今後の焦点です" in profile["game_state"]
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません" in profile["game_state"]
    assert profile["ui_memo"].startswith("【現在の時事ニュース】2/3枚目")
    assert "速報アーカイブ" not in profile["game_state"]
    assert "速報アーカイブ" not in profile["ui_memo"]


def test_jiji_news_profile_falls_back_when_the_owner_runtime_mismatches(tmp_path):
    _write_jiji_runtime(tmp_path)
    state = json.loads((tmp_path / "jiji_news_corner.json").read_text(encoding="utf-8"))
    state["jiji_news_runtime_identity"]["runtime_id"] = "g4-other99"
    (tmp_path / "jiji_news_corner.json").write_text(json.dumps(state), encoding="utf-8")

    profile = game_profile.build("jiji-news-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（jiji-news-view）】")
    assert "半導体供給の変化" not in profile["game_state"]


def _write_lawsim_runtime(state_dir, *, active_game="lawsim-view", runtime_id="g2-a1b2c3d4",
                          frame_index=1):
    active = {"game": active_game, "runtime_id": runtime_id,
              "generation": 2, "lease_id": "01234567-89ab-4cde-8123-456789abcdef"}
    (state_dir / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": active}, ensure_ascii=False), encoding="utf-8")
    runtime_dir = state_dir / "runtimes" / runtime_id
    runtime_dir.mkdir(parents=True)
    from docich.communist_law_simulator import CORNER_ID
    from docich.lawsim_sessions import session_for_index

    data = session_for_index(1)
    payload = {"corner": CORNER_ID, "session_index": 1, "session": data["session"]}
    (runtime_dir / "lawsim_session.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (runtime_dir / "lawsim_progress.json").write_text(json.dumps({
        "frame_index": frame_index,
        "speaking": True,
        "updated_at": 1_798_000_000.0,
    }), encoding="utf-8")
    return active


def test_lawsim_profile_uses_the_current_frame_without_spoiling_future(tmp_path):
    _write_lawsim_runtime(tmp_path, frame_index=1)

    profile = game_profile.build("lawsim-view", state_dir=tmp_path)

    assert "会議: 「臨時会議 — 調達強化路線」" in profile["game_state"]
    assert "2/7枚目の場面: 第1回会議: 穀物調達の強化" in profile["game_state"]
    assert "国家調達価格を引き下げ" in profile["game_state"]
    assert "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません" in profile["game_state"]
    assert profile["ui_memo"].startswith("【現在の法律シミュレーター】会議:")
    assert "未来の審議・最終結果" in profile["ui_memo"]
    assert "第2回会議" not in profile["game_state"]


def test_lawsim_profile_falls_back_when_the_active_game_mismatches(tmp_path):
    _write_lawsim_runtime(tmp_path, active_game="weather-view")

    profile = game_profile.build("lawsim-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（lawsim-view）】")
    assert "穀物調達の強化" not in profile["game_state"]


def test_lawsim_profile_falls_back_when_frame_sync_is_missing(tmp_path):
    _write_lawsim_runtime(tmp_path)
    (tmp_path / "runtimes" / "g2-a1b2c3d4" / "lawsim_progress.json").unlink()

    profile = game_profile.build("lawsim-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（lawsim-view）】")
    assert "穀物調達の強化" not in profile["game_state"]


def _write_market_paper_runtime(state_dir, *, game="stock-paper-view", market="stocks",
                                active_game=None, as_of=None):
    active_game = active_game or game
    active = {"game": active_game, "runtime_id": "g3-b2c3d4e5",
              "generation": 3, "lease_id": "01234567-89ab-4cde-8123-456789abcdef"}
    (state_dir / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": active}, ensure_ascii=False), encoding="utf-8")
    root = state_dir / "market-paper" / market
    root.mkdir(parents=True)
    connection = sqlite3.connect(root / "paper.sqlite3")
    try:
        connection.executescript("""
            CREATE TABLE metrics (ts REAL PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE fills (id TEXT PRIMARY KEY, ts REAL NOT NULL, body TEXT NOT NULL);
            CREATE TABLE reports (id TEXT PRIMARY KEY, body TEXT NOT NULL);
        """)
        now = time.time() if as_of is None else as_of
        metric = {
            "as_of": now,
            "equity_jpy": "1002450.50",
            "realized_jpy": "1200.25",
            "unrealized_jpy": "1250.25",
            "market_as_of": now,
            "positions": {
                "7203": {"side": 1},
                "9984": {"side": 1},
            },
        }
        fill = {
            "kind": "close", "symbol": "6758", "net_pnl_jpy": "-340.5",
            "reason": "stop_loss", "ts": now - 3,
        }
        connection.execute("INSERT INTO metrics VALUES (?,?)", (now, json.dumps(metric)))
        connection.execute("INSERT INTO fills VALUES (?,?,?)",
                           ("close-1", now - 3, json.dumps(fill)))
        report = {"period_pnl_jpy": "870.4", "complete": True}
        connection.execute("INSERT INTO reports VALUES (?,?)",
                           ("stocks:1", json.dumps(report)))
        connection.commit()
    finally:
        connection.close()
    (root / "selector-state.json").write_text(json.dumps({
        "focused_symbols": ["7203", "9984"], "as_of": time.time() if as_of is None else as_of,
    }), encoding="utf-8")
    return active


def test_stock_paper_profile_uses_committed_metrics_without_investment_invention(tmp_path):
    _write_market_paper_runtime(tmp_path)

    profile = game_profile.build("stock-paper-view", state_dir=tmp_path)

    assert "評価資産は+1002451円" in profile["game_state"]
    assert "確定損益は+1200円、含み損益は+1250円" in profile["game_state"]
    assert "保有は2件（7203、9984）" in profile["game_state"]
    assert "注目銘柄: 7203、9984" in profile["game_state"]
    assert "直近発表の期間損益は+870円（確定）" in profile["game_state"]
    assert "直近の決済: 6758、損切りで-341円" in profile["game_state"]
    assert "価格予測・投資助言" in profile["game_state"]
    assert profile["ui_memo"].startswith("【現在のペーパートレード】評価資産は")


def test_stock_paper_profile_falls_back_for_a_stale_metric(tmp_path):
    _write_market_paper_runtime(tmp_path, as_of=time.time() - 120)

    profile = game_profile.build("stock-paper-view", state_dir=tmp_path)

    assert profile["ui_memo"].startswith("【現在のメイン画面（stock-paper-view）】")
    assert "評価資産は" not in profile["game_state"]


def test_stock_paper_profile_marks_stale_price_input_as_unconfirmed(tmp_path):
    _write_market_paper_runtime(tmp_path)
    db_path = tmp_path / "market-paper" / "stocks" / "paper.sqlite3"
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute("SELECT ts,body FROM metrics ORDER BY ts DESC LIMIT 1").fetchone()
        metric = json.loads(row[1])
        metric["market_as_of"] = row[0] - 60
        connection.execute("UPDATE metrics SET body=? WHERE ts=?", (json.dumps(metric), row[0]))
        connection.commit()
    finally:
        connection.close()

    profile = game_profile.build("stock-paper-view", state_dir=tmp_path)

    assert "価格入力は確認中" in profile["game_state"]
