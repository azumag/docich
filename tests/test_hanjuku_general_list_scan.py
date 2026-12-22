"""A source castle's general list is walked to its end before it is trusted (#3077).

g1075-1d5f65e9 2026-10-30: every read of アルマムーン's list held exactly four
names (08:58-10:19) while three recruits joined (ブカティーニ 09:36, ヴィーナス
09:54, ヘスティア 10:05) and the 11:17 month roster counted 16 generals; eight
were in no castle list. Every castle then read one general, and no 四季王
site found a source from 09:50 (owner: 全然しきおうのボス城出撃してないね).
The list reader kept only the visible rows and never pressed down.

The window size of this list is unmeasured, so the walk relies on no row
count: a list of four or more is walked down until the cursor returns to
where it started, stops moving, or a press limit.
"""
import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import Canvas
from docich.hanjuku.state.regions import world as _world, plan as _plan_region, sorties as _sorties

ROSTER = ['アルファルファ', 'ゼウス', 'ラズベリー', 'キャンディー', 'ココット', 'リースリング']


def general_list(names, row=0):
    c = Canvas()
    c.text(64, 31, 'しゅつげき')
    c.text(64, 47, 'ステータス')
    for i, name in enumerate(names):
        c.text(144, 39 + 16 * i, name)
    c.hand(122, 33 + 16 * row)
    screen = parse(c.frame())
    assert screen.kind == 'general_list'
    return screen


def memory():
    return {'chapter': 1, 'tick': 500, 'active': '1-C1', 'orders': {'1-C1': 'pending'},
            'card_stock': {'グリンボー': 59}}


def window(top, row):
    """The four-row window starting at ``top`` with the hand on ``row``."""
    return general_list(ROSTER[top:top + 4], row)


def walk(mem, screens):
    actions = []
    for screen in screens:
        mem['tick'] += 1
        actions.append(policy.deploy_step(screen, mem))
    return actions


class RosterWalk:
    """Drive the sortie list cursor so batched presses land on real pages.

    The scan now sends several released ``down`` taps per observation, so a
    hand-fed page list no longer matches. This simulates the four-row window
    and cursor wrap the same way ``window``/``general_list`` draw it, applies
    each returned batch, and yields the screen the next observation sees.
    """

    def __init__(self, names, row=0, wrap=True, window=4):
        self.names = list(names)
        self.i = row
        self.wrap = wrap
        self.W = window
        self.queue = []
        self.mutate = None

    def screen(self):
        w = min(max(0, self.i - (self.W - 1)), max(0, len(self.names) - self.W))
        return general_list(self.names[w:w + self.W], self.i - w)

    def press(self, n):
        for _ in range(abs(n)):
            if n >= 0:
                if self.wrap or self.i < len(self.names) - 1:
                    self.i = (self.i + 1) % len(self.names)
            elif self.wrap or self.i > 0:
                self.i = (self.i - 1) % len(self.names)

    def step(self, mem):
        mem['tick'] += 1
        screen = self.queue.pop(0) if self.queue else self.screen()
        if self.mutate is not None:
            screen = self.mutate(screen, mem)
        actions = policy.deploy_step(screen, mem)
        downs = sum(1 for a in actions
                    if isinstance(a, dict) and a.get('buttons') == ['down'])
        ups = sum(1 for a in actions
                  if isinstance(a, dict) and a.get('buttons') == ['up'])
        self.press(downs - ups)
        return actions

    def run(self, mem, limit=80):
        out = []
        for _ in range(limit):
            actions = self.step(mem)
            out.append(actions)
            if (mem.get('general_list_scan') or {}).get('end'):
                break
        return out


def test_a_full_window_is_walked_down_until_the_cursor_wraps():
    # A boss step still needs the whole list: it picks its companion from it.
    mem = boss_site_memory()
    actions = RosterWalk(ROSTER).run(mem)
    # Every page after the first is a released down batch, never one tap.
    assert actions[0] == [policy.pad('down')] * 1 or actions[0][0] == policy.pad('down')
    for batch in actions[1:]:
        pads = [a for a in batch if a.get('type') == 'pad']
        assert pads and all(p['buttons'] == ['down'] for p in pads)
        assert all(a.get('ms') == 35 for a in batch if a.get('type') == 'wait')
    # Wrapped to the first row: the whole list is known and recorded.
    assert mem['general_list_scan']['end'] == 'wrapped'
    assert _world(mem)['garrison']['ネクスドリア'] == ROSTER
    (record,) = [r for r in mem['_records'] if r['decision'] == 'general_list_scanned']
    assert record['observed_metric']['generals'] == ROSTER
    assert record['observed_metric']['end'] == 'wrapped'


