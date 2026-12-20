"""卵を残して敗北の検知（egg-loss detection）の回帰テスト。

実戦闘の記録形に合わせるため、mem に battle cur を組んで
``flows.battle.battle_end`` を実際に呼び、出た ``battle_result`` を
``month_audit.observe`` に渡す。レコードへ 'general' は足さない
（実形は ally のみ）。
"""
from __future__ import annotations

import json
import time

import pytest

from docich import hanjuku_house as house
from docich.hanjuku import month_audit as audit
from docich.hanjuku.flows import battle as B
from docich.hanjuku.flows import battle_menus as BM
from docich.hanjuku.os_layer.screen import Battle, EggRow
from docich.hanjuku.state import egg_memory
from docich.hanjuku_font import TextLine
from docich.hanjuku_screen import Screen, parse
from test_hanjuku_house import status

IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g1-eggcase',
            'generation': 1, 'lease_id': 'synthetic-lease'}
CHAPTER = 9
MONTH = '1-1'


@pytest.fixture
def runtime_dir(tmp_path):
    directory = tmp_path / 'runtimes' / 'g1-eggcase'
    directory.mkdir(parents=True)
    return directory


def memory(**battle_changes):
    battle = {
        'ally': 'キッシュ', 'enemy': 'ハデス', 'castle': 'S', 'side': 'attack',
        'step': 'A:1:M1', 'ally_hp': 0, 'enemy_hp': 40, 'away': 1,
        'planned_cards': [], 'cards_used': [], 'card_evidence_version': 1,
    }
    battle.update(battle_changes)
    return {
        'chapter': CHAPTER, 'month': MONTH, 'tick': 500,
        '_records': [], 'captured': [], 'lost': [],
        'world': {'garrison': {}, 'sorties': {}, 'launched_orders': {},
                  'gold': 10},
        'egg_uses': {'キッシュ': 0},
        'battle': battle,
        'stats': {'wins': 0, 'losses': 0, 'unclassified': 0, 'cards_used': 0,
                  'generals_lost': None, 'cards_confirmed': 0,
                  'card_evidence_version': 1},
    }


def observation(mem, *, tick=500):
    mem['tick'] = tick
    mem['chapter'] = CHAPTER
    mem['month'] = MONTH
    return {'policy': mem, 'step': tick, 'decision_trace': dict(IDENTITY),
            'screen_kind': 'map', 'phase': 'field',
            'bot_version': 'synthetic-v1'}


def read_panel(mem):
    """通常戦の戦闘パネルを1回読む（白行は読まない）。"""
    battle = mem['battle']
    screen = Screen(lines=[], hand=None, text='', battle=Battle(
        enemy=battle['enemy'], enemy_hp=battle['enemy_hp'],
        ally=battle['ally'], ally_hp=30))
    B.battle_step(screen, mem)
    mem['battle']['ally_hp'] = 0


def run_battle(runtime, mem, *, now=1000, panel=False):
    if panel:
        # 実経路の再現: 戦闘パネルを読むと台帳由来の own_egg_positive_observed
        # が立つ。ここでは白行は一度も読まない（egg_white_seen は False）。
        read_panel(mem)
    # パネル読込は away を 0 に戻すので、戦闘終了の2連続観測まで進める。
    B.battle_end(mem, 'map')
    B.battle_end(mem, 'map')
    after = observation(mem, tick=500)
    before = audit.capture(observation(memory(), tick=499))
    records = [row for row in mem['_records'] if row['decision'] == 'battle_result']
    audit.observe(runtime, before, after, records, now=now)
    return audit.load_incidents(runtime)


def egg_fingerprint(kind='battle_loss_with_resources'):
    return audit._fingerprint(CHAPTER, kind, [kind, f'{kind}_with_egg'])


def card_fingerprint(kind='battle_loss_with_resources'):
    return audit._fingerprint(CHAPTER, kind, [kind])


def test_t1_normal_menu_white_row_then_conserve_is_a_high_egg_loss(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=False)
    mem['egg_uses'] = {'キッシュ': 2}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['confidence'] == 'high'
    assert incident['battle_event']['resources'] == ['egg']
    assert incident['fingerprint'] == egg_fingerprint()
    assert incident['battle_event']['egg_selected'] == 0
    assert incident['battle_event']['egg_uses_ledger'] == 2


