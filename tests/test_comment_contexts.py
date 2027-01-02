"""Game-independent native comment contexts (#829 PR-3d)."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.comment import contexts, game_profile  # noqa: E402
from docich.comment.sorengame_context import SorenGameContextProvider  # noqa: E402

GOLDEN = json.loads((ROOT / "tests/fixtures/comment_context_golden.json").read_text(encoding="utf-8"))


def _input_root(tmp_path: Path) -> Path:
    root = tmp_path / "fixture"
    for relative, content in GOLDEN["inputs"]["files"].items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content.replace("@ROOT@", str(root)), encoding="utf-8")
    for relative, timestamp in GOLDEN["inputs"]["mtimes"].items():
        os.utime(root / relative, (timestamp, timestamp))
    return root


def _provider_env(root: Path) -> dict[str, str]:
    def p(path: str) -> str:
        return str(root / path)

    return {
        "COMMENT_OPS_CONTEXT_MAX_CHARS": "1200",
        "COMMENT_OPS_BRIEF_ITEMS": "2",
        "COMMENT_CELEBRATION_HISTORY_ITEMS": "2",
        "MIN_GAMES_BEFORE_IMPROVE": "12",
        "TMP_HISTORY_DIR": "history",
        # The legacy builder ignores SCORE_HISTORY_FILE and reads this fixed
        # filename from its root. Keep a decoy override to pin that behavior.
        "SCORE_HISTORY_FILE": p("wrong_scores.txt"),
        "RUSSIA_CREATION_HISTORY_FILE": p("russia.tsv"),
        "SOVIET_CREATION_HISTORY_FILE": p("soviet.tsv"),
        "SOVIET_CREATION_ARCHIVE_FILE": p("archive.tsv"),
        "AB_STATE_FILE": p("ab.json"),
        "PREDICTION_WORKER_PAUSED_FILE": p("prediction.paused"),
        "DOCICH_GAME_SWITCH_CANONICAL_FILE": p("canonical.json"),
        "SOREN_GAME_LIFECYCLE_DIR": p("lifecycle"),
        "SOREN_GAME_STATE_FILE": p("game_state.json"),
        "SOREN_GAME_COUNT_FILE": p("game_count.txt"),
        "SOREN_IMPROVE_PAUSED_FILE": p("improve.paused"),
        "CODEX_WORK_OVERLAY_STATE_FILE": p("work.json"),
        "IMPROVE_STATE_FILE": p("improve.json"),
        "COMMENT_OPS_BRIEF_FILE": p("ops_brief.md"),
        "SOREN91_ENABLED": "0",
        "SOREN91_DAILY_ENABLED": "1",
    }


def test_game_independent_context_helpers_match_legacy_golden(tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    if hasattr(time, "tzset"):
        time.tzset()
    root = _input_root(tmp_path)
    history = root / "history"
    current = root / "comments/comment_current.txt"
    expected = GOLDEN["outputs"]

    assert contexts.format_batch_context("alice: one\nbob: two\nalice: three\n") == expected["batch"]
    assert contexts.recent_spoken_context(
        history, history_limit=3, total_limit=500, item_limit=100,
        current_file=str(current), mode="main", include_current=True,
    ) == expected["recent_main"]
    assert contexts.recent_spoken_context(
        history, history_limit=3, total_limit=500, item_limit=100,
        current_file=str(current), mode="soren91", include_current=False,
    ) == expected["recent_soren91"]
    assert contexts.followup_hints(
        root / "batch.txt", history, history_limit=3,
        current_file=str(current), mode="main", include_current=True,
    ) == expected["followup_main"]
    assert contexts.followup_hints(
        root / "batch.txt", history, history_limit=3,
        current_file=str(current), mode="soren91", include_current=False,
    ) == expected["followup_soren91"]
    assert contexts.advice_context_tail(root / "advice.txt", 4) == expected["advice_tail"]
    extracted = contexts.extract_structured_advice(root / "advice_comments.txt", fallback_mode="main")
    assert "\n".join(item.as_legacy_row() for item in extracted) == expected["structured_advice"]
    past_topics = contexts.past_topics_block(root / "radio_topics.txt", limit=3)
    assert past_topics == expected["past_topics"]
    assert "RAW_TOPIC_PAYLOAD" not in past_topics


def test_typed_soren_provider_matches_legacy_context_golden(tmp_path):
    root = _input_root(tmp_path)
    env = _provider_env(root)
    env["OPENAI_API_KEY"] = "synthetic-secret-marker-never-retain"
    provider = SorenGameContextProvider(root, env)
    assert isinstance(provider, contexts.GameContextProvider)
    assert "OPENAI_API_KEY" not in provider.env
    main = provider.build(host_mode="main")
    soren91 = provider.build(host_mode="soren91")
    assert main == contexts.GameContext(
        game_state_context=GOLDEN["outputs"]["game_main"],
        comment_ops_context=GOLDEN["outputs"]["ops_main"],
        celebration_history_context=GOLDEN["outputs"]["celebration"],
    )
    assert "synthetic-secret-marker" not in main.comment_ops_context
    assert soren91 == contexts.GameContext(
        game_state_context=(
            "- いまのメイン画面はソ連ゲーム91(対戦版/メリケンAI)です。このゲームにはスコアの概念がなく、"
            "順位(何人抜きで何位だったか)で振り返ります。本編(ソレンゲーム)のスコア・建国統計は、"
            "いまの画面のゲームのものではないので、91のスコアとして読み上げないこと。"
        ),
        comment_ops_context=GOLDEN["outputs"]["ops_soren91"],
        celebration_history_context=GOLDEN["outputs"]["celebration"],
    )

    # The stopped handover branch must report the saved final score, while a
    # user-owned improve pause remains explicit and is never auto-cleared.
    (root / "canonical.json").write_text("{}\n", encoding="utf-8")
    (root / "lifecycle/ack.json").write_text('{"status":"stopped"}\n', encoding="utf-8")
    (root / "improve.paused").touch()
    stopped = provider.build(host_mode="main")
    assert stopped.comment_ops_context == GOLDEN["outputs"]["ops_stopped"]


def test_provider_protocol_normalizes_mode_and_calls_once():
    source = ast.parse((ROOT / "src/docich/comment/contexts.py").read_text(encoding="utf-8"))
    imported_modules = set()
    for node in ast.walk(source):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)
        elif isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
    assert not any("sorengame_context" in module for module in imported_modules)

    class Provider:
        def __init__(self):
            self.modes = []

        def build(self, *, host_mode):
            self.modes.append(host_mode)
            return contexts.GameContext(game_state_context=host_mode)

    provider = Provider()
    assert isinstance(provider, contexts.GameContextProvider)
    assert contexts.build_game_context(provider, host_mode="other") == contexts.GameContext(
        game_state_context="main"
    )
    assert provider.modes == ["main"]


def test_golden_regenerates_against_checked_out_legacy_on_linux(tmp_path):
    sn = ROOT / "games/soviet_now"
    if sys.platform != "linux" or not (sn / "eloop_lib.sh").is_file():
        pytest.skip("requires the pinned soviet_now checkout and Linux legacy shell tools")
    output = tmp_path / "comment_context_golden.json"
    subprocess.run([
        sys.executable, str(ROOT / "scripts/golden/comment_context_golden.py"),
        "--soviet-now", str(sn), "--out", str(output),
    ], check=True, capture_output=True, text=True)
    fresh = json.loads(output.read_text(encoding="utf-8"))
    pinned = json.loads((ROOT / "tests/fixtures/comment_context_golden.json").read_text(encoding="utf-8"))
    fresh["provenance"].pop("soviet_now_commit", None)
    fresh["provenance"].pop("platform", None)
    pinned["provenance"].pop("soviet_now_commit", None)
    pinned["provenance"].pop("platform", None)
    assert fresh == pinned


def test_other_active_game_does_not_inherit_soren_live_board(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'hanjuku-hero'},
        'candidate': {'game': 'soren91'}}))
    result = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main')
    assert '半熟英雄' in result.game_state_context
    assert 'snapshot_score=' not in result.game_state_context
    assert 'next=type' not in result.game_state_context
    assert '現在の戦闘・勝敗・操作について、メモにない細部は推測で補わず' in result.game_state_context
    assert '確認できる事実の範囲で自然に答えてください' in result.game_state_context


def test_non_soviet_profile_screen_gets_compact_soviet_reference_without_live_board(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'twenty48'}}))
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context

    assert '現在のメイン画面: twenty48' in text
    assert '参考統計（現在の画面ではないソ連ゲーム。コメントがソ連ゲームの話題のときだけ使う）:' in text
    assert '終了スコア: 件数=15, 全体平均=80, 全体最高=150, 直近終了スコア=150' in text
    assert 'ロシア建国 total=2, 直近=9/10, Game#12, score=400, turns=90' in text
    assert 'ソ連建国 total=1, 直近=9/11, Game#13, score=500, turns=100' in text
    assert '建国履歴（各直近1件まで）' in text
    assert '現在画面の説明には使わない' in text
    for forbidden in ('ライブ状態補助', 'ライブ盤面補助', 'snapshot_score', 'next=type', 'nextNext'):
        assert forbidden not in text


def test_soviet_screen_does_not_duplicate_compact_reference(tmp_path):
    root = _input_root(tmp_path)
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context

    assert 'ライブ状態補助' in text
    assert '全体スコア統計' in text
    assert '参考統計（現在の画面ではないソ連ゲーム' not in text


def test_reference_failure_does_not_break_a_non_soviet_profile_context(tmp_path, monkeypatch):
    from docich.comment import soviet_reference
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'twenty48'}}))

    def broken(*args, **kwargs):
        raise RuntimeError('broken history')

    monkeypatch.setattr(soviet_reference, 'build_reference', broken)
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert '現在のメイン画面: twenty48' in text
    assert '参考統計（現在の画面ではないソ連ゲーム' not in text


def test_flyhome_screen_gets_its_own_state_note_without_soren_board(tmp_path):
    import time as _time
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'external-video-view'}}))
    (root / 'external_video_corner.json').write_text(json.dumps({
        'status': 'active', 'started_at': _time.time() - 125 * 60}))
    result = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main')
    text = result.game_state_context
    assert 'Fly Me To The Home!' in text and '約125分経過' in text
    assert '50面' in text and '推測で補わない' in text
    assert 'snapshot_score=' not in text


def test_external_video_ops_line_uses_the_fail_closed_profile_blurb(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'external-video-view'}}))
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').comment_ops_context

    assert '特別コーナー。配信者のPCで遊んでいるゲームの映像をOBSから受けて映している' in text.splitlines()[0]
    assert '画面から分からない仕掛けや数値は創作しない' in text.splitlines()[0]


def test_flyhome_note_omits_elapsed_when_corner_is_not_active(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'external-video-view'}}))
    (root / 'external_video_corner.json').write_text(json.dumps({'status': 'restoring', 'started_at': 1.0}))
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert '経過' not in text and 'Fly Me To The Home!' in text


def test_special_corner_note_follows_webui_settings(tmp_path):
    from docich.special_corner import save_settings
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'external-video-view'}}))
    save_settings(root, {'title': 'ゲームA', 'title_suffix': '初見クリアに挑戦', 'category_id': '1',
                         'category_name': 'Game A', 'comment_prompt': 'ゲームAの映像です。\n目標はクリア。',
                         'closing_prompt': ''})
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert 'ゲームA(特別コーナー)' in text
    assert 'コーナーの説明: ゲームAの映像です。 目標はクリア。' in text
    assert 'Fly Me' not in text and '50面' not in text


def test_ops_context_prefers_the_profile_blurb_for_a_retro_game(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'twenty48'}}))
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').comment_ops_context
    first = text.splitlines()[0]
    assert '2048はタイルを合体させて2048を目指す' in first
    # The older static table used a different wording.  Once the game-owned
    # profile carries the configured intro, that newer source must win.
    assert '4x4の盤でタイルを合体させて2048を目指す' not in first


def test_ops_context_rejects_a_multiline_profile_blurb(tmp_path, monkeypatch):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'twenty48'}}))
    monkeypatch.setattr(game_profile, 'build', lambda *args, **kwargs: {
        'schema': 1, 'game': 'twenty48', 'blurb': '一行目\n二行目'})
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').comment_ops_context
    assert '一行目' not in text.splitlines()[0]
    assert '4x4の盤でタイルを合体させて2048を目指す' in text.splitlines()[0]


def _hanjuku_ops(tmp_path, *, config=None, max_chars="1200", host_mode="main", game="hanjuku-hero"):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': game}}))
    env = _provider_env(root)
    env['COMMENT_OPS_CONTEXT_MAX_CHARS'] = max_chars
    if config is not None:
        (root / 'hanjuku-hero.toml').write_text(config, encoding='utf-8')
        env['DOCICH_HANJUKU_CONFIG_FILE'] = str(root / 'hanjuku-hero.toml')
    else:
        env['DOCICH_HANJUKU_CONFIG_FILE'] = str(root / 'missing.toml')
    return SorenGameContextProvider(root, env).build(host_mode=host_mode).comment_ops_context


ENABLED_TOML = '[hanjuku.chart_adjust]\nenabled = true\nagents = "a:b"\n'


def test_hanjuku_screen_explains_how_the_bot_works(tmp_path):
    text = _hanjuku_ops(tmp_path, config=ENABLED_TOML)
    for needle in ('半熟英雄BOTの仕組み', 'ヒューリスティック', '動作ログを見て定期的に改善', '保守的',
                   'ハイブリッド', 'アルゴリズムへ置き換えられる', 'レイテンシ',
                   'ソ連ゲームの戦略改善・メリケンAIの行は半熟BOTの話ではない'):
        assert needle in text, needle
    lines = text.split('\n')
    assert '画面が違ってもソレンゲームの話として答える' in lines[1]
    assert '半熟英雄BOTの仕組み' in lines[2]


@pytest.mark.parametrize('config, expected, forbidden', [
    (ENABLED_TOML, 'LLMの動的判断は有効', '止めていて'),
    ('[hanjuku.chart_adjust]\nenabled = false\nagents = "a:b"\n', '一時的に止めていて', '動的判断は有効'),
    ('[hanjuku.chart_adjust]\nenabled = true\nagents = ""\n', '一時的に止めていて', '動的判断は有効'),
    ('[hanjuku.chart_adjust]\nenabled = true\nagents = "a:b"\ndirect_enabled = true\ndirect_agents = ""\n',
     '一時的に止めていて', '動的判断は有効'),
])
def test_hanjuku_llm_state_follows_measured_config(tmp_path, config, expected, forbidden):
    text = _hanjuku_ops(tmp_path, config=config)
    assert expected in text
    assert forbidden not in text


@pytest.mark.parametrize('config', [None, 'enabled = [broken', '[hanjuku.chart_adjust]\nenabled = "yes"\n'])
def test_hanjuku_llm_state_is_omitted_when_config_is_unreadable(tmp_path, config):
    text = _hanjuku_ops(tmp_path, config=config)
    assert 'ハイブリッド' in text
    assert 'いまの状態' not in text


def test_hanjuku_explanation_survives_the_ops_character_limit(tmp_path):
    text = _hanjuku_ops(tmp_path, config=ENABLED_TOML, max_chars='200')
    assert 'レイテンシ' in text and 'LLMの動的判断は有効' in text


@pytest.mark.parametrize('game, host_mode', [('robots', 'main'), ('sorengame', 'main'), ('hanjuku-hero', 'soren91')])
def test_hanjuku_explanation_is_only_for_the_hanjuku_screen(tmp_path, game, host_mode):
    text = _hanjuku_ops(tmp_path, config=ENABLED_TOML, game=game, host_mode=host_mode)
    assert '半熟英雄BOTの仕組み' not in text


def test_provider_uses_the_game_profile_as_its_single_source(tmp_path):
    from docich.comment import game_profile
    text = _hanjuku_ops(tmp_path, config=ENABLED_TOML)
    lines = text.split('\n')
    assert lines[2:2 + len(game_profile.HANJUKU_HOW_IT_WORKS)] == list(game_profile.HANJUKU_HOW_IT_WORKS)
    assert lines[2 + len(game_profile.HANJUKU_HOW_IT_WORKS)] == game_profile.HANJUKU_LLM_ON


def test_provider_reads_its_allowlisted_env_not_os_environ(tmp_path, monkeypatch):
    other = tmp_path / 'process-env.toml'
    other.write_text('[hanjuku.chart_adjust]\nenabled = false\nagents = "a:b"\n', encoding='utf-8')
    monkeypatch.setenv('DOCICH_HANJUKU_CONFIG_FILE', str(other))
    text = _hanjuku_ops(tmp_path, config=ENABLED_TOML)  # the provider env says: enabled
    assert 'LLMの動的判断は有効' in text and '止めていて' not in text


def test_doushi_corner_context_names_the_leader_and_popular_card(tmp_path):
    # owner 2026-11-23: コーナー中の返答を画面（同志カード大賞のボード）に合わせる。
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'doushi-view'}}))
    runtime_id = 'g4-a1b2c3d4'
    runtime_dir = root / 'runtimes' / runtime_id
    runtime_dir.mkdir(parents=True)
    (root / 'doushi_corner.json').write_text(json.dumps({
        'doushi_runtime_identity': {'game': 'doushi-view', 'runtime_id': runtime_id,
                                    'generation': 4, 'lease_id': 'l1'}}))
    (runtime_dir / 'doushi_ranking.json').write_text(json.dumps({'payload': {
        'by_count': [{'rank': 1, 'username': 'アリス', 'redemption_count': 42}],
        'by_points': [{'rank': 1, 'username': 'ボブ', 'total_points': 1200}],
        'popular_cards': [{'rank': 1, 'card_name': '赤いカード', 'actual_count': 30,
                           'drawer_count': 5}]}}), encoding='utf-8')
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert '同志カード大賞' in text
    assert 'アリス' in text and '42枚' in text
    assert 'ボブ' in text and '1200ポイント' in text
    assert '赤いカード' in text and '30枚' in text
    assert len(text) <= 600


def test_doushi_corner_falls_back_without_a_payload(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'doushi-view'}}))
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert isinstance(text, str) and text


def test_yosou_corner_context_names_the_leader_and_round_count(tmp_path):
    # owner 2026-11-23: コーナー中の返答が画面（予想王のボード）と噛み合うようにする。
    from docich import prediction_leaderboard as lb
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'yosou-view'}}))
    ledger = lb.new_ledger()
    lb.record(ledger, {'id': 'p1', 'title': 't', 'status': 'RESOLVED',
                       'winning_outcome_id': 'o1', 'ended_at': '2026-11-01T00:00:00Z',
                       'outcomes': [{'id': 'o1', 'title': 'a', 'users': 1, 'channel_points': 100,
                                     'top_predictors': [{'user_id': 'u1', 'user_login': 'alice',
                                                         'user_name': 'Alice429',
                                                         'channel_points_used': 10,
                                                         'channel_points_won': 200}]},
                                    {'id': 'o2', 'title': 'b', 'users': 0, 'channel_points': 0,
                                     'top_predictors': None}]},
              corner='hanjuku')
    lb.save(root / lb.FILE, ledger)
    from docich.comment import prompt
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    final_context = prompt.with_defaults({'game_state_context': text})['game_state_context']
    assert '予想王' in text
    assert '確定した予想は1件' in text
    assert 'Alice429' in text
    assert 'Alice429' in final_context
    assert '確定した予想は1件' in final_context
    assert '\n' in text
    assert len(final_context) <= 600


def test_yosou_corner_falls_back_without_a_ledger(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'yosou-view'}}))
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert isinstance(text, str) and text
    assert '確定した予想は' not in text


def test_yosou_corner_reports_zero_for_an_existing_empty_ledger(tmp_path):
    from docich import prediction_leaderboard as lb
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'yosou-view'}}))
    lb.save(root / lb.FILE, lb.new_ledger())
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert '確定した予想は0件' in text
    assert '的中率トップは' not in text


def test_yosou_corner_falls_back_for_a_corrupt_ledger(tmp_path):
    from docich import prediction_leaderboard as lb
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'yosou-view'}}))
    (root / lb.FILE).write_text('{', encoding='utf-8')
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert '確定した予想は' not in text


def test_mystery_corner_context_names_the_case_and_phase(tmp_path):
    # owner 2026-11-23: ミステリー中のコメント返しが画面と無関係だった。
    # ケース（被害者・場所・容疑者）と段階を返答コンテキストに含める。
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'mystery-view'}}))
    (root / 'mystery_view.json').write_text(json.dumps({
        'phase': 'interrogate',
        'case': {'victim': '評論家・ペン太', 'place': '山中のペンション',
                 'suspects': [{'name': 'ゴン太', 'role': '運転手'},
                              {'name': 'ワトすけ', 'role': '弁護士'}]}}), encoding='utf-8')
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert 'AI探偵ミステリー' in text
    assert '評論家・ペン太' in text and '山中のペンション' in text
    assert 'ゴン太（運転手）' in text
    assert '容疑者尋問' in text
    assert len(text) <= 600


def test_mystery_corner_falls_back_when_the_payload_is_missing(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'mystery-view'}}))
    text = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert isinstance(text, str) and text
    assert 'AI探偵ミステリー' in text
    assert '容疑者:' not in text
    assert 'いまの段階:' not in text


def test_provider_non_soviet_game_state_comes_from_the_profile_module(tmp_path):
    from docich.comment import game_profile
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'hanjuku-hero'}}))
    state = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    profile_state = game_profile.build('hanjuku-hero')['game_state']
    assert state.startswith(profile_state + '\n\n参考統計（現在の画面ではないソ連ゲーム')


def test_provider_hanjuku_state_uses_the_same_fresh_runtime_measurement(tmp_path):
    root = _input_root(tmp_path)
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g2-abcdef12',
                'generation': 2, 'lease_id': 'lease-1'}
    switch = {'phase': 'ready', 'game': 'sorengame', 'active': identity}
    (root / 'canonical.json').write_text(json.dumps(switch), encoding='utf-8')
    (root / 'game_switch.json').write_text(json.dumps(switch), encoding='utf-8')
    runtime = root / 'runtimes' / identity['runtime_id']
    runtime.mkdir(parents=True)
    now = time.time()
    (runtime / 'hanjuku_run.json').write_text(json.dumps({
        **identity, 'observed_at': now, 'playing': True}), encoding='utf-8')
    (runtime / 'hanjuku_bot.json').write_text(json.dumps({
        'decision_trace': identity,
        'screen_kind': 'monster_menu',
        'policy': {'chapter': 3,
                   'monster_panel': {'ally': 'バルーンフィンチ', 'ally_hp': 1800,
                                     'enemy': 'ヒュドラ', 'enemy_hp': 1000},
                   'monster_menu_choice': 'skill1',
                   'monster_menu_key': ['ふくらむ', 'シャウト', 'たまごにもどれ']},
    }), encoding='utf-8')
    state = SorenGameContextProvider(root, _provider_env(root)).build(host_mode='main').game_state_context
    assert '第3話' in state and 'バルーンフィンチ' in state
    assert '選択中の技: ふくらむ' in state



def test_jiji_context_names_breaking_news_and_deep_dive_corner(tmp_path):
    from docich.comment.contexts import past_topics_block

    path = tmp_path / "past_topics.txt"
    path.write_text(
        "[12:00] Game#1 [jiji]: payload\n"
        "[12:30] Game#1 [jiji-news]: payload\n",
        encoding="utf-8",
    )

    block = past_topics_block(path)

    assert "[jiji] 時事ニュース速報をお伝えしました" in block
    assert "[jiji-news] 時事ニュースのまとめと深掘り解説をしました" in block


def test_provider_threads_comment_text_to_the_hanjuku_game_profile(tmp_path):
    root = _input_root(tmp_path)
    (root / 'canonical.json').write_text(json.dumps({
        'phase': 'ready', 'game': 'sorengame', 'active': {'game': 'hanjuku-hero'}}))
    provider = SorenGameContextProvider(root, _provider_env(root))
    result = provider.build(host_mode='main', comments_text='viewer: ウゴカザルって何？')
    assert 'ウゴカザル' in result.game_state_context
    assert 'HP120' in result.game_state_context


def test_build_game_context_threads_comment_text_when_supplied(tmp_path):
    class Provider:
        def build(self, *, host_mode, comments_text=''):
            return contexts.GameContext(game_state_context=f'{host_mode}:{comments_text}')

    result = contexts.build_game_context(
        Provider(), host_mode='other', comments_text='viewer: ウゴカザルって何？')
    assert result.game_state_context == 'main:viewer: ウゴカザルって何？'