def test_the_planned_general_below_the_window_ends_the_walk_at_his_page():
    """Owner 2026-11-07: the list is a lookup for the general the plan named."""
    mem = memory()
    rw = RosterWalk(ROSTER)
    for _ in range(8):
        actions = rw.step(mem)
        if (mem.get('general_list_scan') or {}).get('end') == 'named':
            break
    # 1-C1 sends ココット, fifth in the list: the walk stops on his page.
    assert mem['general_list_scan']['end'] == 'named'
    assert mem['general_list_scan']['general'] == 'ココット'
    (actions,) = walk(mem, [rw.screen()])
    pads = [a for a in actions if a.get('type') == 'pad']
    assert pads and all(p['buttons'] in (['a'], ['down']) for p in pads)
    assert not [r for r in mem['_records'] if r['decision'] == 'order_substitute']
    assert _plan_region(mem)['orders']['1-C1'] != 'failed'
    assert not (_plan_region(mem).get('general_override') or {}).get('1-C1')


def test_a_short_list_is_read_as_before():
    mem = memory()
    (actions,) = walk(mem, [general_list(['アルファルファ', 'ココット', 'ゼウス'], 0)])
    assert actions == [policy.pad('down'), {'type': 'wait', 'ms': 35}, policy.pad('a')]  # toward and confirm ココット, no walk
    assert _world(mem)['garrison']['アルマムーン'] == ['アルファルファ', 'ココット', 'ゼウス']
    assert 'general_list_scan' not in mem


def test_the_planned_general_on_the_page_starts_the_sortie_at_once():
    """Owner 2026-11-07: the plan says who sorties; once he is on screen the
    list does not need to be read to its end before selecting him."""
    mem = memory()                                   # 1-C1 sends ココット
    names = ['アルファルファ', 'ココット', 'ゼウス', 'ラズベリー']
    (actions,) = walk(mem, [general_list(names, 1)])
    assert actions == [policy.pad('a')]
    scan = mem['general_list_scan']
    assert (scan['end'], scan['general'], scan['presses']) == ('named', 'ココット', 0)
    (record,) = [r for r in mem['_records'] if r['decision'] == 'general_list_scanned']
    assert record['observed_metric'] == {'generals': names, 'end': 'named',
                                         'general': 'ココット', 'presses': 0}
    # That page proves those names are here, not who else is: no garrison.
    assert not _world(mem).get('garrison')


def test_four_names_in_a_longer_window_end_when_the_cursor_wraps():
    mem = boss_site_memory()
    four = HOME[:4]
    actions = RosterWalk(four).run(mem)
    assert actions[0][0] == policy.pad('down')
    assert mem['general_list_scan']['end'] == 'wrapped'
    assert _world(mem)['garrison']['ネクスドリア'] == four


def test_a_cursor_that_stops_moving_ends_the_walk():
    mem = boss_site_memory()
    actions = RosterWalk(ROSTER, wrap=False).run(mem)
    # The last row never wraps: three unchanged frames after a press end it.
    assert mem['general_list_scan']['end'] == 'stalled'
    assert _world(mem)['garrison']['ネクスドリア'] == ROSTER
    (record,) = [r for r in mem['_records'] if r['decision'] == 'general_list_scanned']
    assert record['observed_metric']['end'] == 'stalled'