def test_t2_selected_egg_then_melee_loss_is_not_reported(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=False)
    BM._note_egg_selected(mem)
    assert mem['battle']['egg_selected'] == 1
    assert mem['battle']['egg_white_seen'] is False
    mem['battle']['egg_summon_seen'] = True
    mem['battle']['egg_battle'] = False       # panel re-read reset the latch
    mem['egg_uses'] = {'キッシュ': 1}
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t3_summon_menu_white_row_then_loss_is_a_high_egg_loss(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=True,
                 egg_summon_seen=True)
    mem['egg_uses'] = {'キッシュ': 2}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    assert incidents[0]['confidence'] == 'high'
    assert incidents[0]['battle_event']['resources'] == ['egg']
    assert incidents[0]['fingerprint'] == egg_fingerprint()
    # The issue body prints egg_summon_seen; the event must carry the measured
    # flag rather than a missing key that renders as False.
    assert incidents[0]['battle_event']['egg_summon_seen'] is True
    assert 'この戦闘の召喚 True' in audit.render(incidents[0])


def test_t3b_white_row_with_current_zero_ledger_is_not_a_leftover(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=False)
    assert mem['egg_uses'] == {'キッシュ': 0}
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t4_grey_egg_row_in_summon_battle_is_not_reported(runtime_dir):
    # 灰色行は白行ではないので egg_white_seen は立たない。台帳が正でも
    # 召喚戦に入っているので残存の証拠にしない。
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=True,
                 egg_summon_seen=True)
    mem['egg_uses'] = {'キッシュ': 3}
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t5_ledger_only_positive_is_a_high_egg_loss(runtime_dir):
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False)
    mem['egg_uses'] = {'キッシュ': 3}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    event = incidents[0]['battle_event']
    assert event['resources'] == ['egg']
    assert event['egg_ledger_only'] is True
    assert event['egg_uses_ledger'] == 3
    assert incidents[0]['confidence'] == 'high'


def test_t6_ledger_positive_after_a_selection_is_not_a_leftover(runtime_dir):
    mem = memory(egg_white_seen=False, egg_selected=1, egg_battle=False)
    mem['egg_uses'] = {'キッシュ': 3}
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t7_egg_plus_unconfirmed_card_stays_high_with_a_reason(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=False,
                 cards_selected=['ブラッキー'], cards_used=[],
                 cards_unclassified=['ブラッキー'])
    mem['egg_uses'] = {'キッシュ': 2}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['confidence'] == 'high'
    assert incident['confidence_reasons'] == [
        'cards_unconfirmed_signature_card_only']
    assert incident['battle_event']['resources'] == ['egg', 'card']
    assert incident['fingerprint'] == egg_fingerprint()


def test_t8_unconfirmed_card_only_stays_medium(runtime_dir):
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False,
                 cards_selected=['ブラッキー'], cards_used=[],
                 cards_unclassified=['ブラッキー'])
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    assert incidents[0]['confidence'] == 'medium'
    assert incidents[0]['confidence_reasons'] == ['cards_unconfirmed_signature']
    assert incidents[0]['battle_event']['resources'] == ['card']


def test_t9_unclassified_ally_zero_enemy_unread_is_a_loss(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=False,
                 ally_hp=0, enemy_hp=None)
    mem['egg_uses'] = {'キッシュ': 2}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    event = incidents[0]['battle_event']
    assert event['outcome'] == 'loss'
    assert event['outcome_source'] == 'ally_zero_enemy_unread'

    count = len(incidents)
    unresolved_ally = memory(egg_white_seen=True, egg_selected=0, egg_battle=False,
                             ally_hp=None, enemy_hp=40)
    assert len(run_battle(runtime_dir, unresolved_ally)) == count

    both_zero = memory(egg_white_seen=True, egg_selected=0, egg_battle=False,
                       ally_hp=0, enemy_hp=0)
    assert len(run_battle(runtime_dir, both_zero)) == count


