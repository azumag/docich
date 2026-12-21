"""Duel (はたしあい) decline guard: funds, army size and strong opponents.

Synthetic native glyphs/cursors only; no game or input transport is involved.

Covered rules (owner 2026-11-25 + insurance 2026-12-15):
- gold >= 500G -> decline_duel_funded
- generals >= 20 -> decline_duel_army
- opponent combat >= hero combat (14) -> decline_duel_strong_opponent
- chapter 7 or later -> decline_duel_chapter7
- betrayal (うらぎ) has no choice and is never a decline target
- a monthly owner (month_sub / month_exit / merchant confirm) must not
  swallow the duel yes/no and answer うむッ! on its own.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_policy as policy
from docich.hanjuku.state.regions import flow as _flow, world as _world
from docich.hanjuku.flows.prompts import (_duel_generals, _duel_gold, _duel_opponent,
                                         DUEL_DECLINE_GOLD, DUEL_DECLINE_GENERALS,
                                         DUEL_HERO_COMBAT)
from docich.hanjuku.identity import run_identity
from docich.hanjuku.os_layer.font import UNKNOWN, TextLine
from docich.hanjuku.os_layer.readers import _duel_named_opponent, _is_duel_prompt
from docich.hanjuku.os_layer.roster import LAST_COMPLETE_KEY, PENDING_JOINS_KEY
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku_bot import NO_INPUT_HOLD_MAX, decide
from docich.hanjuku_screen import Battle, parse
from test_hanjuku_chart_bot import Canvas, GREEN
from test_hanjuku_month_foreground import monthly_canvas, monthly_memory

IDENT = {'game': 'hanjuku-hero', 'runtime_id': 'run-1', 'generation': 1, 'lease_id': 'lease-1'}
OTHER_IDENT = {'game': 'hanjuku-hero', 'runtime_id': 'run-2', 'generation': 2, 'lease_id': 'lease-2'}


def _line(y, x, word):
    return TextLine(y, tuple((x + 8 * i, ch) for i, ch in enumerate(word)))


def yes_no_screen(prompt_text, *, opponent_text=None, hand=(162, 177, 180, 190),
                  header=None, extra_lines=()):
    """Synthetic yes/no screen: dialog y>=120 lines, choices at 183/199."""
    lines = list(extra_lines)
    if opponent_text is not None:
        lines.append(_line(151, 24, opponent_text))
    lines.append(_line(167, 24, prompt_text))
    lines.append(_line(183, 184, 'うむッ!'))
    lines.append(_line(199, 184, 'いかんッ!'))
    text = '\n'.join(line.text for line in lines)
    return Screen(lines, hand, text, header=header, kind='yes_no')


def duel_canvas(gold=100, *, background=False, cursor='accept',
                prompt='いって ごあいて ねがえぬか?', opponent=None,
                both_choices=True, extra_text=None):
    canvas = monthly_canvas() if background else Canvas((50, 30, 10))
    for y in range(0, 32):
        for x in range(256):
            canvas.put(x, y, (50, 30, 10))
    if gold is not None:
        canvas.text(16, 15, f'2ねん11のつき{gold}G')
    for y in range(128, 207):
        for x in range(18, 236):
            canvas.put(x, y, GREEN)
    if extra_text is not None:
        canvas.text(24, 135, extra_text)
    if opponent is not None:
        canvas.text(24, 151, opponent)
    canvas.text(24, 167, prompt)
    canvas.text(184, 183, 'うむッ!')
    if both_choices:
        canvas.text(184, 199, 'いかんッ!')
    if cursor in ('accept', 'ambiguous'):
        canvas.hand(162, 177)
    if cursor in ('decline', 'ambiguous'):
        canvas.hand(162, 193)
    return canvas.frame()


def counted_mem(count, *, chapter=1, now=100, count_tick=95, scope_chapter=1,
                identity=IDENT, counted_identity=IDENT, scope_month='2-11'):
    return {'chapter': chapter, 'tick': now, '_run_identity': identity,
            'country_general_count': {
                'count': count, 'identity': (run_identity(counted_identity)
                                             if counted_identity is not None else None),
                'scope': [scope_chapter, scope_month], 'tick': count_tick}}


def roster_mem(names, *, chapter=3, now=100, pending=(), identity=IDENT,
               rec_identity=IDENT, rec_chapter=None, rec_tick=95, schema=1, complete=True):
    mem = {'chapter': chapter, 'tick': now, '_run_identity': identity,
           LAST_COMPLETE_KEY: {
               'schema': schema, 'identity': run_identity(rec_identity),
               'chapter': chapter if rec_chapter is None else rec_chapter,
               'tick': rec_tick, 'complete': complete, 'names': list(names)}}
    if pending is not None:
        mem[PENDING_JOINS_KEY] = list(pending)
    return mem


def variant_of(mem):
    record = mem['_records'][-1]
    return record['strategy_variant'], record


# ---------------------------------------------------------------- prompt tokens

@pytest.mark.parametrize('text', [
    'ごあいてねがえぬか?', 'はたしあいをして', 'ぶげいしゃのちょうせん',
    'いっきうちだ!', 'ご あいて', 'はたし あい', ' ごあいて ',
])
def test_duel_prompt_tokens(text):
    assert _is_duel_prompt(text) is True


@pytest.mark.parametrize('text', [
    'うらぎりもの', 'よろしいですかな?', 'しょうぐんをぼしゅうしますか?',
    '', None, 'うむッ!いかんッ!',
])
def test_duel_prompt_rejects_non_duel(text):
    assert _is_duel_prompt(text) is False


# ------------------------------------------------------------------ opponent name

@pytest.mark.parametrize('text,expected', [
    ('ポセイドン', 'ポセイドン'),
    ('せっしゃ ポセイドン ぶげいしゃ', 'ポセイドン'),
    ('ポセイトン', 'ポセイドン'),               # dakuten dropped, 4+ chars
    ('ラ ターシュ', 'ラ ターシュ'),
    ('ラターシュ', 'ラ ターシュ'),
    ('ラ\u3000ターシュ', 'ラ ターシュ'),
    ('ゼウス', 'ゼウス'),
    ('ギー', 'ギー'),
    ('ジン', 'ジン'),
    ('じゅうじキー', None),
    ('エンジン', None),
    ('カインド', None),
    ('どうし', None),
    ('しゅじんこう', None),
    ('だいじん', None),
    ('\ufffdギー', None),
    ('ポセイドンとゼウス', None),               # two names at once
    ('ポセイドン ゼウス', None),
    ('', None),
])
def test_duel_named_opponent(text, expected):
    assert _duel_named_opponent(text) == expected


def test_duel_named_opponent_two_names_in_separate_segments():
    screen = yes_no_screen('はたしあいか?', opponent_text='ポセイドン',
                           extra_lines=(_line(159, 24, 'ゼウス'),))
    assert _duel_named_opponent(screen) is None


def test_duel_named_opponent_ignores_header_area():
    screen = Screen([_line(15, 16, 'ポセイドン'), _line(167, 24, 'ごあいてねがえぬか?')],
                    None, 'ポセイドンごあいてねがえぬか?', kind='yes_no')
    # Dialog segments come from y>=120 lines; only the prompt line remains.
    assert _duel_named_opponent(screen) is None


# ------------------------------------------------------------------------ gold

@pytest.mark.parametrize('header_gold,mem_gold,expected', [
    (499, 9999, (499, 'header')),
    (500, None, (500, 'header')),
    (501, None, (501, 'header')),
    (0, 600, (0, 'header')),                     # header wins even when poor
    (None, 600, (600, 'mem')),
    ('missing', 600, (600, 'mem')),
    (True, 600, (600, 'mem')),                   # bool header rejected -> mem
    (500.0, 600, (600, 'mem')),
    ('600', 600, (600, 'mem')),
    (-1, 600, (600, 'mem')),
    (True, None, (None, None)),
    (500.0, None, (None, None)),
    ('600', None, (None, None)),
    (-500, None, (None, None)),
    (None, True, (None, None)),
    (None, 500.0, (None, None)),
    (None, -1, (None, None)),
    (None, '600', (None, None)),
])
def test_duel_gold_sources(header_gold, mem_gold, expected):
    header = None if header_gold == 'missing' else {'gold': header_gold}
    screen = Screen([], None, '', header=header, kind='yes_no')
    mem = {} if mem_gold is None else {'gold': mem_gold}
    assert _duel_gold(screen, mem) == expected


@pytest.mark.parametrize('gold,expected_variant,expected_choice', [
    (499, 'accept_duel', 'うむッ!'),
    (500, 'decline_duel_funded', 'いかんッ!'),
    (501, 'decline_duel_funded', 'いかんッ!'),
])
def test_gold_boundary_in_yes_no(gold, expected_variant, expected_choice):
    mem = {}
    screen = yes_no_screen('はたしあいか?', header={'gold': gold})
    policy.yes_no_step(screen, mem)
    variant, record = variant_of(mem)
    assert variant == expected_variant
    assert record['choice'] == expected_choice
    assert record['observed_metric']['gold'] == gold
    assert record['observed_metric']['gold_source'] == 'header'


@pytest.mark.parametrize('chapter,expected_variant,expected_choice', [
    (6, 'accept_duel', 'うむッ!'),
    (7, 'decline_duel_chapter7', 'いかんッ!'),
    (9, 'decline_duel_chapter7', 'いかんッ!'),
    (None, 'accept_duel', 'うむッ!'),
])
def test_chapter_seven_and_later_always_decline_duels(chapter, expected_variant, expected_choice):
    mem = {} if chapter is None else {'chapter': chapter}
    if type(chapter) is int and chapter >= 7:
        mem['duel_event'] = {'opponent': 'ポセイドン'}
    screen = yes_no_screen('はたしあいか?', header={'gold': 100})
    policy.yes_no_step(screen, mem)
    variant, record = variant_of(mem)
    assert variant == expected_variant
    assert record['choice'] == expected_choice
    assert record['observed_metric']['chapter'] == chapter
    if variant == 'decline_duel_chapter7':
        assert 'duel_event' not in mem


def test_chapter7_uses_the_fresh_duel_event_when_the_confirmation_text_is_degraded():
    # 実画面の確認文は選択行だけ残り、果たし合い固有語が欠けることがある。
    # 直前の挑戦文が同じ章・run内で観測済みなら、未分類の既定承諾へ落とさない。
    mem = {'chapter': 7, 'tick': 100, '_run_identity': IDENT}
    policy.note_duel_event(_duel_text_screen('せっしゃ ゼウス ぶげいしゃです',
                                              opponent_line='せっしゃ ゼウス'), mem)
    mem['tick'] = 120
    screen = yes_no_screen('よろしいですかな?', header={'gold': 100})

    policy.yes_no_step(screen, mem)
    variant, record = variant_of(mem)
    assert variant == 'decline_duel_chapter7'
    assert record['choice'] == 'いかんッ!'
    assert record['observed_metric']['event_context'] is True
    assert 'duel_event' not in mem


@pytest.mark.parametrize('mutate', ['stale', 'foreign_chapter', 'foreign_identity', 'betrayal'])
def test_degraded_confirmation_without_a_fresh_duel_event_stays_unclassified(mutate):
    mem = {'chapter': 7, 'tick': 100, '_run_identity': IDENT}
    policy.note_duel_event(_duel_text_screen('せっしゃ ゼウス ぶげいしゃです',
                                              opponent_line='せっしゃ ゼウス'), mem)
    if mutate == 'stale':
        mem['tick'] = 100 + policy.DUEL_EVENT_WINDOW + 1
    elif mutate == 'foreign_chapter':
        mem['tick'] = 120
        mem['chapter'] = 8
    elif mutate == 'foreign_identity':
        mem['tick'] = 120
        mem['_run_identity'] = OTHER_IDENT
    else:
        mem['tick'] = 120
        mem['duel_event']['betrayal'] = True
    screen = yes_no_screen('よろしいですかな?', header={'gold': 100})

    policy.yes_no_step(screen, mem)
    variant, _ = variant_of(mem)
    assert variant == 'unclassified_prompt', mutate


def test_gold_mem_fallback_and_header_priority_in_yes_no():
    mem = {'gold': 600}
    policy.yes_no_step(yes_no_screen('ごあいてか?', header=None), mem)
    variant, record = variant_of(mem)
    assert variant == 'decline_duel_funded'
    assert record['observed_metric']['gold_source'] == 'mem'

    mem = {'gold': 600}
    policy.yes_no_step(yes_no_screen('ごあいてか?', header={'gold': None}), mem)
    variant, record = variant_of(mem)
    assert variant == 'decline_duel_funded'
    assert record['observed_metric']['gold_source'] == 'mem'

    mem = {'gold': 600}
    policy.yes_no_step(yes_no_screen('ごあいてか?', header={'gold': 100}), mem)
    variant, record = variant_of(mem)
    assert variant == 'accept_duel'
    assert record['observed_metric']['gold'] == 100
    assert record['observed_metric']['gold_source'] == 'header'


# --------------------------------------------------------------------- generals

@pytest.mark.parametrize('count,expected', [(19, (19, 'country_general_count')),
                                            (20, (20, 'country_general_count')),
                                            (21, (21, 'country_general_count'))])
def test_country_count_boundaries(count, expected):
    assert _duel_generals(counted_mem(count)) == expected


def test_country_count_minimal_dict_compat():
    # Existing chart-bot test shape: no chapter/identity/tick/scope at all.
    assert _duel_generals({'country_general_count': {'count': 20}}) == (20, 'country_general_count')


def test_country_count_same_chapter_other_month_ok():
    assert _duel_generals(counted_mem(20, scope_month='2-12')) == (20, 'country_general_count')


@pytest.mark.parametrize('mem', [
    counted_mem(20, scope_chapter=2),                       # different chapter
    counted_mem(20, counted_identity=OTHER_IDENT),          # different identity
    counted_mem(20, count_tick=101),                        # future tick
    counted_mem(20, count_tick=-1),
    counted_mem(33),
    counted_mem(-1),
    counted_mem(True),
    counted_mem(20.0),
    {'chapter': 1, 'tick': 100, '_run_identity': IDENT,
     'country_general_count': {'count': 20}},               # chapter known, scope missing
    {'_run_identity': IDENT,
     'country_general_count': {'count': 20, 'identity': None}},  # identity present but run known? no: counted None vs cur dict -> NG
])
def test_country_count_rejections(mem):
    assert _duel_generals(mem) == (None, None)


def test_country_count_identity_none_run_unknown():
    mem = {'country_general_count': {'count': 20, 'identity': IDENT}}
    assert _duel_generals(mem) == (None, None)
    mem = {'country_general_count': {'count': 20, 'identity': None}}
    assert _duel_generals(mem) == (20, 'country_general_count')


def test_country_count_tick_rules_when_now_unknown():
    mem = {'country_general_count': {'count': 20, 'tick': 5}}
    assert _duel_generals(mem) == (20, 'country_general_count')
    mem = {'country_general_count': {'count': 20, 'tick': -1}}
    assert _duel_generals(mem) == (None, None)
    mem = counted_mem(20, now='now')
    mem['country_general_count']['tick'] = 95
    assert _duel_generals(mem) == (20, 'country_general_count')


def test_roster_last_complete_count_and_pending_joins():
    names = [f'名簿{i}' for i in range(19)]
    mem = roster_mem(names, pending=['新人1', '新人2'])
    assert _duel_generals(mem) == (21, 'roster_last_complete')
    # Duplicate pending joins do not double count.
    mem = roster_mem(names + ['新人1'], pending=['新人1', '新人2'])
    assert _duel_generals(mem) == (21, 'roster_last_complete')
    # Invalid pending entries are ignored, valid ones still count.
    mem = roster_mem(names, pending=['新人1', '新人2', UNKNOWN, '', 3, 'x' * 33])
    assert _duel_generals(mem) == (21, 'roster_last_complete')
    # Cap at MAX_GENERALS.
    mem = roster_mem([f'名簿{i}' for i in range(32)], pending=['新人1', '新人2'])
    assert _duel_generals(mem) == (32, 'roster_last_complete')


@pytest.mark.parametrize('mem', [
    roster_mem([f'名簿{i}' for i in range(20)], complete=False),
    roster_mem([f'名簿{i}' for i in range(20)], schema=2),
    roster_mem([f'名簿{i}' for i in range(20)], schema='1'),
    roster_mem([f'名簿{i}' for i in range(20)], rec_chapter=4),
    roster_mem([f'名簿{i}' for i in range(20)], rec_identity=OTHER_IDENT),
    roster_mem([f'名簿{i}' for i in range(20)], rec_tick=101),
    roster_mem([f'名簿{i}' for i in range(20)], rec_tick=-1),
    roster_mem(['名簿0', '名簿0'] + [f'名簿{i}' for i in range(18)]),  # duplicate
    roster_mem([f'名簿{i}' for i in range(19)] + [f'悪い{UNKNOWN}名']),
    roster_mem([]),
    roster_mem([f'名簿{i}' for i in range(33)]),
    # roster source needs a known run identity and chapter
    {LAST_COMPLETE_KEY: {'schema': 1, 'identity': IDENT, 'chapter': 3, 'tick': 1,
                         'complete': True, 'names': [f'名簿{i}' for i in range(20)]}},
])
def test_roster_last_complete_rejections(mem):
    assert _duel_generals(mem) == (None, None)


def test_generals_do_not_use_army_count_owned_or_garrison():
    mem = {'army_count_owned': 25}
    _world(mem)['garrison'] = {'城': [f'駐留{i}' for i in range(25)]}
    assert _duel_generals(mem) == (None, None)


def test_country_count_primary_wins_over_roster():
    mem = counted_mem(10)
    mem[PENDING_JOINS_KEY] = []
    mem[LAST_COMPLETE_KEY] = {'schema': 1, 'identity': run_identity(IDENT), 'chapter': 1,
                              'tick': 90, 'complete': True,
                              'names': [f'名簿{i}' for i in range(25)]}
    assert _duel_generals(mem) == (10, 'country_general_count')


@pytest.mark.parametrize('count,variant', [(19, 'accept_duel'), (20, 'decline_duel_army'),
                                           (21, 'decline_duel_army')])
def test_generals_boundary_in_yes_no(count, variant):
    mem = counted_mem(count)
    policy.yes_no_step(yes_no_screen('ごあいてか?', header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == variant
    assert record['observed_metric']['generals'] == count
    assert record['observed_metric']['generals_source'] == 'country_general_count'


def test_roster_generals_in_yes_no():
    mem = roster_mem([f'名簿{i}' for i in range(19)], pending=['新人1', '新人2'])
    policy.yes_no_step(yes_no_screen('ごあいてか?', header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == 'decline_duel_army'
    assert record['observed_metric']['generals'] == 21
    assert record['observed_metric']['generals_source'] == 'roster_last_complete'


# ----------------------------------------------------------------- strong opponent

def test_hero_combat_floor_is_fourteen():
    assert DUEL_HERO_COMBAT == 14


@pytest.mark.parametrize('name,combat', [
    ('アポロン', 14), ('ギー', 14), ('ラ ターシュ', 14), ('ラターシュ', 14),
    ('ポセイドン', 15), ('ポセイトン', 15), ('カシス', 15), ('ジン', 15),
    ('カイン', 15), ('カミュ', 15),
])
def test_strong_opponents_are_declined(name, combat):
    mem = {}
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text=name,
                                     header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == 'decline_duel_strong_opponent'
    assert record['choice'] == 'いかんッ!'
    metric = record['observed_metric']
    assert metric['opponent_combat'] == combat
    assert metric['hero_combat'] == 14
    assert metric['opponent_source'] == 'screen'


def test_weaker_opponent_is_accepted_with_combat_read():
    mem = {}
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text='ゼウス',
                                     header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == 'accept_duel'
    assert record['observed_metric']['opponent'] == 'ゼウス'
    assert record['observed_metric']['opponent_combat'] == 13
    assert record['observed_metric']['opponent_read'] is True


@pytest.mark.parametrize('text', [
    'じゅうじキー', 'キール', 'マラスキーノ', 'エンジン', 'カインド',
    'どうし', 'しゅじんこう', 'だいじん', f'{UNKNOWN}ギー',
])
def test_false_positive_names_do_not_decline(text):
    mem = {}
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text=text,
                                     header={'gold': 100}), mem)
    seen, _ = variant_of(mem)
    assert seen == 'accept_duel'


def test_two_named_generals_do_not_decline():
    mem = {}
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text='ポセイドンとゼウス',
                                     header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == 'accept_duel'
    assert record['observed_metric']['opponent'] is None


def test_mixed_exact_and_folded_names_are_ambiguous():
    mem = {}
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text='ゼウスとポセイトン',
                                     header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == 'accept_duel'
    assert record['observed_metric']['opponent'] is None


def test_unknown_opponent_fails_open():
    mem = {}
    policy.yes_no_step(yes_no_screen('ごあいてねがえぬか?', header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == 'accept_duel'
    assert record['observed_metric']['opponent'] is None
    assert record['observed_metric']['opponent_combat'] is None
    assert record['observed_metric']['opponent_read'] is False


def test_betrayal_wording_is_not_a_duel_prompt_in_yes_no():
    mem = {}
    policy.yes_no_step(yes_no_screen('うらぎりものが あらわれた', header={'gold': 9999}), mem)
    seen, _ = variant_of(mem)
    assert seen != 'decline_duel_funded'
    assert seen == 'unclassified_prompt'


# --------------------------------------------------------------------- priority

def test_duel_priority_funded_then_army_then_strong():
    # funded beats army and strong
    mem = counted_mem(20)
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text='ポセイドン',
                                     header={'gold': 600}), mem)
    seen, record = variant_of(mem)
    assert seen == 'decline_duel_funded'
    assert record['observed_metric']['generals'] == 20
    assert record['observed_metric']['opponent'] == 'ポセイドン'

    # army beats strong
    mem = counted_mem(20)
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text='ポセイドン',
                                     header={'gold': 100}), mem)
    seen, _ = variant_of(mem)
    assert seen == 'decline_duel_army'

    # strong alone
    mem = counted_mem(10)
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text='ポセイドン',
                                     header={'gold': 100}), mem)
    seen, _ = variant_of(mem)
    assert seen == 'decline_duel_strong_opponent'

    # weak opponent accepted
    mem = counted_mem(10)
    policy.yes_no_step(yes_no_screen('はたしあいか?', opponent_text='ゼウス',
                                     header={'gold': 100}), mem)
    seen, _ = variant_of(mem)
    assert seen == 'accept_duel'

    # unknown opponent accepted (fail-open)
    mem = counted_mem(10)
    policy.yes_no_step(yes_no_screen('はたしあいか?', header={'gold': 100}), mem)
    seen, _ = variant_of(mem)
    assert seen == 'accept_duel'


# ------------------------------------------------------- note_duel_event carry-over

def _duel_text_screen(text, *, opponent_line=None):
    lines = []
    if opponent_line is not None:
        lines.append(_line(151, 24, opponent_line))
    return Screen(lines, None, text, kind='text')


def test_note_duel_event_records_named_opponent():
    mem = {'chapter': 1, 'tick': 100, '_run_identity': IDENT}
    policy.note_duel_event(_duel_text_screen('せっしゃ ポセイドン ぶげいしゃです',
                                              opponent_line='せっしゃ ポセイドン'), mem)
    event = mem['duel_event']
    assert event['tick'] == 100 and event['text']
    assert event['opponent'] == 'ポセイドン'
    assert event['opponent_tick'] == 100
    assert event['chapter'] == 1
    assert event['identity'] == run_identity(IDENT)


def test_note_duel_event_carryover_keeps_original_opponent_tick():
    mem = {'chapter': 1, 'tick': 100, '_run_identity': IDENT}
    policy.note_duel_event(_duel_text_screen('せっしゃ ポセイドン ぶげいしゃです',
                                              opponent_line='せっしゃ ポセイドン'), mem)
    mem['tick'] = 130
    policy.note_duel_event(_duel_text_screen('ごあいてねがえぬか?'), mem)
    assert mem['duel_event']['opponent'] == 'ポセイドン'
    assert mem['duel_event']['opponent_tick'] == 100
    assert mem['duel_event']['tick'] == 130


@pytest.mark.parametrize('age,chapter,identity,betrayal_text', [
    (41, 1, IDENT, False),      # older than DUEL_EVENT_WINDOW
    (10, 2, IDENT, False),      # different chapter
    (10, 1, OTHER_IDENT, False),  # different identity
    (10, 1, IDENT, True),       # betrayal in between carries no opponent
])
def test_note_duel_event_carryover_rejections(age, chapter, identity, betrayal_text):
    mem = {'chapter': 1, 'tick': 100, '_run_identity': IDENT}
    policy.note_duel_event(_duel_text_screen('せっしゃ ポセイドン ぶげいしゃです',
                                              opponent_line='せっしゃ ポセイドン'), mem)
    mem['tick'] = 100 + age
    mem['chapter'] = chapter
    mem['_run_identity'] = identity
    text = 'うらぎりものだ ごあいてか?' if betrayal_text else 'ごあいてねがえぬか?'
    policy.note_duel_event(_duel_text_screen(text), mem)
    assert 'opponent' not in mem['duel_event']
    if betrayal_text:
        assert mem['duel_event'].get('betrayal') is True
        # and the prompts-side guard also refuses a betrayal event
        assert _duel_opponent(yes_no_screen('ごあいてか?'), mem) == (None, None, None)


def test_note_duel_event_betrayal_never_names_opponent():
    mem = {'chapter': 1, 'tick': 100, '_run_identity': IDENT}
    policy.note_duel_event(_duel_text_screen('ポセイドンが うらぎった',
                                              opponent_line='ポセイドンが'), mem)
    assert mem['duel_event'].get('betrayal') is True
    assert 'opponent' not in mem['duel_event']


def test_duel_event_opponent_used_by_yes_no_and_consumed_on_decline():
    mem = {'chapter': 1, 'tick': 100, '_run_identity': IDENT, 'gold': 100}
    policy.note_duel_event(_duel_text_screen('せっしゃ ポセイドン ぶげいしゃです',
                                              opponent_line='せっしゃ ポセイドン'), mem)
    policy.yes_no_step(yes_no_screen('ごあいてねがえぬか?', header={'gold': 100}), mem)
    seen, record = variant_of(mem)
    assert seen == 'decline_duel_strong_opponent'
    assert record['observed_metric']['opponent'] == 'ポセイドン'
    assert record['observed_metric']['opponent_source'] == 'duel_event'
    assert 'duel_event' not in mem


def test_accept_duel_keeps_event_and_battle_binds_it():
    mem = {'chapter': 1, 'tick': 100, '_run_identity': IDENT, 'gold': 100}
    policy.note_duel_event(_duel_text_screen('せっしゃ ゼウス ぶげいしゃです',
                                              opponent_line='せっしゃ ゼウス'), mem)
    policy.yes_no_step(yes_no_screen('ごあいてねがえぬか?', header={'gold': 100}), mem)
    seen, _ = variant_of(mem)
    assert seen == 'accept_duel'
    assert 'duel_event' in mem
    screen = Screen(lines=[], hand=None, text='', kind='battle',
                    battle=Battle('キッシュ', 40, 'どうし', 90))
    for _ in range(3):
        mem['tick'] = int(mem.get('tick') or 0) + 1
        policy.battle_step(screen, mem)
    assert mem['battle'].get('event_duel') is True


def test_duel_event_stale_or_foreign_chapter_not_used_by_prompts():
    for mutate in ('window', 'chapter', 'identity'):
        mem = {'chapter': 1, 'tick': 100, '_run_identity': IDENT, 'gold': 100}
        policy.note_duel_event(_duel_text_screen('せっしゃ ポセイドン ぶげいしゃです',
                                                  opponent_line='せっしゃ ポセイドン'), mem)
        if mutate == 'window':
            mem['tick'] = 100 + policy.DUEL_EVENT_WINDOW + 1
        elif mutate == 'chapter':
            mem['chapter'] = 2
            mem['tick'] = 110
        else:
            mem['_run_identity'] = OTHER_IDENT
            mem['tick'] = 110
        policy.yes_no_step(yes_no_screen('ごあいてねがえぬか?', header={'gold': 100}), mem)
        seen, _ = variant_of(mem)
        assert seen == 'accept_duel', mutate


# ----------------------------------------------- decide(): monthly owner cannot steal

def duel_state(owner, *, generals=None):
    mem = monthly_memory()
    mem['tick'] = 100
    mem['gold'] = 100
    mem['shop'] = {'key': '2-11', 'egg': 'done', 'items': [],
                   'merchant_done': True, 'soldiers': 0, 'soldiers_done': True}
    if generals is not None:
        mem['country_general_count'] = counted_mem(generals)['country_general_count']
    if owner in ('recruit', 'egg', 'chikujou'):
        _flow(mem)['month_sub'] = {'kind': owner, 'gold_before': 59, 'presses': 0,
                                   'key': '2-11', 'left_menu': True}
    elif owner == 'month_exit':
        mem['month_exit'] = True
    elif owner == 'month_merchant_confirm':
        mem['month_merchant_confirm'] = True
    return {'policy': mem}


def move_confirm(direction):
    return [policy.pad(direction), {'type': 'wait', 'ms': policy.MENU_NAV_RELEASE_MS},
            policy.pad('a')]


CONDITIONS = {
    'funded': dict(frame=lambda bg: duel_canvas(600, background=bg),
                   variant='decline_duel_funded', generals=None),
    'army': dict(frame=lambda bg: duel_canvas(100, background=bg),
                 variant='decline_duel_army', generals=20),
    'strong': dict(frame=lambda bg: duel_canvas(100, background=bg, opponent='ポセイドン'),
                   variant='decline_duel_strong_opponent', generals=None),
    'accept': dict(frame=lambda bg: duel_canvas(100, background=bg, opponent='ゼウス'),
                   variant='accept_duel', generals=10),
}


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('owner', [None, 'recruit', 'egg', 'chikujou',
                                   'month_exit', 'month_merchant_confirm'])
@pytest.mark.parametrize('condition', ['funded', 'army', 'strong', 'accept'])
def test_decide_duel_overrides_monthly_owner(background, owner, condition):
    spec = CONDITIONS[condition]
    frame = spec['frame'](background)
    actions, state = decide(frame, duel_state(owner, generals=spec['generals']),
                            run_identity=IDENT)
    mem = state['policy']
    expected_choice = 'うむッ!' if spec['variant'] == 'accept_duel' else 'いかんッ!'
    assert actions == ([policy.pad('a')] if expected_choice == 'うむッ!'
                       else move_confirm('down'))
    records = [r for r in state['_records'] if r.get('strategy_variant') == spec['variant']]
    assert len(records) == 1, (condition, owner, background, state['_records'])
    assert records[0]['choice'] == expected_choice
    decisions = {r['decision'] for r in state['_records']}
    assert not ({'month_sub_step', 'month_confirm', 'month_yes_no_confirm'} & decisions)
    sub = _flow(mem).get('month_sub')
    if owner in ('recruit', 'egg', 'chikujou'):
        assert sub['presses'] == 0
        assert 'confirm_sent' not in sub
        assert sub.get('payment_interrupted') is True
    elif owner == 'month_exit':
        assert mem.get('month_exit') is True
    elif owner == 'month_merchant_confirm':
        assert mem.get('month_merchant_confirm') is True
    if spec['variant'] != 'accept_duel':
        assert 'duel_event' not in mem
    else:
        assert 'duel_event' in mem


def test_decide_two_frame_duel_event_carryover():
    mem = monthly_memory()
    mem['tick'] = 100
    mem['gold'] = 100
    mem['_run_identity'] = IDENT
    policy.note_duel_event(_duel_text_screen('せっしゃ ポセイドン ぶげいしゃです',
                                              opponent_line='せっしゃ ポセイドン'), mem)
    frame = duel_canvas(100, opponent=None)
    actions, state = decide(frame, {'policy': mem}, run_identity=IDENT)
    assert actions == move_confirm('down')
    records = [r for r in state['_records']
               if r.get('strategy_variant') == 'decline_duel_strong_opponent']
    assert len(records) == 1
    assert records[0]['observed_metric']['opponent_source'] == 'duel_event'
    assert records[0]['observed_metric']['opponent'] == 'ポセイドン'
    assert 'duel_event' not in state['policy']


# ---------------------------------------------------------- unreadable cursor

@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('owner', [None, 'recruit', 'month_exit'])
@pytest.mark.parametrize('cursor', ['missing', 'ambiguous'])
def test_unreadable_duel_cursor_never_blind_accepts(background, owner, cursor):
    frame = duel_canvas(600, background=background, cursor=cursor)
    screen = parse(frame)
    assert screen.hand is None and screen.selected is None
    actions, state = decide(frame, duel_state(owner), run_identity=IDENT)
    assert actions == []
    state['no_input_frames'] = [frame.digest()]
    state['no_input_streak'] = NO_INPUT_HOLD_MAX
    actions, state = decide(frame, state, run_identity=IDENT)
    assert actions == [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 100}]
    assert policy.pad('a') not in actions
    decisions = [r['decision'] for r in state['_records']]
    assert 'no_input_fallback' in decisions or 'month_menu_unowned_escape' in decisions


def test_unreadable_decline_cursor_walks_down_before_forced_answer():
    mem = {}
    screen = yes_no_screen('ごあいてか?', hand=None, header={'gold': 600})
    for _ in range(policy.YES_NO_UNREAD_BOUND):
        assert policy.yes_no_step(screen, mem) == []
    assert 'yes_no_unread' in mem
    # First forced action walks toward the decline row; it never blind-A's
    # the default accept row.
    assert policy.yes_no_step(screen, mem) == [policy.pad('down')]
    assert mem['_records'][-1]['decision'] == 'yes_no_forced_move'


def test_forced_answer_clears_duel_event_but_forced_move_keeps_it():
    mem = {'duel_event': {'tick': 0, 'text': 'はたしあい'}, 'tick': 0}
    screen = yes_no_screen('ごあいてか?', hand=None, header={'gold': 600})
    for _ in range(policy.YES_NO_UNREAD_BOUND):
        assert policy.yes_no_step(screen, mem) == []
    assert policy.yes_no_step(screen, mem) == [policy.pad('down')]
    assert mem['_records'][-1]['decision'] == 'yes_no_forced_move'
    assert 'duel_event' in mem
    assert policy.yes_no_step(screen, mem) == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'yes_no_forced_answer'
    assert 'duel_event' not in mem


# ------------------------------------------------------- month_sub_step direct

@pytest.mark.parametrize('boss_dispatch', [False, True])
@pytest.mark.parametrize('kind,text', [
    ('yes_no', 'ごあいてねがえぬか?\nうむッ!\nいかんッ!'),
    ('yes_no', 'ごあいてねがえぬか?\nうむッ\nいかんッ'),          # no '!'
    ('month_menu', 'ごあいてねがえぬか?\nうむッ!\nいかんッ!'),
    ('month_menu', 'ぶげいしゃの はたしあい\nうむッ!\nいかんッ!'),
])
def test_month_sub_step_yields_duel_prompt(boss_dispatch, kind, text):
    mem = monthly_memory()
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 59, 'presses': 0,
                               'key': '2-11', 'left_menu': True}
    lines = []
    if kind == 'month_menu':
        lines = [_line(167, 24, text.split('\n')[0]),
                 _line(183, 184, 'うむッ!'),
                 _line(199, 184, 'いかんッ!')]
    screen = Screen(lines, None, text, kind=kind)
    assert policy.month_sub_step(screen, mem, boss_dispatch=boss_dispatch) is None
    sub = _flow(mem)['month_sub']
    assert sub['presses'] == 0
    assert 'confirm_sent' not in sub
    assert sub.get('payment_interrupted') is True


@pytest.mark.parametrize('kind,text', [
    ('yes_no', 'よろしいですかな?\nうむッ!\nいかんッ!'),
    ('month_menu', 'ごあいてねがえぬか?'),                      # duel words, no choices
])
def test_month_sub_step_keeps_non_duel_owner(kind, text):
    mem = monthly_memory()
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 100000, 'presses': 0,
                               'key': '2-11', 'left_menu': True}
    mem['shop'] = {'key': '2-11', 'recruit': 'opened'}
    screen = Screen([], None, text, kind=kind)
    result = policy.month_sub_step(screen, mem)
    # Non-duel frames keep their owner handling (whatever it decides); the
    # duel yield/interrupt must not have fired.
    sub = _flow(mem).get('month_sub') or {}
    assert not sub.get('payment_interrupted')


# ------------------------------------------------------------ month_step direct

def test_month_step_delegates_duel_without_polluting_month_state():
    frame = duel_canvas(100, background=True, opponent='ポセイドン',
                        extra_text='じゅうじキー')
    screen = parse(frame)
    mem = monthly_memory()
    mem['tick'] = 100
    mem['_run_identity'] = IDENT
    mem['shop'] = {'key': '2-11', 'soldier_receipt': {'status': 'pending'},
                   'egg': 'opened', 'recruit': 'opened'}
    mem['month_exit'] = True
    mem['month_merchant_confirm'] = True
    shop_before = deepcopy(mem['shop'])
    actions = policy.month_step(screen, mem)
    assert actions == move_confirm('down')
    seen, _ = variant_of(mem)
    assert seen == 'decline_duel_strong_opponent'
    assert mem['shop'] == shop_before
    assert mem.get('month_exit') is True
    assert mem.get('month_merchant_confirm') is True


def test_month_step_delegates_funded_duel_over_pending_receipt():
    frame = duel_canvas(600, background=True)
    screen = parse(frame)
    mem = monthly_memory()
    mem['shop'] = {'soldier_receipt': {'status': 'pending'}}
    shop_before = deepcopy(mem['shop'])
    assert policy.month_step(screen, mem) == move_confirm('down')
    seen, _ = variant_of(mem)
    assert seen == 'decline_duel_funded'
    assert mem['shop'] == shop_before


def test_month_step_accepts_weak_duel_without_consuming_exit_flags():
    frame = duel_canvas(100, background=True, opponent='ゼウス')
    screen = parse(frame)
    mem = monthly_memory()
    mem['month_exit'] = True
    mem['month_merchant_confirm'] = True
    assert policy.month_step(screen, mem) == [policy.pad('a')]
    seen, _ = variant_of(mem)
    assert seen == 'accept_duel'
    # Accepting the duel does not confirm a month exit or merchant entry.
    assert not any(r['decision'] in ('month_confirm', 'month_yes_no_confirm')
                   for r in mem.get('_records', []))
    assert mem.get('month_merchant_confirm') is True


def test_betrayal_surviving_month_menu_keeps_month_owner():
    # うらぎ text on a month menu is not a duel prompt: month_step's own
    # pending-receipt guard still owns the frame.
    frame = duel_canvas(600, background=True, prompt='うらぎりものだ!')
    screen = parse(frame)
    mem = monthly_memory()
    mem['shop'] = {'key': '2-11', 'soldier_receipt': {'status': 'pending'}}
    assert policy.month_step(screen, mem) == []
    assert not any(r.get('strategy_variant', '').startswith('decline_duel')
                   for r in mem.get('_records', []))


# ------------------------------------------------------ chapter 7+ duel_guard

def test_duel_guard_holds_text_then_moves_down_before_confirming():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem = {'chapter': 9, 'tick': 100, '_run_identity': IDENT, '_records': []}
    screen = _duel_text_screen('8ねん4のつき949Gわたしとはたしあいをしてそなたがかてばはいかにくわわろう。')
    policy.note_duel_event(screen, mem)
    for _ in range(prompts_flow.DUEL_GUARD_SETTLE):
        assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    assert any(r['decision'] == 'situation_held' and r['observed_metric'].get('duel_guard')
               for r in mem['_records'])
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('down')]
    assert mem['_records'][-1]['decision'] == 'duel_guard_forced_move'
    for expected_count in range(1, prompts_flow.DUEL_GUARD_POST_MOVE_SETTLE + 1):
        assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
        assert mem['duel_guard']['post_move_observations'] == expected_count
    assert any(r['decision'] == 'duel_guard_post_move_settle' for r in mem['_records'])
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'duel_guard_forced_answer'
    # duel_event stays armed until an explicit decline or battle end.
    assert 'duel_event' in mem

    # Changing text resets moved so the next unread screen starts with down again.
    mem['tick'] = 101
    next_screen = _duel_text_screen('8ねん4のつき949Gいってごあいて')
    for _ in range(prompts_flow.DUEL_GUARD_SETTLE):
        assert prompts_flow.duel_guard_step(next_screen, mem, phase='dialogue') == []
    assert prompts_flow.duel_guard_step(next_screen, mem, phase='dialogue') == [policy.pad('down')]


def test_duel_guard_holds_unknown_frames_in_chapter7_plus():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem = {'chapter': 9, 'tick': 100, '_run_identity': IDENT, '_records': []}
    policy.note_duel_event(_duel_text_screen('いってごあいて'), mem)
    unknown = Screen([], None, '', kind='unknown')
    assert prompts_flow.duel_guard_step(unknown, mem, phase='dialogue') == []
    assert mem['duel_guard']['held'] is True
    assert mem['_records'][-1]['decision'] == 'situation_held'


def test_duel_guard_declines_partial_choice_when_ikan_and_hand_are_readable():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem = {'chapter': 9, 'tick': 100, '_run_identity': IDENT, '_records': []}
    policy.note_duel_event(_duel_text_screen('いってごあいて'), mem)
    # うむッ! is missing so screen.kind falls back to 'text', but いかんッ! is readable.
    lines = [_line(167, 24, 'いってごあいて'), _line(199, 184, 'いかんッ!')]
    screen = Screen(lines, (162, 195, 182, 208), 'いってごあいていかんッ!', kind='text')
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('a')]
    assert mem['_records'][-1]['strategy_variant'] == 'decline_duel_chapter7'
    assert 'duel_event' not in mem
    assert 'duel_guard' not in mem


@pytest.mark.parametrize('chapter,betrayal', [(6, False), (9, True)])
def test_duel_guard_skips_early_chapters_and_betrayal(chapter, betrayal):
    from docich.hanjuku.flows import prompts as prompts_flow

    mem = {'chapter': chapter, 'tick': 100, '_run_identity': IDENT, '_records': []}
    text = 'うらぎりものだ' if betrayal else 'わたしとはたしあいをして'
    screen = _duel_text_screen(text)
    policy.note_duel_event(screen, mem)
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') is None
    assert 'duel_guard' not in mem


def test_duel_guard_releases_on_yes_no_and_battle_without_dropping_event_on_battle():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem = {'chapter': 9, 'tick': 100, '_run_identity': IDENT, '_records': []}
    policy.note_duel_event(_duel_text_screen('はたしあい'), mem)
    mem['duel_guard'] = {'held': True, 'key': 'x'}
    battle = Screen([], None, '', kind='battle')
    assert prompts_flow.duel_guard_step(battle, mem, phase='battle') is None
    assert 'duel_guard' not in mem
    assert 'duel_event' in mem

    mem['duel_guard'] = {'held': True, 'key': 'x'}
    yn = yes_no_screen('ごあいてか?', header={'gold': 100})
    assert prompts_flow.duel_guard_step(yn, mem, phase='dialogue') is None
    assert 'duel_guard' not in mem


def test_decide_blocks_blind_a_on_chapter9_duel_text():
    c = Canvas()
    c.text(56, 7, '9わ8ねん4のつき949G')
    c.text(24, 151, 'いってごあいて')
    frame = c.frame()
    actions, state = decide(frame, {'policy': {'chapter': 9, 'tick': 100, '_run_identity': IDENT}},
                            run_identity=IDENT)
    assert actions == []
    assert any(r.get('decision') == 'situation_held'
               and (r.get('observed_metric') or {}).get('duel_guard')
               for r in state['_records'])
    assert state['policy']['duel_guard']['held'] is True


# ------------------------------------------------------ post-move settle regressions

def _seed_duel_mem(chapter=9, text='わたしとはたしあいをして', **updates):
    mem = {'chapter': chapter, 'tick': 100, '_run_identity': IDENT, '_records': []}
    screen = _duel_text_screen(text)
    policy.note_duel_event(screen, mem)
    mem.update(updates)
    return mem, screen


def _drive_guard_to_first_down(screen, mem):
    from docich.hanjuku.flows import prompts as prompts_flow

    for _ in range(prompts_flow.DUEL_GUARD_SETTLE):
        assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('down')]
    assert mem['_records'][-1]['decision'] == 'duel_guard_forced_move'


def test_duel_guard_post_move_settle_delays_forced_answer():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem, screen = _seed_duel_mem()
    _drive_guard_to_first_down(screen, mem)
    for expected in range(1, prompts_flow.DUEL_GUARD_POST_MOVE_SETTLE + 1):
        assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
        assert mem['duel_guard']['held'] is True
        assert mem['duel_guard']['post_move_observations'] == expected
    settle_records = [r for r in mem['_records'] if r['decision'] == 'duel_guard_post_move_settle']
    assert len(settle_records) == 1
    assert settle_records[0]['observed_metric']['post_move_observations'] == 1
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('a')]
    assert mem['_records'][-1]['decision'] == 'duel_guard_forced_answer'


def test_duel_guard_page_change_during_post_move_settle_resets_state():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem, screen = _seed_duel_mem()
    _drive_guard_to_first_down(screen, mem)
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    page3 = _duel_text_screen('いって ごあいて ねがえぬか?')
    assert prompts_flow.duel_guard_step(page3, mem, phase='dialogue') == []
    guard = mem['duel_guard']
    assert guard['key'] == (page3.text or '')[-40:]
    assert guard['moved'] is False
    assert guard['forced'] == 0
    assert guard['post_move_observations'] == 0
    assert not any(r['decision'] == 'duel_guard_forced_answer' for r in mem['_records'])


def test_duel_guard_page3_yes_no_is_declined_by_yes_no_step():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem, screen = _seed_duel_mem()
    _drive_guard_to_first_down(screen, mem)
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    page3 = yes_no_screen('いって ごあいて ねがえぬか?', header={'gold': 100})
    assert prompts_flow.duel_guard_step(page3, mem, phase='dialogue') is None
    assert 'duel_guard' not in mem
    actions = policy.yes_no_step(page3, mem)
    assert actions == move_confirm('down')
    records = [r for r in mem['_records'] if r.get('strategy_variant') == 'decline_duel_chapter7']
    assert len(records) == 1
    assert records[0]['choice'] == 'いかんッ!'
    assert 'duel_event' not in mem


def test_duel_guard_degraded_text_page3_moves_down_then_settles_then_confirms():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem, page2 = _seed_duel_mem()
    _drive_guard_to_first_down(page2, mem)
    page3 = _duel_text_screen('いって ごあいて ねがえぬか?')
    for _ in range(prompts_flow.DUEL_GUARD_SETTLE):
        assert prompts_flow.duel_guard_step(page3, mem, phase='dialogue') == []
    assert prompts_flow.duel_guard_step(page3, mem, phase='dialogue') == [policy.pad('down')]
    answers_before = sum(r['decision'] == 'duel_guard_forced_answer' for r in mem['_records'])
    for _ in range(prompts_flow.DUEL_GUARD_POST_MOVE_SETTLE):
        assert prompts_flow.duel_guard_step(page3, mem, phase='dialogue') == []
    assert prompts_flow.duel_guard_step(page3, mem, phase='dialogue') == [policy.pad('a')]
    answers_after = sum(r['decision'] == 'duel_guard_forced_answer' for r in mem['_records'])
    assert answers_after == answers_before + 1


def test_duel_guard_choice_band_ignores_left_aligned_prose_wrap():
    from docich.hanjuku.flows import prompts as prompts_flow

    prose = 'そなたが かてば はいかに くわわろう。'
    lines = [_line(167, 24, 'わたしとはたしあいをして'), _line(183, 24, prose)]
    screen = Screen(lines, None, 'わたしとはたしあいをして\n' + prose, kind='text')
    assert prompts_flow._duel_choice_band(screen) is False
    mem = {'chapter': 9, 'tick': 100, '_run_identity': IDENT, '_records': []}
    policy.note_duel_event(screen, mem)
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    assert mem['duel_guard']['choice_suspect'] is False
    for _ in range(prompts_flow.DUEL_GUARD_SETTLE - 1):
        assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('down')]

    right = Screen([_line(183, 184, 'はいかに')], None, 'はいかに', kind='text')
    assert prompts_flow._duel_choice_band(right) is True
    choices = Screen([_line(183, 184, 'うむッ!'), _line(199, 184, 'いかんッ!')],
                     None, 'うむッ!\nいかんッ!', kind='text')
    assert prompts_flow._duel_choice_band(choices) is True


# ------------------------------------------------------ early-chapter guard basis

def _early_chapter_mem_and_screen(condition):
    if condition == 'funded':
        mem = {'chapter': 6, 'tick': 100, '_run_identity': IDENT, '_records': [], 'gold': 600}
        screen = _duel_text_screen('わたしとはたしあいをして')
    elif condition == 'army':
        mem = counted_mem(20, chapter=6, scope_chapter=6)
        mem.update(tick=100, _run_identity=IDENT, _records=[])
        screen = _duel_text_screen('わたしとはたしあいをして')
    elif condition == 'strong':
        mem = {'chapter': 6, 'tick': 100, '_run_identity': IDENT, '_records': [], 'gold': 100}
        screen = _duel_text_screen('せっしゃ ポセイドン ぶげいしゃです',
                                   opponent_line='せっしゃ ポセイドン')
    else:
        raise AssertionError(condition)
    policy.note_duel_event(screen, mem)
    return mem, screen


@pytest.mark.parametrize('condition,expected_variant', [
    ('funded', 'decline_duel_funded'),
    ('army', 'decline_duel_army'),
    ('strong', 'decline_duel_strong_opponent'),
])
def test_early_chapter_duel_guard_activates_only_with_decline_condition(condition, expected_variant):
    from docich.hanjuku.flows import prompts as prompts_flow

    mem, screen = _early_chapter_mem_and_screen(condition)
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    assert 'duel_guard' in mem
    held = [r for r in mem['_records'] if r['decision'] == 'situation_held']
    assert held[-1]['observed_metric']['strategy_variant'] == expected_variant

    mem = {'chapter': 6, 'tick': 100, '_run_identity': IDENT, '_records': [], 'gold': 100}
    screen = _duel_text_screen('わたしとはたしあいをして')
    policy.note_duel_event(screen, mem)
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') is None
    assert 'duel_guard' not in mem

    mem = {'chapter': 6, 'tick': 100, '_run_identity': IDENT, '_records': [], 'gold': 600}
    screen = _duel_text_screen('うらぎりものだ!')
    policy.note_duel_event(screen, mem)
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') is None
    assert 'duel_guard' not in mem


@pytest.mark.parametrize('condition,expected_variant', [
    ('funded', 'decline_duel_funded'),
    ('army', 'decline_duel_army'),
    ('strong', 'decline_duel_strong_opponent'),
])
def test_early_chapter_degraded_choice_decline_uses_actual_variant(condition, expected_variant):
    from docich.hanjuku.flows import prompts as prompts_flow

    mem, _ = _early_chapter_mem_and_screen(condition)
    lines = [_line(167, 24, 'いってごあいて'), _line(199, 184, 'いかんッ!')]
    screen = Screen(lines, (162, 195, 182, 208), 'いってごあいていかんッ!', kind='text')
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('a')]
    assert mem['_records'][-1]['strategy_variant'] == expected_variant
    assert mem['_records'][-1]['strategy_variant'] != 'decline_duel_chapter7'
    assert 'duel_event' not in mem


def test_early_chapter_forced_actions_log_the_actual_variant():
    from docich.hanjuku.flows import prompts as prompts_flow

    mem, screen = _early_chapter_mem_and_screen('funded')
    _drive_guard_to_first_down(screen, mem)
    move = mem['_records'][-1]
    assert move['observed_metric']['strategy_variant'] == 'decline_duel_funded'
    assert '500G' in move['reason']
    for _ in range(prompts_flow.DUEL_GUARD_POST_MOVE_SETTLE):
        assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == []
    settle = [r for r in mem['_records'] if r['decision'] == 'duel_guard_post_move_settle'][-1]
    assert settle['observed_metric']['strategy_variant'] == 'decline_duel_funded'
    assert '500G' in settle['reason']
    assert prompts_flow.duel_guard_step(screen, mem, phase='dialogue') == [policy.pad('a')]
    answer = mem['_records'][-1]
    assert answer['observed_metric']['strategy_variant'] == 'decline_duel_funded'
    assert '500G' in answer['reason']


# ------------------------------------------------------ duel_event cleanup

def _mem_with_live_duel_event():
    mem, _ = _seed_duel_mem()
    mem['duel_guard'] = {'held': True, 'key': 'x'}
    return mem


def test_note_duel_event_clears_on_decline_farewell():
    mem = _mem_with_live_duel_event()
    policy.note_duel_event(_duel_text_screen('しつれいつかまつる'), mem)
    assert 'duel_event' not in mem
    assert 'duel_guard' not in mem


@pytest.mark.parametrize('kind', ['month_menu', 'map', 'map_target', 'world_map'])
def test_note_duel_event_clears_on_non_duel_month_map_kinds(kind):
    hand = (16, 40) if kind == 'month_menu' else None
    mem = _mem_with_live_duel_event()
    policy.note_duel_event(Screen([], hand, '2ねん11のつき59Gしょうにん', kind=kind), mem)
    assert 'duel_event' not in mem
    assert 'duel_guard' not in mem

    mem = _mem_with_live_duel_event()
    policy.note_duel_event(Screen([], hand, 'ごあいてねがえぬか?', kind=kind), mem)
    assert 'duel_event' in mem


def test_note_duel_event_keeps_opponent_on_handless_month_menu_page_transition():
    mem = _mem_with_live_duel_event()
    mem['duel_event']['opponent'] = 'ラビオリ'
    policy.note_duel_event(Screen([], None, '2ねん11のつき59Gしょうにん', kind='month_menu'), mem)
    assert mem['duel_event']['opponent'] == 'ラビオリ'


def test_duel_confirmation_screen_accepts_month_menu_without_exclamation():
    lines = [
        _line(160, 24, 'ごあいてねがえぬか?'),
        _line(184, 184, 'うむッ'),
        _line(200, 184, 'いかんッ'),
    ]
    screen = Screen(lines, (168, 184), 'ごあいてねがえぬか?\nうむッ\nいかんッ', kind='month_menu')
    assert policy._is_duel_confirmation_screen(screen) is True


def test_note_duel_event_month_menu_betrayal_text_is_not_dropped():
    mem = {'chapter': 9, 'tick': 100, '_run_identity': IDENT, '_records': [],
           'duel_guard': {'held': True}}
    policy.note_duel_event(Screen([], None, 'うらぎりものだ!', kind='month_menu'), mem)
    assert mem['duel_event'].get('betrayal') is True
    assert 'duel_guard' in mem


@pytest.mark.parametrize('kind', ['text', 'unknown', 'battle'])
def test_note_duel_event_keeps_event_on_text_unknown_and_battle(kind):
    mem = _mem_with_live_duel_event()
    policy.note_duel_event(Screen([], None, '2ねん11のつき59Gしょうにん', kind=kind), mem)
    assert 'duel_event' in mem
    assert 'duel_guard' in mem


def test_stale_duel_event_does_not_decline_monthly_confirmation_after_cleanup():
    def fresh_mem():
        mem, _ = _seed_duel_mem(chapter=12)
        mem['gold'] = 600
        return mem

    control = fresh_mem()
    screen = yes_no_screen('しょうぐんをぼしゅうしますか?', header={'gold': 600})
    policy.yes_no_step(screen, control)
    assert any(r.get('strategy_variant') == 'decline_duel_chapter7' for r in control['_records'])

    cleaned = fresh_mem()
    policy.note_duel_event(_duel_text_screen('しつれいつかまつる'), cleaned)
    policy.yes_no_step(screen, cleaned)
    assert cleaned['_records'][-1]['strategy_variant'] == 'unclassified_prompt'
    assert cleaned['_records'][-1]['choice'] == 'うむッ!'
    assert not any(r.get('strategy_variant', '').startswith('decline_duel') for r in cleaned['_records'])


# ------------------------------------------------------ measured foreground handoff

def test_month_sub_step_duel_yield_requires_measured_foreground():
    mem = monthly_memory()
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 59, 'presses': 0,
                               'key': '2-11', 'left_menu': True}
    text = 'ごあいてねがえぬか?\nうむッ!\nいかんッ!'
    policy.month_sub_step(Screen([], None, text, kind='month_menu'), mem)
    assert not (_flow(mem).get('month_sub') or {}).get('payment_interrupted')

    lines = [_line(167, 24, 'ごあいてねがえぬか?'),
             _line(183, 184, 'うむッ!'), _line(199, 184, 'いかんッ!')]
    mem = monthly_memory()
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 59, 'presses': 0,
                               'key': '2-11', 'left_menu': True}
    assert policy.month_sub_step(Screen(lines, None, text, kind='month_menu'), mem) is None
    assert _flow(mem)['month_sub'].get('payment_interrupted') is True


@pytest.mark.parametrize('lines', [
    [_line(167, 24, 'ごあいてねがえぬか?'), _line(183, 24, 'うむッ!'), _line(199, 24, 'いかんッ!')],
    [_line(167, 24, 'ごあいてねがえぬか?')],
])
def test_month_step_does_not_delegate_left_or_incomplete_duel_text(lines):
    text = '\n'.join(line.text for line in lines)
    screen = Screen(lines, None, text, kind='month_menu')
    mem = monthly_memory()
    mem['shop'] = {'key': '2-11', 'soldier_receipt': {'status': 'pending'}}
    policy.month_step(screen, mem)
    assert not any(r.get('strategy_variant', '').startswith('decline_duel')
                   for r in mem.get('_records', []))


# ------------------------------------------------------ stale duel/trade protection

def test_stale_duel_event_does_not_hijack_trade_guard_yes_no():
    mem, _ = _seed_duel_mem(chapter=9)
    mem['gold'] = 600
    mem['trade_guard'] = {'tick': 100, 'chosen': False, 'named': 'ゼウス'}
    lines = [_line(183, 184, 'うむッ!'), _line(199, 184, 'いかんッ!')]
    screen = Screen(lines, (162, 177, 182, 189), 'うむッ!\nいかんッ!', kind='yes_no')
    assert policy.yes_no_step(screen, mem) == move_confirm('down')
    assert mem['_records'][-1]['strategy_variant'] == 'decline_general_trade'
    assert not any(r.get('strategy_variant', '').startswith('decline_duel') for r in mem['_records'])


def test_stale_duel_event_does_not_hijack_general_trade_prompt():
    mem, _ = _seed_duel_mem(chapter=9)
    mem['gold'] = 600
    prompt = 'そちらのゼウスしょうぐんとわがぐんのイキのいいのとではどーだ?'
    screen = yes_no_screen(prompt, header={'gold': 600})
    assert policy.yes_no_step(screen, mem) == move_confirm('down')
    assert mem['_records'][-1]['strategy_variant'] == 'decline_general_trade'
    assert not any(r.get('strategy_variant', '').startswith('decline_duel') for r in mem['_records'])


def test_betrayal_duel_event_survives_text_frame_and_binds_battle():
    mem = {'chapter': 9, 'tick': 100, '_run_identity': IDENT, '_records': []}
    policy.note_duel_event(_duel_text_screen('うらぎりものだ!'), mem)
    assert mem['duel_event'].get('betrayal') is True
    policy.note_duel_event(Screen([], None, '戦闘への遷移', kind='text'), mem)
    assert 'duel_event' in mem
    battle = Screen(lines=[], hand=None, text='', kind='battle',
                    battle=Battle('キッシュ', 40, 'どうし', 90))
    for _ in range(3):
        mem['tick'] = int(mem.get('tick') or 0) + 1
        policy.battle_step(battle, mem)
    assert mem['battle'].get('event_duel') is True
