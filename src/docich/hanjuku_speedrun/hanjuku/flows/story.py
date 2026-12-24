"""Story scenes: turn their pages with several A presses per observation.

Measured 2026-12-23 (seed 1 of the chart trials): 480 observations before the
first map, 50 between the boss entry and its first panel and 520 between the
boss's defeat and chapter 2 were scripted text, about 40% of chapter 1. One
observation costs about 0.8 s and sent at most one A.

Only scenes that cannot ask anything are turned this way: a new game or
chapter before its first map, and the talk around a boss battle. The monthly
events and the summon battles keep their own reviewed pacing, because there an
early A can land on a choice.
"""
from __future__ import annotations

from docich.hanjuku_speedrun.hanjuku.os_layer.commands import FPS
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

PHASES = frozenset({'concert', 'event', 'dialogue'})
# Pages appear between these kinds of screen; anything else ended the scene.
SCENE_KINDS = frozenset({'text', 'unknown', 'boss_attack_started'})
FIELD_KINDS = frozenset({'map', 'main_menu', 'month_menu', 'world_map', 'castle_menu'})
TAP_FRAMES, GAP_FRAMES, TAPS = 4, 4, 8


def _ms(frames):
    return max(16, round(frames * 1000 / FPS))


def _burst():
    tap = {'type': 'pad', 'buttons': ['a'], 'hold_ms': _ms(TAP_FRAMES)}
    gap = {'type': 'wait', 'ms': _ms(GAP_FRAMES)}
    return [action for _ in range(TAPS) for action in (tap, gap)][:-1]


def note(mem, phase, kind):
    """Follow which scripted scene is on: 'opening', 'boss', 'field' or none."""
    scene = mem.get('story_scene')
    if kind in FIELD_KINDS:
        # The game is being played: the opening is over until the next chapter
        # ends. The transition mark used to outlive it, so every unread frame
        # of chapter 2 got eight A presses: they closed the Y map just opened
        # for a jump and opened menus nobody asked for (g1841, 2026-12-24).
        scene = 'field'
        mem.pop('chapter_transition_pending', None)
    elif mem.get('chapter_transition_pending') or scene is None and (not mem.get('chapter') and not mem.get('resume_chapter_pending')):
        scene = 'opening'
    elif kind == 'boss_attack_started':
        scene = 'boss'
    elif scene == 'boss' and kind not in SCENE_KINDS:
        scene = 'boss_battle'      # the panel or a command box: its own flow paces it
    elif scene == 'boss_battle' and phase == 'concert':
        scene = 'boss'             # the curtain scene after the battle
    if scene:
        mem['story_scene'] = scene
    else:
        mem.pop('story_scene', None)
    return scene


def step(screen, mem, phase, kind, actions, *, guarded=False):
    """The page-turning burst, or None to keep the planned input."""
    if not rta_chart.enabled():
        return None
    if (note(mem, phase, kind) not in ('opening', 'boss') or guarded
            or mem.get('bijin_gift_hold') is True or mem.get('bijin_guard')
            or mem.get('bijin_pace')):
        return None
    party = mem.get('starter_party')
    if (phase not in PHASES or kind not in ('text', 'unknown') or screen.hand is not None
            or (isinstance(party, dict) and not party.get('confirm_sent'))):
        return None
    if actions and not (len(actions) == 1 and actions[0].get('buttons') == ['a']):
        return None
    return _burst()