def test_t10_egg_fingerprints_match_and_card_fingerprint_stays_legacy(runtime_dir):
    def build(metric, now):
        event = audit._battle_resource_event({
            'decision': 'battle_result', 'outcome': 'loss',
            'observed_metric': metric, 'ally': 'キッシュ',
            'chart_step': 'A:1:M1'})
        assert event is not None
        after = {'policy': {'chapter': CHAPTER, 'month': MONTH, 'tick': 1}}
        return audit._build_battle_resource_incident(
            runtime_dir, {}, after, event, now)

    first = build({'egg_uses': 2, 'ally_hp': 0, 'enemy_hp': 40}, 1000)
    second = build({'egg_uses': 1, 'ally_hp': 0, 'enemy_hp': 40}, 1100)
    card = build({'cards_selected': ['クースカン'], 'cards_used': [],
                  'ally_hp': 0, 'enemy_hp': 40}, 1200)
    assert first['fingerprint'] == second['fingerprint'] == egg_fingerprint()
    assert card['fingerprint'] == card_fingerprint()


class FakeGh:
    def __init__(self, issues=None, comments=None):
        self.issues = issues if issues is not None else []
        self.comments = comments if comments is not None else []
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ['auth', 'status']:
            return 0, '', ''
        if args[:2] == ['issue', 'list']:
            return 0, json.dumps(self.issues), ''
        if args[:2] == ['issue', 'view']:
            return 0, json.dumps({'comments': self.comments}), ''
        if args[:2] == ['issue', 'comment']:
            return 0, 'https://example.invalid/comment', ''
        if args[:2] == ['issue', 'create']:
            return 0, 'https://example.invalid/issue'
        return 1, '', 'unexpected'


def test_t11_human_comment_does_not_start_cooldown_but_bot_comment_does(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=False)
    mem['egg_uses'] = {'キッシュ': 2}
    incidents = run_battle(runtime_dir, mem)
    record = incidents[0]
    issue = {'number': 7,
             'body': f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->"}
    now = time.time()

    human = [{'body': '人が確認しました',
              'createdAt': time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                         time.gmtime(now - 60))}]
    result = audit.file_issue(runtime_dir, gh=FakeGh(issues=[issue],
                                                     comments=human),
                              scanner=lambda path: True, now=now)
    assert result['status'] == 'commented'

    bot = [{'body': '<!-- hanjuku-month-audit occurrence=older-episode -->',
            'createdAt': time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                       time.gmtime(now - 60))}]
    result = audit.file_issue(runtime_dir, gh=FakeGh(issues=[issue],
                                                     comments=bot),
                              scanner=lambda path: True, now=now)
    assert result['status'] == 'cooldown'


def test_t12_tracker_failure_is_named_and_state_is_still_written(
        runtime_dir, monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError('synthetic tracker failure')

    monkeypatch.setattr(audit, '_track_boss', boom)
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=False)
    mem['egg_uses'] = {'キッシュ': 2}
    incidents = run_battle(runtime_dir, mem)
    assert [row['kind'] for row in incidents] == ['battle_loss_with_resources']
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text(encoding='utf-8'))
    assert saved['write_tick'] >= 1
    err = capsys.readouterr().err
    assert 'hanjuku-month-audit: tracker_failed _track_boss RuntimeError' in err


def test_t13_melee_only_summon_loss_is_not_an_egg_loss(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=0, egg_battle=True,
                 egg_summon_seen=True, egg_melee_only=True)
    mem['egg_uses'] = {'キッシュ': 3}
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def _egg_battle_screen(**changes):
    fields = {'kind': 'egg_battle_menu', 'text': 'たまごをつかう こうげき',
              'hand': None, 'lines': []}
    fields.update(changes)
    return Screen(**fields)


def test_t14_egg_battle_step_marks_white_row_and_counts_only_a_confirmed_selection():
    screen = _egg_battle_screen()
    mem = memory()
    mem['egg_uses'] = {'キッシュ': 2}
    # Walking to the egg row is visible evidence, not a selection.
    assert BM.egg_battle_step(screen, mem) == [BM.pad('down')]
    assert mem['battle']['egg_summon_seen'] is True
    assert mem['battle']['egg_white_seen'] is True
    assert 'egg_selected' not in mem['battle']
    assert BM.egg_battle_step(screen, mem) == [BM.pad('down')]
    assert 'egg_selected' not in mem['battle']
    # Only the frame that returns A on the egg row counts one selection and
    # clears the white-row latch.
    assert BM.egg_battle_step(screen, mem) == [BM.pad('a')]
    assert mem['battle']['egg_selected'] == 1
    assert mem['battle']['egg_white_seen'] is False