def test_g1075_a_scanned_roster_sends_the_weak_companion_to_the_season_king_site():
    """The 11:16 lists left no source for 4-B2; a walked legal-source roster
    still produces a boss companion under the weak-first owner policy."""
    from docich import hanjuku_chart as chart
    home = ['どうし', 'ピスタチオ', 'キッシュ', 'クランベリー', 'アポロン', 'ヘスティア']
    normal = [c for c in chart.CASTLE_NAMES[4] if c not in ('アルマムーン', 'ボス')]
    mem = {'chapter': 4, 'tick': 140000, 'active': '4-B2', 'orders': {'4-B2': 'pending'},
           'captured': normal, 'lost': [], 'card_stock': {'クースカン': 3, 'グリンボー': 40},
           'source_override': {'4-B2': 'ネクスドリア'}}

    rw = RosterWalk(home)
    for _ in range(10):
        rw.step(mem)
        if (mem.get('general_list_scan') or {}).get('end'):
            break
    # クランベリー (51/5, no egg) is the weakest measured companion and leaves
    # the hero four. The walked list knows her index, so the move ships as
    # released batches.
    for _ in range(15):
        actions = rw.step(mem)
        if (_plan_region(mem).get('general_override') or {}).get('4-B2'):
            break
    assert _world(mem)['garrison']['ネクスドリア'] == home
    assert _plan_region(mem)['general_override']['4-B2'] == 'クランベリー'


def test_a_dropped_dakuten_in_the_walk_is_folded_back_to_the_roster():
    """g1075 2026-10-31: キャンティー/ポセイトン readings held 4-B1 ~10 min."""
    mem = boss_site_memory()
    misread = ['アルファルファ', 'ゼウス', 'ラズベリー', 'キャンティー',
               'ココット', 'リースリング']
    actions = RosterWalk(misread).run(mem)
    assert actions[0][0] == policy.pad('down')
    assert mem['general_list_scan']['end'] == 'wrapped'
    assert _world(mem)['garrison']['ネクスドリア'] == ROSTER


def boss_site_memory():
    """Chapter 4 4-B2 sortie from its legal canonical source castle."""
    from docich import hanjuku_chart as chart
    normal = [c for c in chart.CASTLE_NAMES[4] if c not in ('アルマムーン', 'ボス')]
    return {'chapter': 4, 'tick': 140000, 'active': '4-B2', 'orders': {'4-B2': 'pending'},
            'captured': normal, 'lost': [], 'card_stock': {'クースカン': 3, 'グリンボー': 40},
            'source_override': {'4-B2': 'ネクスドリア'}}


HOME = ['どうし', 'ピスタチオ', 'キッシュ', 'クランベリー', 'アポロン', 'ヘスティア']


def test_a_dropped_dakuten_in_the_walk_does_not_hold_a_boss_sortie():
    """The same misread during the walk held the g1075 4-B1 sortie as an
    unverifiable identity until the input stall."""
    mem = boss_site_memory()
    misread = ['どうし', 'ピスタチオ', 'キッシュ', 'クランヘリー', 'アポロン', 'ヘスティア']
    rw = RosterWalk(misread)
    for _ in range(10):
        rw.step(mem)
        if (mem.get('general_list_scan') or {}).get('end'):
            break
    assert mem['general_list_scan']['end'] == 'wrapped'
    # The walked list folds back to the roster; the weak-first クランベリー
    # pick keeps moving as one release-separated run for the known distance.
    for _ in range(15):
        actions = rw.step(mem)
        if (_plan_region(mem).get('general_override') or {}).get('4-B2'):
            break
    assert _world(mem)['garrison']['ネクスドリア'] == HOME
    assert _plan_region(mem)['general_override']['4-B2'] == 'クランベリー'
    held = [r for r in mem['_records']
            if r.get('reason') == '出撃一覧の本人・カーソルを確認できないため保留']
    assert not held


def test_a_spaced_general_name_is_one_strictly_visible_menu_option():
    screen = general_list(['ココット', 'ラ ターシュ', 'ゼウス'], 1)
    assert policy._present_generals(screen) == ['ココット', 'ラ ターシュ', 'ゼウス']
    assert policy._general_visible(screen, 'ラ ターシュ')
    assert policy.menu_to(screen, 'ラ ターシュ') == 'here'


