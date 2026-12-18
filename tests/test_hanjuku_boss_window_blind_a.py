"""#6991: unresolved boss entries must not receive the unchecked scripted-scene A."""

import docich.hanjuku.orchestrator as orchestrator
import docich.hanjuku.os_layer.screen as screen_module
from docich.hanjuku.orchestrator import decide
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_screen import Screen


def solid(rgb=(255, 255, 255)):
    return Frame(256, 224, bytes(rgb) * (256 * 224))


def boss_entry_memory(tick=100, entry_tick=100):
    return {'chapter': 12, 'tick': tick,
            'boss_entry_last': {'ジェラート': {
                'general': 'ジェラート', 'castle': 'ボス', 'side': 'attack',
                'entry_evidence': 'measured_boss_entry', 'tick': entry_tick}}}


def install_event_text(monkeypatch, hand=None, phase='event'):
    monkeypatch.setattr(screen_module, 'parse',
                        lambda frame, phase=None: Screen([], hand, 'ボスのもとへせめこんだ', kind='text'))
    monkeypatch.setattr(orchestrator, 'classify', lambda frame: phase)


def decide_n(mem, count):
    state = {'policy': mem}
    frame = solid()
    actions = []
    for _ in range(count):
        actions, state = decide(frame, state)
    return actions, state


def test_recent_boss_entry_suppresses_legacy_a_and_uses_only_the_bounded_burst(monkeypatch):
    install_event_text(monkeypatch)
    state = {'policy': boss_entry_memory()}
    frame = solid()
    presses = []
    for _ in range(13):
        actions, state = decide(frame, state)
        presses.append(actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}])
    assert presses == [False, False, False, True, False, False, True,
                       False, False, True, False, False, False]
    watch = state['policy']['unknown_hold_watch']
    assert watch['presses'] == 3
    assert not [r for r in state.get('_records', []) if r['decision'] == 'event_text_advance']


def test_expired_boss_entry_window_keeps_the_legacy_scripted_scene_confirm(monkeypatch):
    install_event_text(monkeypatch)
    actions, _state = decide_n(boss_entry_memory(tick=1000, entry_tick=100), 1)
    assert actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}]


def test_live_boss_entry_battle_record_also_suppresses_legacy_a(monkeypatch):
    install_event_text(monkeypatch)
    mem = {'chapter': 12, 'tick': 100,
           'battle': {'enemy': None, 'ally': 'ジェラート', 'panel': 'boss_entry_seed',
                      'precombat': True, 'summon_scene': True,
                      'entry_evidence': 'measured_boss_entry'}}
    actions, state = decide(solid(), {'policy': mem})
    assert actions == []
    assert state['policy']['unknown_hold_watch']['presses'] == 0


def test_an_unrecognized_hand_cursor_does_not_reenable_the_blind_a(monkeypatch):
    install_event_text(monkeypatch, hand=(80, 192))
    state = {'policy': boss_entry_memory()}
    frame = solid()
    presses = []
    for _ in range(6):
        actions, state = decide(frame, state)
        presses.append(actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}])
    assert presses == [False, False, False, True, False, False]
    assert state['policy']['unknown_hold_watch']['presses'] == 1


def test_a_blinking_hand_cursor_does_not_hide_a_frozen_boss_entry_text(monkeypatch):
    """docich#7255: the boss-entry guard's bounded A must use the text identity.

    The live post-entry dialogue kept one readable line while the cursor/background
    animation changed every raw digest. With no live battle record the total-frame
    battle shortcut did not apply, the hand cursor kept the frame out of
    plain_text_hold, and the bounded owner never reached its unchanged-frame proof.
    """
    install_event_text(monkeypatch, hand=(80, 192), phase='dialogue')
    mem = boss_entry_memory()
    _plan_region(mem)['active'] = 'A:da59c2da:M2c5bc5'
    state = {'policy': mem}
    presses = []
    records = []
    for index in range(6):
        actions, state = decide(solid((index + 1, 0, 0)), state)
        presses.append(actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}])
        records.extend(state.get('_records') or [])
    assert presses == [False, False, False, True, False, False]
    assert state['policy']['unknown_hold_watch']['presses'] == 1
    advances = [r for r in records if r['decision'] == 'unknown_hold_advance']
    assert len(advances) == 1


def test_dialogue_text_also_stays_on_the_bounded_boss_entry_owner(monkeypatch):
    """A plain-text shape must not route around #6991 through event_text_advance."""
    install_event_text(monkeypatch, phase='dialogue')
    state = {'policy': boss_entry_memory()}
    frame = solid()
    records = []
    for _ in range(4):
        _actions, state = decide(frame, state)
        records.extend(state.get('_records') or [])
    assert not [r for r in records if r['decision'] == 'event_text_advance']
    assert [r for r in records if r['decision'] == 'unknown_hold_advance']