def test_t15_disabled_or_empty_egg_row_is_not_white_and_other_owners_stay_separate():
    disabled = _egg_battle_screen(disabled_item_box=True)
    mem = memory()
    mem['egg_uses'] = {'キッシュ': 2}
    BM.egg_battle_step(disabled, mem)
    assert mem['battle'].get('egg_white_seen') is not True

    empty = _egg_battle_screen()
    mem = memory()
    mem['egg_uses'] = {'キッシュ': 0}
    BM.egg_battle_step(empty, mem)
    assert mem['battle'].get('egg_white_seen') is not True

    # The enemy general's command box still mirrors its visible summon rows
    # before returning, so the overlay does not lose the live monster state.
    from test_hanjuku_enemy_general_command import memory as enemy_memory, native
    enemy = native(17492)
    mem = enemy_memory()
    assert BM.egg_battle_step(enemy, mem) == []
    assert mem['battle']['summon_active'] is True
    assert mem['battle']['ally_monster'] == 'ヒュドラ'
    assert mem['battle']['ally_monster_hp'] == 396
    assert mem['battle'].get('egg_summon_seen') is not True
    assert mem['battle'].get('egg_white_seen') is not True
    assert mem['battle'].get('egg_melee_only') is not True

    # A measured zombie is answered by melee; the egg remains untouched.
    from test_hanjuku_zombie_melee import encounter, with_zombie
    screen, mem = encounter()
    with_zombie(screen)
    BM.egg_battle_step(screen, mem)
    assert mem['battle']['egg_melee_only'] is True


def test_t16_panel_read_ledger_only_egg_plus_unconfirmed_card_stays_high(
        runtime_dir):
    # F2 の実経路: 通常戦で戦闘パネルを読むと、台帳の正数から
    # own_egg_positive_observed が立ち、battle_end では
    # egg_available_unused=True になる。白行は一度も読んでいなくても、
    # 卵の未使用証拠を未確認札の署名限界で隠さず high で起票する。
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False,
                 cards_selected=['ブラッキー'], cards_used=[],
                 cards_unclassified=['ブラッキー'])
    mem['egg_uses'] = {'キッシュ': 3}
    read_panel(mem)
    # パネル読込相当で台帳由来の実測フラグが立ったことを確認する。
    assert mem['battle']['own_egg_positive_observed'] is True
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['confidence'] == 'high'
    assert incident['confidence_reasons'] == [
        'cards_unconfirmed_signature_card_only']
    event = incident['battle_event']
    assert event['resources'] == ['egg', 'card']
    # 台帳のみの正数ではない（own_egg_positive_observed 由来）。白行の
    # 実測が無くても egg_available_unused を卵の独立証拠として扱う。
    assert event['egg_ledger_only'] is False
    assert event['egg_available_unused'] is True
    assert event['egg_white_seen'] is False


def test_t18_panel_read_white_row_plus_unconfirmed_card_stays_high(runtime_dir):
    # F2 の対照: 同じ実経路でも白行を実測していれば、卵は独立した証拠に
    # なり、未確認札が残っていても high のまま。
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False,
                 cards_selected=['ブラッキー'], cards_used=[],
                 cards_unclassified=['ブラッキー'])
    mem['egg_uses'] = {'キッシュ': 3}
    BM.egg_battle_step(_egg_battle_screen(), mem)
    assert mem['battle']['egg_white_seen'] is True
    incidents = run_battle(runtime_dir, mem, panel=True)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['confidence'] == 'high'
    assert incident['confidence_reasons'] == [
        'cards_unconfirmed_signature_card_only']
    event = incident['battle_event']
    assert event['resources'] == ['egg', 'card']
    assert event['egg_white_seen'] is True


def test_t17_summon_battle_ledger_only_positive_without_white_row_is_not_a_loss(
        runtime_dir):
    # 召喚戦で白行を一度も読めていないなら、台帳由来の
    # own_egg_positive_observed だけでは実測の卵残存にしない (F3)。
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=True,
                 egg_summon_seen=True, own_egg_positive_observed=True)
    mem['egg_uses'] = {'キッシュ': 2}
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def _menu_row(y, word, x=176):
    return TextLine(y, tuple((x + i * 8, ch) for i, ch in enumerate(word)))