def test_a_spaced_general_name_in_the_walk_does_not_hold_a_boss_sortie():
    """docich#6715: ラ ターシュ is one roster row, not two unknown generals."""
    mem = boss_site_memory()
    home = ['どうし', 'ピスタチオ', 'キッシュ', 'クランベリー',
            'ラ ターシュ', 'アポロン', 'ヘスティア']
    rw = RosterWalk(home)
    for _ in range(12):
        rw.step(mem)
        if (mem.get('general_list_scan') or {}).get('end'):
            break
    assert mem['general_list_scan']['end'] == 'wrapped'
    for _ in range(15):
        rw.step(mem)
        if (_plan_region(mem).get('general_override') or {}).get('4-B2'):
            break
    assert _world(mem)['garrison']['ネクスドリア'] == home
    assert _plan_region(mem)['general_override']['4-B2'] == 'クランベリー'
    assert _plan_region(mem)['orders']['4-B2'] != 'failed'
    held = [r for r in mem['_records']
            if r.get('reason') == '出撃一覧の本人・カーソルを確認できないため保留']
    assert not held


def test_a_dropped_dakuten_on_the_visible_page_does_not_hold_a_boss_sortie():
    mem = boss_site_memory()
    rw = RosterWalk(HOME)

    def misread_wrap_frame(screen, mem):
        # Only the wrap frame (cursor home, names already read) drops the mark.
        scan = mem.get('general_list_scan') or {}
        if rw.i == 0 and scan.get('names'):
            w = min(max(0, rw.i - (rw.W - 1)), max(0, len(rw.names) - rw.W))
            names = [g.replace('クランベリー', 'クランヘリー')
                     for g in rw.names[w:w + rw.W]]
            return general_list(names, rw.i - w)
        return screen

    rw.mutate = misread_wrap_frame
    for _ in range(10):
        actions = rw.step(mem)
        if (mem.get('general_list_scan') or {}).get('end'):
            break
    assert mem['general_list_scan']['end'] == 'wrapped'
    # The walked list folds back to the roster; the weak-first クランベリー
    # pick keeps moving as one release-separated run for the known distance.
    for _ in range(15):
        rw.step(mem)
        if (_plan_region(mem).get('general_override') or {}).get('4-B2'):
            break
    assert _world(mem)['garrison']['ネクスドリア'] == HOME
    assert _plan_region(mem)['general_override']['4-B2'] == 'クランベリー'
    held = [r for r in mem['_records']
            if r.get('reason') == '出撃一覧の本人・カーソルを確認できないため保留']
    assert not held


def test_a_completed_roster_settles_a_blind_launch_probe():
    """g1133 2026-11-05: chapter 6's Y view drew units as portraits, so the
    launch probe could never see the committed unit; the source roster is the
    evidence that settles it."""
    from docich.hanjuku.state.regions import world as _world, plan as _plan_region, sorties as _sorties, flow as _flow
    mem = memory()
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'スペンソニア', 'status': 'en_route', 'tick': 400}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'スペンソニア',
        'reads': 3, 'baseline': [], 'blind': True, 'tick': 400}}
    gone = [g for g in ROSTER if g != 'ゼウス']
    mem['general_list_scan'] = {'step': '1-C1', 'castle': 'アルマムーン',
                                'end': 'wrapped', 'names': gone, 'presses': 6,
                                'tick': mem['tick']}
    walk(mem, [general_list(gone, 0)])
    assert '1-A3' not in (_flow(mem).get('launch_probe') or {})
    assert _plan_region(mem)['orders']['1-A3'] == 'launched'
    assert not (_flow(mem).get('launch_miss') or {}).get('1-A3')
    (record,) = [r for r in mem['_records'] if r['decision'] == 'sortie_launch_confirmed']
    assert record['general'] == 'ゼウス' and record['observed_metric']['castle'] == 'アルマムーン'


def test_a_roster_confirmed_launch_clears_an_earlier_launch_miss():
    """docich#6276: a roster-confirmed launch must clear launch_miss, the same
    way confirm_sortie_launch_from_field does. Before the fix the miss from an
    earlier general's attempt on the same step survived the confirmation, so
    the next general's single miss hit LAUNCH_MISS_LIMIT and failed the step
    (g1506 ch1 4-6: パプリカ miss 22:38:47, ビシソワーズ confirmed 22:41:54,
    ラズベリー failed 23:06:52 with misses: 2)."""
    from docich.hanjuku.state.regions import world as _world, plan as _plan_region, sorties as _sorties, flow as _flow
    mem = memory()
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'スペンソニア', 'status': 'en_route', 'tick': 400}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'スペンソニア',
        'reads': 3, 'baseline': [], 'blind': True, 'tick': 400}}
    _flow(mem)['launch_miss'] = {'1-A3': 1}
    gone = [g for g in ROSTER if g != 'ゼウス']
    mem['general_list_scan'] = {'step': '1-C1', 'castle': 'アルマムーン',
                                'end': 'wrapped', 'names': gone, 'presses': 6,
                                'tick': mem['tick']}
    walk(mem, [general_list(gone, 0)])
    assert '1-A3' not in (_flow(mem).get('launch_probe') or {})
    assert _plan_region(mem)['orders']['1-A3'] == 'launched'
    assert not (_flow(mem).get('launch_miss') or {}).get('1-A3')
    (record,) = [r for r in mem['_records'] if r['decision'] == 'sortie_launch_confirmed']
    assert record['general'] == 'ゼウス'


