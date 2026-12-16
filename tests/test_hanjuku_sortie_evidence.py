"""Sortie uncertainty uses synthetic structured observations, not ROM assets.

Quantity layouts are only as calibrated as the measured g328 panel: single
digits at x=232 and two-digit stock with tens at x=224. Other placements
assert holds rather than pretending an unmeasured inventory format is real.
"""
import importlib.util
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich import hanjuku_policy as policy
from docich.hanjuku_font import TextLine, UNKNOWN
from docich.hanjuku_pixels import Frame, read_png
from docich.hanjuku_screen import Screen
from docich.hanjuku.state.regions import flow as _flow, journal as _journal
from docich.hanjuku.state.regions import world as _world, sorties as _sorties, plan as _plan_region


def menu(kind, words, hand=True):
    lines = [TextLine(47 + 16 * index, tuple((144 + 8 * i, ch) for i, ch in enumerate(word)))
             for index, word in enumerate(words)]
    screen = Screen(lines=lines, text=''.join(words), kind=kind,
                  hand=(122, 41, 139, 53) if hand else None)
    return actor_panel(screen, 'ゼウス') if kind in {'card_select', 'sortie_confirm'} else screen


def measured_card_select(names=('イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース'),
                         *, selected=0, stock='2', remaining='3', stocks=None,
                         more_above=None, more_below=None):
    rows = {31: [(136 + 8*i, ch) for i, ch in enumerate('きりふだセレクト')]
                  + [(208 + 8*i, ch) for i, ch in enumerate(f'あと{remaining}こ')],
            127: [(136 + 8*i, ch) for i, ch in enumerate('バトルようのきりふだです')]}
    for i, name in enumerate(names):
        value = str((stocks[i] if stocks else stock))
        cells = [(160 + 8*j, ch) for j, ch in enumerate(name)]
        if len(value) == 1:
            cells.append((232, value))
        elif len(value) == 2:
            cells.extend([(224, value[0]), (232, value[1])])
        else:
            raise ValueError(f'unsupported stock {value!r}')
        rows[55 + 16*i] = cells
    for x, y in [(16, 23), (160, 23), (136, 47), (144, 47), (136, 55), (144, 55),
                 (160, 63), (160, 79), (32, 87), (184, 95), (32, 103), (208, 119)]:
        rows.setdefault(y, []).append((x, UNKNOWN))
    lines = [TextLine(y, tuple(sorted(cells))) for y, cells in sorted(rows.items())]
    return actor_panel(Screen(lines=lines, text=''.join(line.known for line in lines), kind='card_select',
                  hand=(138, 49 + selected*16, 158, 62 + selected*16),
                  card_more_above=more_above, card_more_below=more_below), 'ゼウス')


def measured_empty_card_select():
    # Live g1373 decision-043 (2026-11-29): the empty picker draws the same
    # 「きりふだはありません……」 message the confirmation panel uses, but in
    # the card-select panel at x=168/y=55,71 and with no hand cursor.
    rows = {31: [(136 + 8*i, ch) for i, ch in enumerate('きりふだセレクト')],
            55: [(168 + 8*i, ch) for i, ch in enumerate('きりふだは')],
            71: [(168 + 8*i, ch) for i, ch in enumerate('ありません……')]}
    lines = [TextLine(y, tuple(sorted(cells))) for y, cells in sorted(rows.items())]
    screen = Screen(lines=lines, text=''.join(line.known for line in lines),
                    kind='card_select', hand=None)
    return actor_panel(screen, 'ゼウス')


def memory():
    # These kit/actor contracts start after boss unlock and rare discovery.
    return {'rare_scan_month': 'chapter-1:unknown', 'chapter': 1, 'active': '1-B1', 'variant': 'chart',
            'captured': list(set(policy.chart.CASTLE_NAMES[1]) - {'アルマムーン', 'けっかい'}),
            'orders': {'1-B1': 'pending'}, 'picked': [], 'sortie_general': {'1-B1': 'ゼウス'}}


@pytest.mark.parametrize('word,hand', [('クースカン', False), ('クースカン1', True),
                                      ('クースカン' + UNKNOWN, True), ('ノリウツール', True)])
def test_unreadable_card_target_never_becomes_missing_or_picked(word, hand):
    mem = memory()
    screen = menu('card_select', [word], hand)
    # A known card preceding an unknown glyph is still not a complete label.
    for _ in range(2):
        assert policy.deploy_step(screen, mem) == []
        assert mem['picked'] == [] and _plan_region(mem)['active'] == '1-B1'
        assert _plan_region(mem)['orders']['1-B1'] == 'pending'
    assert all(r['decision'] == 'situation_held' for r in mem['_records'])
    record = mem['_records'][-1]
    assert record['card'] == 'クースカン'
    assert record['observed_metric']['confirmation'] == 'unclassified'
    assert record['observed_metric']['candidates']
    assert record['deviation_reason'] and record['strategy_variant'] != 'chart'


def test_exact_card_selection_is_only_a_plan_and_clears_stale_context():
    mem = memory()
    _plan_region(mem)['order_context'] = {'1-B1': {'actual_general': 'old'}}
    assert policy.deploy_step(measured_card_select(('クースカン', 'ノリウツール', 'イッテツーン', 'ダイチスイム')), mem) == [policy.pad('a')]
    assert mem['picked'] == ['クースカン']
    assert '1-B1' not in _plan_region(mem).get('order_context', {})
    assert mem['_records'][-1]['resulting_event'] == 'selection_planned_not_yet_confirmed'


def test_unknown_card_name_row_is_read_but_never_selected():
    # g454 10:02: バルムンク (an event card outside CARD_NAMES) made every
    # card_select reading fail and the sortie held forever.
    screen = measured_card_select(('バルムンク', 'フットバース'), stocks=[1, 2])
    inventory = policy._measured_card_select(screen)
    assert [row['card'] for row in inventory['rows']] == ['バルムンク', 'フットバース']
    assert inventory['remaining'] == 3
    mem = {'chapter': 1, 'active': '1-A2', 'variant': 'chart',
           'orders': {'1-A2': 'pending'}, 'picked': []}
    assert policy.deploy_step(screen, mem) == [policy.pad('down')]
    assert 'バルムンク' not in mem.get('picked', [])
    assert mem['card_stock'] == {'バルムンク': 1, 'フットバース': 2}
    # A malformed name (digit inside) still fails the structure.
    assert policy._measured_card_select(measured_card_select(('バル2ンク',), stocks=[1])) is None


def test_card_select_hand_left_edge_jitter_is_accepted():
    # g1133 2026-11-05 decision-001/002 vs decision-081: the same row-1 cursor
    # measured x0=139 in some frames and x0=138 in others. Accepting only 138
    # held every reading and cancelled the sortie after CARD_UNREADABLE_LIMIT.
    screen = measured_card_select(selected=0)
    screen.hand = (139, 49, 156, 62)
    inventory = policy._measured_card_select(screen)
    assert inventory is not None and inventory['selected_y'] == 55
    screen.hand = (139, 49, 158, 62)
    assert policy._measured_card_select(screen) is not None
    # The jitter is one pixel: a wider left edge is still a different object.
    screen.hand = (140, 49, 156, 62)
    assert policy._measured_card_select(screen) is None


def test_torn_card_select_header_is_classified_and_inventory_read():
    # Live g1635 2026-12-11: セレクト was read as セ��ト. The panel was then
    # treated as an unowned status panel and B cancelled every planned card.
    from docich.hanjuku_screen import classify_text

    screen = measured_card_select(('クースカン', 'ノリウツール', 'イッテツーン', 'ダイチスイム'))
    lines = []
    for line in screen.lines:
        if line.y != 31:
            lines.append(line)
            continue
        lines.append(TextLine(line.y, tuple(
            (x, UNKNOWN if x in (176, 184) else ch) for x, ch in line.cells)))
    screen.lines = lines
    screen.text = ''.join(line.text for line in lines)

    assert classify_text(screen) == 'card_select'
    inventory = policy._measured_card_select(screen)
    assert inventory is not None
    assert [row['card'] for row in inventory['rows']] == [
        'クースカン', 'ノリウツール', 'イッテツーン', 'ダイチスイム']


