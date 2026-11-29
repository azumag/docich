"""An absent roster name at the end of a full top-to-end walk marks it lost.

ch9 2026-11-17 (driver, origin/main b90bb2f67): all 15 boss pursuits closed
general_not_found. The two generals had left the country list, but nothing
wrote generals_lost, so the wave kept them and every later pursuit failed.
"""
from pathlib import Path
from types import SimpleNamespace

from docich.hanjuku.flows import boss_pursuit as bp
from docich.hanjuku.flows import house

LIST = ['どうし', 'ココット', 'レモン']


def memory(general='ポワソン'):
    return {'chapter': 9, 'tick': 5000,
            bp.LIST_KEY: {general: {'step': 'A', 'launched': 3000}},
            'boss_pursuit': {'general': general, 'step': 'A', 'phase': 'pick',
                             'reads': 0, 'seeks': 0, 'x_retries': 0}}


def screen(selected):
    return SimpleNamespace(kind='text', hand=None, selected=selected, text='')


def feed(monkeypatch, names, selected):
    """Feed one roster read per step, with a controllable cursor position."""
    it = iter(names)
    monkeypatch.setattr(house, 'roster', lambda _screen: next(it))
    return [screen(s) for s in selected]


def test_end_of_list_with_general_absent_marks_lost(monkeypatch):
    mem = memory()
    probe = _flow(mem)['boss_pursuit']
    screens = feed(monkeypatch, [LIST] * 5,
                   ['どうし', 'ココット', 'レモン', 'レモン', 'レモン'])
    for s in screens:
        bp.step(s, mem, None)
    assert 'ポワソン' in (mem.get('generals_lost') or [])
    assert probe['phase'] == 'close'
    assert probe['outcome'] == 'general_absent_from_roster'
    assert 'ポワソン' not in (bp.track(mem) or {})


def test_scrolling_list_does_not_mark_lost(monkeypatch):
    mem = memory()
    probe = _flow(mem)['boss_pursuit']
    pages = [['どうし', 'ココット'], ['ココット', 'レモン'],
             ['レモン', 'X'], ['X', 'Y']]
    screens = feed(monkeypatch, pages, ['どうし', 'レモン', 'X', 'Y'])
    for s in screens:
        bp.step(s, mem, None)
    assert not mem.get('generals_lost')
    assert probe['phase'] == 'pick'


def test_list_opened_mid_way_never_marks_absent(monkeypatch):
    """A list opened below its top cannot prove a general is missing."""
    mem = memory()
    probe = _flow(mem)['boss_pursuit']
    screens = feed(monkeypatch, [['ココット', 'レモン']] * 4, ['レモン'] * 4)
    actions = [bp.step(s, mem, None) for s in screens]
    assert actions == [[bp.pad('up')]] * 4
    assert not mem.get('generals_lost')
    assert probe['phase'] == 'pick'
    assert probe.get('outcome') != 'general_absent_from_roster'


FIXTURE = Path(__file__).parent / 'fixtures' / 'hanjuku' / 'roster_absent_end'


def test_real_roster_frames_mark_absent_only_at_list_end():
    """Captured 2026-11-17 r2 roster walk, 32 names, general ポワソン absent.

    The cursor reaches the physical scroll end at f027 and reads stay
    identical; mid-list the same page can repeat once only (f009). Lost must
    fire at the third identical end read (f030), never mid-list.
    """
    from PIL import Image
    from docich.hanjuku.os_layer.pixels import Frame
    from docich.hanjuku.os_layer.screen import parse
    mem = memory()
    fired = None
    for path in sorted(FIXTURE.glob('f*.png')):
        im = Image.open(path).convert('RGB')
        frame = Frame(im.width, im.height, im.tobytes())
        screen = parse(frame)
        bp.step(screen, mem, frame)
        if mem.get('generals_lost') and fired is None:
            fired = path.name
    assert fired == 'f030.png'
    assert mem['generals_lost'] == ['ポワソン']


def test_general_back_in_a_garrison_is_removed_from_lost():
    mem = memory()
    mem['generals_lost'] = ['ポワソン']
    mem['world'] = {'sorties': {}, 'garrison': {'イデ！': ['ポワソン']}}
    bp.track(mem)
    assert mem['generals_lost'] == []


def test_a_write_back_garrison_listing_does_not_heal_a_lost_general():
    # Devin review on #4414: the march record's write-back (orders.
    # _expire_spent_sorties) leaves a camped general in the source garrison.
    # The roster walk then marks him lost; the same stale listing must not
    # call him back home on the next track().
    mem = memory()
    mem['world'] = {'sorties': {}, 'garrison': {'イデ！': ['ポワソン', 'ココット']}}
    bp._mark_lost(mem, 'ポワソン')
    assert mem['generals_lost_garrison'] == {'ポワソン': ['イデ！']}
    bp.track(mem)
    assert mem['generals_lost'] == ['ポワソン']
    assert 'ポワソン' not in mem[bp.LIST_KEY]


def test_a_listing_in_another_castle_still_heals_a_lost_general():
    mem = memory()
    mem['world'] = {'sorties': {}, 'garrison': {'イデ！': ['ポワソン']}}
    bp._mark_lost(mem, 'ポワソン')
    # A real roster read after the loss, in a different castle: a genuine return.
    mem['world']['garrison'] = {'イデ！': [], 'イソ': ['ポワソン']}
    lost_at = mem['generals_lost_at']['ポワソン']
    mem['world']['garrison_observed_at'] = {'イソ': lost_at + 1}
    bp.track(mem)
    assert mem['generals_lost'] == []


def test_a_write_back_after_the_loss_does_not_heal_it():
    # Owner follow-up on #4414 (Devin review): if orders._expire_spent_sorties
    # writes the general back into a garrison *after* the roster walk confirmed
    # the loss, the page is bookkeeping, not a new observation. The old v994
    # castle set alone could call it a different castle and clear the loss.
    import time
    mem = memory()
    mem['world'] = {'sorties': {}, 'garrison': {'イデ！': ['ポワソン']}}
    bp._mark_lost(mem, 'ポワソン')
    at = mem['generals_lost_at']['ポワソン']
    assert at <= time.time() and mem['generals_lost'] == ['ポワソン']
    # The march record's write-back lands later, into a different castle, with
    # no fresh page read (orders._expire_spent_sorties drops observed_at).
    mem['world']['garrison'] = {'イデ！': [], 'イソ': ['ポワソン']}
    mem['world']['garrison_observed_at'] = {'イデ！': at - 10}
    bp.track(mem)
    assert mem['generals_lost'] == ['ポワソン']
    assert 'ポワソン' not in mem[bp.LIST_KEY]

from docich.hanjuku.state.regions import flow as _flow