def test_a_completed_roster_still_listing_him_rolls_the_launch_back():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory()
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'スペンソニア', 'status': 'en_route', 'tick': 400}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'スペンソニア',
        'reads': 3, 'baseline': [], 'blind': True, 'tick': 400}}
    _world(mem)['garrison'] = {'アルマムーン': ['ゼウス', 'ヴィーナス']}
    mem['general_list_scan'] = {'step': '1-C1', 'castle': 'アルマムーン',
                                'end': 'wrapped', 'names': ROSTER, 'presses': 6,
                                'tick': mem['tick']}
    walk(mem, [general_list(ROSTER, 0)])
    assert '1-A3' not in (_flow(mem).get('launch_probe') or {})
    assert _plan_region(mem)['orders']['1-A3'] == 'pending'
    assert _flow(mem)['launch_miss']['1-A3'] == 1


def test_a_roster_read_settles_a_probe_before_the_marker_surveys_finish():
    """The roster often arrives first (g1133 00:38:04 survey, 00:38:40 roster)."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory()
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'スペンソニア', 'status': 'en_route', 'tick': 400}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'スペンソニア',
        'reads': 1, 'baseline': [], 'tick': 400}}
    gone = [g for g in ROSTER if g != 'ゼウス']
    mem['general_list_scan'] = {'step': '1-C1', 'castle': 'アルマムーン',
                                'end': 'stalled', 'names': gone, 'presses': 6,
                                'tick': mem['tick']}
    walk(mem, [general_list(gone, 0)])
    assert '1-A3' not in (_flow(mem).get('launch_probe') or {})
    assert _plan_region(mem)['orders']['1-A3'] == 'launched'
    assert not (_flow(mem).get('launch_miss') or {}).get('1-A3')


def test_a_short_list_still_listing_him_rolls_a_kept_probe_back():
    """docich#3515: one-general castles never start a walk, so the kept probe
    must settle from the short list itself."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory()
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'ボス', 'status': 'en_route', 'tick': 400,
                               'launch_kept': True}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'ボス',
        'reads': 3, 'baseline': [], 'blind': True, 'kept': True, 'tick': 400}}
    mem['garrison'] = {'アルマムーン': []}
    walk(mem, [general_list(['ゼウス', 'ココット'], 0)])
    assert '1-A3' not in (_flow(mem).get('launch_probe') or {})
    assert _plan_region(mem)['orders']['1-A3'] == 'pending'
    assert _flow(mem)['launch_miss']['1-A3'] == 1


def test_a_roster_probe_reads_and_backs_out_without_sending():
    """docich#3515: the read-only probe settles the phantom, then leaves
    without selecting a general."""
    from docich import hanjuku_chart as chart
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory()
    mem['chapter'] = 6
    owned = [c for c in chart.castles(6) if not chart.is_boss_castle(c)]
    mem['captured'] = list(owned)
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'ボス', 'status': 'en_route', 'tick': 400,
                               'launch_kept': True}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'ボス',
        'reads': 3, 'baseline': [], 'blind': True, 'kept': True, 'tick': 400}}
    probe_order = {'step': 'Mprobe', 'general': 'しょうぐん', 'source': 'アルマムーン',
                   'target': 'ボス', 'cards': [], 'after': None, 'purpose': 'attack',
                   'note': 'probe', 'source_probe': True, 'roster_probe': True}
    _plan_region(mem)['chart_plan'] = {'orders': [probe_order]}
    _plan_region(mem)['active'] = 'Mprobe'
    _plan_region(mem)['orders']['Mprobe'] = 'pending'
    mem['garrison'] = {'アルマムーン': []}
    (actions,) = walk(mem, [general_list(['ゼウス', 'ココット'], 0)])
    assert actions == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders']['Mprobe'] == 'done'
    assert _plan_region(mem)['orders']['1-A3'] == 'pending'
    assert '1-A3' not in _sorties(mem)
    assert any(r['decision'] == 'roster_probe_complete' for r in mem['_records'])