def test_unreadable_card_select_departs_without_the_planned_cards():
    """Owner 2026-11-10: a sortie continues without its cards rather than cancelling."""
    mem = {'chapter': 1, 'active': '1-A2', 'variant': 'chart',
           'orders': {'1-A2': 'pending'}, 'picked': [], '_records': []}
    screen = menu('card_select', ['クースカン1'], True)
    for _ in range(policy.NORMAL_CARD_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
        assert _plan_region(mem)['orders']['1-A2'] == 'pending'
    assert policy.deploy_step(screen, mem) == [policy.pad('b')]
    assert _plan_region(mem)['orders']['1-A2'] == 'pending'          # not failed
    assert mem.get('card_skip_departure', {}).get('1-A2') == 1  # v624: skip count, not a flag (P2 changed this to `is True` by mistake)
    # B did not leave the list: take the highlighted card instead of looping.
    for _ in range(policy.NORMAL_CARD_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert any(r['decision'] == 'card_list_unreadable_depart' for r in mem['_records'])


def test_empty_card_select_is_a_zero_stock_read_and_departs_cardless():
    # docich#5903/#5904/#5907: this panel is not unreadable OCR noise. It is
    # the game's explicit empty-inventory state, so the planner's ledger becomes
    # zero instead of asking for the same opening cards again every month.
    mem = {'chapter': 1, 'active': '1-A2', 'variant': 'chart', 'month': '16-4', 'tick': 10,
           'orders': {'1-A2': 'pending'}, 'picked': [], '_records': [],
           'card_stock': {'フットバース': 3}, 'balmung_held': {'month': '16-4', 'stock': 2},
           'card_census_due': {'reason': 'unreadable_card_loop', 'reasons': ['unreadable_card_loop'],
                               'month': '16-4', 'tick': 1, 'wait_key': None}}
    screen = measured_empty_card_select()
    assert policy._empty_card_select(screen)
    assert not policy._empty_card_select(measured_card_select())
    assert policy.deploy_step(screen, mem) == [policy.pad('b')]
    assert mem['card_stock']['フットバース'] == 0
    assert len(mem['card_stock']) == len(policy.CARD_IDS)
    assert 'card_census_due' not in _flow(mem)
    assert mem['card_drop']['1-A2'] == ['フットバース']
    assert 'balmung_held' not in mem
    assert policy._stock_cards(mem, None) == []
    drift = next(r for r in mem['_records'] if r['decision'] == 'ledger_drift')
    assert drift['card'] == 'フットバース'
    assert drift['observed_metric'] == {'ledger': 3, 'read': 0, 'basis': 'full'}
    record = next(r for r in mem['_records'] if r['decision'] == 'card_select_empty')
    assert record['observed_metric']['evidence'] == 'measured_empty_card_select'
    assert record['observed_metric']['dropped'] == ['フットバース']
    assert record['observed_metric']['census_due_cleared'] is True
    # The confirmation now expects nothing and approves the measured empty kit.
    assert policy.deploy_step(measured_empty_sortie(), mem) == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'sortie_confirm'


def test_empty_card_select_drops_only_the_unpicked_planned_copies():
    mem = {'chapter': 1, 'active': '1-C2', 'variant': 'chart', 'month': '16-4', 'tick': 10,
           'orders': {'1-C2': 'pending'}, 'picked': ['ダイチスイム'], '_records': []}
    assert policy.deploy_step(measured_empty_card_select(), mem) == [policy.pad('b')]
    assert mem['picked'] == ['ダイチスイム']
    assert mem['card_drop']['1-C2'] == ['ダイチスイム', 'ブラッキー']
    record = next(r for r in mem['_records'] if r['decision'] == 'card_select_empty')
    assert record['observed_metric']['planned'] == ['ダイチスイム', 'ダイチスイム', 'ブラッキー']
    assert record['observed_metric']['dropped'] == ['ダイチスイム', 'ブラッキー']
    assert record['observed_metric']['picked'] == ['ダイチスイム']
    assert policy.deploy_step(measured_loaded_sortie('ダイチスイム'), mem) == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'sortie_confirm'
    assert mem['_records'][-1]['cards'] == ['ダイチスイム']


def test_empty_card_select_rejects_shifted_or_cursored_panels():
    screen = measured_empty_card_select()
    replace_cell(screen, 55, 168, None)
    assert not policy._empty_card_select(screen)
    screen = measured_empty_card_select()
    screen.hand = (138, 49, 158, 62)
    assert not policy._empty_card_select(screen)


def test_a_base_boss_sortie_cancels_after_bounded_reads_without_dropping_required_cards():
    mem = memory()                       # active 1-B1, the base boss order
    screen = menu('card_select', ['クースカン1'], True)
    for _ in range(policy.CARD_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    assert policy.deploy_step(screen, mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders']['1-B1'] == 'pending' and _plan_region(mem)['active'] is None
    assert not mem.get('card_drop') and not mem.get('kit_spent')


def test_sortie_card_stock_is_recorded_for_the_adjusted_chart():
    # g438 04:04: the adjusted chart planned ミックミー/エンジェリン that the
    # player never held. The card panel now feeds the request's card_stock.
    mem = {'chapter': 1, 'active': '1-A2', 'variant': 'chart',
           'orders': {'1-A2': 'pending'}, 'picked': []}
    screen = measured_card_select(('イッテツーン', 'ブラッキー', 'フットバース', 'クースカン'),
                                  stocks=[10, 1, 2, 2])
    policy.deploy_step(screen, mem)
    assert mem['card_stock'] == {'イッテツーン': 10, 'ブラッキー': 1,
                                 'フットバース': 2, 'クースカン': 2}
    assert policy._adjust_situation(mem)['card_stock'] == mem['card_stock']
    # No ▲/▼ scroll arrow is the whole inventory: a known card that is no
    # longer shown is out of stock now (depleted items disappear).
    policy.deploy_step(measured_card_select(('ブラッキー', 'クースカン'), stocks=[1, 1],
                                            more_above=False, more_below=False), mem)
    assert mem['card_stock'] == {'イッテツーン': 0, 'ブラッキー': 1,
                                 'フットバース': 0, 'クースカン': 1}
    # A panel with an unread arrow is a window: only the rows it shows update.
    policy.deploy_step(measured_card_select(('イッテツーン', 'ブラッキー', 'フットバース', 'クースカン'),
                                            stocks=[1, 1, 1, 1]), mem)
    policy.deploy_step(measured_card_select(('イッテツーン', 'ブラッキー', 'フットバース', 'クースカン'),
                                            stocks=[2, 1, 1, 1]), mem)
    assert mem['card_stock']['イッテツーン'] == 2
    assert mem['card_stock']['クースカン'] == 1


def test_general_cursor_failure_does_not_install_a_substitute():
    mem = memory()
    assert policy.deploy_step(menu('general_list', ['どうし', 'ゼウス'], hand=False), mem) == []
    assert not _plan_region(mem).get('general_override') and not _plan_region(mem).get('source_override')
    assert _plan_region(mem)['active'] == '1-B1' and mem['_records'][-1]['decision'] == 'situation_held'


@pytest.mark.parametrize('cards,hand', [([], True), (['クースカン'], True),
    (['クースカン1', 'ノリウツール'], True),
    (['クースカン', 'ノリウツール', UNKNOWN], True),
    (['クースカン', 'ノリウツール'], False)])
def test_uncertain_or_mismatched_sortie_is_not_approved(cards, hand):
    mem = memory()
    mem['picked'] = ['クースカン', 'ノリウツール']  # even a legacy false selection is insufficient
    _plan_region(mem)['order_context'] = {'1-B1': {'actual_general': 'old'}}
    assert policy.deploy_step(menu('sortie_confirm', ['うむッ!'] + cards, hand), mem) == []
    assert _plan_region(mem)['active'] == '1-B1' and _plan_region(mem)['orders']['1-B1'] == 'pending'
    assert 'cursor' not in mem and '1-B1' not in _plan_region(mem).get('order_context', {})
    assert mem['picked'] == ['クースカン', 'ノリウツール']
    rec = mem['_records'][-1]
    assert rec['decision'] == 'situation_held'
    assert rec['strategy_variant'] == 'sortie_cards_unclassified'
    assert rec['observed_metric']['confirmation'] == 'unclassified'
    assert not any(r['decision'] == 'sortie_confirm' for r in mem['_records'])


def test_confirmed_card_names_record_selected_and_planned_generals_separately():
    mem = memory()
    mem.update(active='1-A2', orders={'1-A2': 'pending'},
               general_override={'1-A2': 'ゼウス'})
    screen = measured_loaded_sortie()
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    rec = mem['_records'][-1]
    assert rec['general'] == 'ゼウス' and rec['planned_general'] == 'どうし'
    assert rec['strategy_variant'] == 'substitute_general' and rec['deviation_reason']
    context = _plan_region(mem)['order_context']['1-A2']
    assert context['actual_general'] == 'ゼウス' and context['planned_general'] == 'どうし'
    assert context['expected_metric'] == {'general': 'どうし', 'cards': ['フットバース']}
    assert context['observed_metric'] == {'general': 'ゼウス', 'cards': ['フットバース']}


def commit_departure(mem):
    """The sender-journal receipt plus the field map returning (docich#3193 A)."""
    trace = {'decision_id': 'test:1:1', 'frame_sha256': 'e' * 64, 'planned_at': 1.0}
    _flow(mem)['departure_request']['request_trace'] = trace
    _journal(mem)['_departure_input'] = {'request_trace': trace, 'a_inputs': 1}
    policy.observe_sortie_transition(Screen([], None, '', kind='map'), mem, 'map_target')


def test_launch_record_uses_selected_general_and_keeps_chart_general(monkeypatch):
    mem = memory()
    mem.update(active='1-A2', orders={'1-A2': 'pending'}, general_override={'1-A2': 'ゼウス'})
    monkeypatch.setattr(policy, 'nav_step', lambda *args, **kwargs: 'arrived')
    assert policy.target_step(menu('map_target', []), mem, None) == [policy.pad('a')]
    commit_departure(mem)
    rec = next(r for r in mem['_records'] if r['decision'] == 'order_launched')
    assert rec['general'] == _world(mem)['launched']['ゴーメン']['general'] == 'ゼウス'
    assert rec['planned_general'] == 'どうし'
    assert rec['strategy_variant'] == 'substitute_general' and rec['deviation_reason']
    assert 'ゼウス' in rec['reason'] and 'どうしを' not in rec['reason']


@pytest.mark.parametrize('kind,record', [('card_select', None), ('sortie_confirm', None),
    ('general_list', None),
    ('general_list', {'decision': 'sortie_input', 'screen': 'general_list', 'reason': '主人公選択'}),
    ('map', {'decision': 'order_start', 'cards': ['クースカン'], 'general': 'どうし',
             'source': 'スペンソニア', 'target': 'けっかい', 'reason': '携行計画'}),
    ('text', {'decision': 'card_missing'}),
    ('text', {'decision': 'situation_held', 'screen': 'card_select', 'reason': '読取保留'})])
def test_sortie_capture_keeps_exact_read_frame_even_without_records(tmp_path, kind, record):
    path = Path(__file__).resolve().parents[1] / 'brains/hanjuku/bot.py'
    spec = importlib.util.spec_from_file_location('sortie_capture_bot', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    frame = Frame(256, 224, bytes(256 * 224 * 3))
    state = {'step': 241, 'screen_kind': kind, 'policy': memory()}
    module.persist(tmp_path, state, [] if record is None else [record], {'hanjuku': {}},
                   actions=[], frame_sha256=frame.digest(), frame=frame)
    entries = [json.loads(line) for line in (tmp_path/'hanjuku_decisions.jsonl').read_text().splitlines()]
    plan = entries[0]
    assert plan['snapshot'] == 'decision-001.png'
    assert read_png(tmp_path/'hanjuku_frames'/plan['snapshot']).digest() == plan['frame_sha256']
    assert state['decision_trace']['frame_sha256'] == plan['frame_sha256']
    assert len(list((tmp_path/'hanjuku_frames').glob('*.png'))) == 1


@pytest.mark.parametrize('words,hand', [(['ゼウス' + UNKNOWN], True), (['どうし', 'ゼウス'], False),
                                       (['どうし' + UNKNOWN], True)])
def test_boss_never_substitutes_from_an_unreadable_list(words, hand):
    mem = memory()
    _plan_region(mem)['general_override'] = {'1-B1': 'ゼウス'}
    assert policy.deploy_step(menu('general_list', words, hand), mem) == []
    assert '1-B1' not in _plan_region(mem).get('sortie_general', {})
    assert not _plan_region(mem).get('source_override')
    assert _plan_region(mem)['orders']['1-B1'] == 'pending' and _plan_region(mem)['active'] == '1-B1'
    assert mem['_records'][-1]['decision'] == 'situation_held'


def test_boss_visible_hero_does_not_authorize_an_uncalibrated_kit(monkeypatch):
    mem = memory()
    _plan_region(mem)['general_override'] = {'1-B1': 'ゼウス'}
    _plan_region(mem)['card_override'] = {'1-B1': ['イッテツーン', 'イッテツーン']}
    assert policy.deploy_step(menu('general_list', ['どうし', 'ゼウス']), mem) == [policy.pad('down')]
    picked = menu('general_list', ['どうし', 'ゼウス'])
    picked.hand = (122, 57, 139, 69)
    assert policy.deploy_step(picked, mem) == [policy.pad('a')]
    assert _plan_region(mem)['sortie_general']['1-B1'] == _plan_region(mem)['general_override']['1-B1'] == 'ゼウス'
    for cards in (['イッテツーン', 'イッテツーン'], ['クースカン', 'ノリウツール']):
        screen = menu('sortie_confirm', ['うむッ!'] + cards)
        screen.lines.insert(0, TextLine(31, tuple((16 + 8*i, ch) for i, ch in enumerate('ゼウス'))
                                      + tuple((80 + 8*i, ch) for i, ch in enumerate('しょうぐん'))))
        assert policy.deploy_step(screen, mem) == []
    assert '1-B1' not in _plan_region(mem).get('order_context', {})
    monkeypatch.setattr(policy, 'nav_step', lambda *args, **kwargs: pytest.fail('unverified boss navigation'))
    assert policy.target_step(menu('map_target', []), mem, None) == []


def test_boss_target_uses_existing_context_without_relabeling_companion(monkeypatch):
    # Unit-test an already supplied context; this does not calibrate a receipt.
    mem = memory()
    _plan_region(mem)['sortie_general']['1-B1'] = 'ゼウス'
    _plan_region(mem)['order_context'] = {'1-B1': {'actual_general': 'ゼウス',
                                   'observed_metric': {'cards': ['クースカン', 'ノリウツール']}}}
    _plan_region(mem)['general_override'] = {'1-B1': 'どうし'}
    monkeypatch.setattr(policy, 'nav_step', lambda *args, **kwargs: 'arrived')
    assert policy.target_step(menu('map_target', []), mem, None) == [policy.pad('a')]
    commit_departure(mem)
    assert _world(mem)['launched']['けっかい']['general'] == 'ゼウス'


@pytest.mark.parametrize('kind', ['card_select', 'sortie_confirm', 'map_target'])
def test_legacy_boss_flow_without_hero_evidence_is_held(kind, monkeypatch):
    mem = memory()
    _plan_region(mem).pop('sortie_general', None)
    _plan_region(mem)['general_override'] = {'1-B1': 'ゼウス'}
    _plan_region(mem)['order_context'] = {'1-B1': {'actual_general': 'ゼウス',
                                   'observed_metric': {'cards': ['クースカン', 'ノリウツール']}}}
    monkeypatch.setattr(policy, 'nav_step', lambda *args, **kwargs: pytest.fail('unverified boss navigation'))
    screen = menu(kind, ['うむッ!', 'クースカン', 'ノリウツール'])
    actions = policy.target_step(screen, mem, None) if kind == 'map_target' else policy.deploy_step(screen, mem)
    assert actions == [] and _plan_region(mem)['active'] == '1-B1'
    assert mem['_records'][-1]['decision'] == 'situation_held'


def retry_context():
    return {'strategy_variant': 'retry_chart_boss_kit',
            'deviation_reason': 'ボス戦のHP敗北を確認。主人公と既定切り札を再確認して再試行',
            'expected_metric': {'general': 'どうし', 'cards': ['クースカン', 'ノリウツール'],
                                'goal': 'クイーン戦勝利'}}


@pytest.mark.parametrize('retry', [False, True])
def test_retry_context_follows_every_sortie_input_and_action_plan(tmp_path, monkeypatch, retry):
    path = Path(__file__).resolve().parents[1] / 'brains/hanjuku/bot.py'
    spec = importlib.util.spec_from_file_location('sortie_retry_trace_bot', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    mem = foot_order_memory()
    context = {'strategy_variant': 'retry_with_opening_cards', 'deviation_reason': '敗北後の再出撃',
               'expected_metric': {'cards': ['フットバース'], 'goal': '次戦勝利'}}
    if retry:
        mem['retry_context'] = {'1-A2': context}
    nav_results = iter([[policy.pad('down')], 'arrived'])
    monkeypatch.setattr(policy, 'nav_step', lambda *args, **kwargs: next(nav_results))
    screens = [menu('castle_menu', ['しゅつげき']),
               menu('general_list', ['ゼウス', 'どうし']),
               menu('general_list', ['どうし']),
               measured_card_select(), measured_card_select(selected=3),
               # v1352: carrying フットバース on the previous screen takes one
               # copy off the row, so the next window reads 1 (not the stale 2).
               measured_card_select(stocks=[2, 2, 2, 1]), measured_loaded_sortie(),
               menu('map_target', []), menu('map_target', [])]
    seen = set()
    for step, screen in enumerate(screens):
        mem['_records'] = []
        if screen.kind == 'map_target' and _flow(mem).get('departure_request') is not None:
            # The send boundary: a readable journal without this request's A.
            trace = {'decision_id': 't', 'frame_sha256': 'e' * 64, 'planned_at': 1.0}
            if _flow(mem)['departure_request'].get('request_trace'):
                _journal(mem)['_departure_input'] = {'request_trace': _flow(mem)['departure_request']['request_trace'],
                                           'a_inputs': 0}
            else:
                _flow(mem)['departure_request']['request_trace'] = trace
                _journal(mem)['_departure_input'] = {'request_trace': trace, 'a_inputs': 0}
        actions = (policy.target_step(screen, mem, None) if screen.kind == 'map_target'
                   else policy.deploy_step(screen, mem))
        assert actions
        records = mem['_records']
        state = {'step': step, 'screen_kind': screen.kind, 'policy': mem}
        module.persist(tmp_path, state, records, {'hanjuku': {}}, actions=actions, frame_sha256='e'*64)
        entries = [json.loads(line) for line in (tmp_path/'hanjuku_decisions.jsonl').read_text().splitlines()]
        plan = next(r for r in reversed(entries) if r['event'] == 'action_plan')
        if retry:
            assert records, screen.kind
            for key in ('strategy_variant', 'deviation_reason', 'expected_metric'):
                assert plan[key] == context[key], (screen.kind, key)
                assert all(record[key] == context[key] for record in records), (screen.kind, key)
            assert plan['chart_step'] == '1-A2'
        else:
            assert plan['strategy_variant'] == 'chart' and plan['deviation_reason'] is None
        seen.update(record['decision'] for record in records)
    assert {'card_pick', 'sortie_confirm', 'sortie_departure_requested'} <= seen
    if retry:
        assert 'sortie_input' in seen
        assert _plan_region(mem)['order_context']['1-A2']['expected_metric'] == context['expected_metric']


def test_retry_hold_preserves_strategy_and_logs_current_uncertainty():
    mem = memory()
    context = retry_context()
    mem['retry_context'] = {'1-B1': context}
    assert policy.deploy_step(menu('card_select', ['クースカン'], hand=False), mem) == []
    record = mem['_records'][-1]
    assert record['decision'] == 'situation_held'
    assert all(record[key] == value for key, value in context.items())
    assert record['observed_metric']['confirmation'] == 'unclassified'
    assert 'カーソル' in record['reason']
    assert mem['picked'] == []


def measured_empty_sortie():
    # Reconstruct only the measured text-cell layout, never the ROM screenshot.
    spans = [(47, 136, 'きりふだ'), (63, 176, 'きりふだは'), (79, 176, 'ありません……'),
             (95, 136, 'ーしゅつげき'), (95, 192, 'しますか?ー'),
             (111, 160, 'うむッ!'), (127, 160, 'いかんッ!')]
    rows = {}
    for y, x, text in spans:
        rows.setdefault(y, []).extend((x + 8 * i, ch) for i, ch in enumerate(text))
    # Measured non-body glyph rows and left/cursor tiles are not card text.
    for x, y in [(16, 23), (104, 23), (160, 39), (200, 55), (168, 87),
                 (0, 95), (136, 103), (144, 103), (136, 111), (144, 111), (72, 119)]:
        rows.setdefault(y, []).append((x, UNKNOWN))
    lines = [TextLine(y, tuple(sorted(cells))) for y, cells in sorted(rows.items())]
    return Screen(lines=lines, text=''.join(line.known for line in lines),
                  kind='sortie_confirm', hand=(138, 105, 156, 118))


def empty_order_memory():
    return {'chapter': 1, 'active': '1-A1', 'variant': 'chart',
            'orders': {'1-A1': 'pending'}, 'picked': []}


def replace_cell(screen, y, x, value):
    rows = {line.y: dict(line.cells) for line in screen.lines}
    if value is None:
        rows[y].pop(x)
    else:
        rows.setdefault(y, {})[x] = value
    screen.lines = [TextLine(row_y, tuple(sorted(cells.items()))) for row_y, cells in sorted(rows.items())]
    screen.text = ''.join(line.known for line in screen.lines)


def test_measured_empty_sortie_ignores_only_background_and_cursor_unknowns():
    screen = measured_empty_sortie()
    assert any(UNKNOWN in line.text for line in screen.lines)
    assert policy._empty_sortie_inventory(screen)
    mem = empty_order_memory()
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    record = mem['_records'][-1]
    assert record['decision'] == 'sortie_confirm' and record['cards'] == []
    assert record['inventory_evidence'] == 'measured_empty_sortie'
    assert _plan_region(mem)['order_context']['1-A1']['observed_metric']['cards'] == []


@pytest.mark.parametrize('y,x,value', [(63, 208, None), (79, 224, None),
    (63, 200, UNKNOWN), (79, 232, UNKNOWN), (95, 192, UNKNOWN), (127, 192, None)])
def test_occluded_empty_receipt_cells_still_approve_a_carriless_sortie(y, x, value):
    # docich#5146: the deploy flow shares the repair dispatch's sprite
    # allowance — one hidden or lost expected cell no longer holds a sortie
    # that carries nothing. The strict receipt still rejects them.
    screen = measured_empty_sortie()
    replace_cell(screen, y, x, value)
    assert not policy._empty_sortie_inventory(screen)
    mem = empty_order_memory()
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'sortie_confirm'


@pytest.mark.parametrize('y,x,value', [(47, 136, 'あ'), (111, 160, UNKNOWN)])
def test_partial_empty_receipt_and_unknown_body_cells_hold(y, x, value):
    # A readable wrong character fails even the tolerant receipt; a うむッ!
    # hidden by the sprite passes the receipt but leaves no item to approve.
    screen = measured_empty_sortie()
    replace_cell(screen, y, x, value)
    assert not policy._empty_sortie_inventory(screen)
    mem = empty_order_memory()
    assert policy.deploy_step(screen, mem) == []
    assert mem['_records'][-1]['decision'] == 'situation_held'
    assert '1-A1' not in _plan_region(mem).get('order_context', {})


def test_empty_receipt_rejects_shifted_text_and_present_card_names():
    for change in ('shift', 'card'):
        screen = measured_empty_sortie()
        if change == 'shift':
            screen.lines = [TextLine(line.y, tuple((x - 8, ch) for x, ch in line.cells))
                            if line.y == 63 else line for line in screen.lines]
        else:
            screen.lines.append(TextLine(143, tuple((136 + 8 * i, ch) for i, ch in enumerate('クースカン'))))
        assert not policy._empty_sortie_inventory(screen)
        assert policy.deploy_step(screen, empty_order_memory()) == []


def test_missing_empty_receipt_never_turns_no_readable_cards_into_empty_inventory():
    screen = menu('sortie_confirm', ['うむッ!', 'いかんッ!'])
    assert policy.deploy_step(screen, empty_order_memory()) == []


def test_measured_empty_receipt_does_not_approve_boss_without_its_kit():
    mem = memory()
    assert policy._empty_sortie_inventory(measured_empty_sortie())
    assert policy.deploy_step(measured_empty_sortie(), mem) == []
    assert mem['_records'][-1]['decision'] == 'situation_held'
    assert '1-B1' not in _plan_region(mem).get('order_context', {})


def test_nonempty_uncalibrated_unknowns_remain_held():
    screen = menu('sortie_confirm', ['うむッ!', 'クースカン', 'ノリウツール'])
    replace_cell(screen, 23, 16, UNKNOWN)
    assert not policy._empty_sortie_inventory(screen)
    assert policy.deploy_step(screen, memory()) == []


def foot_order_memory():
    # Isolate calibrated selection after bounded rare-stock discovery.
    return {'rare_scan_month': 'chapter-1:unknown', 'chapter': 1, 'active': '1-A2', 'variant': 'chart',
            'orders': {'1-A2': 'pending'}, 'picked': []}


def test_measured_two_digit_stock_row_keeps_cursor_and_moves_to_planned_card():
    # Live g328: イッテツーン stock 10 is tens at x=224 and ones at x=232.
    mem = {'rare_scan_month': 'chapter-1:unknown', 'chapter': 1, 'active': '1-C2', 'variant': 'chart',
           'orders': {'1-C2': 'pending'}, 'picked': []}
    screen = measured_card_select(('イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース'),
                                  stocks=('10', '2', '2', '2'), selected=0, remaining='3')
    inventory = policy._measured_card_select(screen)
    assert inventory is not None
    assert inventory['rows'][0] == {'y': 55, 'card': 'イッテツーン', 'stock': 10}
    assert inventory['inventory_evidence'] == 'measured_four_row_card_select'
    assert policy.deploy_step(screen, mem) == [policy.pad('down')]
    assert mem['picked'] == []
    assert mem['_records'][-1]['observed_metric']['target_stock'] == 2
    screen = measured_card_select(('イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース'),
                                  stocks=('10', '2', '2', '2'), selected=1, remaining='3')
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['picked'] == ['ダイチスイム']


def test_measured_card_menu_ignores_background_and_moves_to_footbath():
    mem = foot_order_memory()
    for selected in range(3):
        screen = measured_card_select(selected=selected)
        assert any(UNKNOWN in line.text for line in screen.lines)
        assert policy.deploy_step(screen, mem) == [policy.pad('down')]
        assert mem['picked'] == []
    assert policy.deploy_step(measured_card_select(selected=3), mem) == [policy.pad('a')]
    assert mem['picked'] == ['フットバース']
    record = mem['_records'][-1]
    assert record['decision'] == 'card_pick'
    assert record['resulting_event'] == 'selection_planned_not_yet_confirmed'
    assert record['observed_metric'] == {'stock': 2, 'remaining': 3,
                                         'inventory_evidence': 'measured_four_row_card_select', 'observed_rows': 4,
                                         'more_above': None, 'more_below': None}
    assert not _plan_region(mem).get('order_context')


@pytest.mark.parametrize('y,x,value', [(31, 136, 'あ'), (31, 224, UNKNOWN), (31, 240, 'こ'),
    (55, 160, UNKNOWN), (71, 168, 'あ'), (103, 232, UNKNOWN), (103, 232, None),
    (103, 216, '1'), (103, 224, '0'), (103, 240, '0'), (87, 208, UNKNOWN), (127, 136, None)])
def test_unmeasured_card_menu_cells_never_select_or_infer_missing(y, x, value):
    screen = measured_card_select(selected=3)
    replace_cell(screen, y, x, value)
    mem = foot_order_memory()
    assert policy.deploy_step(screen, mem) == []
    assert mem['picked'] == [] and _plan_region(mem)['active'] == '1-A2'
    assert mem['_records'][-1]['decision'] == 'situation_held'
    assert not policy._measured_card_select(screen)


@pytest.mark.parametrize('hand', [None, (122, 49, 139, 62), (138, 50, 158, 63),
                                   (138, 113, 158, 126), (138, 49, 158, 61)])
def test_unknown_card_cursor_position_or_shape_is_held(hand):
    screen = measured_card_select()
    screen.hand = hand
    mem = foot_order_memory()
    assert policy.deploy_step(screen, mem) == [] and mem['picked'] == []


@pytest.mark.parametrize('change', ['zero_stock', 'zero_slots', 'missing_middle_row', 'extra_row', 'wrong_name'])
def test_zero_inventory_or_unmeasured_list_layout_is_held(change):
    screen = measured_card_select(selected=3)
    if change == 'zero_stock':
        replace_cell(screen, 103, 232, '0')
    elif change == 'zero_slots':
        replace_cell(screen, 31, 224, '0')
    elif change == 'missing_middle_row':
        screen.lines = [line for line in screen.lines if line.y != 87]
    elif change == 'extra_row':
        replace_cell(screen, 111, 160, 'あ')
    else:
        screen = measured_card_select(('クースカン', 'ダイチスイム', 'ブラッキー', 'ノリウツール'))
    mem = foot_order_memory()
    if change == 'wrong_name':
        # A full panel is first scrolled for the card; past that bound it holds.
        mem['card_scroll'] = {_plan_region(mem)['active']: policy.CARD_SCROLL_LIMIT}
    assert policy.deploy_step(screen, mem) == []
    assert mem['picked'] == []
    assert mem['_records'][-1]['decision'] == 'situation_held'


def test_old_minimal_synthetic_card_label_is_not_a_measured_inventory():
    mem = foot_order_memory()
    assert policy.deploy_step(menu('card_select', ['フットバース']), mem) == []
    assert mem['picked'] == []


@pytest.mark.parametrize('y,x,text', [(119, 160, 'クースカン'), (119, 136, 'あ'),
                                     (39, 136, 'あ'), (39, 160, 'ノリウツール')])
def test_extra_right_pane_text_outside_measured_rows_rejects_menu(y, x, text):
    screen = measured_card_select(selected=3)
    for i, ch in enumerate(text):
        replace_cell(screen, y, x + 8*i, ch)
    mem = foot_order_memory()
    assert policy._measured_card_select(screen) is None
    assert policy.deploy_step(screen, mem) == []
    assert mem['picked'] == []
    assert mem['_records'][-1]['decision'] == 'situation_held'


@pytest.mark.parametrize('retry', [False, True])
def test_calibrated_card_cursor_decision_is_joined_to_action_plan(tmp_path, retry):
    mem = foot_order_memory()
    context = {'strategy_variant': 'retry_with_opening_cards',
               'deviation_reason': '戦闘敗北後の再出撃',
               'expected_metric': {'goal': '次戦の勝利'}}
    if retry:
        mem['retry_context'] = {'1-A2': context}
    actions = policy.deploy_step(measured_card_select(), mem)
    assert actions == [policy.pad('down')]
    assert mem['picked'] == []
    assert len(mem['_records']) == 1
    record = mem['_records'][0]
    assert record['decision'] == 'sortie_input' and record['reason']
    observed = {'desired_card': 'フットバース', 'selected_y': 55, 'selected_card': 'イッテツーン',
                'target_y': 103, 'target_stock': 2, 'remaining': 3,
                'inventory_evidence': 'measured_four_row_card_select', 'observed_rows': 4,
                'more_above': None, 'more_below': None}
    assert record['observed_metric'] == observed
    if retry:
        assert all(record[key] == value for key, value in context.items())
    else:
        assert record['strategy_variant'] == 'chart' and record['deviation_reason'] is None
        assert record['expected_metric'] == {'card': 'フットバース', 'goal': '予定切り札へカーソルを合わせる'}
    path = Path(__file__).resolve().parents[1] / 'brains/hanjuku/bot.py'
    spec = importlib.util.spec_from_file_location('sortie_card_move_trace_bot', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    state = {'step': 1115, 'screen_kind': 'card_select', 'policy': mem}
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g328-test', 'generation': 328, 'lease_id': 'test-lease'}
    module.persist(tmp_path, state, mem['_records'], {'hanjuku': identity},
                   actions=actions, frame_sha256='c'*64)
    entries = [json.loads(line) for line in (tmp_path/'hanjuku_decisions.jsonl').read_text().splitlines()]
    plan, decision = entries
    assert plan['reason_decisions'] == ['sortie_input']
    assert plan['decision_id'] == decision['decision_id'] == state['decision_trace']['decision_id']
    assert plan['frame_sha256'] == decision['frame_sha256'] == 'c'*64
    assert decision['observed_metric'] == observed
    for key in ('chart_step', 'strategy_variant', 'deviation_reason', 'expected_metric'):
        assert plan[key] == decision[key] == record[key]
    assert all(plan[key] == decision[key] == value for key, value in identity.items())


@pytest.mark.parametrize('y', [55, 71, 87, 103])
@pytest.mark.parametrize('x', [136, 144])
def test_known_text_in_card_row_cursor_margin_rejects_menu(y, x):
    screen = measured_card_select(selected=3)
    replace_cell(screen, y, x, 'あ')
    mem = foot_order_memory()
    assert policy._measured_card_select(screen) is None
    assert policy.deploy_step(screen, mem) == []
    assert mem['picked'] == []
    assert mem['_records'][-1]['decision'] == 'situation_held'


def measured_loaded_sortie(cards=('フットバース',)):
    if isinstance(cards, str):
        cards = (cards,)
    screen = measured_empty_sortie()
    rows = {line.y: dict(line.cells) for line in screen.lines}
    for y in (47, 63, 79):
        rows[y] = {x: ch for x, ch in rows[y].items() if x < 136}
    rows[47].update((136 + 8*i, ch) for i, ch in enumerate('きりふだ'))
    for y, card in zip((47, 63, 79), cards):
        rows[y].update((176 + 8*i, ch) for i, ch in enumerate(card))
    rows[47].update({16: 'H', 24: 'P', 56: '9', 64: '0', 72: '/', 88: '9', 96: '0'})
    rows.setdefault(31, {}).update({136: 'へ', 144: 'い', 152: 'し', 208: '6', 224: 'に', 232: 'ん'})
    screen.lines = [TextLine(y, tuple(sorted(cells.items()))) for y, cells in sorted(rows.items())]
    screen.text = ''.join(line.known for line in screen.lines)
    return actor_panel(screen, 'ゼウス')


@pytest.mark.parametrize('right_edge', [156, 158])
def test_measured_single_card_receipt_ignores_left_stats_and_background(right_edge):
    screen = measured_loaded_sortie()
    screen.hand = (138, 105, right_edge, 118)
    assert policy._sortie_inventory(screen) == ['フットバース']
    mem = foot_order_memory()
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    record = mem['_records'][-1]
    assert record['cards'] == ['フットバース']
    assert record['inventory_evidence'] == 'measured_single_card_sortie'
    assert _plan_region(mem)['order_context']['1-A2']['observed_metric']['cards'] == ['フットバース']


@pytest.mark.parametrize('y,x,value', [(47, 200, UNKNOWN), (47, 216, None), (47, 224, '2'),
    (63, 176, UNKNOWN), (79, 176, 'あ'), (55, 136, 'あ'),
    (87, 160, 'あ'), (119, 160, 'あ'), (111, 160, UNKNOWN)])
def test_partial_or_extra_single_card_receipt_is_held(y, x, value):
    screen = measured_loaded_sortie()
    replace_cell(screen, y, x, value)
    inventory = policy._sortie_inventory(screen)
    assert inventory is None
    mem = foot_order_memory()
    assert policy.deploy_step(screen, mem) == []
    assert mem['_records'][-1]['decision'] == 'situation_held'
    assert '1-A2' not in _plan_region(mem).get('order_context', {})


@pytest.mark.parametrize('y,x,value', [(47, 232, UNKNOWN), (95, 136, UNKNOWN)])
def test_sprite_occluded_fixed_cells_still_approve_the_read_kit(y, x, value):
    # docich#5146: cells the castle sprite hides are not a mismatch on the
    # deploy flow either. The strict receipt still rejects the panel.
    screen = measured_loaded_sortie()
    replace_cell(screen, y, x, value)
    assert policy._sortie_inventory(screen) is None
    mem = foot_order_memory()
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'sortie_confirm'
    assert mem['_records'][-1]['cards'] == ['フットバース']


@pytest.mark.parametrize('hand', [None, (130, 105, 150, 118), (138, 121, 156, 134)])
def test_single_card_receipt_with_unknown_cursor_is_held(hand):
    screen = measured_loaded_sortie()
    screen.hand = hand
    assert policy.deploy_step(screen, foot_order_memory()) == []


def test_single_card_and_empty_receipts_cannot_substitute_for_required_inventory():
    assert policy.deploy_step(measured_loaded_sortie(), empty_order_memory()) == []
    assert policy.deploy_step(measured_empty_sortie(), foot_order_memory()) == []
    assert policy.deploy_step(measured_loaded_sortie('クースカン'), memory()) == []


@pytest.mark.parametrize('y', [63, 79, 143])
def test_additional_card_requires_exact_plan_or_rejects_unmeasured_row(y):
    screen = measured_loaded_sortie()
    for i, ch in enumerate('クースカン'):
        replace_cell(screen, y, 176 + i*8, ch)
    expected = ['フットバース', 'クースカン'] if y == 63 else None
    assert policy._sortie_inventory(screen) == expected
    assert policy.deploy_step(screen, foot_order_memory()) == []


@pytest.mark.parametrize('step,cards,general', [
    ('1-B1', ('クースカン', 'ノリウツール'), 'ゼウス'),
    ('1-C2', ('ダイチスイム', 'ダイチスイム', 'ブラッキー'), 'ココット'),
])
def test_structured_multi_card_slots_are_only_approved_on_exact_chart_match(step, cards, general):
    screen = measured_loaded_sortie(cards)
    mem = memory()
    mem.update(active=step, orders={step: 'pending'},
               sortie_general={step: general})
    assert policy._sortie_inventory(screen) == list(cards)
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    rec = mem['_records'][-1]
    assert rec['inventory_evidence'] == 'structured_card_slots'
    assert rec['cards'] == list(cards)
    assert _plan_region(mem)['order_context'][step]['observed_metric']['cards'] == list(cards)


def test_structured_two_card_slots_never_fill_a_three_card_chart_plan():
    mem = memory()
    mem.update(active='1-C2', orders={'1-C2': 'pending'})
    screen = measured_loaded_sortie(('ダイチスイム', 'ブラッキー'))
    assert policy._sortie_inventory(screen) == ['ダイチスイム', 'ブラッキー']
    assert policy.deploy_step(screen, mem) == []
    assert mem['_records'][-1]['decision'] == 'situation_held'


@pytest.mark.parametrize('change', ['unknown_glyph', 'partial_name', 'quantity_suffix',
                                    'extra_row', 'unknown_cursor', 'gap'])
def test_multi_card_inventory_requires_complete_contiguous_panel(change):
    screen = measured_loaded_sortie(('クースカン', 'ノリウツール'))
    if change == 'unknown_glyph':
        replace_cell(screen, 63, 200, UNKNOWN)
    elif change == 'partial_name':
        replace_cell(screen, 63, 200, None)
    elif change == 'quantity_suffix':
        replace_cell(screen, 63, 240, '2')
    elif change == 'extra_row':
        replace_cell(screen, 87, 176, 'あ')
    elif change == 'unknown_cursor':
        screen.hand = None
    elif change == 'gap':
        for y in (63,):
            screen.lines = [line for line in screen.lines if line.y != y]
        screen.text = ''.join(line.known for line in screen.lines)
    inventory = policy._sortie_inventory(screen)
    if change == 'gap':
        assert inventory == ['クースカン']
    else:
        assert inventory is None
    mem = memory()
    assert policy.deploy_step(screen, mem) == []
    assert mem['_records'][-1]['decision'] == 'situation_held'
    assert '1-B1' not in _plan_region(mem).get('order_context', {})


def test_old_complete_name_synthetic_does_not_confirm_unmeasured_layout():
    screen = menu('sortie_confirm', ['うむッ!', 'フットバース'])
    assert policy.deploy_step(screen, foot_order_memory()) == []


def test_measured_three_row_menu_after_final_footbath_pick_allows_only_valid_exit():
    screen = measured_card_select(('イッテツーン', 'ダイチスイム', 'ブラッキー'), selected=2, remaining='2')
    screen.hand = (138, 81, 156, 94)  # g328 step 3066 measured hand
    mem = {'chapter': 1, 'active': '1-V2', 'variant': 'chart',
           'orders': {'1-V2': 'pending'}, 'picked': ['フットバース']}
    inventory = policy._measured_card_select(screen)
    assert inventory['observed_rows'] == 3
    assert inventory['inventory_evidence'] == 'structured_card_select'
    assert policy.deploy_step(screen, mem) == [policy.pad('b')]
    assert mem['picked'] == ['フットバース']
    # A missing planned item is still unknown, never a confirmed shortage.
    mem['picked'] = []
    assert policy.deploy_step(screen, mem) == []
    assert mem['picked'] == [] and mem['_records'][-1]['decision'] == 'situation_held'
    assert not any(r['decision'] == 'card_missing' for r in mem['_records'])


@pytest.mark.parametrize('row_count', [1, 2, 3])
@pytest.mark.parametrize('right_edge', [156, 158])
def test_structurally_complete_prefix_rows_are_not_labelled_as_measured_four_rows(row_count, right_edge):
    # One/two-row layouts are structural contracts, not claims of live receipts.
    names = ('フットバース', 'イッテツーン', 'ダイチスイム')[:row_count]
    screen = measured_card_select(names)
    screen.hand = (138, 49, right_edge, 62)
    mem = foot_order_memory()
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['picked'] == ['フットバース']
    record = mem['_records'][-1]
    assert record['resulting_event'] == 'selection_planned_not_yet_confirmed'
    assert record['observed_metric'] == {'stock': 2, 'remaining': 3,
        'inventory_evidence': 'structured_card_select', 'observed_rows': row_count,
        'more_above': None, 'more_below': None}


@pytest.mark.parametrize('change', ['blank_cursor', 'zero_rows', 'missing_first', 'missing_middle',
    'unknown_tail', 'count_only_tail', 'partial_tail', 'extra_text', 'unknown_name', 'unknown_stock',
    'two_digit_stock', 'duplicate_name', 'wrong_hand'])
def test_uncertain_short_inventory_never_exits_even_after_all_planned_picks(change):
    screen = measured_card_select(('イッテツーン', 'ダイチスイム', 'ブラッキー'), selected=2, remaining='2')
    if change == 'blank_cursor':
        screen.hand = (138, 97, 158, 110)
    elif change in {'zero_rows', 'missing_first', 'missing_middle'}:
        removed = {55, 71, 87} if change == 'zero_rows' else {55 if change == 'missing_first' else 71}
        screen.lines = [line for line in screen.lines if line.y not in removed]
    elif change == 'unknown_tail':
        replace_cell(screen, 103, 160, UNKNOWN)
    elif change == 'count_only_tail':
        replace_cell(screen, 103, 232, '2')
    elif change == 'partial_tail':
        replace_cell(screen, 103, 160, 'フ')
    elif change == 'extra_text':
        replace_cell(screen, 119, 160, 'あ')
    elif change == 'unknown_name':
        replace_cell(screen, 87, 160, UNKNOWN)
    elif change == 'unknown_stock':
        replace_cell(screen, 87, 232, UNKNOWN)
    elif change == 'two_digit_stock':
        replace_cell(screen, 87, 240, '0')
    elif change == 'duplicate_name':
        screen = measured_card_select(('イッテツーン', 'イッテツーン', 'ブラッキー'), selected=2)
    elif change == 'wrong_hand':
        screen.hand = (138, 81, 157, 94)
    mem = foot_order_memory()
    mem['picked'] = ['フットバース']
    assert policy._measured_card_select(screen) is None
    assert policy.deploy_step(screen, mem) == []
    assert mem['picked'] == ['フットバース']
    assert mem['_records'][-1]['decision'] == 'situation_held'


def empty_general_list_screen():
    """Measured g340 stall frame: empty list beside the castle menu, no hand."""
    def line(y, x, word):
        return TextLine(y, tuple((x + 8 * i, ch) for i, ch in enumerate(word)))
    lines = [line(31, 64, 'しゅつげき'), line(39, 136, 'しょうぐんは'),
             line(47, 64, 'ステータス'), line(79, 152, 'おりません……')]
    from docich.hanjuku_screen import joined, classify_text
    text = joined(lines)
    screen = Screen(lines=lines, hand=None, text=text, kind='unknown')
    screen.kind = classify_text(screen)
    return screen


def test_empty_general_list_without_hand_is_not_misread_as_castle_menu():
    screen = empty_general_list_screen()
    assert screen.kind == 'general_list'
    assert screen.hand is None
    assert 'おりません' in screen.text


def empty_list_memory():
    # 1-C1 is a non-boss order sourced from アルマムーン (empty-list recovery path).
    return {'chapter': 1, 'active': '1-C1', 'variant': 'chart',
            'orders': {'1-C1': 'pending'}, 'picked': []}


def test_empty_general_list_at_home_retires_the_stale_actor_order():
    mem = empty_list_memory()  # 1-C1 already sources from アルマムーン.
    screen = empty_general_list_screen()
    # A home fallback would reopen the same empty list forever. Retire the
    # unsent stale-actor order instead; no departure input was sent, so this is
    # not a sortie failure.
    assert policy.deploy_step(screen, mem) == [policy.pad('b')]
    assert not (_plan_region(mem).get('source_override') or {}).get('1-C1')
    assert _plan_region(mem)['active'] is None and _plan_region(mem)['orders']['1-C1'] == 'failed'
    assert mem['_records'][-1]['decision'] == 'sortie_actor_missing'
    assert mem['_records'][-1]['deviation_reason']
    assert not _plan_region(mem).get('general_override')


def test_empty_general_list_from_a_non_home_source_still_falls_back_to_home():
    mem = {'chapter': 1, 'active': '1-V2', 'variant': 'chart',
           'orders': {'1-V2': 'pending'}, 'picked': [],
           'captured': ['ナキューメラ']}
    screen = empty_general_list_screen()
    assert policy.deploy_step(screen, mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['source_override']['1-V2'] == 'アルマムーン'
    assert _plan_region(mem)['active'] is None and _plan_region(mem)['orders']['1-V2'] == 'pending'
    assert mem['_records'][-1]['decision'] == 'order_source_changed'
    assert not _plan_region(mem).get('general_override')


def test_empty_general_list_after_home_fallback_fails_the_order_with_evidence():
    mem = empty_list_memory()
    _plan_region(mem)['source_override'] = {'1-C1': 'アルマムーン'}
    screen = empty_general_list_screen()
    assert policy.deploy_step(screen, mem) == [policy.pad('b')]
    assert _plan_region(mem)['orders']['1-C1'] == 'failed' and _plan_region(mem)['active'] is None
    rec = mem['_records'][-1]
    assert rec['decision'] == 'sortie_actor_missing'
    assert rec['deviation_reason']


def test_castle_menu_without_hand_holds_with_evidence_instead_of_empty_plan():
    mem = memory()
    screen = menu('castle_menu', ['しゅつげき', 'ステータス'], hand=False)
    assert policy.deploy_step(screen, mem) == []
    assert _plan_region(mem)['active'] == '1-B1'
    assert mem['_records'][-1]['decision'] == 'situation_held'
    assert 'しゅつげき' in mem['_records'][-1]['reason']


def _c2_memory():
    """1-C2 wants ダイチスイム x2 + ブラッキー (non-boss)."""
    return {'chapter': 1, 'active': '1-C2', 'variant': 'chart', 'captured': ['ジョンリギ'],
            'orders': {'1-C2': 'pending'}, 'picked': []}


def test_a_picked_card_kept_after_its_drop_approves_the_sortie():
    # g454 12:22: the plan イッテツーンx2 had one copy picked and the second
    # dropped as out of stock; removing every copy of the card shrank the plan
    # below what the game carried and the confirmation held forever.
    mem = _c2_memory()
    mem['picked'] = ['ブラッキー', 'ダイチスイム']
    mem['card_drop'] = {'1-C2': ['ダイチスイム']}    # one unpicked copy left behind
    screen = measured_loaded_sortie(('ブラッキー', 'ダイチスイム'))
    assert policy._deploy_cards(policy._order(mem), mem) == ['ダイチスイム', 'ブラッキー']
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'sortie_confirm'


def test_a_readable_but_mismatched_kit_is_approved_after_bounded_readings():
    mem = _c2_memory()
    mem['picked'] = ['ブラッキー']
    screen = measured_loaded_sortie(('ブラッキー', 'ダイチスイム'))
    for _ in range(policy.SORTIE_CONFIRM_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
        assert mem['_records'][-1]['decision'] == 'situation_held'
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert [r['decision'] for r in mem['_records'][-2:]] == ['sortie_kit_mismatch', 'sortie_confirm']


def test_an_unreadable_sortie_confirmation_approves_once_then_cancels():
    """Owner 2026-11-10: an unreadable departure confirmation departs anyway.

    The first unreadable round presses the default (はい); a second round means
    the blind A did nothing, so the existing cancel path takes over.
    """
    mem = _c2_memory()
    screen = menu('sortie_confirm', ['うむッ!'], hand=False)
    for _ in range(policy.SORTIE_CONFIRM_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    blind = policy.deploy_step(screen, mem)
    assert blind[0] == policy.pad('a') and blind[-1] == policy.pad('a')
    assert mem['_records'][-1]['decision'] == 'sortie_confirm_blind_approve'
    for _ in range(policy.SORTIE_CONFIRM_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    assert policy.deploy_step(screen, mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders']['1-C2'] == 'failed' and _plan_region(mem)['active'] is None


def test_a_card_absent_from_the_panel_is_left_behind_after_bounded_readings():
    """g401 21:16: ダイチスイム was not on the panel and the sortie screen stayed open."""
    mem = _c2_memory()
    screen = measured_card_select(('イッテツーン', 'ブラッキー', 'フットバース', 'ノリウツール'),
                                  stocks=('11', '1', '1', '1'))
    mem['card_scroll'] = {'1-C2': policy.CARD_SCROLL_LIMIT}      # already scrolled for it
    mem['picked'] = ['ブラッキー']                                # the visible card goes first
    for _ in range(policy.CARD_MISS_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
        assert mem['_records'][-1]['decision'] == 'situation_held'
    assert policy.deploy_step(screen, mem) == []
    rec = mem['_records'][-1]
    assert rec['decision'] == 'card_dropped' and rec['dropped'] == ['ダイチスイム', 'ダイチスイム']
    assert rec['observed_metric']['complete_list'] is False      # 4 rows may hide more
    assert rec['deviation_reason'] == 'ダイチスイムを選べないため携行せずに出撃する'
    assert policy._deploy_cards(policy._order(mem), mem) == ['ブラッキー', 'フットバース']
    assert policy.deploy_step(screen, mem) == [policy.pad('down')]
    # 次の観測では、落とした札で空いた残り枠へ既存の強い札を残したまま追加する。
    assert policy._deploy_cards(policy._order(mem), mem) == ['ブラッキー', 'フットバース', 'ノリウツール']


def test_no_carry_slot_left_drops_every_remaining_card():
    mem = _c2_memory()
    mem['picked'] = ['ブラッキー']
    screen = measured_card_select(('ダイチスイム', 'ブラッキー'), stocks=('2', '1'), remaining='0')
    for _ in range(policy.CARD_MISS_LIMIT):
        policy.deploy_step(screen, mem)
    assert mem['_records'][-1]['dropped'] == ['ダイチスイム', 'ダイチスイム']
    assert policy._deploy_cards(policy._order(mem), mem) == ['ブラッキー']
    assert policy.deploy_step(screen, mem) == [policy.pad('b')]   # on to the sortie confirm


def test_boss_kit_is_never_dropped_while_a_card_may_be_hidden():
    # A full panel whose IDs end below クースカン(13)/ノリウツール(11) does not
    # prove them out of stock. Proven absence: test_hanjuku_boss_card_proven_absent.
    mem = memory()
    mem['card_scroll'] = {'1-B1': policy.CARD_SCROLL_LIMIT}
    screen = measured_card_select(('イッテツーン', 'ブラッキー', 'ダイチスイム', 'グリンボー'),
                                  stocks=('3', '1', '1', '1'))
    order = policy._order(mem)
    # Owner 2026-11-02 (切り札不足でも延期しない, #3201): unproven stock does
    # not defer the assault — each unselectable strict card is dropped after
    # its bounded hold and the sortie continues to the confirmation.
    for _ in range(policy.CARD_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    assert mem['card_drop']['1-B1'] == ['クースカン']
    for _ in range(policy.CARD_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    assert mem['card_drop']['1-B1'] == ['クースカン', 'ノリウツール']
    assert policy.deploy_step(screen, mem) == [policy.pad('b')]
    assert policy._deploy_cards(order, mem) == []
    assert _plan_region(mem)['active'] == '1-B1' and _plan_region(mem)['orders'][order['step']] == 'pending'


def test_a_boss_card_below_a_full_panel_is_reached_by_scrolling_after_visible_ones():
    """g421 13:27: クースカン (bought x4) was below the 4-row panel; the boss sortie held."""
    mem = memory()                                   # 1-B1: クースカン + ノリウツール
    panel = measured_card_select(('イッテツーン', 'ブラッキー', 'ダイチスイム', 'ノリウツール'),
                                 stocks=('11', '1', '1', '2'), selected=3)
    assert policy.deploy_step(panel, mem) == [policy.pad('a')]          # visible ノリウツール first
    assert mem['picked'] == ['ノリウツール']
    assert policy.deploy_step(panel, mem) == [policy.pad('down')]       # scroll for クースカン
    assert mem['_records'][-1]['decision'] == 'card_scroll'
    for _ in range(policy.CARD_SCROLL_LIMIT - 1):
        policy.deploy_step(panel, mem)
    assert policy.deploy_step(panel, mem) == []                          # bounded: boss kit holds


def test_picking_visible_card_resets_old_search_before_scrolling_to_required_card():
    mem = memory()
    mem['card_scroll'] = {'1-B1': policy.CARD_SCROLL_LIMIT, 'other': 2}
    panel = measured_card_select(('イッテツーン', 'ブラッキー', 'ダイチスイム', 'ノリウツール'),
                                 stocks=('11', '1', '1', '2'), selected=3)
    assert policy.deploy_step(panel, mem) == [policy.pad('a')]
    assert mem['card_scroll'] == {'other': 2}
    assert policy.deploy_step(panel, mem) == [policy.pad('down')]
    assert not mem.get('card_drop')


# These new-path tests use the already measured name/header cells. No game
# operation or arbitrary alternate-name override establishes the actor.
def actor_panel(screen, general):
    right = tuple(cell for line in screen.lines if line.y == 31 for cell in line.cells if cell[0] >= 136)
    screen.lines = [line for line in screen.lines if line.y != 31] + [
        TextLine(31, tuple((16 + 8*i, ch) for i, ch in enumerate(general))
                 + tuple((80 + 8*i, ch) for i, ch in enumerate('しょうぐん')) + right)]
    screen.text = ''.join(line.known for line in screen.lines)
    return screen


def selected_list(names, index=0):
    screen = menu('general_list', names)
    screen.hand = (122, 41 + index*16, 139, 53 + index*16)
    return screen


def test_hero_priority_full_boss_departure_keeps_real_actor_through_battle(monkeypatch):
    from docich.hanjuku_screen import Battle
    mem = memory()
    mem['tick'] = 100
    # The hero is visible and planned, but the existing cursor is on him.
    assert policy.deploy_step(selected_list(['どうし', 'ゼウス']), mem) == [policy.pad('down')]
    assert '1-B1' not in _plan_region(mem).get('sortie_general', {})
    assert policy.deploy_step(selected_list(['どうし', 'ゼウス'], 1), mem) == [policy.pad('a')]
    assert _plan_region(mem)['sortie_general']['1-B1'] == 'ゼウス'
    cards = ('クースカン', 'ノリウツール')
    assert policy.deploy_step(actor_panel(measured_card_select(cards), 'ゼウス'), mem) == [policy.pad('a')]
    assert policy.deploy_step(actor_panel(measured_card_select(cards, selected=1), 'ゼウス'), mem) == [policy.pad('a')]
    assert policy.deploy_step(actor_panel(measured_card_select(cards), 'ゼウス'), mem) == [policy.pad('b')]
    assert policy.deploy_step(actor_panel(measured_loaded_sortie(cards), 'ゼウス'), mem) == [policy.pad('a')]
    context = _plan_region(mem)['order_context']['1-B1']
    assert context['actual_general'] == 'ゼウス' and context['planned_general'] == 'どうし'
    assert context['observed_metric']['cards'] == list(cards)
    # Hot-load/adopted-plan bookkeeping cannot relabel the already confirmed
    # unit. Even a changed override must keep the selected companion.
    _plan_region(mem)['general_override']['1-B1'] = 'どうし'
    monkeypatch.setattr(policy, 'nav_step', lambda *args, **kwargs: 'arrived')
    assert policy.target_step(menu('map_target', []), mem, None) == [policy.pad('a')]
    commit_departure(mem)
    assert _sorties(mem)['1-B1']['general'] == _world(mem)['launched']['けっかい']['general'] == 'ゼウス'
    launch = mem['_records'][-1]
    assert launch['general'] == 'ゼウス' and launch['planned_general'] == 'どうし'
    message = Screen([], None, 'ゼウスしょうぐんがボスじょうにせめこんだ!!', kind='boss_attack_started')
    assert policy.message_step(message, mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert _plan_region(mem)['attack']['general'] == 'ゼウス' and _plan_region(mem)['attack']['step'] == '1-B1'
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 85), kind='battle')
    policy.battle_step(panel, mem); policy.battle_step(panel, mem)
    assert mem['battle']['ally'] == 'ゼウス' and mem['battle']['step'] == '1-B1'
    assert mem['battle']['strategy_variant'] == 'substitute_general'
    assert any(r['decision'] == 'battle_start' and r['ally'] == 'ゼウス' for r in mem['_records'])


@pytest.mark.parametrize('kind', ['card_select', 'sortie_confirm'])
def test_priority_selection_input_missing_never_relabels_actual_hero(kind):
    mem = memory()
    policy.deploy_step(selected_list(['どうし', 'ゼウス'], 1), mem)
    screen = measured_card_select() if kind == 'card_select' else measured_loaded_sortie(('クースカン', 'ノリウツール'))
    assert policy.deploy_step(actor_panel(screen, 'どうし'), mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['active'] is None and '1-B1' not in _plan_region(mem).get('sortie_general', {})
    assert not any(r['decision'] == 'sortie_confirm' for r in mem['_records'])
    assert mem['_records'][-1]['decision'] == 'sortie_actor_unconfirmed'


def test_priority_actor_unknown_is_bounded_and_does_not_issue_more_a():
    mem = memory()
    policy.deploy_step(selected_list(['ゼウス']), mem)
    screen = measured_card_select()
    screen.lines = [line for line in screen.lines if line.y != 31]
    for _ in range(2):
        assert policy.deploy_step(screen, mem) == []
    assert policy.deploy_step(screen, mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['active'] is None and not mem['sortie_actor_miss']


@pytest.mark.parametrize('words', [['どうし', 'ゼウス', 'ゼウス'], ['どうし', '未確認'],
                                   ['どうし', 'ゼウス' + UNKNOWN]])
def test_priority_rejects_duplicates_unknown_and_partial_names(words):
    mem = memory()
    assert policy.deploy_step(selected_list(words), mem) == []
    assert '1-B1' not in _plan_region(mem).get('sortie_general', {})


def test_busy_companion_does_not_force_a_substitute_or_remove_hero_guard():
    mem = memory()
    mem.update(tick=100, egg_uses={'どうし': 3},
               sorties={'elsewhere': {'general': 'ゼウス', 'target': 'ゴーメン', 'tick': 99, 'status': 'en_route'}})
    assert policy.deploy_step(selected_list(['どうし', 'ゼウス']), mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['active'] is None and '1-B1' not in _plan_region(mem).get('sortie_general', {})


def test_broken_or_depleted_hero_may_open_list_but_only_companion_can_commit():
    from docich import hanjuku_chart as chart
    boss = next(o for o in chart.orders(1) if o['step'] == '1-B1')
    mem = memory()
    mem.update(egg_uses={'どうし': 0}, house_eggs={'どうし': {'broken': True}},
               garrison={'スペンソニア': ['どうし', 'ゼウス']}, captured=list(chart.castles(1)))
    assert policy._ready(boss, mem)
    assert policy.deploy_step(selected_list(['どうし', 'ゼウス'], 1), mem) == [policy.pad('a')]
    assert _plan_region(mem)['sortie_general']['1-B1'] == 'ゼウス'
    assert not policy._boss_egg_depleted(boss, mem) and not policy._broken_hero_order(boss, mem)
    # Garrison memory did not prove a companion was actually selectable.
    other = memory()
    other.update(egg_uses={'どうし': 0}, house_eggs={'どうし': {'broken': True}},
                 garrison={'スペンソニア': ['どうし', 'ゼウス']})
    assert policy.deploy_step(selected_list(['どうし']), other) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(other).get('active') is None and not _plan_region(other).get('sortie_general')


def test_priority_keeps_single_defender_and_explicit_nonhero_chart_role():
    # Outside guard-free chapters 1/2/3/9, the retake guard still cancels a
    # singleton before selection.
    order = {'step': '4-retake', 'general': 'どうし', 'source': 'アルマムーン',
             'target': 'ミヒラギアン', 'purpose': 'retake', 'cards': [], 'after': None}
    mem = memory()
    mem.update(chapter=4, active='4-retake', orders={'4-retake': 'pending'},
               captured=['アルカ'], lost=['ミヒラギアン'],
               garrison={'アルマムーン': ['どうし'], 'アルカ': ['ゼウス']},
               chart_plan={'orders': [order]}, launched_orders={'4-retake': order})
    assert policy.deploy_step(selected_list(['どうし']), mem) == [policy.pad('b'), policy.pad('b')]
    assert mem['_records'][-1]['decision'] == 'sortie_held_source_defender'
    # The new rule is scoped to a planned hero, not every chart actor.
    mem = memory()
    mem.update(active='1-C1', orders={'1-C1': 'pending'})
    assert policy.deploy_step(selected_list(['ココット', 'ゼウス']), mem) == [policy.pad('a')]
    assert not _plan_region(mem).get('general_override')


def test_chart_source_companion_is_inspected_before_following_a_busy_hero():
    from docich import hanjuku_chart as chart
    boss = next(o for o in chart.orders(1) if o['step'] == '1-B1')
    mem = memory()
    mem.update(tick=100, captured=list(chart.castles(1)),
               garrison={'スペンソニア': ['ゼウス', 'ココット'], 'ゴーメン': ['どうし']},
               sorties={'other': {'general': 'どうし', 'target': 'ジョンリギ', 'tick': 99, 'status': 'en_route'}})
    _plan_region(mem)['orders'] = {o['step']: 'launched' for o in chart.orders(1)}
    _plan_region(mem)['orders']['1-B1'] = 'pending'
    assert policy.next_order(mem) == boss
    assert not _plan_region(mem).get('source_override')
    assert policy.deploy_step(selected_list(['ココット', 'ゼウス']), mem) == [policy.pad('a')]
    assert _plan_region(mem)['sortie_general']['1-B1'] == 'ココット'


def test_new_nonhero_selection_does_not_inherit_previous_sortie_actor():
    mem = memory()
    mem.update(active='1-C1', orders={'1-C1': 'pending'},
               order_context={'1-C1': {'actual_general': 'ゼウス'}},
               sortie_general={'1-C1': 'ゼウス'})
    assert policy.deploy_step(selected_list(['ココット', 'ゼウス']), mem) == [policy.pad('a')]
    from docich import hanjuku_chart as chart
    order = next(o for o in chart.orders(1) if o['step'] == '1-C1')
    assert policy._deploy_context(order, mem)['general'] == 'ココット'


def test_a_readable_actor_name_is_accepted_without_the_menu_label(monkeypatch=None):
    """g1163 2026-11-10: 7 sorties an hour were cancelled on label misses.

    The name is the strong evidence; the しょうぐん label's columns drift.
    """
    from docich.hanjuku.flows import deploy

    row = type('Row', (), {'y': 31,
                           'span': lambda self, a, b: ('ゼウス' if (a, b) == (16, 80) else '')})()
    screen = type('Screen', (), {'lines': [row], 'kind': 'general_list'})()
    mem = {'_records': [], '_run_identity': None,
           'sortie_general': {'A:x:M1': 'ゼウス'}}
    order = {'step': 'A:x:M1', 'general': 'ゼウス', 'source': 'あるまむーん',
             'source_probe': True}
    assert deploy._selected_actor_guard(screen, mem, order) is None


def test_a_one_character_ocr_slip_is_the_intended_actor():
    """g1163 2026-11-10 01:09-01:30: every ポセイドン sortie was cancelled.

    OCR read the sortie screen's ポセイドン as ホセイドン (and ポ??ドン); the
    observed text is not a known general, so one bad character is a read error.
    """
    from docich.hanjuku.flows import deploy

    assert deploy._actor_name_slip('ホセイドン', 'ポセイドン') is True
    from docich.hanjuku.os_layer.font import UNKNOWN
    assert deploy._actor_name_slip('ポ' + UNKNOWN * 2 + 'ドン', 'ポセイドン') is True
    # A real general is never a slip, and an unrelated name is not either.
    assert deploy._actor_name_slip('ゼウス', 'ポセイドン') is False
    assert deploy._actor_name_slip('アテナ', 'アテナ') is False


def test_an_unreadable_name_goes_through_the_slip_rule():
    """ポセイドン's name read as ポ??ドン for 26 minutes of retries (v604)."""
    from docich.hanjuku.flows import deploy

    from docich.hanjuku.os_layer.font import UNKNOWN
    assert deploy._actor_name_slip('ポ' + UNKNOWN * 2 + 'ドン', 'ポセイドン') is True
    assert deploy._actor_name_slip('ホセイドン', 'ポセイドン') is True


def test_the_slip_record_does_not_pass_general_twice():
    """v604 crashed every actor observation: _deploy_context already has general.

    docich decision_log._record() raised TypeError (duplicate 'general') and the
    brain exited with code 2 on every observation (g1163 2026-11-10 02:0x).
    """
    import inspect

    from docich.hanjuku.flows import deploy

    source = inspect.getsource(deploy._selected_actor_guard)
    slip = source.split("sortie_actor_ocr_slip", 1)[1].split("return None", 1)[0]
    assert "general=selected" not in slip


def test_a_short_name_with_unreadable_characters_is_the_actor():
    """キール read as キ?? cancelled every キール sortie (2026-11-10 02:1x)."""
    from docich.hanjuku.flows import deploy
    from docich.hanjuku.os_layer.font import UNKNOWN

    assert deploy._actor_name_slip('キ' + UNKNOWN * 2, 'キール') is True
    # A different readable character still fails, and so does a real general.
    assert deploy._actor_name_slip('ヒ' + UNKNOWN * 2, 'キール') is False
    # A readable, different real general is never a slip.
    assert deploy._actor_name_slip('ゼウス', 'キール') is False


def test_a_different_general_may_depart_for_an_ordinary_castle():
    """Owner 2026-11-10: 計画と違う将軍でもかわりを出撃OK（通常城のみ）。"""
    from docich.hanjuku.flows import deploy

    row = type('Row', (), {'y': 31,
                           'span': lambda self, a, b: ('アテナ' if (a, b) == (16, 80) else '')})()
    screen = type('Screen', (), {'lines': [row], 'kind': 'card_select'})()
    # Multi-step mem in the migrated layout: the other steps' cached actors
    # must survive the substitute write (#3918: a flat write used to replace
    # the whole plan sortie_general dict on the next _plan_region call).
    mem = {'_records': [], '_run_identity': None,
           'plan': {'sortie_general': {'A:x:M1': 'ゼウス',
                                       'A:x:M2': 'キッシュ',
                                       'A:x:M3': 'ポセイドン'}}}
    order = {'step': 'A:x:M1', 'general': 'ゼウス', 'source': 'あるまむーん',
             'target': 'ゴーメン', 'source_probe': True}
    assert deploy._selected_actor_guard(screen, mem, order) is None
    assert _plan_region(mem)['sortie_general'] == {'A:x:M1': 'アテナ',
                                                  'A:x:M2': 'キッシュ',
                                                  'A:x:M3': 'ポセイドン'}
    assert any(r['decision'] == 'sortie_actor_substituted' for r in mem['_records'])


def test_a_card_missing_from_the_price_table_still_leaves_the_panel_readable():
    """ゲンゴナイト/ライチスイム rejected the whole きりふだ panel (v613).

    g1163 2026-11-10 04:52: five holds then a cancel while ゲンゴナイト was on
    screen. The row is read; the card is never selected by name.
    """
    from docich.hanjuku.os_layer import readers

    assert 'ゲンゴナイト' in readers.ALL_CARD_NAMES
    assert 'ゲンゴナイト' not in readers.reference.CARD_IDS
    assert 'ライチスイム' in readers.ALL_CARD_NAMES


def test_one_missing_glyph_in_the_description_still_reads_the_panel():
    """'バトルよ' + 'のきりふだです' (う missing) rejected the panel (v621).

    g1163 2026-11-10 07:4x: 15 card-list holds an hour from this dropout alone.
    """
    screen = measured_card_select(selected=3)
    from docich.hanjuku.os_layer.font import TextLine
    screen.lines = [TextLine(y=l.y, cells=tuple((x, ch) for x, ch in l.cells if not (l.y == 127 and x == 168)))
                    for l in screen.lines]
    inventory = policy._measured_card_select(screen)
    assert inventory is not None and len(inventory['rows']) == 4
