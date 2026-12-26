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
# Lines only a fight writes. The command box between them stays for less than
# one burst, which picks its first row and leaves the three cards unused.
# 「ボスモンスター○○しゅつげん!」 is the last page before the first box.
FIGHT_TEXT = ('こうげき', 'ポイント', 'ダメージ', 'もういっちょ', 'ボスモンスター')
CURTAIN_HP = 300        # a boss last read above this is still standing


def _ms(frames):
    return max(16, round(frames * 1000 / FPS))


def _burst():
    tap = {'type': 'pad', 'buttons': ['a'], 'hold_ms': _ms(TAP_FRAMES)}
    gap = {'type': 'wait', 'ms': _ms(GAP_FRAMES)}
    return [action for _ in range(TAPS) for action in (tap, gap)][:-1]


def _boss_hp(mem):
    seen = mem.get('boss_hp_seen')
    hp = seen.get('hp') if isinstance(seen, dict) else None
    return hp if type(hp) is int else None


def note(mem, phase, kind, text=''):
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
        # Only the first army hears the boss speak. The next ones start at his
        # monster: 24 HP ココット, ユイートル and シャルドネ each died with three
        # ビッグウェイブ in hand (g1841 chapter 6, 2026-12-24 22:35-22:51).
        scene = 'boss' if _boss_hp(mem) is None else 'boss_battle'
    elif scene == 'boss' and any(word in text for word in FIGHT_TEXT):
        scene = 'boss_battle'
    elif scene == 'boss' and kind not in SCENE_KINDS:
        scene = 'boss_battle'      # the panel or a command box: its own flow paces it
    elif scene == 'boss_battle' and phase == 'concert' and (_boss_hp(mem) or 0) <= CURTAIN_HP:
        scene = 'boss'             # the curtain scene after the battle
    if scene:
        mem['story_scene'] = scene
    else:
        mem.pop('story_scene', None)
    return scene


# Where the puppet on the story's TV reads as a hand. The choices of a page
# without readable rows (camp menus, the load screen, the priest) lie outside.
PUPPET_X, PUPPET_Y = (112, 126), (66, 98)


def _choosing(screen, kind, text):
    """A hand that could point at a choice, not the puppet on the story's TV.

    g1874 2026-12-26 13:41:04: the end of chapter 2 is told by puppets on a TV.
    One reads as a hand, so four pages got one A each after seven observations.
    """
    if screen.hand is None:
        return False
    x, y = screen.hand[0], screen.hand[1]
    return not (kind == 'text' and text and not getattr(screen, 'menu_rows', None)
                and '?' not in text and '？' not in text
                and PUPPET_X[0] <= x <= PUPPET_X[1] and PUPPET_Y[0] <= y <= PUPPET_Y[1])


def step(screen, mem, phase, kind, actions, *, guarded=False):
    """The page-turning burst, or None to keep the planned input."""
    if not rta_chart.enabled():
        return None
    text = str(getattr(screen, 'text', '') or '').replace(' ', '')
    if (note(mem, phase, kind, text) not in ('opening', 'boss') or guarded
            or mem.get('bijin_gift_hold') is True or mem.get('bijin_guard')
            or mem.get('bijin_pace')):
        return None
    party = mem.get('starter_party')
    if (phase not in PHASES or kind not in ('text', 'unknown') or _choosing(screen, kind, text)
            or (isinstance(party, dict) and not party.get('confirm_sent'))):
        return None
    if actions and not (len(actions) == 1 and actions[0].get('buttons') == ['a']):
        return None
    return _burst()