def _normal_menu_screen(words, **changes):
    rows = [_menu_row(176 + i * 16, word) for i, word in enumerate(words)]
    fields = {'kind': 'battle_menu', 'text': ''.join(words), 'hand': None,
              'lines': rows, 'menu_rows': rows, 'menu_cursor': 176}
    fields.update(changes)
    return Screen(**fields)


@pytest.mark.parametrize('body,broken', [('こわれている', True), ('なし', False)])
def test_t19_status_unusable_egg_overrides_a_stale_positive_ledger(
        runtime_dir, body, broken):
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False)
    mem['egg_uses'] = {'キッシュ': 4}
    info = house._observe_status(parse(status('キッシュ', body)), mem)
    assert info['broken'] is broken
    assert 'キッシュ' not in mem['egg_uses']

    # 旧スナップショットや未移行の並行 writer が使用不可卵の正数を残していても、
    # egg_memory の broken/present=False 観測が台帳へ負けないことを確認する。
    mem['egg_uses']['キッシュ'] = 4
    read_panel(mem)
    assert mem['battle']['own_egg_positive_observed'] is False
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t19_status_rotten_egg_is_the_usable_zombie_type(runtime_dir):
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False)
    info = house._observe_status(parse(status('キッシュ', 'くさってる4')), mem)
    assert info['broken'] is False
    assert mem['egg_types']['キッシュ'] == 'くさってる'
    assert mem['egg_uses']['キッシュ'] == 4
    assert egg_memory.holds_egg(mem, 'キッシュ') is True


@pytest.mark.parametrize('words,side', [
    (['たいきゃく'], 'attack'),
    (['きりふだ', 'たいきゃく'], 'attack'),
    (['きりふだ'], 'defense'),
])
def test_t20_normal_menu_unavailable_measured_then_loss_is_not_reported(runtime_dir, words, side):
    # Issue #5910 (ch7 ゼウス) の再現形: 台帳は正でも、通常戦闘メニューの
    # 救済コマンドが読めた時点で「たまごをつかう」の白行が無かった。
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False, side=side)
    mem['egg_uses'] = {'キッシュ': 4}
    BM.battle_menu_step(_normal_menu_screen(words), mem)
    assert mem['battle']['egg_menu_unavailable_seen'] is True
    assert mem['battle']['own_egg_positive_observed'] is True
    assert mem['battle']['egg_white_seen'] is False
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t21_scrolled_bottom_page_does_not_measure_egg_unavailable():
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False)
    mem['chapter'] = 12
    screen = _normal_menu_screen(
        ['きりふだ', 'たいきゃく'],
        egg_rows=[EggRow('キッシュ', 30, 'ally', 176)],
        menu_cursor=208)
    assert BM.battle_menu_step(screen, mem) == [BM.pad('up')]
    assert mem['battle'].get('egg_menu_unavailable_seen') is not True


def test_t20b_stale_battle_actor_does_not_measure_egg_unavailable():
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False)
    mem['egg_uses'] = {'キッシュ': 4}
    screen = _normal_menu_screen(
        ['きりふだ', 'たいきゃく'],
        egg_rows=[EggRow('ゼウス', 30, 'ally', 176)])
    BM.battle_menu_step(screen, mem)
    assert mem['battle'].get('egg_menu_unavailable_seen') is not True


def test_t21b_card_flow_scrolled_bottom_page_does_not_measure_egg_unavailable():
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False)
    mem['chapter'] = 12
    mem['battle']['card_flow'] = {'card': 'イッテツーン', 'stage': 'list', 'list_ticks': 0}
    screen = _normal_menu_screen(
        ['きりふだ', 'たいきゃく'],
        egg_rows=[EggRow('キッシュ', 30, 'ally', 176)],
        menu_cursor=208)
    BM.battle_menu_step(screen, mem)
    assert mem['battle'].get('egg_menu_unavailable_seen') is not True


def test_t22_white_row_clears_the_unavailable_latch():
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False,
                 egg_menu_unavailable_seen=True)
    screen = _normal_menu_screen(['こうげき', 'たまごをつかう'])
    BM.battle_menu_step(screen, mem)
    assert mem['battle']['egg_white_seen'] is True
    assert mem['battle']['egg_menu_unavailable_seen'] is False