def test_an_executable_source_probe_with_no_sendable_spare_finishes_as_negative_evidence():
    """#7330: a probe that proves the list has only the forbidden hero is a
    negative read, not a failed sortie launch."""
    mem = memory()
    mem['chapter'] = 3
    probe_order = {'step': 'Mprobe', 'general': '—', 'source': 'アルマムーン',
                   'target': 'グリン', 'cards': [], 'after': None,
                   'purpose': 'retake', 'note': 'probe', 'source_probe': True}
    _plan_region(mem)['chart_plan'] = {'orders': [probe_order]}
    _plan_region(mem)['active'] = 'Mprobe'
    _plan_region(mem)['orders'] = {'Mprobe': 'pending'}
    mem['captured'] = ['アルマムーン', 'リグア']
    mem['garrison'] = {'アルマムーン': ['どうし'], 'リグア': ['レモン']}

    (actions,) = walk(mem, [general_list(['どうし'], 0)])

    assert actions == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders']['Mprobe'] == 'done'
    assert any(r['decision'] == 'source_probe_no_sendable_actor' for r in mem['_records'])
    assert not any(r['decision'] == 'order_failed' for r in mem['_records'])


def test_incomplete_long_roster_keeps_due_for_retry():
    """An interrupted four-plus-name scan must not consume a blind launch read."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory()
    mem['roster_read_due'] = {'アルマムーン': 490}
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'ボス', 'status': 'en_route', 'tick': 400}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'ボス',
        'reads': 3, 'blind': True, 'kept': True, 'tick': 400}}
    # The walk reached its safety limit, not the end of the roster.
    mem['general_list_scan'] = {'step': '1-C1', 'castle': 'アルマムーン',
                                'end': 'limit', 'names': ROSTER[:4],
                                'presses': 16, 'tick': mem['tick']}
    walk(mem, [general_list(ROSTER[:4], 0)])
    assert mem['roster_read_due'] == {'アルマムーン': 490}
    assert '1-A3' in _flow(mem)['launch_probe']
    assert _plan_region(mem)['orders']['1-A3'] == 'launched'


def test_a_full_army_roster_wraps_inside_the_scaled_press_limit():
    """g1190 2026-11-16 33-4: イデ！'s boss-phase roster held 18 generals; the
    flat 16-press cap ended every walk at 'limit', roster_read_due never
    cleared and the interim probe was re-issued 100+ times. The country's
    general count bounds the walk instead."""
    army = ['どうし', 'アルファルファ', 'ナストリーニ', 'ランプータン', 'デュオニソス', 'キャロット',
            'カペリーニ', 'ドリアン', 'ソーピニヨン', 'シャルドネ', 'オレガノ', 'シフォン',
            'コンポート', 'ユイートル', 'セミヨン', 'バーミセリ', 'バラクーダ', 'ビシソワーズ']

    mem = boss_site_memory()
    mem['country_general_count'] = {'count': 32, 'scope': [4, '140-0']}
    mem['roster_read_due'] = {'ネクスドリア': 139990, 'アルマムン': 139980}
    actions = RosterWalk(army).run(mem)
    assert actions[0][0] == policy.pad('down')
    # Batches still count one press per tap; the scaled bound covers the lap.
    assert mem['general_list_scan']['presses'] > 16
    assert mem['general_list_scan']['end'] == 'wrapped'
    assert _world(mem)['garrison']['ネクスドリア'] == army
    # The completed read settles this castle's due request without clearing another castle alias.
    assert mem['roster_read_due'] == {'アルマムン': 139980}


def test_the_army_count_fallback_keeps_the_flat_limit():
    """Without a country count the old 16-press bound still ends the walk."""
    army = ['どうし', 'アルファルファ', 'ナストリーニ', 'ランプータン', 'デュオニソス', 'キャロット',
            'カペリーニ', 'ドリアン', 'ソーピニヨン', 'シャルドネ', 'オレガノ', 'シフォン',
            'コンポート', 'ユイートル', 'セミヨン', 'バーミセリ', 'バラクーダ', 'ビシソワーズ']

    mem = boss_site_memory()
    RosterWalk(army, wrap=False).run(mem)
    assert mem['general_list_scan']['presses'] >= 16
    assert mem['general_list_scan']['end'] == 'limit'


@pytest.mark.parametrize('count', [4, 5, 6, 7])
def test_an_in_page_roster_is_read_in_one_or_two_observations(count):
    """A roster that fits the eight-row window is complete on the first page;
    the walk only has to see the cursor come back, in one or two batches."""
    from docich.hanjuku.os_layer.readers import GENERAL_HP
    names = list(GENERAL_HP)[:count]
    mem = boss_site_memory()
    actions = RosterWalk(names, window=8).run(mem)
    assert len(actions) <= 3
    assert mem['general_list_scan']['end'] == 'wrapped'
    assert _world(mem)['garrison']['ネクスドリア'] == names
    # The first observation is already a released batch, never one tap per row.
    pads = [a for a in actions[0] if a.get('type') == 'pad']
    assert len(pads) > 1
    assert all(a.get('ms') == 35 for a in actions[0] if a.get('type') == 'wait')


@pytest.mark.parametrize('count', [12, 16])
@pytest.mark.parametrize('wrap', [True, False])
def test_a_scrolling_roster_is_read_without_missing_a_name(count, wrap):
    """Longer rosters scroll in batches; the walk still ends with every name."""
    from docich.hanjuku.os_layer.readers import GENERAL_HP
    names = list(GENERAL_HP)[:count]
    mem = boss_site_memory()
    actions = RosterWalk(names, wrap=wrap, window=8).run(mem)
    scan = mem['general_list_scan']
    assert set(scan['names']) == set(names)
    if wrap:
        # A wrap batch can jump the last page, so the lap is verified one
        # press at a time before 'wrapped' is claimed.
        assert scan['end'] == 'wrapped'
        assert len(actions) <= count + 8
    else:
        # A non-wrapping list ends at the last row: 'stalled' or the press
        # bound, but never before every name was read.
        assert scan['end'] in ('stalled', 'limit')
        assert len(actions) <= 8
    assert _world(mem)['garrison']['ネクスドリア'] == names


def test_scan_batches_keep_menu_feedback_and_the_fast_interval():
    """The released down batches must stay inside the 250 ms feedback path."""
    from docich.hanjuku.os_layer.commands import menu_navigation_feedback
    from docich.hanjuku.os_layer.readers import GENERAL_HP
    from test_hanjuku_menu_cursor_tempo import entry, state
    mem = boss_site_memory()
    screen = general_list(list(GENERAL_HP)[:8], 0)
    actions = policy.deploy_step(screen, mem)
    pads = [a for a in actions if a.get('type') == 'pad']
    assert len(pads) > 1
    observed = state(screen)
    assert menu_navigation_feedback(observed, actions)
    assert entry.observation_interval_ms(observed, actions) == 250


def test_the_status_name_check_folds_the_half_width_exclamation():
    """The status panel draws イデ！ as イデ！; that castle is still the source."""
    from docich import hanjuku_chart as chart
    from docich.hanjuku_screen import Screen
    order = {'step': 'I:9', 'general': 'どうし', 'source': 'イデ！', 'target': 'ボス',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 9, 'orders': {'I:9': 'pending'}, 'picked': [], '_records': [],
           'active': 'I:9', 'launched_orders': {'I:9': order},
           'cursor': list(chart.castles(9)['オシロガ'])}
    status = Screen(lines=[], hand=None, kind='castle_menu',
                    text='しゅつげきイデ!じょうステータスしゅうにゅう30Gレベル3しょうぐん18めいどうし')
    assert policy._check_source_castle(status, mem, order) == [policy.pad('b')]
    assert mem['castle_verified'] == 'I:9'
    assert mem['cursor'] == list(chart.castles(9)['イデ！'])
    assert not [r for r in mem['_records'] if r['decision'] == 'source_castle_mismatch']


def test_a_finished_interim_order_leaves_the_slot():
    """g1190 chapter 9: roster probe I:381454:101 completed 'done', the state
    budget pruned its orders entry, and the absent status read as "not
    started" — the same read-only order re-issued for hours. Retiring the
    interim slot on the terminal state breaks that loop."""
    from docich.hanjuku.strategy.orders import _finish_order
    mem = {'chapter': 9, 'orders': {}, '_records': [], 'picked': [],
           'chart_adjust': {'interim_order': {'step': 'I:381454:101', 'general': 'しょうぐん',
                                              'source': 'イデ！', 'target': 'ボス',
                                              'roster_probe': True}}}
    _plan_region(mem)['active'] = 'I:381454:101'
    _finish_order(mem, 'done', reason='読取のみの指示を終了')
    assert mem['chart_adjust']['interim_order'] is None


def test_a_pruned_interim_status_does_not_block_the_next_mint():
    """The state budget prune can beat _finish_order to the slot (a status
    written directly, or an order finished by another path). A started step
    whose orders entry vanished is treated as finished, not busy."""
    from docich.hanjuku.strategy.replan import _mechanical_interim
    state = {'interim_order': {'step': 'I:381454:101', 'general': 'しょうぐん',
                               'source': 'イデ！', 'target': 'ボス',
                               'roster_probe': True}}
    mem = {'chapter': 9, 'tick': 5000, 'orders': {}, '_records': [], 'picked': [],
           'chart_adjust': state, 'captured': [], 'lost': [],
           'order_start_tick': {'I:381454:101': 4990}}
    _mechanical_interim(mem, state, '381454', 'd')
    assert state.get('interim_order') is None or \
        state['interim_order']['step'] != 'I:381454:101'


def test_partial_short_ocr_during_scan_does_not_settle_probe():
    """A truncated visible page is not proof of a short roster mid-scan."""
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory()
    mem['roster_read_due'] = {'アルマムーン': 490}
    _plan_region(mem)['orders']['1-A3'] = 'launched'
    mem['sorties'] = {'1-A3': {'general': 'ゼウス', 'source': 'アルマムーン',
                               'target': 'ボス', 'status': 'en_route', 'tick': 400}}
    _flow(mem)['launch_probe'] = {'1-A3': {
        'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'ボス',
        'reads': 3, 'blind': True, 'kept': True, 'tick': 400}}
    mem['general_list_scan'] = {'step': '1-C1', 'castle': 'アルマムーン',
                                'end': 'limit', 'names': ROSTER[:4],
                                'presses': 16, 'tick': mem['tick']}
    walk(mem, [general_list(ROSTER[:2], 0)])
    assert 'アルマムーン' in mem['roster_read_due']
    assert '1-A3' in _flow(mem)['launch_probe']


@pytest.mark.parametrize('names', [['どうし', 'ココット', 'レモン'], ['ココット']])
def test_a_staging_boss_probe_keeps_the_hub_floor_on_the_list_it_reads(names):
    """Chapter 12: the hub list is unread after a recruiting month, so the wave
    is planned as a probe; the list it opens must still leave the floor."""
    from docich import hanjuku_chart as chart
    hub = 'ヘリオポリス'
    mem = memory()
    mem['chapter'] = 12
    mem['captured'] = [c for c in chart.castles(12) if not chart.is_boss_castle(c)]
    mem['boss_spawned'] = 12
    mem['boss_staging'] = {'chapter': 12, 'phase': 'ready', 'since': 400, 'started': 400,
                           'reverts': 0}
    if 'どうし' in names:
        mem['hero_post'] = {'castle': hub, 'tick': 450}
    probe_order = {'step': 'A:12345678:Mprobe', 'general': '—', 'source': hub,
                   'target': 'ボス', 'cards': [], 'after': None, 'purpose': 'attack',
                   'note': 'probe', 'source_probe': True}
    _plan_region(mem)['chart_plan'] = {'orders': [probe_order]}
    _plan_region(mem)['active'] = probe_order['step']
    _plan_region(mem)['orders'] = {probe_order['step']: 'pending'}
    mem['garrison'] = {}

    (actions,) = walk(mem, [general_list(names, 0)])

    assert actions == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders'][probe_order['step']] == 'done'
    assert any(r['decision'] == 'source_probe_no_sendable_actor' for r in mem['_records'])
