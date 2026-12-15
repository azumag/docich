"""docich#5127 follow-up: consume ``roster_read_due`` in every chapter.

PR #5129 (v1387) registered the bounded destination-roster read for a recall
whose input was sent but whose picker never closed (``arrival_unconfirmed``).
The only general consumption was chapter 9's corridor probe, and the boss
wave honoured a due solely for a blind/kept ``launch_probe``'s own source —
in the reproduction chapter (ch10) the due expired unread and the recalled
general stayed unaccounted. ``interim_candidates`` now mints one read-only
roster probe for the due castle, so the sortie menu's list read — the arrival
receipt — actually launches in any chapter.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import replan, routes
from docich.hanjuku.state.regions import world as _world

ANY = replan.MOVE_ANY_GENERAL

BOSS = chart.boss_castle(10)
NORMAL = sorted(set(chart.CASTLE_NAMES[10]) - {BOSS})
DUE = 'ファルゲ'


def memory(captured=NORMAL, garrison=None, chapter=10, **fields):
    mem = {'chapter': chapter, 'month': '42-6', 'tick': 100,
           'captured': list(captured), 'lost': [], 'orders': {},
           'garrison': {c: None for c in captured},
           'world': {'sorties': {}},
           '_records': [], 'house_eggs': {}, 'general_location_unknown': []}
    if garrison:
        _world(mem)['garrison'].update(garrison)
    mem.update(fields)
    return mem


def candidates(mem):
    return list(replan.interim_candidates(mem).values())


def test_a_due_castle_mints_a_read_only_roster_probe():
    # ch10 reproduction: the whole road is held, the boss waves are the plan,
    # and a recall's arrival confirmation still has to open the list. The due
    # castle's last read came back empty, so no other order is planned out of
    # it — the roster probe is what re-reads it.
    mem = memory(garrison={DUE: []},
                 roster_read_due={DUE: 100})
    probe = next((o for o in candidates(mem) if o.get('roster_probe')), None)
    assert probe is not None, 'the due roster read must be planned'
    assert probe['source'] == DUE
    assert probe['general'] == ANY
    assert probe.get('source_probe') is True
    assert DUE in (mem.get('roster_read_due') or {}), \
        'the mint does not consume the due — the complete read does'


def test_the_due_probe_leads_the_plan():
    """The arrival receipt may not starve behind the boss waves."""
    mem = memory(garrison={DUE: []},
                 roster_read_due={DUE: 100})
    first = candidates(mem)[0]
    assert first.get('roster_probe') is True and first['source'] == DUE


def test_the_probe_is_startable_from_the_recorded_garrison():
    mem = memory(garrison={DUE: ['リーキ']},          # one measured defender
                 roster_read_due={DUE: 100})
    probe = next(o for o in candidates(mem) if o.get('roster_probe'))
    from docich import hanjuku_chart_adjust as chart_adjust
    assert chart_adjust.startable(probe, replan._adjust_situation(mem)) is None


def test_a_future_due_waits_for_the_walk():
    """The due is a due *time*: read after the recalled general can arrive."""
    mem = memory(garrison={DUE: []},
                 roster_read_due={DUE: 100 + 180})
    assert not [o for o in candidates(mem) if o.get('roster_probe')]
    mem['tick'] += 180
    probe = next((o for o in candidates(mem) if o.get('roster_probe')), None)
    assert probe is not None and probe['source'] == DUE


def test_a_stale_due_is_dropped_not_probed():
    """A due older than the TTL must not keep minting an unbudgeted probe."""
    mem = memory(garrison={DUE: []},
                 roster_read_due={DUE: 100 - routes.ROSTER_READ_DUE_TTL - 1})
    assert not [o for o in candidates(mem) if o.get('roster_probe')]
    assert DUE not in (mem.get('roster_read_due') or {})


def test_an_unowned_due_castle_is_not_probed():
    mem = memory(captured=[c for c in NORMAL if c != 'ケントルム'],
                 roster_read_due={'ケントルム': 100})
    assert not [o for o in candidates(mem) if o.get('roster_probe')
                and o.get('source') == 'ケントルム']


def test_the_due_probe_is_chapter_agnostic():
    """The consumption is the shared interim path, not a chapter-9 rule."""
    owned = [c for c in chart.castles(6) if not chart.is_boss_castle(c)]
    mem = memory(chapter=6, captured=owned,
                 garrison={'カバルッサ': []},
                 roster_read_due={'カバルッサ': 100})
    probe = next((o for o in candidates(mem) if o.get('roster_probe')), None)
    assert probe is not None and probe['source'] == 'カバルッサ'


# --- same-month roster_probe failure block ----------------------------------
def _probe_order(source=DUE):
    return {'step': 'probe_step', 'general': ANY, 'source': source,
            'target': BOSS, 'cards': [], 'after': None, 'purpose': 'move',
            'source_probe': True, 'roster_probe': True}


def test_one_roster_probe_failure_does_not_block_reissue():
    from docich.hanjuku.strategy import orders
    mem = memory(garrison={DUE: []}, roster_read_due={DUE: 100})
    orders.note_roster_probe_failed(mem, 'probe_step', _probe_order())
    entry = (mem.get('roster_probe_failed') or {}).get(DUE)
    assert entry == {'month': '42-6', 'count': 1, 'tick': 100, 'step': 'probe_step'}
    assert not orders.roster_probe_blocked(mem, DUE)
    probe = next((o for o in candidates(mem) if o.get('roster_probe')), None)
    assert probe is not None and probe['source'] == DUE
    # The block bookkeeping never consumes the due itself.
    assert DUE in (mem.get('roster_read_due') or {})


def test_two_roster_probe_failures_block_reissue_until_next_month():
    from docich.hanjuku.strategy import orders
    mem = memory(garrison={DUE: []}, roster_read_due={DUE: 100})
    orders.note_roster_probe_failed(mem, 'probe_step', _probe_order())
    orders.note_roster_probe_failed(mem, 'probe_step', _probe_order())
    assert (mem.get('roster_probe_failed') or {})[DUE]['count'] == 2
    assert orders.roster_probe_blocked(mem, DUE)
    assert not [o for o in candidates(mem) if o.get('roster_probe')
                and o.get('source') == DUE]
    # The due is suppressed, not popped: it can mint again next month.
    assert DUE in (mem.get('roster_read_due') or {})
    mem['month'] = '42-7'
    assert not orders.roster_probe_blocked(mem, DUE)
    probe = next((o for o in candidates(mem) if o.get('roster_probe')), None)
    assert probe is not None and probe['source'] == DUE


def test_a_failure_in_a_new_month_restarts_the_count():
    from docich.hanjuku.strategy import orders
    mem = memory(garrison={DUE: []}, roster_read_due={DUE: 100})
    orders.note_roster_probe_failed(mem, 'probe_step', _probe_order())
    mem['month'] = '42-7'
    orders.note_roster_probe_failed(mem, 'probe_step', _probe_order())
    assert (mem.get('roster_probe_failed') or {})[DUE] == {
        'month': '42-7', 'count': 1, 'tick': 100, 'step': 'probe_step'}
    assert not orders.roster_probe_blocked(mem, DUE)


def test_non_probe_failures_are_not_counted():
    from docich.hanjuku.strategy import orders
    mem = memory(garrison={DUE: []}, roster_read_due={DUE: 100})
    orders.note_roster_probe_failed(mem, 's1', {'source': DUE})
    orders.note_roster_probe_failed(mem, 's2', {'roster_probe': True, 'source': ''})
    orders.note_roster_probe_failed(mem, 's3', None)
    assert not mem.get('roster_probe_failed')


def test_finish_order_failed_records_interim_roster_probe_before_pop():
    from docich.hanjuku.strategy import orders
    mem = memory(garrison={DUE: []}, roster_read_due={DUE: 100})
    order = _probe_order()
    step = order['step']
    mem['chart_adjust'] = {'interim_order': order}
    mem['plan'] = {'active': step, 'orders': {}}
    orders._finish_order(mem, 'failed')
    assert (mem.get('roster_probe_failed') or {})[DUE]['count'] == 1
    assert mem['plan']['orders'][step] == 'failed'
    assert mem['plan']['active'] is None


def test_end_castle_jump_abandon_records_interim_roster_probe_before_pop():
    from types import SimpleNamespace
    from docich.hanjuku.flows import map as map_flow
    mem = memory(garrison={DUE: []}, roster_read_due={DUE: 100})
    order = _probe_order()
    step = order['step']
    mem['chart_adjust'] = {'interim_order': order}
    mem['plan'] = {'active': step, 'orders': {}}
    screen = SimpleNamespace(kind='map', text='', hand=None, selected=None, lines=[])
    for _ in range(map_flow.CASTLE_JUMP_ABANDON):
        mem['castle_jump'] = {'step': step, 'source': DUE, 'phase': 'menu',
                              'age': 0, 'total': 0, 'scrolls': 0}
        map_flow._end_castle_jump(screen, mem, 'menu_not_open')
    assert (mem.get('roster_probe_failed') or {})[DUE]['count'] == 1
    assert mem['plan']['orders'][step] == 'failed'
    assert mem['plan']['active'] is None