def test_t22b_later_unavailable_row_clears_the_white_latch(runtime_dir):
    # #6271 の再現形: 卵選択後に召喚戦中の白行を再測しても、終盤の通常メニューが
    # 卵行の使用不可を証明したら、古い白行で敗北を起票しない。
    mem = memory(egg_white_seen=True, egg_selected=1, egg_battle=True,
                 egg_summon_seen=True)
    mem['egg_uses'] = {'キッシュ': 3}
    BM.battle_menu_step(_normal_menu_screen(['きりふだ', 'たいきゃく']), mem)
    assert mem['battle']['egg_menu_unavailable_seen'] is True
    assert mem['battle']['egg_white_seen'] is False
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t23_hidden_grey_command_rows_measure_unavailable():
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False)
    screen = _normal_menu_screen([], hidden_battle_commands=True)
    BM.battle_menu_step(screen, mem)
    assert mem['battle']['egg_menu_unavailable_seen'] is True


def test_t24_summon_menu_unavailable_after_a_selection_is_not_reported(runtime_dir):
    # #6428 の再現形: 卵を一度選んで召喚戦へ入り、後の召喚戦メニューでは
    # 「たまごをつかう」が使えない表示へ変わった。古い白行を残存卵の証拠に
    # すると、使えない卵を残して敗北したという偽の high incident になる。
    mem = memory(egg_white_seen=True, egg_selected=1, egg_battle=True,
                 egg_summon_seen=True)
    mem['egg_uses'] = {'キッシュ': 3}
    mem['egg_action'] = 'use_egg'
    BM.egg_battle_step(_egg_battle_screen(text='こうげき'), mem)
    assert mem['battle']['egg_menu_unavailable_seen'] is True
    assert mem['battle']['egg_white_seen'] is False
    incidents = run_battle(runtime_dir, mem)
    assert incidents == []


def test_t25_menu_unread_evidence_is_carried_into_the_incident(runtime_dir):
    mem = memory(egg_white_seen=False, egg_selected=0, egg_battle=False,
                 egg_menu_unread_seen=True)
    mem['egg_uses'] = {'キッシュ': 3}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    event = incidents[0]['battle_event']
    assert event['egg_menu_unread_seen'] is True
    assert event['egg_menu_unavailable_seen'] is False
    assert 'menu未読 True' in audit.render(incidents[0])


def test_t26_unresolved_command_open_at_terminal_loss_is_medium(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=1, egg_battle=True,
                 egg_summon_seen=True, resource_menu_observed=True,
                 command_open_pending={'owner': 'survival', 'waits': 2,
                                       'ally_hp': 20, 'enemy_hp': 100})
    mem['egg_uses'] = {'キッシュ': 1}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['resource_menu_open_unconfirmed']
    event = incident['battle_event']
    assert event['resources'] == ['egg']
    assert event['command_open_pending'] is True
    assert event['command_open_owner'] == 'survival'
    assert event['resource_menu_observed'] is True
    assert event['resource_menu_after_egg'] is False


def test_t27_post_egg_resource_menu_keeps_the_loss_high(runtime_dir):
    mem = memory(egg_white_seen=True, egg_selected=1, egg_battle=True,
                 egg_summon_seen=True, resource_menu_observed=True,
                 resource_menu_after_egg=True,
                 command_open_pending={'owner': 'survival', 'waits': 1,
                                       'ally_hp': 20, 'enemy_hp': 100})
    mem['egg_uses'] = {'キッシュ': 1}
    incidents = run_battle(runtime_dir, mem)
    assert len(incidents) == 1
    assert incidents[0]['confidence'] == 'high'
    assert incidents[0]['confidence_reasons'] == []


def test_t28_menu_after_allied_egg_end_latches_the_post_egg_receipt():
    mem = memory(egg_white_seen=True, egg_selected=1, egg_battle=True,
                 egg_summon_seen=True, ally_egg_lost=True)
    BM.battle_menu_step(_normal_menu_screen(['きりふだ', 'たいきゃく']), mem)
    assert mem['battle']['resource_menu_observed'] is True
    assert mem['battle']['resource_menu_after_egg'] is True
