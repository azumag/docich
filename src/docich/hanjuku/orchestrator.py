"""Orchestrator: which layer owns this observation, and the no-input fallback.

``decide`` classifies the frame (``os_layer.phase``), parses it, lets the
foreground owners (resume, trade guard, monthly/house/recall transactions)
claim it in priority order and otherwise dispatches on the screen kind to a
``flows`` procedure. It never writes or sends: the caller persists the
returned records and sends the bounded pad actions.
"""
from __future__ import annotations

from .os_layer.pixels import Frame
import time
import unicodedata

from . import decision_log
from .flows import (battle as battle_flow, battle_menus as battle_menus_flow,
                    card_census as card_census_flow,
                    deploy as deploy_flow, egg_recovery as egg_recovery_flow, map as map_flow,
                    month as month_flow, name as name_flow, password as password_flow,
                    prompts as prompts_flow, recall as recall_flow, shop as shop_flow,
                    status_panel)
from .judgment import battle as battle_judgment
from .judgment.balloon import balloon_turn_boundary
from .state.recall_phases import RecallStage
from .strategy import campaign, card_census as card_census_booking, edition, goals, orders as strategy_orders
from .os_layer import readers
from .os_layer.commands import BATTLE_TEXT_HOLD_A_FRAMES, hold_a, hold_battle_open
from .os_layer.navigation import observe_jump_foreground
from .os_layer.phase import classify, shop_exit_confirmation
from .version import BOT_VERSION
from .state.regions import flow as _flow, owned_value, world as _world
from .os_layer.world import SORTIE_BUSY_TICKS
from .state.session_phases import ArmyCheckStage, CardCensusStage, PostMonthStage


# Owner directive (2026-10-03): 保留 is not an end state. When one screen stays
# frozen and the bot has planned no input for more than this many observations,
# decide() sends the phase's default input instead of waiting forever.
#
# The bound sits above every finite wait the policy already resolves itself
# (RECALL_LIMIT=90, EGG_RITUAL_LIMIT=64, RARE_SCAN_LIMIT=32,
# RECRUIT_CANDIDATE_LIMIT=32, MONSTER_MENU_HOLD_LIMIT=30,
# house.STEP_LIMIT=24), so no bounded step is cut short. At the normal 1.5 s
# observation interval 100 observations is 150 s, well inside the 300 s
# screen-stall terminal (hanjuku_run.STALL_SECONDS) that ends the run while
# nothing is being pressed.
NO_INPUT_HOLD_MAX = 100
# docich#4650: the shop's closing confirmation is a two-row yes/no the shop
# flow itself answers with A (its measured default row). When that screen is
# observed outside the shop owner, the no-input backstop waited
# NO_INPUT_HOLD_MAX first -- 150 s in production -- for a key that has no
# alternative. Answer it after a short settle; guarded screens keep the hold.
SHOP_EXIT_HOLD_MAX = 4
# docich#4650: the remaining unowned screens get the same short settle. Each
# helper returns its screen's measured default key only when no flow owns the
# screen; guarded scenes stay fail-closed.
SHOP_LIST_HOLD_MAX = 4
GIFT_REQUEST_HOLD_MAX = 4
MAP_UNOWNED_HOLD_MAX = 10
# A battle command menu owns the screen: it is a decision point, not a scene.
# The g1190 chapter-9 attacks froze on one for 101 observations (minutes) before
# the generic fallback pressed one key. Bound the battle menu's no-input wait
# sooner; the orphan-menu hold and every bounded battle flow stay excluded by
# the same gate.
BATTLE_COMMAND_MENU_HOLD_MAX = 30
# docich#6053 (g1373): an unowned month_menu whose owners all returned []
# sat for the whole 300 s stall terminal; the generic backstop's single B per
# NO_INPUT_HOLD_MAX could not break it. B is the month menu's own safe key
# (never a purchase), so an ownerless frame gets it at the same ~60 s bound
# the map idle already uses, repeating each window until an owner returns.
MONTH_MENU_UNOWNED_STALL = 40
# docich#6100 (g1433, third recurrence after g1373/g1403): one B per ~40
# observations never freed the frame before screen_stalled. While the same
# unowned screen persists, B is pressed every observation for this budget -
# cancel is the only key that cannot start a purchase - then the measured
# も〜おしまい! exit takes over for a bounded tail.
MONTH_MENU_UNOWNED_BUDGET = 24
MONTH_MENU_UNOWNED_HARD_LIMIT = 84
# docich#6163 (g1494): the unowned month menu blinked between two frame
# digests every observation, so the escape's exact-digest guard discarded
# the episode on every flip and presses never reached the B budget. A digest
# outside the episode's pair is admitted only provisionally: it joins the
# pair once a known member returns (the alternation that proves a blink),
# and a foreign digest that holds the frame this many observations without
# a return ends the episode as a real screen change.
MONTH_MENU_UNOWNED_BLINK_LIMIT = 4
# A message box over the field that no flow claims is acknowledged sooner:
# the fallback presses A there anyway (g1067 11:13: a castle-progress notice).
FIELD_TEXT_HOLD_MAX = 4
# A map frame that plans no input is idle, not a scene. g1288 2026-11-20
# 04:24:18-04:26:57 sat on a map for 101 frozen observations (~159 s) before
# the generic 100-observation backstop pressed SELECT, and the month's first
# sortie was delayed by the whole idle. Scan/sortie owners stay excluded
# through ``bounded_wait``; the remaining map wait is bounded at ~60 s so the
# bot resumes steering instead of standing still.
MAP_NO_INPUT_HOLD_MAX = 40
MAP_HOLD_KINDS = frozenset({'map', 'map_target', 'world_map', 'field_menu'})
# The whole map animates constantly (flags blink, units march), so the raw
# frame digest changes every observation and the no-input streak never
# accumulates there: every owner can return [] forever without the generic
# backstop noticing. A legitimate owner never holds a world_map frame longer
# than the bounded fade/settle waits below (Y_JUMP_UNKNOWN_HOLD_MAX = 6), so
# past this many consecutive no-input observations the view is unowned or its
# owner is stuck. B cancels a destination picker; Y closes the owner survey.
WORLD_MAP_NO_INPUT_CLOSE = 12
WORLD_MAP_NO_INPUT_RETRY = 4

# The title screen's つづき (battery-save resume) gets this many tries before a
# blind Start; a new game from the title must never happen while a save exists.
TITLE_CONTINUE_TRIES = 3

BATTLE_TRANSITION_PENDING_KEYS = (
    'successor_seen', 'attack_successor_seen', 'entry_successor_seen',
    'unlocated_successor_seen', 'unlocated_zero_candidate', 'finished_replacement_seen')


def _battle_transition_visuals(frame):
    dark = lambda r, g, b: max(r, g, b) < 25
    edge_dark = lambda r, g, b: max(r, g, b) < 70
    paper = lambda r, g, b: r > 185 and g > 185 and b > 155
    return {
        'dark25': round(frame.fraction((0, 0, 256, 224), dark), 3),
        'battle_edge_dark70': round(frame.fraction((8, 170, 9, 206), edge_dark), 3),
        'battle_paper_left': round(frame.fraction((16, 174, 113, 191), paper), 3),
        'battle_paper_right': round(frame.fraction((146, 174, 234, 191), paper), 3),
        'frame_sha256_12': frame.digest()[:12],
    }




def _note_input_silence(mem, kind, phase, actions, streak):
    """Snapshot live bounded-wait owners as input silence escalates.

    docich#7354: bounded_wait の owner（発射確認・月次・行軍・戦闘等）が活きている間は
    no_input_fallback が抑止される設計で、待ちが無限に延びると外部 watchdog の
    コーナー停止だけが残り、停止時の決定表には誰が待ちを所有していたか残らない。
    連続する無入力観測が 60/150/300 回を超えた時点で一度ずつ、活きている owner
    キーと画面状態を記録し、次の停滞を自己説明可能にする。入力が再開すれば再武装
    する。観測回数で数えるのは、wall-clock を state に残すと cached/uncached の
    再現性が壊れるためで、再起動をまたいでも正しく数え続けられる。診断のみで
    入力計画には使わない。
    """
    if actions:
        mem.pop('_input_silence_count', None)
        mem.pop('_input_silence_reported', None)
        return
    count = mem.get('_input_silence_count')
    count = count + 1 if type(count) is int and 0 <= count < 1000000 else 1
    mem['_input_silence_count'] = count
    reported = mem.setdefault('_input_silence_reported', [])
    if not isinstance(reported, list):
        return
    for threshold in (60, 150, 300):
        if count < threshold or threshold in reported:
            continue
        reported.append(threshold)
        flow_state = _flow(mem)
        owners = {
            'battle': bool(mem.get('battle')),
            'menu_open_grace': bool(menu_open_grace_active(mem)),
        }
        for key in ('house', 'month_sub', 'y_jump', 'resume_egg_ritual', 'launch_probe'):
            if owned_value(mem, key):
                owners[key] = True
        orphan = mem.get('orphan_battle_menu')
        if orphan:
            owners['orphan_battle_menu'] = (
                {'attempts': orphan.get('attempts')}
                if isinstance(orphan, dict) else True
            )
        for key in ('recall', 'sortie_attempt', 'departure_request'):
            value = flow_state.get(key)
            if value:
                owners[key] = sorted(value) if isinstance(value, dict) and len(value) <= 6 else True
        from .state.regions import plan as _plan_region
        metric = {
            'silence_observations': count,
            'threshold': threshold,
            'owners': owners,
            'sortie_launch_pending': mem.get('sortie_launch_pending'),
            'frozen_streak': streak,
            'active_plan': _plan_region(mem).get('active'),
        }
        decision_log._record(mem, 'input_silence_owner_snapshot', screen=kind, phase=phase,
                observed_metric=metric,
                reason='連続する無入力観測が閾値を超えたため、bounded wait のどの owner が待ちを所有しているかを記録する')


def _trace_command_open_frame(mem, kind, phase):
    """Append this frame's kind to a live command-open pending's bounded trace.

    docich#7316/#7332: 救済メニュー開放待ちの窓で記録が途絶えると、致死演出で
    入力不能だったのか、別 owner の前景kindに消費されたのかを決定ログだけでは
    区別できない。pending は評価のたびに生きているため、観測のたびに kind を
    連続重複つぶしの run-length で最大 ``TRACE_MAX`` エントリまで残し、
    清算・破棄・再送の記録が窓の frame 列をそのまま答えられるようにする。
    診断のみで入力計画には使わない。
    """
    cur = mem.get('battle')
    if not isinstance(cur, dict):
        return
    pending = cur.get('command_open_pending')
    if not isinstance(pending, dict):
        return
    trace = pending.setdefault('kind_trace', [])
    if not isinstance(trace, list):
        return
    entry_kind = f"{phase}/{kind}"
    if trace and trace[-1][0] == entry_kind:
        trace[-1][1] += 1
        return
    TRACE_MAX = 24
    if len(trace) >= TRACE_MAX:
        # 窓の終端（致死に至る列）が証拠なので、古い半分を落として残す。
        del trace[:TRACE_MAX // 2]
    trace.append([entry_kind, 1])


def _note_battle_transition_frame(mem, screen, frame, phase):
    """Record visual evidence for an unknown/dark frame inside a live battle.

    The record is diagnostic only: it does not own the frame, does not change
    which confirmation readings are reset, and never plans input.
    """
    cur = mem.get('battle')
    if not isinstance(cur, dict):
        return
    interesting = screen.kind == 'unknown' or phase == 'transition'
    if not interesting:
        cur.pop('battle_transition_frame_episode', None)
        return
    pending = [key for key in BATTLE_TRANSITION_PENDING_KEYS if cur.get(key)]
    if isinstance(cur.get('command_open_pending'), dict):
        pending.append('command_open_pending')
    flow = cur.get('card_flow')
    if isinstance(flow, dict) and isinstance(flow.get('stage'), str):
        pending.append(f"card_flow:{flow['stage']}")
    episode = f"{phase}/{screen.kind}"
    if cur.get('battle_transition_frame_episode') == episode:
        return
    cur['battle_transition_frame_episode'] = episode
    metric = _battle_transition_visuals(frame)
    metric.update({
        'pending': pending,
        'text_chars': len(screen.text or ''),
        'battle_panel_present': screen.battle is not None,
        'hand_present': screen.hand is not None,
    })
    decision_log._record(mem, 'battle_transition_frame', **battle_judgment._battle_labels(cur),
            ally=cur.get('ally'), enemy=cur.get('enemy'), castle=cur.get('castle'), side=cur.get('side'),
            screen=screen.kind, phase=phase,
            observed_metric=metric,
            reason='戦闘確認の途中にunknown/暗転フレームが挟まったため、後で原因を特定できるよう視覚指標を記録する')


def _chapter9_field_recall(mem):
    """docich#3958: let chapter 9's mechanical march see field camps again.

    The monthly pass is off in mechanical mode, so the only live mechanism
    for a general left camping on the field is the map-observed camp recall
    in flows/recall.py. It is not chapter-gated itself: before the boss phase
    ``camp_stays`` is False, so a visible camp is recalled home as in other
    chapters; in the boss phase the same call already re-sends the camp at
    the moving boss. This predicate only decides whether the orchestrator
    hands an idle map frame to that existing flow.
    """
    from .strategy import corridor
    if corridor.mechanical(mem):
        return True
    # docich#4675: any chapter needs the camp recall when the army cannot
    # concentrate. ch1 3-3 ran with next_order None, four castles at one
    # defender each and four generals unaccounted for: no castle could
    # donate or attack, and the monthly pass had nothing to move. A
    # visible camp's recall is then the only way back to two defenders.
    from .state.regions import plan as _plan
    if _plan(mem).get('active') is not None:
        return False
    garrison = (mem.get('world') or {}).get('garrison') or {}
    rows = [names for names in garrison.values() if isinstance(names, list)]
    if not rows:
        return False
    # Owner 2026-11-09: a camped general is never recalled home in the moving
    # boss's phase; recall.camp_stays already enforces that inside the flow.
    return all(len(names) < 2 for names in rows)


# Owner evidence #2076 (g713 UID16229): between a complete battle panel and the
# command box the game draws the menu over several frames. The panel reads
# 'unknown' while the coarse phase can still be 'event', so the generic
# scene-confirm A fired on every one of those frames (UID16229 sent the default
# A on a mid-draw panel). A press from that window can be accepted as soon as
# the box starts taking input and confirm the top row (たまごをつかう) the bot
# never chose, before any cursor evidence exists. Hold this draw window a
# bounded number of observations instead: a box that finishes drawing reads as
# battle_menu and its own owner takes over, and a frame that stays unreadable
# still falls through to the phase default after the hold.
BATTLE_DRAW_HOLD_MAX = 3
# Kinds that prove the previous observation was inside an actual battle
# foreground. A 'text' conversation or an unreadable frame never qualifies.
BATTLE_OWNED_KINDS = frozenset({'battle', 'battle_menu', 'battle_menu_pending',
                                'okunote_menu', 'egg_battle_menu', 'egg_choice_menu',
                                'monster_menu', 'monster_menu_pending', 'egg_battle_menu_pending'})
# The concert's optional music picker is closed with B, but a stale gold-
# cursor match can keep the picker test true on a screen B never changes. On
# 2026-10-10 17:45 UTC exactly that sent B 128 times until the 300 s
# screen-stalled terminal ended the corner (#1996). After this many unchanged
# observations with the same concert input, press A instead so the policy
# itself leaves the screen rather than waiting for the stall watchdog.
CONCERT_PICKER_REPEAT_MAX = 8
# docich#7370: exhausted のまま二度とBを押さない設計だと、退出にBが要る画面へ
# 後から辿り着いた時に構造的に永久停滞する（実際にコーナー停止した）。かといって
# digest ごとの再武装はB-A往復の振動を招く。そこで画面内容の質的変化
# （kind/text の変化）でのみ小幅に再武装し、episode 通算のB総数に上限を置いて
# 振動を bounded に保つ。
CONCERT_PICKER_REARM_TOTAL_MAX = 24
# A scripted event dialogue (phase 'concert'/'event'/'dialogue', kind 'text')
# can sit on the same narration line while another owner (status scan, map
# registration, house flow) holds the frame and returns []: the ordinary A
# handler then never runs, so the line advances only every 10-15 s or not at
# all (g1139 2026-11-06: 12:06/12:48 ~30 min stalls, 13:35 multi-second line
# gaps). Count unchanged narration observations in policy memory (persisted
# every decision) and press A, the dialogue advance key, promptly.
EVENT_TEXT_ADVANCE_PHASES = frozenset({'concert', 'event', 'dialogue'})
EVENT_TEXT_ADVANCE_MAX = 3

# Menu and banner panels drawn over the map: their identity for the no-input
# hold is the text and cursor the panel itself reads, not the pixels behind
# it. Water and other map animations give these kinds a fresh frame digest on
# every observation, so a digest-keyed streak never passed 2 and the corner
# ended input_stalled while the same menu sat open (#3599: a castle_menu held
# ~100 s with zero input). Kinds outside this set keep the digest key: on a
# bare map, a battle or an unreadable frame the animation *is* the content
# and must not be counted as a frozen screen. Every listed kind carries
# readable menu/banner text; an empty read falls back to the digest anyway.
MENU_HOLD_KINDS = frozenset({
    'month_menu', 'main_menu', 'castle_menu', 'castle_info', 'general_list',
    'card_select', 'sortie_confirm', 'discharge_menu', 'shop_exit_confirm',
    'shop_quantity_prompt', 'shop_quantity', 'shop_list', 'gift_request',
    'summer_bonus', 'yes_no', 'name_entry', 'password_entry',
    'sealed_castle', 'boss_attack_started', 'field_encounter_started',
    'attack_started', 'defense_started', 'barrier_removed',
    'field_card_list',
    # Battle resource menus are panel text over the same animated battle/map
    # background. The semantic key only feeds the no-input watchdog; bounded
    # command-open waits and enemy-owned display holds are decided elsewhere.
    'monster_menu', 'okunote_menu', 'egg_choice_menu',
})


def _no_input_hold_key(kind, screen, digest):
    """Identity key for the no-input watchdog on one parsed screen."""
    if kind == 'text' and screen.text:
        return f'text:{screen.text}'
    if kind in MENU_HOLD_KINDS and screen.text:
        return (f'menu:{kind}:{screen.text}:{screen.menu_cursor}'
                f':{screen.selected}:{screen.hand}')
    return digest


def _same_event_line(watch, key):
    """Whether a changed narration key is still the same line.

    Dialogue text is typed out character-by-character, so each observation
    extends the previous text and a strict key equality restarts the wait on
    every typed frame: g1270 48-7 logged situation_held alternating
    concert/event with a fresh digest on every observation while the month
    dialogue typed. A prefix extension is the typewriter reveal of the same
    line, not a new line.
    """
    prev = watch.get('key') if isinstance(watch, dict) else None
    if prev == key:
        return True
    if not (isinstance(prev, str) and isinstance(key, str)
            and prev.startswith('text:') and key.startswith('text:')):
        return False
    old, new = prev[5:], key[5:]
    return len(new) > len(old) and new.startswith(old)


def event_text_advance(mem, phase, kind, key, actions, guarded=False):
    """True when an unchanged scripted event narration line should advance.

    The counter lives in the policy memory, which the brain persists on every
    decision, so it survives the fresh per-observation subprocess. Any action,
    a phase/kind change, or a changed line resets it. A line still being
    typed out keeps the count and overrides the no-action requirement: the
    new text only extends the previous one.
    """
    watch = mem.get('event_text_watch') or {}
    raw = watch.get('count') if isinstance(watch, dict) else None
    # The dialogue typewriter extends the line every frame; another rule's
    # generic confirm does not make it a different screen (g1270 48-7: the
    # alternating concert/event holds each planned a pad, so the count never
    # even started). Keep the last text key so a line still typing counts
    # while a planned action exists.
    last = mem.get('event_text_last')
    typing = (isinstance(last, str) and isinstance(key, str)
              and last.startswith('text:') and key.startswith('text:')
              and len(key) > len(last) and key.startswith(last))
    if kind == 'text' and isinstance(key, str) and key.startswith('text:'):
        mem['event_text_last'] = key
    else:
        mem.pop('event_text_last', None)
    if guarded:
        count = 0
    elif phase in EVENT_TEXT_ADVANCE_PHASES and kind == 'text' and (
            not actions or typing):
        count = (raw + 1 if _same_event_line(watch, key)
                 and type(raw) is int and raw >= 0 else 1)
    else:
        count = 0
    advance = count >= EVENT_TEXT_ADVANCE_MAX
    if advance:
        count = 0
    if count:
        mem['event_text_watch'] = {'key': key, 'count': count}
    else:
        mem.pop('event_text_watch', None)
    return advance


def _chikujou_partial_castle_label(text, chapter):
    """Recognize a typewriter prefix of a catalog castle without changing state labels."""
    folded = ''.join(unicodedata.normalize('NFKC', text or '').split())
    if len(folded) < 2:
        return False
    labels = (month_flow.STATUS_NAMES.get(name, name)
              for name in month_flow.chart.CASTLE_NAMES.get(chapter or 1, ()))
    for label in labels:
        native = ''.join(unicodedata.normalize('NFKC', label).split())
        if native.startswith(folded):
            return True
        if folded.startswith(native) and folded[len(native):].startswith('じょう'):
            return True
    return False


def _chikujou_menu_text_owned(mem, kind, key):
    """A live castle list/result owns its text; generic event A must not select it."""
    sub = _flow(mem).get('month_sub')
    if (kind != 'text' or not isinstance(sub, dict)
            or sub.get('kind') != 'chikujou'):
        return False
    text = key[5:] if isinstance(key, str) and key.startswith('text:') else ''
    return (_is_chikujou_prompt(text)
            or _chikujou_partial_castle_label(text, mem.get('chapter'))
            or any(token in text for token in
                   ('どのしろをぞうちく', 'どのしろをそうたく',
                    'これいじょうのぞうちく', 'うむッ', 'いかんッ',
                    'よろしいですかな', 'かかりますが',
                    'おかねがたりません', 'しょうぐんがおりませなんだ')))


def _dome_camp_menu_text_owned(recall, recall_dialog, kind):
    """Recognize recall-owned dome text so its bounded menu wait can restart once."""
    return bool(recall_dialog and isinstance(recall, dict)
                and recall.get('stage') == RecallStage.MENU
                and recall.get('camp_kind') == 'dome'
                and kind == 'text')


def event_text_advance_step(mem, phase, kind, key, actions, guarded=False, dome_recall=None):
    """Advance unrelated event narration without consuming a live foreground-owner wait."""
    guarded = guarded or _chikujou_menu_text_owned(mem, kind, key)
    advanced = event_text_advance(mem, phase, kind, key, actions, guarded)
    if advanced:
        sub = _flow(mem).get('month_sub')
        if isinstance(sub, dict) and sub.get('kind') == 'chikujou':
            # The A belongs to unrelated scripted narration, not a failed
            # castle transition. Give the resumed native list its own wait.
            sub['build_wait'] = 0
        if (isinstance(dome_recall, dict) and dome_recall.get('stage') == RecallStage.MENU
                and dome_recall.get('camp_kind') == 'dome'
                and dome_recall.get('event_text_advance_restarted') is not True):
            # One known text advance gets a fresh menu window. Further event
            # A presses must not extend the dome's bounded close indefinitely.
            dome_recall['menu_other'] = 0
            dome_recall['event_text_advance_restarted'] = True
    return advanced


# docich#4632: an unreadable scripted-scene frame (kind 'unknown' in a
# concert/event/dialogue phase) held by a foreground owner got no input until
# NO_INPUT_HOLD_MAX, and a fade or animation restarted even that streak: the
# g1190 throne chant sat 57 observations and the Sugiyama concert invite 107.
# Give an unchanged scene the same bounded A unknown_hold_advance gives a
# claimed screen; a different image still waits. Guarded purchase/trade
# prompts keep their fail-closed contract: neither helper sends a blind key
# to a pending unconfirmed choice.
SCENE_UNKNOWN_ADVANCE = 6
SCENE_UNKNOWN_ADVANCE_MAX = 3


def shop_exit_unowned_input(kind, streak, *, guarded=False, army_owned=False,
                            map_registration_hold=False,
                            orphan_battle_menu=False):
    '''docich#4650: the key an unowned shop closing confirmation should get.

    Returns ''a'' past a short settle and None otherwise. The shop flow answers
    this confirmation with A whenever it owns the screen; the no-input backstop
    is the only thing that reaches it otherwise, and it waited
    NO_INPUT_HOLD_MAX observations (~150 s at the production 1.5 s cadence) for
    a key with no alternative. Every guarded scene (duel/trade/beauty hold, a
    running march or battle, the army-count ownership, a map registration hold
    and an orphaned battle menu) stays fail-closed.
    '''
    if kind != 'shop_exit_confirm' or streak <= SHOP_EXIT_HOLD_MAX:
        return None
    if guarded or army_owned or map_registration_hold or orphan_battle_menu:
        return None
    return 'a'


def _shop_list_plan_pending(mem):
    shop = mem.get('shop')
    return isinstance(shop, dict) and bool(shop.get('items') or shop.get('want'))


def shop_list_unowned_input(kind, streak, *, guarded=False, army_owned=False,
                            map_registration_hold=False,
                            orphan_battle_menu=False,
                            shop_plan_pending=False):
    '''docich#4650: leave only a genuinely unowned merchant list.

    A remaining purchase row or quote is still owned by the shop flow even when
    its cursor is unreadable. Do not let the early B fallback discard that plan.
    Guarded scenes and pending purchases stay fail-closed.
    '''
    if kind != 'shop_list' or streak <= SHOP_LIST_HOLD_MAX:
        return None
    if (guarded or army_owned or map_registration_hold or orphan_battle_menu
            or shop_plan_pending):
        return None
    return 'b'


def gift_request_unowned_input(kind, streak, *, guarded=False,
                              bijin_gift_hold=False, army_owned=False,
                              map_registration_hold=False,
                              orphan_battle_menu=False,
                              gift_selection_pending=False):
    '''docich#4650: accept only a genuinely unowned gift request.

    A parsed gift row with an unread cursor is still owned by gift_step; it must
    not be confirmed by the default-A fallback. Guarded scenes stay fail-closed.
    '''
    if kind != 'gift_request' or streak <= GIFT_REQUEST_HOLD_MAX:
        return None
    if (guarded or bijin_gift_hold or army_owned or map_registration_hold
            or orphan_battle_menu or gift_selection_pending):
        return None
    return 'a'


def map_unowned_input(kind, streak, *, guarded=False, army_owned=False,
                      map_registration_hold=False, orphan_battle_menu=False):
    '''docich#4650: the key an unowned field map should get.

    Returns 'select' (recenter the cursor) past a short settle and None
    otherwise, mirroring the field no-input fallback for an idle map. Guarded
    scenes stay fail-closed.
    '''
    if kind != 'map' or streak <= MAP_UNOWNED_HOLD_MAX:
        return None
    if guarded or army_owned or map_registration_hold or orphan_battle_menu:
        return None
    # One recenter per settle window, not one per observation: the caller
    # keeps no_input_streak running while the map stays unowned, so returning
    # 'select' for every streak above the bound pressed SELECT every ~1.5 s
    # (g1288 2026-11-20 13:57: streak 24..29, 19 records in one frozen map).
    # The streak is not reset by this key, so gate on its period instead.
    return 'select' if streak % (MAP_UNOWNED_HOLD_MAX + 1) == 0 else None


def _mark_unowned_map_recenter(mem):
    '''Invalidate the old route estimate after the fallback SELECT.

    SELECT moves the field cursor to the hero. Keep the old cell unusable until
    the next map observation consumes the same select_centered receipt used by
    map_step's normal focus path.
    '''
    tick = int(mem.get('tick') or 0)
    mem['nav_last'] = None
    mem['uncertain'] = True
    mem['select_focus_tick'] = tick
    if mem.get('chapter'):
        mem['select_centered'] = tick
    else:
        mem.pop('select_centered', None)


FIELD_IDLE_WORLD_MAP_STREAK = 1       # the field hold itself: one no-input observation
FIELD_IDLE_WORLD_MAP_INTERVAL = 200   # ~5 min between whole-map observations


def field_idle_world_map_nudge(mem, phase, kind, streak):
    """Open the whole map with Y when the field is completely idle.

    Owner 2026-11-23: a held field map should observe the whole board instead
    of sitting still.  The world-map step reads every castle/flag and closes
    again; a 200-tick interval keeps it from reopening continuously.
    """
    if phase != 'field' or kind not in ('map', 'map_target'):
        return None
    if streak < FIELD_IDLE_WORLD_MAP_STREAK:
        return None
    # The whole-map observation is only a bounded refresh for an established,
    # unowned field. It must not bootstrap an unbound runtime or interrupt a
    # map-discovery transaction / pending sortie.
    identity = mem.get('_run_identity')
    if (
        not isinstance(identity, dict)
        or identity.get('game') != 'hanjuku-hero'
        or type(identity.get('generation')) is not int
        or not isinstance(identity.get('runtime_id'), str) or not identity['runtime_id']
        or not isinstance(identity.get('lease_id'), str) or not identity['lease_id']
    ):
        return None
    from .state.regions import plan as _plan_region
    plan = _plan_region(mem)
    orders = plan.get('orders')
    if plan.get('active') or (
        isinstance(orders, dict) and any(value == 'pending' for value in orders.values())
    ):
        return None
    # Native map discovery owns the field until its measured registration
    # flow returns control. Do not interrupt the one-roof bootstrap or a
    # partially registered chapter with an unsolicited Y.
    if isinstance(mem.get('map_discovery'), dict):
        return None
    if mem.get('world_map_due') or mem.get('world_map_pending') or mem.get('y_jump'):
        return None
    now = int(mem.get('tick') or 0)
    last = mem.get('world_map_tick')
    if type(last) is int and 0 <= now - last < FIELD_IDLE_WORLD_MAP_INTERVAL:
        return None
    mem['world_map_due'] = True
    decision_log._record(mem, 'field_idle_world_map', screen=kind, phase=phase,
                         observed_metric={'streak': streak, 'tick': now},
                         reason='フィールドが完全な待状態のためYで全体マップを開き、全城を観察する')
    return [pad('y')]


def scene_hold_advance(mem, phase, kind, digest, actions, guarded, *,
                        blocked=False):
    """Bounded A for an unreadable scripted-scene frame an owner keeps held.

    Like scene_hold_forced_step, ``blocked`` marks screens an active bounded
    transaction or a battle still owns: those keep their own answer budget
    and get no blind key from here either.
    """
    # A field event after a battle draws its message over the bare map
    # ('map'); the owner held it without an input and the A was never sent
    # (owner 2026-11-22: フィールド出てるのに dialog hold).  Keep the same
    # unchanged-frame bound as an unreadable scene.
    if (guarded or blocked or actions
            or kind not in ('unknown', 'map', 'world_map')
            or phase not in EVENT_TEXT_ADVANCE_PHASES):
        mem.pop('scene_hold_watch', None)
        return None
    watch = mem.get('scene_hold_watch')
    if not isinstance(watch, dict):
        watch = {}
    recent = [d for d in (watch.get('recent') or []) if isinstance(d, str)][:2]
    same = digest in recent
    watch['n'] = int(watch.get('n') or 0) + 1 if same else 1
    watch['recent'] = ([digest] + [d for d in recent if d != digest])[:2]
    if not same:
        watch['presses'] = 0
    mem['scene_hold_watch'] = watch
    if watch['n'] < SCENE_UNKNOWN_ADVANCE:
        return None
    presses = int(watch.get('presses') or 0)
    if presses >= SCENE_UNKNOWN_ADVANCE_MAX:
        return None
    watch['presses'] = presses + 1
    watch['n'] = 0
    decision_log._record(mem, 'scene_hold_advance', screen=kind, phase=phase,
                         observed_metric={'press': presses + 1,
                                          'frame_sha256': digest},
                         reason='場面の読めない画面を所有者が入力なしに保留し続けているため、同一画像の確認のうえAを1回送って進める')
    # The whole-map view is toggled with Y; A would select a castle and B did
    # not close it.  A held world-map inspection otherwise keeps the field
    # plan from ever reaching next_order (owner 2026-11-22 ch4 47-x).
    return [pad('y')] if kind == 'world_map' else [pad('a')]


# docich#4632: a scripted concert/event scene a foreground owner keeps
# holding past this many observations gets a forced response: the reviewed
# phase-default A. Guarded holds (a pending unconfirmed trade/beauty choice),
# bounded transactions (house/month_sub/recall/map registration/...) and
# battles own their answers and are excluded; an observation that already
# planned an input keeps the episode but does not grow the hold count.
SCENE_HOLD_PHASES = frozenset({'concert', 'event'})
SCENE_HOLD_FORCE_MAX = 40      # ~60 s of held scene frames -> forced response
SCENE_HOLD_FORCE_SEQUENCES = 3 # forced responses per unchanged episode


def live_summon_scene_battle(mem):
    battle = mem.get('battle')
    return (isinstance(battle, dict)
            and bool(battle.get('summon_scene') or mem.get('summon_scene')))


def scene_forced_blocked(mem, kind):
    flow = _flow(mem)
    recall = bool(flow.get('recall'))
    sortie_or_house = bool(flow.get('sortie_attempt') or owned_value(mem, 'house'))
    other_bounded = any(owned_value(mem, key) for key in
                        ('month_sub', 'y_jump', 'resume_egg_ritual'))
    if live_summon_scene_battle(mem) and kind in ('text', 'unknown'):
        return bool(mem.get('_map_registration_hold') or recall or other_bounded)
    return bool(recall or sortie_or_house or other_bounded
                or mem.get('battle') or mem.get('_map_registration_hold'))


def scene_hold_forced_step(screen, mem, phase, kind, actions, *, guarded, blocked):
    """Force a reviewed response on a scripted scene held too long.

    ``guarded`` marks a hold that may sit on a pending unconfirmed choice
    (trade guard / beauty guard): those never get a blind key from here and
    do not grow the count either. ``blocked`` marks screens an active bounded
    transaction or a battle still owns. The watch keys on the screen text
    (kind for unreadable frames) -- not the phase or frame digest -- so the
    reported concert/event phase flicker and a fading scene still count as
    one episode.
    """
    if (phase not in SCENE_HOLD_PHASES or blocked
            or kind not in ('text', 'unknown', 'yes_no')):
        mem.pop('scene_hold_forced', None)
        return None
    prev = mem.get('scene_hold_forced')
    if not isinstance(prev, dict):
        prev = {}
    key = [kind, (screen.text or '')[:24]]
    if prev.get('key') != key:
        prev = {}
    watch = {'key': key,
             'n': int(prev.get('n') or 0),
             'sequences': int(prev.get('sequences') or 0),
             'exhausted': bool(prev.get('exhausted'))}
    mem['scene_hold_forced'] = watch
    if actions or guarded:
        return None
    watch['n'] += 1
    if watch['n'] < SCENE_HOLD_FORCE_MAX:
        return None
    if watch['sequences'] >= SCENE_HOLD_FORCE_SEQUENCES:
        if not watch['exhausted']:
            watch['exhausted'] = True
            decision_log._record(mem, 'scene_hold_forced_exhausted',
                                 screen=kind, phase=phase,
                                 observed_metric={'sequences': watch['sequences'],
                                                  'text': (screen.text or '')[:40]},
                                 reason='場面の強制応答を上限まで送っても画面が変わらないため、これ以上の盲入力を止める')
        return None
    watch['n'] = 0
    watch['sequences'] += 1
    decision_log._record(mem, 'scene_hold_forced', screen=kind, phase=phase,
                         observed_metric={'sequence': watch['sequences'],
                                          'held_observations': SCENE_HOLD_FORCE_MAX,
                                          'text': (screen.text or '')[:40]},
                         reason='場面の保留が閾値を超えたため、フェーズ既定の応答をAで決定して停滞を解消する')
    return [pad('a')]


PHASE_A_ESCAPE_MAX = 10   # identical readable screens holding the default A


def phase_a_escape_step(mem, phase, kind, text, actions, *, step=None):
    """Break a phase-default A that the same readable screen keeps ignoring.

    g1190 2026-11-18 10:40 (#4543): the ちくじょう castle list
    「どのしろを そうたく なさいますか?」/「これいじょうの ぎょうらくは…」 sat
    in phase dialogue while the default A was sent on every observation; the
    frame never changed and the run ended screen_stalled. One B closes that
    list (probe on the saved state). Count identical (phase, kind, text)
    observations that planned the default A; after the bound send B once and
    restart the count. A changed line, another phase/kind, or any other
    planned action resets it, so typed dialogue and real flows never match.
    """
    confirm = (isinstance(actions, list) and len(actions) == 1
               and isinstance(actions[0], dict) and actions[0].get('type') == 'pad'
               and actions[0].get('buttons') == ['a'])
    # The 築城 castle list also stalls as a *hold* (no planned input) when its
    # wording differs from the measured 「そうたく」 line: 66-10 read
    # 「これいじょうのぞうちくはできませんぞ!! どのしろをぞうちくなさいますか?」
    # and the dialogue flow held it forever. A hold on that list is the same
    # escape: B once closes it.
    expand_prompt = ('ぞうちくなさいます' in (text or '')
                     or 'そうたくなさいます' in (text or '')
                     or 'これいじょうのぞうちく' in (text or ''))
    held = isinstance(actions, list) and not actions
    if (not (confirm or (held and expand_prompt)) or kind != 'text' or mem.get('battle')
            or phase not in ('dialogue', 'month_menu', 'event')):
        mem.pop('phase_a_escape', None)
        return None
    # The 築城 prompt shares its screen with the month's gold, which changes
    # between observations and reset the count; key the stall on the prompt
    # phrase alone so the bound is reachable.
    key = (f'{phase}:{kind}:chikujou-prompt' if expand_prompt
           else f'{phase}:{kind}:{text or ""}')
    watch = mem.get('phase_a_escape') or {}
    n = (int(watch.get('n') or 0) + 1
         if isinstance(watch, dict) and watch.get('key') == key
         and (step is None or watch.get('step') == step - 1) else 1)
    if n >= PHASE_A_ESCAPE_MAX:
        mem['phase_a_escape'] = {'key': key, 'n': 0, 'step': step}
        decision_log._record(mem, 'phase_a_escape', screen=kind, phase=phase,
                             observed_metric={'identical_observations': n,
                                              'limit': PHASE_A_ESCAPE_MAX,
                                              'text': (text or '')[:40]},
                             reason='同じ文面に既定のAを送り続けても進まないため、Bを1回だけ送って閉じる')
        return [pad('b')]
    mem['phase_a_escape'] = {'key': key, 'n': n, 'step': step}
    return None


# #4528: an observation-only stall record. 40 observations is ~60 s at the
# normal 1.5 s cadence -- long enough to ignore a transient frame, well inside
# the 300 s screen_stalled terminal that ends a run.
SEMANTIC_STALL_OBSERVATIONS = 40


def semantic_stall_observe(mem, phase, kind, screen, guarded=False):
    """Record a screen that keeps reading the same semantics, input aside.

    The g1190 defence egg battle sat 2.5 h on one readable command box while A
    was pressed every observation (#4528); #4542 did the same with alternating
    A/B on a price-confirm screen. Neither ``screen_stalled`` (a two-digest
    ring that a four-value idle blink resets) nor ``hanjuku_repetition`` (an
    exact screen+input cycle, broken by button alternation) sees either case.

    This is an *observation only*: the planned input and every hold/escape are
    left untouched. The key is (kind, text, menu rows, phase); pressed buttons
    and the frame digest are deliberately excluded, so an A repeat and an A/B
    alternation are one episode and a blinking sprite cannot restart the count.
    One record is emitted per episode, the first time the bound is reached.
    A bounded transaction (recall/house/...) is not a stall and is not counted.
    """
    if guarded or not (screen.text or screen.menu_rows):
        mem.pop('semantic_stall_watch', None)
        return
    rows = [[line.y, [list(span) for span in line.spans()]]
            for line in (screen.menu_rows or []) if type(line.y) is int]
    key = [kind, screen.text or '', rows, phase]
    watch = mem.get('semantic_stall_watch') or {}
    same = isinstance(watch, dict) and watch.get('key') == key
    n = (int(watch.get('n') or 0) + 1) if same else 1
    reported = bool(same and watch.get('reported'))
    if n >= SEMANTIC_STALL_OBSERVATIONS and not reported:
        decision_log._record(
            mem, 'semantic_stall_observed', screen=kind, phase=phase,
            observed_metric={'observations': n, 'limit': SEMANTIC_STALL_OBSERVATIONS,
                             'text': (screen.text or '')[:40], 'menu_rows': rows},
            reason='同一の画面種別・文言・メニュー行・phaseが連続して観測されたため、操作を変えず停滞を記録する')
        reported = True
    mem['semantic_stall_watch'] = {'key': key, 'n': n, 'reported': reported}


def _single_pad(actions, button):
    return (isinstance(actions, list) and len(actions) == 1
            and isinstance(actions[0], dict) and actions[0].get('type') == 'pad'
            and actions[0].get('buttons') == [button])


def pad(button, ms=100):
    return {'type':'pad','buttons':[button],'hold_ms':ms}


def _load_save_label(text):
    """Parse the selected save row of the ロード選択 screen (docich#4535).

    The list row reads 「ーセーブ1ーだい11わ 58ねん9のつき」: the slot, its
    chapter and the saved year/month. Any part may be unreadable; only what
    was actually read is returned. A digit run torn by an unread cell (�)
    is a partial read, not a smaller number — 58ねん seen as �8ねん must not
    become year 8 — so such a field returns None like a missing one.
    """
    import re
    text = text or ''

    def _read(match, group=1):
        if match is None:
            return None
        start, end = match.start(group), match.end(group)
        if (start > 0 and text[start - 1] in '�0123456789'
                or end < len(text) and text[end] == '�'):
            return None
        return int(match.group(group))

    slot = re.search(r'セーブ(\d{1,2})', text)
    chapter = re.search(r'だい(\d{1,2})わ', text)
    date = re.search(r'(\d{1,3})ねん\s*(\d{1,2})のつき', text)
    year = _read(date, 1) if date else None
    month = _read(date, 2) if date else None
    save_chapter = _read(chapter)
    return {
        'save_slot': _read(slot),
        'save_chapter': save_chapter,
        'save_month': (f'{year}-{month}'
                       if year is not None and month is not None else None),
        'save_label': (f'だい{save_chapter}わ {year}ねん{month}のつき'
                       if save_chapter is not None and year is not None
                       and month is not None else None),
    }


def _is_chikujou_prompt(text):
    """The 築城 castle list's 「どのしろをぞうちく…」 prompt (maxed or not)."""
    text = text or ''
    return ('どのしろをぞうちくなさいます' in text
            or 'これいじょうのぞうちく' in text
            or 'どのしろをそうたくなさいます' in text)


def _is_quantity_confirm(kind, text):
    """The purchase confirmation overlays the shop quantity menu."""
    text = text or ''
    return (kind in ('shop_quantity', 'shop_quantity_prompt', 'month_menu')
            and 'よろしいでっか' in text
            and 'うむッ' in text and 'いかんッ' in text)


def _shop_owns_quantity_confirm(mem, kind, screen):
    """The merchant's quote belongs to flows/shop.py, not to the generic A.

    ``want`` exists only after the shop flow chose one planned row at its real
    price, so it is the flow's ownership mark for this exact screen. The
    generic shortcut pressed A without recording the buy, leaving ``want`` and
    ``items`` intact: the next list asked for the same card again and the
    holding-limit refusal was misread as a pre-confirmation refusal
    (prod v1374 93-9: 494G spent, buy 0, refusal 3).

    The mark alone is not enough: it outlived the visit on the B exits, and a
    later quote with the same wording (g1190 63-5) then belonged to nobody.
    Only the two kinds shop_step routes to quantity_step's confirmation branch
    can be the merchant's screen, the quote must actually be visible there,
    and a finished visit (``merchant_done``) never owns another quote.
    """
    shop = mem.get('shop') if isinstance(mem, dict) else None
    if not isinstance(shop, dict) or not shop.get('want'):
        return False
    if shop.get('merchant_done'):
        return False
    if kind not in ('shop_quantity', 'shop_quantity_prompt'):
        return False
    return shop_flow._quote_prompt_visible(screen)


PLAN_STARVE_SECONDS = 120   # wall-clock budget while battles/menus keep the map away
PLAN_STARVE_TICKS = 120     # legacy fallback for state adopted before wall-clock markers


def plan_starved_rearm(mem, phase, kind):
    """Rebuild the field plan while battles/menus keep the map flow away.

    next_order only runs on a map observation; a siege month therefore left
    the plan at its old tick for an hour and order_start at 0 while the
    back-half castles stayed enemy (g1190 2026-11-18 65-10..66-10 — #4584).
    """
    plan = mem.get('plan') or {}
    if kind in ('map', 'map_target', 'world_map') and phase == 'field':
        # A mechanical boss plan is built while battles/menus keep the map
        # flow away.  When the field map is finally foreground (not an event
        # dialogue drawn over the map), set its first pending step active so
        # the ordinary launch flow can start it; the map decision alone does
        # not always reach next_order (ch4 47-x).
        chart_plan = plan.get('chart_plan') or {}
        status = plan.get('orders') or {}
        if chart_plan.get('source') == 'mechanical' and not plan.get('active') and not mem.get('_adjusted'):
            from .strategy import orders as order_mod
            from .. import hanjuku_chart as _chart
            owned = order_mod._owned(mem)
            _normal = {c for c in _chart.castles(mem.get('chapter') or 0)
                       if not _chart.is_boss_castle(c)}
            boss_locked = bool(_normal) and not _normal <= owned
            for order in chart_plan.get('orders') or ():
                step = order.get('step')
                if status.get(step) not in (None, 'pending'):
                    continue
                full = order_mod._order_for_step(mem, step) or order
                if (boss_locked and isinstance(full, dict)
                        and _chart.is_boss_castle(full.get('target'))):
                    # A boss plan built before the chapter's normal castles were
                    # captured stays locked; activating it only walks into
                    # boss_target_locked every observation (chapter 1 loop).
                    continue
                if (isinstance(full, dict) and 'source' in full and 'target' in full
                        and (not order_mod._ready(full, mem)
                             or order_mod._source(full, mem) not in owned
                             or not order_mod._source_list_open(full, mem)
                             or order_mod._retake_reserved(full, mem)
                             # Same stale-step gate next_order applies: an
                             # attack whose target is already ours can never
                             # launch, and activating it only walks into the
                             # deploy route check every observation
                             # (docich#5623).
                             or (full.get('purpose') != 'move'
                                 and not _chart.is_boss_castle(full.get('target'))
                                 and full.get('roster_probe') is not True
                                 and full.get('target') in owned)
                             or order_mod._source_spare_missing(full, mem, allow_probe=True))):
                    continue
                plan['active'] = step
                decision_log._record(mem, 'plan_map_activate', screen=kind, phase=phase,
                                     chart_step=step,
                                     reason='機械ボス計画の先頭手順をフィールドで active にして出撃へ渡す')
                return True
        if phase in ('title', 'title_or_intro'):
            return False
        return False
    if phase in ('title', 'title_or_intro'):
        return False
    if plan.get('active'):
        return False
    # A plan whose orders all went 'failed' (or completed) is dead the same
    # way an empty plan is: next_order skips them forever. #4642, g1190
    # 2026-11-19: the plan's only order was a 'failed' retake and months
    # 4-12..5-3 passed with zero sorties while this guard kept the plan.
    status = plan.get('orders') or {}
    pending = [o for o in (plan.get('chart_plan') or {}).get('orders') or ()
               if status.get(o.get('step')) in (None, 'pending')]
    if pending:
        # A pending order that can never start is dead the same way a failed
        # one is (docich#4642 follow-ups). ``startable`` alone reads the raw
        # order source, while ``_source`` may resolve a source_override to a
        # castle whose garrison lacks the named general (g1190 6-11..7-1:
        # a move whose resolved source was ナキューメラ failed
        # _source_spare_missing for ~1700 ticks while 'pending' kept this
        # rearm from rebuilding). Keep the plan only if some pending order
        # survives next_order's own launch gates.
        from .strategy import orders, replan
        from .. import hanjuku_chart as _chart
        situation = replan._adjust_situation(mem)
        owned = orders._owned(mem)
        if any(replan.chart_adjust.startable(o, situation) is None
               and orders._ready(o, mem)
               and orders._source(o, mem) in owned
               and orders._source_list_open(o, mem)
               and not orders._retake_reserved(o, mem)
               and (o.get('purpose') == 'move'
                    or _chart.is_boss_castle(o.get('target'))
                    or o.get('roster_probe') is True
                    or o.get('target') not in owned)
               and not orders._source_spare_missing(o, mem, allow_probe=True)
               for o in pending):
            return False
    if not mem.get('chapter'):
        return False
    tick, last = mem.get('tick'), mem.get('chart_plan_tick')
    from .strategy import orders, replan
    boss_rearm = orders.boss_only_phase(mem) and not replan._boss_order_covered(mem)
    boss_ticks = replan.BOSS_NO_START_REPLAN_TICKS
    stale_ticks = (tick - last if type(tick) is int and type(last) is int
                   else boss_ticks if type(tick) is int and boss_rearm else 0)
    boss_due = boss_rearm and type(tick) is int and stale_ticks >= boss_ticks

    now_wall = time.time()
    references = []
    if plan.get('chart_plan') and type(plan.get('chart_plan_adopted_at')) in (int, float):
        references.append(float(plan['chart_plan_adopted_at']))
    if type(plan.get('off_map_replan_at')) in (int, float):
        references.append(float(plan['off_map_replan_at']))
    if references:
        stale_seconds = max(0.0, now_wall - max(references))
        wall_due = stale_seconds >= PLAN_STARVE_SECONDS
    elif 'chart_plan' in plan and not plan.get('chart_plan'):
        # A plan already dropped as foreign/unlisted has nothing worth
        # preserving.  Rebuild once now; off_map_replan_at spaces retries.
        # A merely uninitialized scratch state has no such explicit tombstone.
        stale_seconds = None
        wall_due = True
    else:
        # Pre-wall-clock state has only the observation count.  Keep that
        # migration fallback bounded to the same month-scale budget.
        stale_seconds = None
        wall_due = (type(tick) is int and type(last) is int
                    and stale_ticks >= PLAN_STARVE_TICKS)
    if not boss_due and not wall_due:
        return False
    live = [s for s in ((mem.get('world') or {}).get('sorties') or {}).values()
            if isinstance(s, dict) and s.get('status') in ('en_route', 'launched_unconfirmed')]
    if live:
        return False   # a march still walking keeps the plan's reservation
    try:
        replan._off_chart(mem)
    except Exception:
        return False
    if type(tick) is int:
        mem['chart_plan_tick'] = tick
    plan['off_map_replan_at'] = now_wall
    metric = {'stale_ticks': stale_ticks}
    if stale_seconds is not None:
        metric['stale_seconds'] = round(stale_seconds, 1)
    decision_log._record(mem, 'plan_starved_rearm', screen=kind, phase=phase,
                         observed_metric=metric,
                         reason='戦闘や月次が続いてフィールド計画が止まっているため、待機中に計画を組み直す')
    return True


MENU_SCAN_STAGES = frozenset({PostMonthStage.OPEN_MENU, PostMonthStage.TASK_MENU})

def _roster_owner_active(mem):
    """Is a flow currently walking this menu to read the roster?

    docich#4695: the main menu's しょうぐん help line matches the all-generals
    panel's text, so the generic close-with-B rule must stand down while the
    monthly scan is opening that row. docich#6749: an active source probe is
    only a plan intent; it is not evidence that any flow owns this X menu.
    """
    state = _flow(mem).get('post_month_status')
    return isinstance(state, dict) and state.get('stage') in MENU_SCAN_STAGES




def _xmenu_owner_active(mem):
    """Is a flow legitimately walking the X command menu right now?

    docich#4748/#4658: the same しょうぐん help line appears while the castle
    jump, the general jump, the house roster scan, or a camp/boss probe
    navigates the command menu toward しろ/しょうぐん. The stray-panel
    close-with-B rule fired on that frame before the owner could act, so
    every X menu attempt ended as menu_not_open (live g1190-ch1v4 v1231:
    castle_jump_open -> close_panel -> castle_jump_failed, repeatedly).
    """
    for key in ('castle_jump', 'general_jump', 'boss_pursuit'):
        if isinstance(owned_value(mem, key), dict):
            return True
    probe = owned_value(mem, 'arrival_status_probe')
    if (isinstance(probe, dict)
            and not (_flow(mem).get('post_month_status') or _flow(mem).get('house')
                     or _flow(mem).get('recall'))):
        return True
    from .state.house_phases import is_menu_owner
    if is_menu_owner(mem):
        return True
    from .flows import camp_recheck as hanjuku_camp_recheck
    recall = hanjuku_camp_recheck.camp_state(mem)
    return isinstance(recall, dict)


# Census stages that sit on the X command menu or on the list it opens. The
# list's reading stage stays ``open_list`` for every page; ``close`` and
# ``abort_close`` already have their own B step.
CARD_CENSUS_MENU_STAGES = frozenset({CardCensusStage.MENU, CardCensusStage.OPEN_LIST})


def _card_census_owns_menu(mem):
    """Is the full-inventory census walking the X menu right now? (#4988)

    The census opens X and moves the hand to きりふだ exactly like the roster
    flows. While it sits on しょうぐん the same help line as the all-generals
    panel is on screen, so the stray-panel close-with-B rule and the parked
    boss escape both have to stand down until the census has left the menu.
    """
    state = _flow(mem).get('card_census')
    return isinstance(state, dict) and state.get('stage') in CARD_CENSUS_MENU_STAGES


def _post_month_menu_owns(mem):
    '''docich#4658: does the monthly roster scan own this frame's menu?'''
    state = _flow(mem).get('post_month_status')
    return isinstance(state, dict) and state.get('stage') in MENU_SCAN_STAGES

def _recall_owns_dialog(kind, recall_dialog, ch9_field_recall):
    """A camp recall never takes the August vacation/bonus choice.

    The recheck/redefer path held every observation on that menu (g1190
    2026-11-18 62-8: 123 retreat_recheck_unconfirmed and 94
    no_input_fallback on one frozen question), so the choice itself has to own
    the foreground.
    """
    return (bool(recall_dialog or ch9_field_recall)
            and kind not in ('summer_bonus', 'summer_bonus_message'))


def concert_b_instruction_step(phase, kind, screen, mem, digest):
    """Let a screen that names its own exit key close with B.

    g1190 2026-11-18 62-10: the music picker 「00〜37の きょくばんを しじして
    ください。Bボタンで しゅうりょうできます」 sat while the concert picker
    escape had already spent its B budget on an earlier concert sub-screen and
    forced A forever (screen_stalled). An explicit 「Bボタンで しゅうりょう」
    overrides that budget.
    """
    text = screen.text or ''
    if phase != 'concert' or 'Bボタンで' not in text or 'しゅうりょう' not in text:
        return None
    watch = mem.get('concert_picker_watch') or {}
    if not (isinstance(watch, dict) and watch.get('instruction_seen')):
        decision_log._record(mem, 'concert_picker_b_instruction', screen=kind, phase=phase,
                             observed_metric={'frame_sha256': digest},
                             reason='画面がBボタンで終了と明示しているため、B上限に達していてもBで閉じる')
    mem['concert_picker_watch'] = {'b_count': 0, 'exhausted': False, 'instruction_seen': True}
    return [pad('b')]


def _battle_draw_scope(mem):
    """Identity of the live battle whose panel/menu transition is unreadable."""
    cur = mem.get('battle') or {}
    return [mem.get('chapter'), cur.get('ally'), cur.get('enemy'),
            cur.get('start_ally_hp'), cur.get('start_enemy_hp')]


# A Y jump still open while the frame reads 'unknown' (the fade into the view,
# or a view misread): the scene-confirm A there decides the jump wherever the
# cursor happens to be. g1075 2026-10-29: 5 of 26 jumps in 2 h were confirmed
# that way (4 on the first frame after Y, one mid-move), the field cursor
# landed on the sea and the order walked for minutes before cancelling the
# sortie. Hold the A a bounded number of observations; after that the jump is
# dropped and the ordinary default applies again.
Y_JUMP_UNKNOWN_HOLD_MAX = 6
# The fade into the view and a misread mid-move come straight after the field
# map or the view itself; an unreadable run that starts there is one episode.
# A battle or scene that interrupts the view is not the view: g1075 2026-10-29
# 13:12:29-13:13:08, an arrival battle opened mid-jump and holds 2-4 landed on
# its draws, using up the bound before the view came back at 13:13:09.
Y_JUMP_VIEW_KINDS = frozenset({'map', 'map_target', 'world_map'})


CAMP_RECALL_SCENE_RESUMES = 2   # scenes may cut a recall twice before the camp is skipped
# docich#4702: four identical unreadable frames are already ~0.7 s of a
# transition; waiting six cost 8 s a minute in ch4 (82 situation_held in ten
# minutes, mostly unknown screens). The burst bound below still limits blind
# A presses on a screen that never reacts.
UNKNOWN_HOLD_ADVANCE = 4      # identical unreadable frames before one A is sent
UNKNOWN_BATTLE_ADVANCE = 10   # any unreadable frames inside a battle before one A
UNKNOWN_BATTLE_POWER_ADVANCE = 4  # unreadable frames before an established melee burst resumes
# g1253 2026-11-16: an unclassified concert/dance screen sat on `unknown` and
# took 23 A presses in one generation. One unchanged-digest episode gets at most
# this many presses; after that stop pressing and leave the frozen screen to the
# existing screen_stalled watch. A new digest starts a fresh episode.
UNKNOWN_HOLD_BURST_MAX = 3


# Backward-compatible name for the sortie freshness window used by the
# shared recall/sortie ownership predicate.
RECALL_YIELD_TO_SORTIE = recall_flow.DISPATCH_OWNER_SORTIE_TICKS


def _sortie_owns_the_field(mem) -> bool:
    """A march/departure is being steered right now.

    docich#5860 keeps this router predicate identical to the recall flow's
    dispatch-owner test: a fresh sortie attempt, a departure request, a
    foreign target Y jump, or the start-to-launch priority lane all own the
    field. One owner at a time: the sortie is the committed action, the
    recall waits.
    """
    return recall_flow._dispatch_owner_foreign(mem)


def _recall_menu_stray_kind(recall, kind) -> bool:
    return (isinstance(recall, dict) and recall.get('stage') == RecallStage.MENU
            and kind == 'castle_menu')


def _recall_dialog_wanted(recall, screen, phase, mem) -> bool:
    """Whether the in-flight camp recall owns this screen.

    The month routine owns the menu screens, not the field picker: a recall
    that already opened the destination must not idle for the routine's whole
    length (g1163 2026-11-14 02:49-02:55: the dest sat at steps 0 for five
    minutes and the month scene closed it).
    """
    if not (recall and phase != 'concert'):
        return False
    if _sortie_owns_the_field(mem):
        if recall_flow.is_awaiting_dispatch(mem, recall):
            # Coverage outside the window is stopped, not consumed.  Let one
            # frame through only after the bounded hold so the dispatch head
            # can file the bounded preemption terminal.
            blocked = recall_flow._note_dispatch_owner_block(mem, recall)
            if blocked < recall_flow.RECALL_HOLD_TICK_LIMIT:
                return False
        else:
            return False
    from .flows import camp_recheck as hanjuku_camp_recheck
    if hanjuku_camp_recheck.owns_dialog(screen, mem):
        return True
    kind = screen.kind
    return (not recall.get('retreat_recheck') and not recall.get('anonymous_recheck')
            and (not _flow(mem).get('month_sub')
                 or (recall.get('stage') == RecallStage.DEST and kind == 'map_target'))
            and (kind in ('map', 'map_target', 'text')
                 or _recall_menu_stray_kind(recall, kind)
                 or (recall_flow.is_awaiting_dispatch(mem, recall)
                     and kind in ('world_map', 'unknown', 'yes_no'))
                 # docich#5452: a castle menu during destination steering is
                 # mode-loss evidence only the recall's own mis-fired input
                 # could open; route it back so the recall can close it and
                 # restart instead of stalling behind someone else's menu.
                 or (recall_flow.is_move_mode(mem, recall)
                     and kind in ('castle_menu', 'general_list', 'castle_info',
                                  'main_menu'))
                 # Between a 砦's screens the default A would pick the list's
                 # top row or confirm the marker on the 砦 itself, which
                 # cancels the sortie.
                 or (kind == 'unknown'
                     and (recall.get('fort') or recall_flow.in_fort_route(recall)
                          or recall_flow.view_closing(mem, recall)))))


def _recall_after_scene(mem, recall, kind, phase):
    """Keep a scene-cut recall pending instead of starting it over.

    A pre-dispatch scene resumes the field route because the old picker is
    gone. A scene over await_dispatch is different: retain its request/receipt
    and mark the evidence window as covered, since the later field map cannot
    distinguish scene closure from destination-picker acceptance.
    """
    if recall_flow.is_awaiting_dispatch(mem, recall):
        # The A already has a receipt (or is still awaiting one). A concert
        # scene may cover the picker, but it must not erase the request and
        # make a later field map look like picker acceptance.
        if not recall.get('scene_pending'):
            recall_flow._mark_recall_interrupted(mem)
            recall['scene_pending'] = True
        return recall
    _flow(mem).pop('recall_interrupted', None)
    for key in ('dest', 'dest_target', 'marker', 'picker_closed', 'input_sent',
                'input_receipt_confirmed', 'input_receipt_recorded',
                'request_trace', 'a_inputs', 'requested_tick'):
        recall.pop(key, None)
    resumes = int(recall.get('scene_resumes') or 0) + 1
    if resumes > CAMP_RECALL_SCENE_RESUMES:
        # A recall that keeps being cut by scenes is not transient: give the
        # camp the usual failed skip instead of spending every month on it.
        _flow(mem).pop('recall', None)
        # #4468: a scene cut is an interruption, not the recall's own failure.
        # The marker is cleared at the head of every new request (so it cannot
        # shorten an unrelated recall), which left the monthly task reading
        # `interrupted=False` and spending RECALL_TASK_RETRIES on a recall whose
        # A was never sent — unlike a battle cut, which gets a free retry via
        # recall._mark_recall_interrupted. Stamp it at the abandonment point so
        # post_month_status.wait_recall requeues without charging the budget.
        _flow(mem)['recall_interrupted'] = int(mem.get('tick') or 0)
        from .flows.recall import _arm_recall_skip as _arm_skip
        _arm_skip(mem, recall)
        decision_log._record(mem, 'camp_recall_scene_abandoned', screen=kind, phase=phase,
                             observed_metric={'resumes': resumes,
                                              'stage': recall.get('stage'),
                                              'goal': recall.get('goal'),
                                              'target': recall.get('target')},
                             reason='場面の割り込みで帰還が繰り返し中断されるため、この野営を一定期間見送る')
        return None
    recall.update(stage=RecallStage.TO_CAMP, steps=0, resumed_after_scene=True,
                  scene_pending=True, scene_resumes=resumes)
    _flow(mem)['recall'] = recall
    return recall


def plain_text_hold(screen) -> bool:
    """A text screen with no hand cursor has nothing to choose.

    Only an A can move such a screen on, so it gets the same bounded press an
    unreadable screen does (g1163 2026-11-12 21:3x: 101 no-input `text`
    frames in half an hour).
    """
    return getattr(screen, 'kind', None) == 'text' and getattr(screen, 'hand', None) is None


def _boss_window_blind_a_guard(mem):
    """Whether an unresolved measured boss entry forbids the legacy blind A."""
    cur = mem.get('battle')
    if (isinstance(cur, dict) and (cur.get('summon_scene') is True
            or cur.get('entry_evidence') == 'measured_boss_entry'
            or cur.get('panel') in {'boss_entry_seed', 'boss_entry_measured'})):
        return True
    now = mem.get('tick')
    if type(now) is not int:
        return False
    entries = _world(mem).get('boss_entry_last') or {}
    for entry in entries.values() if isinstance(entries, dict) else ():
        if (not isinstance(entry, dict) or entry.get('side') != 'attack'
                or entry.get('entry_evidence') != 'measured_boss_entry'
                or not entry.get('castle')):
            continue
        tick = entry.get('tick')
        if type(tick) is int and 0 <= now - tick <= SORTIE_BUSY_TICKS:
            return True
    return False


# A map with no cursor sprite cannot be steered: nav_step has no cell to read
# and map_step plans no input, so the generic no-input gate only moves the
# screen after NO_INPUT_HOLD_MAX observations (~150 s at the 1.5 s interval).
# g1153 2026-11-07 22:53-22:55 (issue #3721): the next chapter's map sat with
# no HUD, text or cursor for 174 s. SELECT recentres the camera on the hero --
# the measured recovery nav_step already uses for a lost cursor -- and, when
# no order is waiting on the map, one A advances a scene drawn over it. Each
# frozen episode gets one of each; a screen neither moves stays with the gate.
MAP_UNSTEERABLE_HOLD_MAX = 8


def map_unsteerable_nudge(screen, mem, kind, phase, streak, digest):
    """Send one bounded recovery for a frozen map that shows no cursor."""
    if phase != 'field' or kind != 'map':
        return None
    if screen.cursor or screen.marker or screen.text:
        return None
    if streak <= MAP_UNSTEERABLE_HOLD_MAX:
        return None
    from .state.regions import plan as _plan_region
    watch = mem.get('map_unsteerable')
    if not isinstance(watch, dict) or watch.get('digest') != digest:
        watch = {'digest': digest, 'steps': 0}
    steps = watch.get('steps')
    steps = steps if type(steps) is int and 0 <= steps < 2 else 2
    if steps == 1 and _plan_region(mem).get('orders'):
        # A plan still owns this map: a blind A could open a menu at the
        # invisible cell. The SELECT already re-anchored the camera.
        mem['map_unsteerable'] = {'digest': digest, 'steps': steps}
        return None
    if steps >= 2:
        mem['map_unsteerable'] = {'digest': digest, 'steps': steps}
        return None
    actions = [pad('select')] if steps == 0 else [pad('a')]
    mem['map_unsteerable'] = {'digest': digest, 'steps': steps + 1}
    if steps == 0:
        mem['nav_last'] = None
        mem['uncertain'] = True
        mem['select_focus_tick'] = int(mem.get('tick') or 0)
    decision_log._record(mem, 'map_unsteerable_nudge', screen=kind, phase=phase,
                         observed_metric={'streak': streak, 'steps': steps + 1,
                                          'digest': digest[:16]},
                         reason='カーソルの無い地図が同じままなので、SELECT/Aで画面を動かして再観測する')
    return actions


def _text_identity_extends(previous, current):
    if not (isinstance(previous, str) and isinstance(current, str)
            and previous.startswith('text:') and current.startswith('text:')):
        return False
    old, new = previous[5:], current[5:]
    return len(new) > len(old) and new.startswith(old)


def unknown_hold_advance(screen, mem, actions, digest, phase=None):
    """Break a frozen unreadable screen with a bounded burst of A presses.

    g1133 2026-11-05 logged 35 `situation_held` in half an hour: the bot sent no
    input while the screen stayed unknown. Many game screens need one button to
    move on, so an identical frame repeated UNKNOWN_HOLD_ADVANCE times gets a
    single A. A screen that reacts never reaches the bound.

    Inside a battle the frame animates (the boss breathes, the panels flash), so
    no two frames carry the same digest and the identical-frame bound is never
    reached: g1163 2026-11-09 13:12-13:16 held on the chapter-6 boss entry for
    six minutes and the fight expired without a single input. Count consecutive
    unreadable battle frames instead and send the same bounded A.

    A blinking cursor alternates two images forever, which the run's stasis
    clock already reads as one unchanged screen (`recent_frame_sha256`). This
    counter must agree: g1163 2026-11-11 19:09-19:15 froze an unreadable
    'event' frame that flipped between exactly two digests, so every
    observation looked new, no A was ever sent, and the 5-minute stasis latched
    screen_stalled. Keep the last two distinct digests and treat a repeat in
    that pair as the same screen; a genuinely changing screen still misses it.

    g1253 2026-11-16: pressing A every five frames forever on an unclassified
    concert/dance screen is blind play. An unchanged-digest episode now gets at
    most UNKNOWN_HOLD_BURST_MAX presses; a new digest resets the budget and the
    run's screen_stalled watch remains the final backstop.
    """
    if menu_open_grace_active(mem):
        # A/SELECT/B probes during the bounded castle-menu open can move the
        # cursor or cancel the menu before the game finishes drawing it.
        mem.pop('unknown_hold_watch', None)
        return actions
    watch = mem.get('unknown_hold_watch') or {}
    plain = plain_text_hold(screen)
    # A message box over the animated field keeps one readable line while the
    # background pixels change every frame (docich#6441). Digest identity never
    # stabilizes there, so the generic field/text fallback fired before this
    # bounded owner. For plain text the parsed line is the episode identity;
    # unreadable screens keep the two-digest blink identity. The measured
    # boss-entry guard needs the same semantic identity even when an
    # unrecognized hand cursor is visible: the cursor blink/background animation
    # otherwise rewrites every digest while the frozen line itself never changes
    # (docich#7255), so the bounded press this owner is meant to allow never fires.
    boss_window_guard = _boss_window_blind_a_guard(mem)
    text_identity = bool(screen.text) and screen.kind == 'text' and (plain or boss_window_guard)
    hold_identity = (f'text:{screen.text}' if text_identity else digest)
    recent = [d for d in (watch.get('recent') or []) if isinstance(d, str)][:2]
    same = hold_identity in recent
    if not same and plain:
        same = any(_text_identity_extends(previous, hold_identity) for previous in recent)
    if not same:
        # A key outside the two-image blink pair starts a new episode: the
        # A burst budget and its one-shot stop record both reset. Plain text
        # that is still advancing also restarts the consecutive-frame count;
        # only unreadable battle frames keep the animation-tolerant total.
        watch['presses'] = 0
        watch['capped'] = False
        if plain:
            watch['total'] = 0
    watch['n'] = (int(watch.get('n') or 0) + 1) if same else 1
    watch['recent'] = ([hold_identity] + [d for d in recent if d != hold_identity])[:2]
    watch['digest'] = digest
    watch['total'] = int(watch.get('total') or 0) + 1
    mem['unknown_hold_watch'] = watch
    cur = mem.get('battle') if isinstance(mem.get('battle'), dict) else None
    in_battle = bool(cur)
    legacy_single_a = (isinstance(actions, list) and len(actions) == 1
                       and isinstance(actions[0], dict) and actions[0].get('type') == 'pad'
                       and actions[0].get('buttons') == ['a'])
    from .os_layer.screen import _card_picker_rows
    battle_plain_fast = bool(
        in_battle and plain and screen.text and not _card_picker_rows(screen)
        and not _boss_window_blind_a_guard(mem))
    if battle_plain_fast and (not actions or legacy_single_a):
        presses = int(watch.get('presses') or 0)
        if presses < UNKNOWN_HOLD_BURST_MAX:
            watch['presses'] = presses + 1
            watch['pressed'] = True
            decision_log._record(mem, 'unknown_hold_advance', screen=screen.kind,
                                 observed_metric={'digest': digest[:16],
                                                  'held': 0,
                                                  'battle': in_battle,
                                                  'kind': screen.kind, 'phase': phase,
                                                  'variant': mem.get('variant')},
                                 reason='戦闘中の選択肢のない会話文なので、A長押しで送る')
            return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    if (in_battle and watch['total'] >= UNKNOWN_BATTLE_POWER_ADVANCE
            and battle_judgment._unreadable_power_mash_ready(mem, cur)):
        # An unreadable frame during a live clash is still melee, not a frozen
        # scene needing one probing press.  The three-press blind-escape budget
        # must not apply here: without the burst the fight keeps running while
        # the bot sends almost no A (owner report 2026-12-05).
        watch['n'] = 0
        watch['total'] = 0
        decision_log._record(mem, 'battle_melee', **battle_judgment._battle_labels(cur),
                             enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'),
                             ally_hp=cur.get('ally_hp'),
                             observed_metric={'melee_balance': battle_judgment._melee_balance(cur),
                                              'screen': screen.kind, 'digest': digest[:16]},
                             melee_control_mode='unreadable_power_mash',
                             a_frames_sent=battle_flow.POWER_TAPS * 3,
                             reason='戦闘パネルが激突中の描画で読めないため、確立済みの白兵入力をA連打で継続')
        return battle_flow._power_mash(mem, cur)
    # A message box whose sprite keeps animating never repeats a digest, so the
    # identical-frame bound is never reached and the box is held forever
    # (measured chapter 12: thousands of field_menu holds on a text panel).
    # Count consecutive plain-text frames like the battle case and send the same
    # bounded A to advance it.
    # After one press this screen already proved it does not clear itself:
    # waiting the full six frames again just costs frames (g1163 2026-11-12
    # 22:1x: 66 no-input `unknown` frames in ten minutes, mostly three-frame
    # episodes). The first episode is unchanged.
    limit = UNKNOWN_HOLD_ADVANCE - 1 if watch.get('pressed') else UNKNOWN_HOLD_ADVANCE
    if watch['n'] < limit and not (
            (in_battle or plain) and watch['total'] >= UNKNOWN_BATTLE_ADVANCE):
        # The generic legacy confirm is itself an unreviewed blind A on this
        # unreadable screen; only the bounded press below may send it.
        return [] if legacy_single_a else actions
    presses = int(watch.get('presses') or 0)
    if presses >= UNKNOWN_HOLD_BURST_MAX:
        # Further A presses would be blind input on a screen that never reacts.
        # Record the stop once per episode so hold diagnostics can see it.
        if not watch.get('capped'):
            watch['capped'] = True
            decision_log._record(
                mem, 'situation_held', screen=screen.kind, phase=phase,
                observed_metric={'kind': screen.kind, 'phase': phase,
                                 'variant': mem.get('variant'),
                                 'digest': digest[:16], 'presses': presses},
                reason='読めない画面にAを複数回送っても変化しないため、これ以上の盲目的な入力を止める')
        return [] if legacy_single_a else actions
    watch['presses'] = presses + 1
    watch['pressed'] = True
    watch['n'] = 0
    watch['total'] = 0
    decision_log._record(mem, 'unknown_hold_advance', screen=screen.kind,
                         observed_metric={'digest': digest[:16],
                                          'held': UNKNOWN_HOLD_ADVANCE,
                                          'battle': in_battle,
                                          'kind': screen.kind, 'phase': phase,
                                          'variant': mem.get('variant')},
                         reason='読めない画面が同じままなので、Aを1回だけ送って進める')
    if in_battle:
        return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    return [pad('a')]


def y_jump_unknown_hold_step(screen, mem, previous_kind, generic):
    """Withhold the generic confirm while a Y jump is open, boundedly."""
    confirms = (isinstance(generic, list) and len(generic) == 1
                and isinstance(generic[0], dict) and generic[0].get('type') == 'pad'
                and generic[0].get('buttons') == ['a'])
    jump = mem.get('y_jump')
    if screen.kind != 'unknown' or not isinstance(jump, dict):
        return None
    tick = mem.get('tick')
    episode = (previous_kind == 'unknown' and type(tick) is int
               and jump.get('unknown_tick') == tick - 1)
    if previous_kind not in Y_JUMP_VIEW_KINDS and not episode:
        return None
    jump['unknown_tick'] = tick
    if not confirms:
        return None
    held = jump.get('unknown_holds')
    held = held if type(held) is int and held >= 0 else 0
    if held >= Y_JUMP_UNKNOWN_HOLD_MAX:
        from .os_layer.navigation import _note_failed_jump
        mem.pop('y_jump', None)
        _note_failed_jump(mem, jump, 'view_unreadable')
        decision_log._record(mem, 'y_jump_failed', chart_step=jump.get('step'), target=jump.get('goal'),
                             screen=screen.kind,
                             observed_metric={'moves': jump.get('moves'), 'unknown_holds': held},
                             resulting_event='view_unreadable',
                             reason='全体マップのジャンプ中に読めない画面が続いたため、ジャンプを中断して既定の入力に戻す')
        return None
    jump['unknown_holds'] = held + 1
    decision_log._record(mem, 'y_jump_unknown_hold', chart_step=jump.get('step'), target=jump.get('goal'),
                         screen=screen.kind,
                         observed_metric={'held': held + 1, 'limit': Y_JUMP_UNKNOWN_HOLD_MAX,
                                          'moves': jump.get('moves')},
                         reason='全体マップのジャンプ中に読めない画面で既定のAを押すと現在地で決定してしまうため保留する')
    return []


# The owner survey's Y opens the same view with no jump in flight. g1075
# 2026-10-29: 7 of 46 surveys met an unreadable first frame (the fade in) and
# the generic A closed the view unread; at 15:42:44 that hid パタゴーヌ's new
# enemy flag. Hold that A only for the first observations after the survey Y.
WORLD_SURVEY_UNKNOWN_HOLD_TICKS = 3


def world_survey_unknown_hold_step(screen, mem, generic):
    """Withhold the generic confirm on the fade right after the survey Y."""
    confirms = (isinstance(generic, list) and len(generic) == 1
                and isinstance(generic[0], dict) and generic[0].get('type') == 'pad'
                and generic[0].get('buttons') == ['a'])
    opened, tick = mem.get('world_map_tick'), mem.get('tick')
    if (screen.kind != 'unknown' or not confirms or isinstance(mem.get('y_jump'), dict)
            or isinstance(mem.get('y_jump_target_confirmed'), dict)
            or type(opened) is not int or type(tick) is not int
            or not 0 < tick - opened <= WORLD_SURVEY_UNKNOWN_HOLD_TICKS):
        return None
    decision_log._record(mem, 'world_map_unknown_hold', screen=screen.kind,
                         observed_metric={'after_y': tick - opened,
                                          'limit': WORLD_SURVEY_UNKNOWN_HOLD_TICKS},
                         reason='全城確認のYの直後の読めない画面で既定のAを押すと全体マップを読まずに閉じるため保留する')
    return []


# A target jump's confirm returns to the sortie map with the marker on the
# target; the frames between are unreadable. g1075 2026-10-30 05:43:09: the
# generic A on that fade decided the target unseen, the order left the target
# picker unobserved and was recorded launched_unconfirmed (4 of 5 interim
# sorties 04:30-06:19), then re-read from its source list.
Y_JUMP_TARGET_SETTLE_TICKS = 3


def y_jump_target_settle_step(screen, mem, generic):
    """Withhold the generic confirm on the fade right after a target confirm."""
    confirmed = mem.get('y_jump_target_confirmed')
    if not isinstance(confirmed, dict):
        return None
    tick, at = mem.get('tick'), confirmed.get('tick')
    if (screen.kind != 'unknown' or type(tick) is not int or type(at) is not int
            or not 0 < tick - at <= Y_JUMP_TARGET_SETTLE_TICKS):
        mem.pop('y_jump_target_confirmed', None)
        return None
    confirms = (isinstance(generic, list) and len(generic) == 1
                and isinstance(generic[0], dict) and generic[0].get('type') == 'pad'
                and generic[0].get('buttons') == ['a'])
    if not confirms:
        return None
    decision_log._record(mem, 'y_jump_target_settle_hold', chart_step=confirmed.get('step'),
                         screen=screen.kind,
                         observed_metric={'after_confirm': tick - at, 'limit': Y_JUMP_TARGET_SETTLE_TICKS},
                         reason='出撃先ジャンプの決定直後の読めない画面で既定のAを押すと出撃先を見ずに決定するため保留する')
    return []


def y_jump_close_settle_step(screen, mem, generic):
    """Withhold the generic confirm on the fade after a target jump we closed.

    The failed jump's Y returns to the target picker with the marker wherever
    the world cursor stopped; an A there decides that spot (g1163 2026-11-11
    07:59:47, see ``navigation._close_target_jump``). The picker itself is
    readable and the sortie flow walks the marker from there.
    """
    closed = mem.get('y_jump_target_closed')
    if not isinstance(closed, dict):
        return None
    tick, at = mem.get('tick'), closed.get('tick')
    if (screen.kind != 'unknown' or type(tick) is not int or type(at) is not int
            or not 0 < tick - at <= Y_JUMP_TARGET_SETTLE_TICKS):
        mem.pop('y_jump_target_closed', None)
        return None
    confirms = (isinstance(generic, list) and len(generic) == 1
                and isinstance(generic[0], dict) and generic[0].get('type') == 'pad'
                and generic[0].get('buttons') == ['a'])
    if not confirms:
        return None
    decision_log._record(mem, 'y_jump_close_settle_hold', chart_step=closed.get('step'),
                         screen=screen.kind,
                         observed_metric={'after_close': tick - at, 'limit': Y_JUMP_TARGET_SETTLE_TICKS},
                         reason='出撃先ジャンプを決定せず閉じた直後の読めない画面で既定のAを押すと、止まった位置を出撃先に決定するため保留する')
    return []


# The same freeze reaches the egg and monster command boxes, which ignore one
# button exactly like the ordinary たまごをつかう／きりふだ／たいきゃく box.
BATTLE_COMMAND_MENU_KINDS = frozenset({'battle_menu', 'egg_battle_menu', 'monster_menu'})


def menu_open_grace_active(mem):
    """True while a post-A castle menu is still inside its bounded open wait."""
    if '_run_identity' in mem and mem.get('_run_identity') is None:
        # An adopted/hotloaded menu transaction has no authority outside the
        # run that measured it. Do not let its grace outvote identity cleanup.
        return False
    return (bool(mem.get('expect_menu'))
            and int(mem.get('expect_menu_reads') or 0) < map_flow.MENU_OPEN_GRACE_READS)


STATUS_PANEL_LABELS = ('ステータス', 'てきぜんいん', 'ぜんいん', 'しょうぐん')
STATUS_PANEL_HOLD_LIMIT = 3


def status_panel_close_step(screen, mem, phase, actions, *, bounded_wait=False):
    """Close a castle/sortie status panel that the policy has no task for.

    Measured chapter 12: 出撃ステータス / てきぜんいん panels opened from the
    field menu cost thousands of no-input holds because the panel's sprite
    animates (every frame is a new digest, so the frozen-screen fallback never
    fires). B is the panel's own exit key; bounded so a real menu is untouched.
    """
    expired_menu_open = (bool(mem.get('expect_menu'))
                         and int(mem.get('expect_menu_reads') or 0) >= map_flow.MENU_OPEN_GRACE_READS)
    if actions or phase != 'field_menu' or screen.kind != 'text':
        mem.pop('status_panel_holds', None)
        return None
    if menu_open_grace_active(mem):
        # The castle menu can pass through a status-like text frame while it
        # opens. B at this point cancels the very menu the sortie is waiting
        # for; once the bounded grace expires the ordinary close resumes.
        mem.pop('status_panel_holds', None)
        return None
    if bounded_wait and not expired_menu_open:
        mem.pop('status_panel_holds', None)
        return None
    text = ''.join((screen.text or '').split())
    if 'きりふだセ' in text and any(f'あと{n}こ' in text for n in '0123'):
        # A torn card-select header can fall back to kind=text. B is the
        # picker's cancel key, so never treat that foreground as a disposable
        # status panel (measured 2026-12-11: セレクト -> セ��ト).
        mem.pop('status_panel_holds', None)
        return None
    if not any(label in text for label in STATUS_PANEL_LABELS):
        mem.pop('status_panel_holds', None)
        return None
    n = int(mem.get('status_panel_holds') or 0) + 1
    if n < STATUS_PANEL_HOLD_LIMIT:
        mem['status_panel_holds'] = n
        return None
    mem['status_panel_holds'] = 0
    decision_log._record(mem, 'status_panel_close', screen=screen.kind, phase=phase,
                         observed_metric={'text': text[:40], 'holds': n},
                         reason='城メニューの出撃ステータス/敵全員パネルを読めず無入力が続くため、Bで閉じて再観測する')
    return [pad('b')]


VICTORY_MENU_HOLD_LIMIT = 3   # battle-menu observations with the enemy at HP0


def victory_menu_advance(screen, mem, kind, phase, actions):
    """Advance a battle command menu left open after the enemy reached HP0.

    Measured chapter 5 (クロチェット defence): ヴィーナス 82 vs マングスチン 0,
    the command menu stayed on screen and the bot sent no input until
    input_stalled. A is the menu's own advance key once the fight is over.
    """
    if actions or kind != 'battle_menu':
        mem.pop('victory_menu_holds', None)
        return None
    battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    if not (type(battle.get('enemy_hp')) is int and battle['enemy_hp'] <= 0):
        mem.pop('victory_menu_holds', None)
        return None
    n = int(mem.get('victory_menu_holds') or 0) + 1
    if n < VICTORY_MENU_HOLD_LIMIT:
        mem['victory_menu_holds'] = n
        return None
    mem['victory_menu_holds'] = 0
    decision_log._record(mem, 'victory_menu_advance', screen=screen.kind, phase=phase,
                         observed_metric={'holds': n, 'enemy': battle.get('enemy'),
                                          'ally': battle.get('ally')},
                         reason='敵HP0で戦闘メニューが残り無入力のため、Aで戦闘終了フローを進める')
    return [pad('a')]


CHAPTER_END_SAVE_HOLD = 3


def chapter_end_save_accept(screen, mem, kind, phase, actions):
    """Accept a chapter-end save prompt the choice rows cannot resolve.

    Measured chapter 8 end (6ねん12のつき): 「セーブをしゅうりょうして
    よろしいですか?」 held for minutes while the no-input fallback sent B in the
    shop phase, cancelling the save and re-asking. The prompt opens on the
    upper (うむッ!) row, so A is the wanted answer; bounded per episode.
    """
    if actions or kind not in ('yes_no', 'text'):
        mem.pop('chapter_end_save_holds', None)
        return None
    text = ''.join((screen.text or '').split())
    if 'セーブ' not in text or 'よろし' not in text:
        mem.pop('chapter_end_save_holds', None)
        return None
    n = int(mem.get('chapter_end_save_holds') or 0) + 1
    if n < CHAPTER_END_SAVE_HOLD:
        mem['chapter_end_save_holds'] = n
        return None
    mem['chapter_end_save_holds'] = 0
    decision_log._record(mem, 'chapter_end_save_accept', screen=screen.kind, phase=phase,
                         observed_metric={'holds': n, 'text': text[:40]},
                         reason='章末セーブ確認の選択行を読めないため、既定（うむッ!）でAを送る')
    return [pad('a')]


def field_fallback_actions(kind):
    """The no-input fallback's input for a frozen ``field``-phase screen."""
    if kind in {'unknown', 'map'}:
        # A bare map the chart policy has no plan for: SELECT recentres the
        # cursor on the hero (measured) and lets nav_step re-anchor.
        return [pad('select')]
    if kind in {'map_target', 'world_map'}:
        return [pad('b')]                   # leave or cancel an open map view
    if kind in BATTLE_COMMAND_MENU_KINDS:
        # g1190 2026-11-16: A on a stale rescue menu changed nothing and the
        # run ended screen_stalled; B closes it and the melee resumes.
        return [pad('b')]
    return [pad('a')]                       # a message over the field: acknowledge
BATTLE_MENU_HOLD_ADVANCE = 5   # identical readable command frames before one A
# The command box's idle sprite and scroll arrows keep animating, so one
# unchanged screen cycles through several full-frame digests (g1190
# 2026-11-18 04:55-07:25 measured four). Keep a ring instead of the last two
# or the bound restarts on every frame and the menu is never escaped.
BATTLE_MENU_HOLD_RECENT = 6
# A cursor parked on a grey (disabled) row ignores A. Move it up at most this
# many times per unchanged battle-menu episode before the opposite button.
BATTLE_MENU_CURSOR_NUDGES = 2


def battle_menu_cursor_off_rows(screen):
    """The command cursor sits beside a row the parser could not read.

    g1190 2026-11-18 04:55-07:25: a castle-defence egg-battle box showed
    もうこうげき / たまごをつかう with the knight cursor down by the grey
    きりふだ row, and every A was a no-op for 2.5 h while the idle sprite kept
    the digest changing. On the live saved state one ``up`` put the cursor on
    the readable もうこうげき row and the next A opened the summoned monster's
    skill box, so the battle resumed. Only the measured knight cursor and the
    readable rows are evidence; an unreadable cursor (None) is not.
    """
    cursor = screen.menu_cursor
    rows = [line for line in (screen.menu_rows or []) if type(line.y) is int]
    if type(cursor) is not int or not rows:
        return False
    return not any(abs(cursor - line.y) <= 4 for line in rows)


def battle_menu_hold_advance(screen, mem, actions, digest):
    """Break a battle menu that answers the same no-op press forever.

    g1163 2026-11-12 04:44-05:40: a battle command menu stayed on screen while
    the plan kept pressing B, which that box ignores, so the digest never
    changed, `unchanged_seconds` reached 300 s and screen_stalled ended the
    corner — five times in one hour. Repeating the same pad on an unchanged
    battle menu is not progress: after BATTLE_MENU_HOLD_ADVANCE identical
    frames the opposite confirm is sent once, and the count restarts.

    A repeated A on a cursor parked off the readable rows (g1190 above) is a
    different no-op: A is ignored, so the measured escape is one ``up`` to a
    readable row. That nudge is bounded and only taken for A.

    An empty plan keeps its meaning (an orphan parent menu deliberately holds;
    see test_hanjuku_orphan_battle_menu), so only a single repeated pad is
    escalated here.
    """
    if screen.kind not in BATTLE_COMMAND_MENU_KINDS:
        return None
    if (not isinstance(actions, list) or len(actions) != 1
            or not isinstance(actions[0], dict) or actions[0].get('type') != 'pad'):
        # An empty plan on a *readable* command menu is the same no-op class:
        # the menu waits for a confirm that nothing sends (g1190 2026-11-19
        # 64-2: the エピィ/ラン�プキン menu held until input_stalled). Count the
        # unchanged frame ring and send the measured default (A on もうこうげき)
        # after the bound; an unreadable menu keeps its reviewed hold.
        if (isinstance(actions, list) and not actions
                and 'もうこうげき' in (screen.text or '')
                and 'たまごをつかう' in (screen.text or '')):
            watch = mem.get('battle_menu_hold') or {}
            recent = [d for d in (watch.get('recent') or [])
                      if isinstance(d, str)][:BATTLE_MENU_HOLD_RECENT]
            same = (digest in recent) and watch.get('buttons') == []
            watch['n'] = (int(watch.get('n') or 0) + 1) if same else 1
            watch['recent'] = ([digest] + [d for d in recent
                                           if d != digest])[:BATTLE_MENU_HOLD_RECENT]
            watch['digest'] = digest
            watch['buttons'] = []
            mem['battle_menu_hold'] = watch
            if watch['n'] >= BATTLE_MENU_HOLD_ADVANCE:
                watch['n'] = 0
                decision_log._record(mem, 'battle_menu_empty_hold_advance', screen=screen.kind,
                                     observed_metric={'digest': digest[:16],
                                                      'held': BATTLE_MENU_HOLD_ADVANCE},
                                     reason='読める戦闘コマンドに計画が無いまま固定したため、実測の既定（もうこうげき）でAを1回送る')
                return [pad('a')]
            return None
        mem.pop('battle_menu_hold', None)
        return None
    buttons = tuple(actions[0].get('buttons') or ())
    if buttons not in (('b',), ('a',)):
        mem.pop('battle_menu_hold', None)
        return None
    watch = mem.get('battle_menu_hold') or {}
    # A blinking cursor cycles two or more frames, exactly like the
    # unreadable-screen escape learned in v673: comparing one digest would
    # reset the bound on every frame and the menu would never be escaped. Any
    # digest of the recent ring is the same unchanged screen.
    recent = [d for d in (watch.get('recent') or [])
              if isinstance(d, str)][:BATTLE_MENU_HOLD_RECENT]
    same = (digest in recent) and watch.get('buttons') == list(buttons)
    watch['n'] = (int(watch.get('n') or 0) + 1) if same else 1
    watch['recent'] = ([digest] + [d for d in recent
                                   if d != digest])[:BATTLE_MENU_HOLD_RECENT]
    watch['digest'] = digest
    watch['buttons'] = list(buttons)
    mem['battle_menu_hold'] = watch
    if watch['n'] < BATTLE_MENU_HOLD_ADVANCE:
        return None
    watch['n'] = 0
    nudges = watch.get('nudges')
    nudges = nudges if type(nudges) is int and 0 <= nudges <= BATTLE_MENU_CURSOR_NUDGES else 0
    if (buttons == ('a',) and nudges < BATTLE_MENU_CURSOR_NUDGES
            and battle_menu_cursor_off_rows(screen)):
        watch['nudges'] = nudges + 1
        decision_log._record(mem, 'battle_menu_cursor_nudge', screen=screen.kind,
                             observed_metric={'digest': digest[:16],
                                              'cursor': screen.menu_cursor,
                                              'rows': [line.y for line in screen.menu_rows],
                                              'nudge': nudges + 1,
                                              'limit': BATTLE_MENU_CURSOR_NUDGES},
                             reason='カーソルが読めない行にあるためAが効かない。カーソルを上の行へ1回だけ動かす')
        return [pad('up')]
    other = 'a' if buttons == ('b',) else 'b'
    decision_log._record(mem, 'battle_menu_hold_advance', screen=screen.kind,
                         observed_metric={'digest': digest[:16],
                                          'held': BATTLE_MENU_HOLD_ADVANCE,
                                          'from': list(buttons), 'to': other},
                         reason='同じボタンが効かないまま戦闘メニューが変わらないため、逆のボタンを1回だけ送る')
    return [pad(other)]


def battle_draw_hold_step(screen, mem, previous_kind, generic):
    """Withhold a generic confirm on an unreadable battle draw, boundedly.

    Only a phase default that would confirm (a single A) is replaced. A default
    that already plans no input keeps its reviewed meaning untouched.
    """
    confirms = (isinstance(generic, list) and len(generic) == 1
                and isinstance(generic[0], dict) and generic[0].get('type') == 'pad'
                and generic[0].get('buttons') == ['a'])
    scope = _battle_draw_scope(mem)
    cur = mem.get('battle')
    held = mem.get('battle_draw_hold')
    live = isinstance(held, dict) and held.get('scope') == scope
    if not confirms or screen.kind != 'unknown':
        mem.pop('battle_draw_hold', None)
        return None
    # A hold episode owns its own continuation: after the first held frame the
    # previous observation is 'unknown', not the battle foreground that opened
    # the window. The bounded counter, not that kind, ends the episode.
    if (not isinstance(cur, dict) or not cur.get('ally') or not cur.get('enemy')
            or (previous_kind not in BATTLE_OWNED_KINDS and not live)):
        mem.pop('battle_draw_hold', None)
        return None
    if (live and type(held.get('held')) is int and held['held'] >= BATTLE_DRAW_HOLD_MAX):
        # The window is over without a readable box. Hand the frame back to the
        # ordinary phase default instead of holding a real scene forever.
        mem.pop('battle_draw_hold', None)
        return None
    if (not live or type(held.get('held')) is not int
            or not 0 <= held['held'] < BATTLE_DRAW_HOLD_MAX):
        held = mem['battle_draw_hold'] = {'scope': scope, 'held': 0}
    held['held'] += 1
    decision_log._record(mem, 'battle_draw_hold', screen=screen.kind,
                         observed_metric={'held': held['held'], 'limit': BATTLE_DRAW_HOLD_MAX,
                                          'previous_screen': previous_kind,
                                          'ally': cur.get('ally'), 'enemy': cur.get('enemy')},
                         reason='戦闘パネルとメニューの描画途中を読めないため、未確認の最上段を確定しないよう既定Aを保留する')
    return [{'type': 'wait', 'ms': 50}]


def legacy_actions(frame: Frame, phase: str, state: dict, mem: dict | None = None) -> list[dict]:
    """Reviewed v1 rules for screens without readable text or cursor.

    The v1 blind field route (confirm/left/right/up) is removed: map input
    now comes only from the chart policy with a measured cursor. A map
    without a detected cursor waits instead of confirming at an unknown cell.
    """
    phase_step=int(state.get('phase_step',1))
    if phase=='transition':
        return []
    if phase=='name':
        return []  # Only the readable name-entry policy may type or confirm.
    if phase=='month_menu':
        return [pad('b' if phase_step==1 else 'a')]
    if phase=='concert':
        gold=lambda r,g,b:r>150 and 80<g<180 and 30<b<120
        picker=any(frame.fraction((200,y,239,y+1),gold)>.8 for y in range(178,196))
        return [pad('b' if picker else 'a')]
    if phase=='shop':
        return [pad('a' if shop_exit_confirmation(frame) else 'b')]
    if phase=='title' or (phase=='title_or_intro'
                          and isinstance(state.get('title_tries'), dict)):
        # Never press Start blind: a state that boots to the title must resume
        # the battery save (つづき) instead. g1190 2026-11-16 booted a saved
        # state that showed the title, Start began a new game and the whole
        # chapter-9 progress was lost. Only a bounded set of continue attempts,
        # then Start for a cartridge with no save at all.
        tries = state.get('title_tries')
        if not isinstance(tries, dict):
            tries = state['title_tries'] = {'n': 0}
        tries['n'] = int(tries.get('n') or 0) + 1
        if tries['n'] <= TITLE_CONTINUE_TRIES:
            return [pad('down'), {'type': 'wait', 'ms': 200}, pad('a')]
        # A run that already identified a chapter has progress worth keeping.
        # Start on the title menu confirms はじめから, so falling through to it
        # after the continue attempts fail would replace the battery save
        # (g1190 2026-11-16). Hold and let the host restore instead; only a
        # chapter-less cartridge (no save) may start a game here.
        if mem is not None and type(mem.get('chapter')) is int:
            if not tries.get('held'):
                tries['held'] = True
                decision_log._record(
                    mem, 'title_continue_exhausted',
                    observed_metric={'tries': tries['n'] - 1, 'chapter': mem['chapter']},
                    reason='進行中の章があるためタイトルでつづきを再試行し尽くしてもSTARTを送らず、新規ゲームによる上書きを避ける')
            return []
        return [pad('start')]
    if phase in {'field','field_menu','battle'}:
        # A readable battle panel goes through the risk-aware battle_flow.battle_step;
        # without one the target is unknown, and A on the map would open a
        # sortie menu.
        return []
    # Scripted scenes, battle prompts and dark cutscenes use confirm. No
    # reset, emulator shortcuts, arbitrary keys or LLM-produced actions.
    if (isinstance(mem, dict) and isinstance(mem.get('battle'), dict)
            and phase in ('dialogue', 'event')):
        return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    return [pad('a')]


def _no_input_hold_max(kind, phase, screen, bounded_wait, expect_menu_expired=False):
    """No-input bound for a frame no flow claimed.

    A readable field/menu message box is acknowledged after the short settle:
    g1288 2026-11-20 11:00-11:02 sat on an unowned text frame in field_menu
    for 101 frozen observations (~150 s) before the generic backstop pressed
    the same B it would have pressed at the short bound. Event/concert text
    keeps its own pacing (event_text_advance), so it stays on the generic
    bound here.
    """
    if (kind == 'text' and phase in ('field', 'field_menu')
            and screen.text and not bounded_wait):
        return FIELD_TEXT_HOLD_MAX
    if (expect_menu_expired and not bounded_wait
            and phase in ('field', 'field_menu')
            and kind in ('text', 'unknown')):
        # A castle-open A (from castle-jump confirm or normal map navigation)
        # already waited out its menu-open grace: a still-frozen unreadable or
        # textless frame in the bounded window after expiry gets the grace
        # bound, not the generic long bound. expect_menu is deliberately left
        # in place (no_input_fallback does not pop it) so the next map frame
        # runs map_step's expiry handling.
        return map_flow.MENU_OPEN_GRACE_READS
    if kind in BATTLE_COMMAND_MENU_KINDS and not bounded_wait:
        return BATTLE_COMMAND_MENU_HOLD_MAX
    if kind in MAP_HOLD_KINDS and not bounded_wait:
        return MAP_NO_INPUT_HOLD_MAX
    return NO_INPUT_HOLD_MAX


def _fort_picker_owns_map_target(recall, kind, phase):
    """Only the picker opened by the fort-status A belongs to camp recall."""
    return (
        isinstance(recall, dict)
        and recall.get('stage') == RecallStage.FORT_STATUS
        and recall.get('fort_picker_requested') is True
        and kind == 'map_target'
        and phase != 'concert'
    )


def decide(frame: Frame, state: dict, *, adjusted: dict | None = None,
           interim: dict | None = None, experience: dict | None = None,
           recall_inputs: dict | None = None, card_scroll_input: dict | None = None,
           departure_input: dict | None = None,
           overtaken_frames: list | None = None,
           run_identity: dict | None = None,
           chart_edition: str | None = None,
           approx_map: bool = False) -> tuple[list[dict], dict]:
    """Decide with only this observation's verified/optional seed map exposed."""
    from .. import hanjuku_chart
    hanjuku_chart.migrate_legacy_labels(state)
    memory = dict(state.get('policy') or {})
    memory['approx_map'] = bool(approx_map)
    previous_version = state.get('bot_version')
    if previous_version and previous_version != BOT_VERSION:
        # A new bot version re-evaluates the transient battle-menu holds. A
        # legacy orphan flow persisted by an older version otherwise keeps
        # holding a battle fade after resume (g1190 ch9 2026-11-15, input_stalled).
        for key in ('orphan_battle_menu', 'resume_battle_menu',
                    'battle_menu_hold', 'battle_draw_hold'):
            memory.pop(key, None)
        # docich#6789: the deleted cardless escalation (docich#6044) forced a
        # repeatedly unreadable source into a cardless sortie by writing an
        # empty ``card_override`` for its steps. A hot-loaded run can still
        # carry that override, and an empty plan would read as "no cards
        # wanted", silently defeating the empty-kit cancel. No current writer
        # needs a persisted empty kit — the chapter-9 cursor picker rewrites
        # its override on every pick and a mechanical order names no cards —
        # so a version change drops the stale empties once.
        from .state.regions import plan as _plan_region
        overrides = _plan_region(memory).get('card_override')
        if isinstance(overrides, dict):
            for step, cards in list(overrides.items()):
                if cards == []:
                    overrides.pop(step, None)
    # A location mark from an overdue march expires here rather than in the
    # corridor planner: g1163 2026-11-11 23:15-00:05 spent an hour in battles
    # and the month menu without ever planning a sortie, so the planner-only
    # call never ran and 29 of 32 living generals stayed unusable.
    from .os_layer.world import expire_unknown_locations
    expire_unknown_locations(memory)
    # Chapter 9's boss moves: only a fresh Y-view measurement may stand in
    # for its missing static cell (see chart.MOVING_BOSS_CHAPTER).
    reading = memory.get('boss_cell')
    tick = memory.get('tick')
    chapter = memory.get('chapter')
    fresh = (isinstance(reading, dict) and reading.get('chapter') == chapter
             and isinstance(reading.get('cell'), (list, tuple))
             and type(reading.get('tick')) is int and type(tick) is int)
    if fresh and chapter == hanjuku_chart.MOVING_BOSS_CHAPTER:
        # A moving boss's position ages out; a static boss keeps its cell.
        fresh = 0 <= tick - reading['tick'] <= hanjuku_chart.MOVING_BOSS_TICKS
    hanjuku_chart.set_boss_cell(chapter, reading.get('cell') if fresh else None)
    with hanjuku_chart.map_context(memory, approx=approx_map):
        return _decide_impl(frame, state, adjusted=adjusted, interim=interim,
                            experience=experience, recall_inputs=recall_inputs,
                            card_scroll_input=card_scroll_input, departure_input=departure_input,
                            overtaken_frames=overtaken_frames,
                            run_identity=run_identity, chart_edition=chart_edition,
                            _memory=memory)


IDLE_TEXT_KEYS = 24      # distinct (screen kind, text head) pairs kept
IDLE_TEXT_HEAD = 16      # leading characters of the screen text kept

# #4422: caches invalidated when a new run's identity is seen. Named so the
# drop log can report exactly which observations were discarded.
IDENTITY_RESET_KEYS = (
    'house', 'post_month_status', 'post_month_status_last', 'boss_camp_exempt',
    'boss_camp_exempt_scope', 'boss_camp_counted', 'general_statuses', 'house_field_scan',
    'house_scan_tick', 'house_scan_month', 'month_roster_scan',
    'country_income', 'country_wages', 'recruit_field_scan_attempts',
    'recruit_month_scan_attempts', 'recruit_roster_attempts', 'house_eggs',
    'hero_repair_deferral', 'egg_uses', 'egg_zero_owners', 'egg_types',
    'egg_memory', 'egg_pickup_owners',
    'egg_recheck', 'castle_income', 'castle_ownership', 'starter_party',
    'map_registration', 'map_discovery', 'boss_victories', 'obs_cost',
    'generals_lost', 'title_episode',
)


def _identity_label(identity):
    """Short, log-safe run id: ``runtime_id:generation``."""
    if not isinstance(identity, dict):
        return '-'
    return f"{identity.get('runtime_id')}:{identity.get('generation')}"


def _tally_observation(mem, kind, screen, actions):
    """Issue #3194 (36): how many observations send nothing, and while on what.

    g1097 2026-11-02: 36% of 4021 observations issued no input, 1009 of the
    idle ones on a text screen, but the log keeps no screen text, so what they
    waited on was unknowable. Counts only, bounded in keys; never read by a
    decision.
    """
    cost = mem.setdefault('obs_cost', {})
    cost.setdefault('observations', {'n': 0})['n'] += 1
    if actions or kind not in ('text', 'unknown'):
        return
    entry = cost.setdefault('idle_text', {'n': 0, 'by_text': {}})
    entry['n'] += 1
    head = ''.join((getattr(screen, 'text', '') or '').split())[:IDLE_TEXT_HEAD] or '(blank)'
    key = f'{kind}:{head}'
    if key in entry['by_text'] or len(entry['by_text']) < IDLE_TEXT_KEYS:
        entry['by_text'][key] = entry['by_text'].get(key, 0) + 1


def _decide_impl(frame: Frame, state: dict, *, adjusted=None, interim=None,
                 experience=None, recall_inputs=None, card_scroll_input=None, departure_input=None, overtaken_frames=None,
                 run_identity=None, chart_edition=None, _memory):
    """Return bounded pad actions and new policy memory; never write or send.

    ``adjusted`` is a validated runtime-adjusted chart (``hanjuku_chart_adjust``)
    offered for adoption when the base chart has no ready order. ``interim``
    is a JEV answer (a candidate label, never keys) for the pending request.
    ``experience`` is the persistent independent-judgment memory
    (``hanjuku_experience``). None of these are persisted in policy memory.

    Decision records produced for this observation are returned in
    ``state['_records']`` for the caller to persist; the updated experience
    is returned in ``state['_experience']``. Neither is memory.
    """
    from .. import hanjuku_experience as experience_module
    from .flows import house as hanjuku_house
    from .os_layer import roster as hanjuku_roster
    from .. import hanjuku_chart
    from .os_layer.screen import fake_hero_announcement_chapter, month_confirmation_positions, parse
    phase=classify(frame)
    step=int(state.get('step',0))+1
    phase_step=int(state.get('phase_step',0))+1 if state.get('phase')==phase else 1
    mem=_memory
    # The month-scan floor latch belongs to the observation that produced it.
    # Clearing it here makes a persisted latch inert after a restart and lets
    # each new yield re-arm exactly one dispatch-priority frame.
    strategy_orders.clear_sortie_floor_dispatch(mem)
    # v1356/S3b: a policy written before the field-inventory ledger's semantics
    # changed carries an old ``card_stock``. There is no reservation on a
    # hotload, so the first observation after the deploy books exactly one
    # full read (the ledger itself is kept until that read overwrites it).
    card_census_booking.note_ledger_version(mem)
    mem.pop('_map_registration_hold', None)
    mem.pop('_map_cursor_feedback', None)
    mem.pop('_align_observation', None)
    mem.pop('_nav_hold_feedback', None)
    mem.pop('_menu_navigation_feedback', None)
    if phase not in ('dialogue', 'concert', 'event'):
        mem.pop('trade_guard', None)  # release before an earlier foreground owner
    identity = hanjuku_roster.run_identity(run_identity)
    mem['_run_identity'] = identity
    reset_native_map_scope = False
    if identity is not None and mem.get('survey_run_identity') != identity:
        previous_identity = (hanjuku_roster.run_identity(mem.get('survey_run_identity'))
                             or hanjuku_roster.run_identity(state.get('decision_trace')))
        hanjuku_roster.invalidate(mem)
        if previous_identity != identity:
            reset_native_map_scope = bool(mem.get('map_registration') or mem.get('map_discovery'))
            flow_store = _flow(mem)
            removed = [key for key in IDENTITY_RESET_KEYS
                       if key in mem or key in flow_store]
            for key in IDENTITY_RESET_KEYS:
                mem.pop(key, None)
                flow_store.pop(key, None)
            if removed:
                from .state_budget import log_dropped_keys
                log_dropped_keys(source='identity_change', keys=removed,
                                 reason='run_identity_changed',
                                 from_run=_identity_label(previous_identity),
                                 to_run=_identity_label(identity))
        # A matching old trace may retain observed zero counts, but never
        # upgrades an old unbound roster into a complete reusable snapshot.
        mem['survey_run_identity'] = identity
        if previous_identity is not None and previous_identity != identity:
            # S3: a changed runtime identity means the emulator generation may
            # carry a different game state. A *start* has no previous identity,
            # so a bot start/hotload/deploy never clears the ledger (it keeps
            # the same runtime identity across those events).
            if mem.get('chapter') or mem.get('card_stock'):
                card_census_booking.forget_ledger(mem)
                card_census_booking.book(mem, 'runtime_generation')
    mem['_records']=[]
    if reset_native_map_scope and type(mem.get('chapter')) is int and mem['chapter'] in hanjuku_chart.CASTLE_NAMES:
        campaign._enter_chapter(mem, mem['chapter'], evidence='native_map_run_identity_changed',
                                reason='ランIDが変わったため旧ランの実測地図と出撃状態を破棄')
    from .state.regions import journal as _journal, plan as _plan_region
    mem['_adjusted']=adjusted
    mem['_interim']=interim
    _journal(mem)['_recall_inputs']=recall_inputs
    mem['_card_scroll_input']=card_scroll_input
    _journal(mem)['_departure_input']=departure_input
    mem['_experience']=experience if isinstance(experience, dict) else experience_module.empty()
    updated={**state,'phase':phase,'step':step,'phase_step':phase_step,'bot_version':BOT_VERSION}
    if phase in ('title', 'title_or_intro'):
        # docich#4535: a title return that comes back through a battery save
        # rewinds the run's progress. Keep the episode open through its fades
        # (title_or_intro) so the load confirm can record resume_from_save.
        if (phase == 'title' and state.get('phase') != 'title'
                and mem.get('chapter')):
            # S3: the game-over signature, and only the strict title is one.
            # hanjuku_run latches terminal_reason='game_over' on phase
            # == 'title' with three consecutive candidates; title_or_intro is
            # just ``dark > .55`` and also matches battle fades, Y jumps and
            # world-map waits (live g1288 2026-11-22: 42 clears in an hour,
            # none of them a game over). The field inventory belongs to the
            # run that ended, so it is unknown until the next full read. A
            # title reached through a battery save is caught by the
            # resume_from_save path below even when no strict title frame is
            # observed.
            card_census_booking.forget_ledger(mem)
            card_census_booking.book(mem, 'game_over')
        mem['title_episode'] = True
    elif phase in ('field', 'field_menu', 'battle', 'battle_intro'):
        # A title episode ends only when the run is back in the game world.
        # g1190 2026-11-16: the counter survived the episode, so a later title
        # return pressed Start without trying つづき at all. A title fade
        # (title_or_intro) keeps the episode open instead of restarting it.
        updated.pop('title_tries', None)
        mem.pop('title_episode', None)
    updated['status_panel_feedback'] = None
    updated['map_cursor_feedback'] = None
    updated['nav_hold_feedback'] = None
    updated.pop('_records',None)
    updated.pop('_experience',None)
    screen=parse(frame,phase=phase)
    for sent in overtaken_frames or ():
        # (sha256, Frame): an earlier A reached this frame, not the one it was decided on.
        battle_menus_flow.count_overtaken_monster_turn(parse(sent[1], phase=classify(sent[1])), mem, sent[0])
    if prompts_flow.summer_bonus_continue(screen,mem):
        screen.kind='summer_bonus'
    observe_jump_foreground(screen, mem)
    prompts_flow.observe_events(screen,mem,previous_phase=state.get('phase'))
    plan_starved_rearm(mem, phase, screen.kind)
    map_flow.observe_sortie_transition(screen,mem,state.get('screen_kind'))
    # Reconcile the deferred-goal ledger with the facts this observation just
    # updated, before any owner runs: an interrupted or deferred want must be
    # visible to this observation's idle-time scheduling.
    goals.refresh(mem)
    # S3: a booked full-card read waits at the month's first idle map. Record
    # what held it, but take no input here -- the owners below still own the
    # frame and the read starts only when the map is actually free.
    card_census_flow.wait_step(screen, mem)
    kind=screen.kind
    # The battle-end pickup line is text while the fight record is still open.
    # Scan before any foreground owner or early return can consume the frame.
    battle_flow.note_ippatsu_egg_pickup(screen, mem)
    battle_flow.note_battle_egg_dialogue(screen, mem)
    _note_battle_transition_frame(mem, screen, frame, phase)
    _trace_command_open_frame(mem, kind, phase)
    if kind != 'yes_no':
        # yes_no の保留回数は同一画面エピソードだけのもの。商店や別画面を
        # 挟んだ再表示へ forced 回数を持ち越すと、手を読み直す前に無入力
        # 保留上限へ落ちる。
        mem.pop('yes_no_unread', None)
    # docich#6053: the launch latch releases itself after a bounded run of
    # observations on screens no launch step can advance (month_menu etc.).
    # Feed this frame's kind before any owner evaluates the latch.
    strategy_orders.note_sortie_launch_screen(mem, kind)
    if kind != 'gift_request':
        mem.pop('gift_selection_pending', None)
    # Measure dispatch starvation before any foreground owner runs: battles,
    # monthly scenes, recalls and jumps otherwise keep the check itself from
    # ever being evaluated, which is exactly the #5155/#5681 blind spot.
    boss_dispatch_starved = strategy_orders.order_dispatch_starved(mem)
    month_sub = _flow(mem).get('month_sub')
    # docich#5046: a live egg recovery owns its own quote screen. The priest's
    # 「NこでNGになりまんな! よろしでっか?」 classifies as shop_quantity too, but
    # only _egg_recovery_step validates the amount and binds the fee
    # (stage='recovering') before A; the shortcut paid unbound, the ritual kept
    # the MONTH_SUB_LIMIT budget, and the sub died as month_sub_abandoned with
    # the payment unconfirmed. Other month subs never show this wording.
    # v1380: the merchant's own confirmation is equally owned by flows/shop.py,
    # which alone records buy/last_buy/card_stock; the generic A spent the
    # money without any of them.
    egg_sub_live = isinstance(month_sub, dict) and month_sub.get('kind') == 'egg'
    generic_answer = None
    if not egg_sub_live and readers.egg_recovery_foreground(screen):
        # g1639 2-3 (2026-12-12): a dispatch yield dropped the egg sub on
        # its own list, a later A opened the full-recovery quote (50G with
        # 42G in hand), the generic accept below confirmed it, the game
        # answered 「おかねがたりませんぞ」 and the list/quote/refusal loop ran
        # for 10+ minutes. Only _egg_recovery_step checks the fee against
        # the gold, so with no egg sub the list and its quotes close with B.
        decision_log._record(mem, 'egg_recovery_unowned_close', screen=kind,
                             observed_metric={'text': (screen.text or '')[:60],
                                              'selected': screen.selected},
                             reason='卵回復の追跡がない卵回復一覧・見積もりは費用と所持金を照合できないため、決定せずBで閉じる')
        generic_answer = [pad('b')]
    elif (_is_quantity_confirm(kind, screen.text)
            and not egg_sub_live
            and not _shop_owns_quantity_confirm(mem, kind, screen)):
        # The purchase confirmation (「1こで50Gになりまんな! よろしでっか?」)
        # overlays the quantity menu; the quantity step waits on its own
        # overlay and never answers it (g1190 2026-11-18 63-5: the frame was
        # static for minutes with うむッ!/いかんッ! waiting).
        decision_log._record(mem, 'quantity_confirm_accept', screen=kind,
                             observed_metric={'text': (screen.text or '')[:60]},
                             reason='数量の購入確認（よろしでっか?/うむッ!）は手が うむッ! にあるためAで確定する')
        generic_answer = [pad('a')]
    if generic_answer is not None:
        actions = generic_answer
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return actions, updated
    # Snapshot menu ownership before any flow runs: a flow may pop its state
    # mid-frame (house.step -> _finish/_exit), and the generic close rules
    # below must still know this frame's menu belonged to a live owner.
    menu_owner_active = (kind == 'main_menu'
                         and (_roster_owner_active(mem) or _xmenu_owner_active(mem)
                              or _card_census_owns_menu(mem)))
    if (kind == 'main_menu'
            and 'わがくにのすべてのしょうぐんをみることができますぞ' in (screen.text or '')
            and not menu_owner_active):
        # The all-generals roster panel looks like the shop's main menu to the
        # pixel classifier and the shop phase held it every observation
        # (g1190 2026-11-19 67-4: minutes of holds with one decision). B closes
        # the panel and returns to the field.
        #
        # docich#4695: that same sentence is the main menu's help line while
        # the hand is on しょうぐん, so this rule closed the menu every time the
        # monthly scan or a source probe reached the row (live: the probe opened
        # the roster twice and each time the panel/menu was closed with B before
        # A could open the list). While a roster owner is navigating, leave the
        # frame to it.
        decision_log._record(mem, 'close_panel', screen=kind,
                             observed_metric={'text': (screen.text or '')[:60]},
                             reason='全将軍一覧のパネルを実画面文言で確認したためBで閉じる')
        actions = [pad('b')]
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return actions, updated
    if _is_chikujou_prompt(screen.text) and not (
            isinstance(month_sub, dict) and month_sub.get('kind') == 'chikujou'):
        # The 築城 castle list runs out of room and asks which castle to
        # expand; nothing on it can be chosen and the dialogue flow holds it
        # (g1190 2026-11-18 66-10: 「これいじょうのぞうちくはできませんぞ!!
        # どのしろをぞうちくなさいますか?」 sat for minutes). B closes it.
        # A live chikujou month_sub owns the same prompt: the ordinary list
        # reads 「…などのしろをぞうちくなさいますか?」 and a leftover refusal
        # line can sit above a still-selectable list, so _chikujou_step must
        # keep picking untried castles and scrolling (docich#4982: this early
        # B closed the just-opened list with 8 candidates and gold to spare).
        if mem.get('chikujou_prompt_key') != (screen.text or '')[:40]:
            mem['chikujou_prompt_key'] = (screen.text or '')[:40]
            decision_log._record(mem, 'chikujou_leftover', screen=kind,
                                 observed_metric={'text': (screen.text or '')[:60]},
                                 reason='築城の城一覧が上限に達して選択できないため、Bで閉じる')
        if ('これいじょう' in (screen.text or '')
                or 'しょうぐんがおりませなんだ' in (screen.text or '')):
            # Only an observed refusal line may suppress the next months: a
            # bare castle list left behind by a dropped sub is still
            # selectable (docich#5026), so closing it must not mark the
            # candidates refused.
            from .strategy.economy import _chikujou_candidates
            mem['chikujou_refused'] = {'castles': sorted(_chikujou_candidates(mem)), 'skips': 0}
        actions = [pad('b')]
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return actions, updated
    if kind == 'summer_bonus':
        # The August vacation/bonus question owns the foreground: a stale
        # camp recall or the concert hold otherwise answers it with a hold
        # (g1190 2026-11-18 62-8: 123 retreat_recheck_unconfirmed and 94
        # no_input_fallback on this one menu).
        actions = prompts_flow.summer_bonus_step(screen, mem)
        if actions:
            updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
            for key in ('_adjusted', '_interim', '_card_scroll_input'):
                mem.pop(key, None)
            _journal(mem).pop('_departure_input', None)
            _journal(mem).pop('_recall_inputs', None)
            updated['_records'] = mem.pop('_records')
            updated['_experience'] = mem.pop('_experience', None)
            updated['policy'] = mem
            return actions, updated
    if 'ロードなされますかな' in (screen.text or ''):
        # The save/load menu looks like a shop to the pixel classifier, so the
        # shop phase pressed B forever and screen_stalled (g1190 2026-11-15
        # after the local state was replaced by an older save). Load the
        # selected save with A; the prompt itself is the evidence.
        import re as _re
        loaded_chapter = _re.search(r'だい(\d{1,2})わ', screen.text or '')
        # #4615 enters the loaded chapter through the canonical path, which
        # resets the chapter-scoped month; the rollback record below is about
        # the run *before* the load, so take its view first (docich#4535).
        month_before_load = mem.get('month')
        captured_before_load = sorted(mem.get('captured') or ())
        lost_before_load = sorted(mem.get('lost') or ())
        home_lost_before_load = bool(mem.get('home_lost'))
        if (loaded_chapter is not None and 1 <= int(loaded_chapter.group(1)) <= 12
                and int(loaded_chapter.group(1)) != mem.get('chapter')):
            # The save slot names its chapter ("だい9わ"). A fresh policy after
            # a load otherwise keeps chapter None and the corridor plan has no
            # orders to run (g1190 2026-11-15). Enter through the canonical
            # path so the loaded game's chapter-scoped state starts clean.
            campaign._enter_chapter(mem, int(loaded_chapter.group(1)),
                evidence='save_slot',
                reason='セーブのロード画面の章表示を確認したため、読み込む章として確定する')
        decision_log._record(mem, 'load_screen_confirm', screen=kind,
                             observed_metric={'text': (screen.text or '')[-40:],
                                              **({'chapter': mem.get('chapter')}
                                                 if mem.get('chapter') else {})},
                             reason='セーブのロード選択画面を実画面文言で確認したため、選択中のセーブをAでロードする')
        if mem.pop('title_episode', None):
            # docich#4535: a title return resumed through a battery save
            # rewinds the run's month and castle holdings. Record the selected
            # save so the rollback stays provable in the decision log; the
            # flag makes this fire once per title episode.
            decision_log._record(
                mem, 'resume_from_save', screen=kind,
                observed_metric={**_load_save_label(screen.text),
                                 'month_before': month_before_load,
                                 'captured': captured_before_load,
                                 'lost': lost_before_load,
                                 'home_lost': home_lost_before_load},
                reason='タイトル復帰でセーブをロードしたため、読めたセーブ内容とロールバック前の所有城を記録する')
            # S3 (#4988): the second game-over signature. A run resumed from a
            # battery save holds the state the save recorded, not the ledger
            # this policy kept, and production never logged a strict title
            # before the load (0 terminal_reason='game_over' in every retained
            # hanjuku_events log; 0 resume_from_save decisions). Clear the
            # ledger and book the read exactly here, where resume_from_save is
            # recorded, so a title reached without a strict-title frame still
            # repairs the inventory after the hotload.
            card_census_booking.forget_ledger(mem)
            card_census_booking.book(mem, 'game_over')
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return [pad('a')], updated
    if kind == 'password_entry':
        # 章クリア後のパスワード画面 (第11話オヴァリウム扉). 実機プローブ
        # 2026-11-24: 左下は「入力済みの語が増える欄」で、右リストの白行に
        # 手を合わせて A した語だけが受理される。語順はランごとに変わる。
        # ディスパッチはこの 1 本だけ (旧 generic 分岐は到達不能だった)。
        if not mem.get('password_entry_seen'):
            mem['password_entry_seen'] = True
            decision_log._record(mem, 'password_entry_seen', screen=kind,
                                 observed_metric={'text': (screen.text or '')[:120]},
                                 reason='章クリアのパスワード入力を検出。画面の入力済み欄と右リストから PHRASE 順に入力する')
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        # 1 観測につき 1 入力。進捗は毎回、左下の入力済み欄から計算する。
        actions = password_flow.password_step(screen, mem)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return actions, updated
    from .os_layer.commands import menu_navigation_reading
    navigation = menu_navigation_reading(screen)
    updated['menu_navigation_reading'] = {**navigation, 'step': step} if navigation else None
    reveal_chapter = fake_hero_announcement_chapter(screen)
    if reveal_chapter is not None:
        # This explicit field transition owns the foreground even when a
        # repair/recall or battle command was remembered before the reveal.
        if mem.get('battle'):
            battle_flow.battle_end(mem, 'fake_hero_reveal')
        battle_judgment.reset_battle_controls(mem)
        mem['chapter'] = reveal_chapter
        mem.pop('resume_chapter_pending', None)
        decision_log._record(mem, 'fake_hero_reveal',
                       reason='二行の城の正体告知を実画面で確認したため会話を進める',
                       observed_metric={'chapter': reveal_chapter})
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        # '_recall_inputs' is a migrated journal key: popping it flat would
        # leave the journal copy and could drop a legacy value migrate would
        # have folded in (#3923). The other three are still flat keys.
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return [pad('a')], updated
    from .flows import starter as hanjuku_starter
    starter_actions = hanjuku_starter.step(screen, mem, frame)
    if starter_actions is not None:
        # Never let the generic shop/event/no-input fallback skip this list,
        # or let an old monthly/repair transaction own the chapter foreground.
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        # '_recall_inputs' is a migrated journal key: popping it flat would
        # leave the journal copy and could drop a legacy value migrate would
        # have folded in (#3923). The other three are still flat keys.
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return starter_actions, updated
    from .flows import camp_recheck as hanjuku_camp_recheck
    hanjuku_camp_recheck.interrupt(screen, mem)
    hanjuku_camp_recheck.observe_camp_status(screen, mem)
    # #4988: the escape also B-closes a ``main_menu`` (and shop/month text).
    # While the census is walking that menu, its きりふだ step must run first;
    # a parked march can wait the census's bounded few observations.
    stall_actions = (None if _card_census_owns_menu(mem)
                     else map_flow.boss_stall_escape_step(mem, kind, phase))
    if stall_actions is not None:
        # A parked boss march must not stay behind month/shop/house text for
        # hours. One bounded B returns to the field map, where next_order can
        # re-arm the stale step; normal flows resume if no step is parked.
        updated.update(screen_kind=kind, no_input_streak=0, no_input_frames=[])
        # '_recall_inputs' is a migrated journal key: popping it flat would
        # leave the journal copy and could drop a legacy value migrate would
        # have folded in (#3923). The other three are still flat keys.
        for key in ('_adjusted', '_interim', '_card_scroll_input'):
            mem.pop(key, None)
        _journal(mem).pop('_departure_input', None)
        _journal(mem).pop('_recall_inputs', None)
        updated['_records'] = mem.pop('_records')
        updated['_experience'] = mem.pop('_experience', None)
        updated['policy'] = mem
        return stall_actions, updated
    if state.get('screen_kind') != kind:
        # A shop/information/confirmation round trip starts a new navigation
        # episode. No movement failure belongs to a different visible screen.
        mem.pop('month_nav', None)
        mem.pop('house_nav', None)
    map_kinds={'map','map_target','castle_menu','general_list','card_select','sortie_confirm'}
    if kind not in map_kinds and mem.get('cursor'):
        # Battles, events and month menus can move the map cursor.
        mem['uncertain']=True
        for key in ('nav_last','nav_pressed','nav_still'):
            mem.pop(key,None)
    if kind in {'castle_menu','general_list'}:
        mem.pop('expect_menu',None)
        mem.pop('expect_menu_reads',None)
        mem.pop('expect_menu_count_tick',None)
        mem.pop('expect_menu_retried',None)
        mem.pop('expect_menu_select_step',None)
        mem.pop('menu_miss',None)   # a real menu proves the cell was correct
    elif mem.get('expect_menu'):
        # The open sequence crosses text/unknown/fade frames before either the
        # menu or the field returns. Count the whole transaction, not only map
        # frames, so the protection below stays bounded even if neither appears.
        before = int(mem.get('expect_menu_reads') or 0)
        reads = map_flow._count_menu_open_read(mem)
        if before < map_flow.MENU_OPEN_GRACE_READS <= reads and kind in {'text', 'unknown'}:
            decision_log._record(mem, 'castle_menu_open_expired', screen=kind, phase=phase,
                    observed_metric={'reads': reads, 'limit': map_flow.MENU_OPEN_GRACE_READS,
                                     'hand': list(screen.hand or ()), 'text': (screen.text or '')[:48]},
                    reason='城メニュー表示待ちの上限に達したため、残っている文字盤の証拠を記録して通常の回復へ戻る')
    flow=(mem.get('battle') or {}).get('card_flow')
    # The persisted five-item scroll belongs to one battle menu only.  A stale
    # policy.battle can outlive its battle (g1190 ch12 2026-11-24), so expiry
    # is checked against every live frame, not only battle_end.
    battle_menus_flow.expire_human_scroll(screen, mem)
    battle_flow.expire_boss_entry_hold(mem)
    if flow:
        battle_menus_flow.observe_card_announce_text(screen, mem)
        flow=(mem.get('battle') or {}).get('card_flow')
    # A readable card name routes the open list, but a depleted list draws no
    # card name at all (g452 07:14: ヴィーナス had spent both イッテツーン, the
    # きりふだ menu showed nothing, the flow stayed on this text screen and
    # legacy A presses stalled the run). The open list itself is evidence
    # enough to let card_list_step back out with B.
    empty_card_text = battle_menus_flow._is_empty_card_list_text(screen)
    # A released/finished card_flow can leave the explicit empty-list text on
    # screen after a frame drop or delayed input. Inside a live battle that
    # text still belongs to card_list_step (B out), not to the summon dialogue
    # pace that holds A forever. Outside a battle (sortie card_select, shop,
    # etc.) this orphan route must stay off.
    orphan_empty_card_list = (
        isinstance(mem.get('battle'), dict)
        and kind in {'battle','text','unknown'}
        and empty_card_text)
    card_list=orphan_empty_card_list or (bool(flow) and (
        (kind in {'text','unknown'} and (
            (flow.get('stage') == 'list' and (kind == 'text' or flow.get('survival')))
            or any(w in readers.ALL_CARD_NAMES for line in screen.lines for _,w in line.spans())))
        or (kind in {'battle','text','unknown'} and empty_card_text)))
    # Egg/card announcements and fades inside a battle are not its end; only
    # a return to the map or a following event/menu closes the record.
    if kind != 'battle_menu_pending':
        mem.pop('battle_menu_pending_ticks', None)
    if kind != 'monster_menu_pending':
        mem.pop('monster_menu_pending_ticks', None)
    if kind != 'egg_battle_menu_pending':
        mem.pop('egg_battle_menu_pending_ticks', None)
        mem.pop('egg_battle_menu_pending_accepted', None)
        mem.pop('egg_battle_orphan_pending_frames', None)
    if (mem.get('monster_unchosen') and kind not in ('monster_menu', 'monster_menu_pending', 'unknown')
            and (kind != 'text' or screen.text)):
        # The turn moved on (a message, the enemy's menu, the battle field).
        battle_menus_flow.count_unchosen_monster_turn(mem)
    if kind == 'text' and screen.text:
        mem.pop('monster_own_choice', None)
    if kind != 'battle' and mem.get('battle'):
        mem['battle'].pop('successor_seen', None)
        mem['battle'].pop('entry_successor_seen', None)
        mem['battle'].pop('unlocated_successor_seen', None)
        mem['battle'].pop('unlocated_zero_candidate', None)
    # The 帰還先ピッカー (world_map) can cover a fight that already ended at HP 0;
    # it closes that record, but never an unfinished fight (#3009).
    after_battle = (kind in readers.AFTER_BATTLE_KINDS or kind == 'barrier_removed'
                    or (kind == 'world_map' and battle_flow.battle_finished(mem.get('battle'))))
    if mem.get('battle') and after_battle:
        battle_flow.battle_end(mem,kind)
    # docich#7370: a record whose end detection starved on pure narration (no
    # panel, menu, or battle kind for the bound) suppresses every dialogue
    # escape while it stands. Close it without an outcome so the present or
    # month narration can be advanced again.
    elif battle_flow.note_battle_text_stale(mem, kind, screen.battle is not None):
        if battle_flow.close_stale_text_battle(mem, kind):
            battle_judgment.reset_battle_controls(mem)
    if after_battle:
        battle_judgment.reset_battle_controls(mem)
        mem.pop('monster_unchosen', None)
        mem.pop('monster_own_choice', None)
    battle_flow.observe_entry_return(screen, mem)
    battle_flow.observe_season_king_panel(screen, mem)
    # A spinning reel can be unreadable between full glyphs. Such a frame
    # must not refill its bounded stop allowance or lose proven slot mode.
    slot_drawing = ((mem.get('egg_choice') or {}).get('mode') == 'slot'
                    and kind in {'unknown', 'text', 'battle_menu_pending', 'monster_menu_pending', 'egg_battle_menu_pending'})
    if kind != 'egg_choice_menu' and not slot_drawing:
        mem.pop('egg_choice', None)
    # A turn held to its next box shows no page between the two boxes.
    turn_held = mem.pop('summon_turn_held', False)
    if turn_held or kind not in ('egg_battle_menu', 'egg_battle_menu_pending'):
        # The pending kind is the same box mid-draw or accepted as static.
        battle_menus_flow.reset_egg_attack_turn_counters(mem)
    if turn_held or kind not in ('egg_battle_menu', 'egg_battle_menu_pending'):
        mem.pop('egg_menu_stage',None)
        mem.pop('egg_status_attack_ups',None)
        mem.pop('egg_battle_row_dead',None)
        mem.pop('enemy_general_menu', None)
        mem.pop('enemy_general_menu_pending', None)
        mem.pop('enemy_status_menu', None)
    if turn_held or (kind not in ('monster_menu', 'monster_menu_pending', 'unknown')
                     and (kind != 'text' or screen.text)):
        balloon_turn_boundary(mem)
    if turn_held or kind != 'monster_menu':
        for key in ('monster_menu_key','monster_menu_cursor','monster_menu_hold',
                    'monster_menu_choice','monster_menu_choice_key','monster_panel'):
            mem.pop(key,None)
    if kind != 'battle_menu':
        for key in ('indep_menu','indep_menu_key','indep_menu_action','egg_row_dead'):
            mem.pop(key,None)
    # Every explicit foreground confirmation keeps its owner's amount/target
    # checks. A missing hand alone is not evidence of such a foreground: after
    # an egg ritual it may simply be a monthly return with a blinking cursor.
    sub = _flow(mem).get('month_sub') or {}
    # An armed, unconsumed trade guard owns the unlabeled yes/no that follows
    # its offer even when the prompt carries no trade wording. A monthly owner
    # keeps its dialogue and a consumed guard releases normally.
    trade_guard_pending = (isinstance(mem.get('trade_guard'), dict)
                           and not mem['trade_guard'].get('chosen') and not sub)
    event_confirmation = (bool(month_confirmation_positions(screen))
                          and (trade_guard_pending
                               or readers._is_general_trade_prompt(screen.text)
                               or readers._is_goninja_prompt(screen.text)
                               or readers._is_duel_confirmation_screen(screen)))
    month_dialog = ((sub.get('kind') == 'recruit' and not readers.month_menu_ready(screen))
                    or (bool(sub) and bool(month_confirmation_positions(screen))))
    from .flows import camp_recheck as hanjuku_camp_recheck
    recall = hanjuku_camp_recheck.active_owner_state(mem)
    if (recall and phase == 'concert'
            and not recall.get('retreat_recheck') and not recall.get('anonymous_recheck')
            and not recall.get('scene_pending')):
        # g1075 2026-10-29 13:02: the month rolled over while the camp recall
        # was choosing its destination. A scene still owns its text frames.
        # For a pre-dispatch recall, keep the existing bounded resume path.
        # For await_dispatch, preserve the sent request and mark the scene as
        # covering its receipt window; a later map cannot prove picker closure.
        # A pre-dispatch resume clears stale interruption state; an
        # await_dispatch scene keeps a fresh marker only when no input receipt
        # exists, so it cannot be inherited by an unrelated recall.
        usable = [int(d) for d in (mem.get('month_durations') or [])[-3:] if type(d) is int]
        stages = {'stage': recall.get('stage'), 'steps': recall.get('steps'),
                  'goal': recall.get('goal'), 'target': recall.get('target'),
                  'dest_target': recall.get('dest_target'),
                  **({'month_estimate': max(usable)} if usable else {})}
        recall = _recall_after_scene(mem, recall, kind, phase) or {}
        mem['uncertain'] = True
        scene_covered = bool(recall.get('scene_covered'))
        if scene_covered:
            stages.update(scene_covered=True,
                          scene_covered_tick=recall.get('scene_covered_tick'))
            decision = 'camp_recall_scene_covered'
            reason = '送信済み帰還のピッカーが月初場面に覆われたため、再送も受理も推測せず未確認のまま場面を進める'
        else:
            decision = 'camp_recall_interrupted'
            reason = '舞台の場面（月初など）が始まり帰還先の選択が閉じたため、帰還指示を中断して場面を進める'
        decision_log._record(mem, decision, screen=kind, phase=phase,
                             observed_metric=stages, reason=reason)
    if isinstance(recall, dict) and recall.get('scene_pending') and phase != 'concert':
        # One interruption per scene: the scene can stay on screen for many
        # frames, and counting each of them would abandon the camp at once.
        recall.pop('scene_pending', None)
    recall_dialog = _recall_dialog_wanted(recall, screen, phase, mem)
    # docich#3958: chapter 9's mechanical march disables the monthly pass
    # (corridor.mechanical: v665/v668), so no recall task is ever queued, no
    # status panel is opened and nothing seeds the recall state — a camp left
    # on the field stays forever. Reopen the existing camp recall's entry
    # point on idle map frames: ``camp_recall_step`` starts a recall from a
    # visible camp when no recall is in flight, and its own gates
    # (``boss_phase``/``camp_stays`` redirect, skip cooldowns, the named
    # recheck queue of #3008) still apply inside.
    ch9_field_recall = (not recall_dialog and not _sortie_owns_the_field(mem)
                        and not _flow(mem).get('month_sub')
                        and phase != 'concert' and kind == 'map'
                        and frame is not None and _chapter9_field_recall(mem))
    # Cancel an outstanding repair before an emergency recall can move its
    # general; the old house route must not resume afterwards.
    if _flow(mem).get('house') and _flow(mem).get('recall'):
        hanjuku_house.step(screen, mem, frame)
    # A planned summon-preemption must not become a blind A on an unfinished
    # command menu, or be replaced by an old monthly/house transaction.
    battle_flow.note_duel_event(screen, mem)
    battle_flow.adopt_opening_menu(screen, mem)
    recall_flow.note_battle_interruption(screen, mem)
    # A camp recall already in flight outranks the sortie plan's castle jump
    # on the field map and on the camp menu. The jump's confirm A otherwise
    # consumed the frame and the recall was dropped before its first approach
    # step (g1190 2026-11-15 75-9: camp_found at [175,96], then
    # castle_jump_confirm, and the camp menu was closed as 'not a recall in
    # flight'). The same jump ended on the camp menu at 77-8 (173415
    # castle_jump_failed text) and closed it before いどう could be chosen.
    recall_in_flight = hanjuku_camp_recheck.active_owner_state(mem)
    # Snapshot the general-status panel's owner before any flow runs: a flow
    # may pop its state mid-frame, and orphan_battle_menu_step must still know
    # this frame's page belonged to a live reader (post_month_status failed
    # every month with status_unreadable because the orphan B ran first).
    status_panel_owner = status_panel.status_panel_owner_active(mem, screen)
    actions = None
    # S3: an open census owns its map/menu/list frames before every other
    # owner. It returns None on anything else (a battle, a message), so the
    # screen goes to its real owner and the census never holds input.
    recall_y_transition = (recall_flow.recall_y_jump_transition_step(screen, mem)
                           if kind == 'map_target' else None)
    # A RECALL Y press owns the picker fade before every other owner: another
    # input on the old picker can toggle the opening whole-map view closed.
    actions = (recall_y_transition if recall_y_transition is not None
               else card_census_flow.resume_step(screen, mem, frame))
    if isinstance(recall_in_flight, dict):
        stage = recall_in_flight.get('stage')
        camp_menu = (stage == RecallStage.MENU
                     and (recall_flow.is_camp_menu(screen)
                          or recall_flow.is_fort_menu(screen)
                          or _recall_menu_stray_kind(recall_in_flight, kind)))
        fort_route = (recall_flow.in_fort_route(recall_in_flight)
                      and kind in ('text', 'unknown') and phase != 'concert')
        # A fort's A on the selected general status panel opens its own
        # map_target. Route that frame back to recall only while that exact
        # request is pending; unrelated order pickers remain with map_flow.
        fort_picker = _fort_picker_owns_map_target(recall_in_flight, kind, phase)
        # The menu stage also owns the field frames: when the A on the tent
        # did not open the menu, the recall has to re-centre the tent; the
        # sortie's castle jump otherwise consumed the frame (g1190 77-10
        # 178836 camp_enter -> 178838 castle_jump_confirm).
        field_picker = ((stage in {RecallStage.TO_CAMP, RecallStage.DEST, RecallStage.MENU,
                                   RecallStage.Y_ROUTE}
                         and kind in ('map', 'map_target', 'world_map') and phase != 'concert'))
        # At the coverage-timeout frame the recall deliberately outranks the
        # foreign jump/launch owner for one observation; otherwise that owner
        # would consume every frame forever and the bounded preemption terminal
        # required by docich#5860 could never be written.
        coverage_terminal = (recall_dialog
                             and recall_flow.is_awaiting_dispatch(mem)
                             and _sortie_owns_the_field(mem))
        if (recall_y_transition is None
                and (camp_menu or fort_route or fort_picker or field_picker
                     or coverage_terminal)):
            actions = recall_flow.camp_recall_step(screen, mem, frame)
    if (actions is None and phase != 'concert'
            and hanjuku_camp_recheck.owns_recheck_ui(mem)
            and not _flow(mem).get('month_sub')
            and not _flow(mem).get('post_month_status')):
        # v2140: the recheck opened the roster / camp / status menu itself, so
        # it answers that menu before a castle jump, a general jump or the
        # start-to-launch lane. On a foreign screen it drops its own state and
        # returns None, so the frame still reaches its real owner.
        actions = recall_flow.camp_recall_step(screen, mem, frame)
    if actions is None:
        actions = battle_menus_flow.egg_chant_step(screen, mem)
    if actions is None:
        actions = battle_menus_flow.defender_egg_pending_step(screen, mem)
    if actions is None:
        actions = battle_menus_flow.command_open_pending_step(screen, mem)
    if actions is None and not card_list:
        # A live opening-card flow owns the battle/menu transition even when
        # the foreground is typed text or a clipped one-row command box rather
        # than a fully classified battle panel.  This must run before
        # field/house/month housekeeping: those owners may hold transition
        # frames for a sortie, but they must not starve the lethal battle's
        # bounded card-menu retry clock (#6786/#7237).
        # A frame that already carries card-list evidence stays with
        # card_list_step instead: it is the menu receipt, not dead time.
        actions = battle_menus_flow.card_menu_open_transition_step(screen, mem)
    if actions is None:
        actions = map_flow.general_jump_step(screen, mem, frame)
    if actions is None:
        actions = map_flow.castle_jump_step(screen, mem, frame)
    if actions is None:
        # A successful reanchor is a nested interrupt: restore the exact
        # foreground owner before unrelated normal-priority flows run.
        actions = map_flow.resume_reanchored_owner(screen, mem, frame)
    if actions is None:
        actions = egg_recovery_flow.resume_egg_ritual_step(screen, mem)
    if actions is None:
        actions = deploy_flow.resume_sortie_step(screen, mem)
    sortie_cancel_hold = False
    if actions is None:
        actions = deploy_flow.boss_stock_restart_step(screen, mem)
        sortie_cancel_hold = actions == [] and bool(mem.get('boss_stock_restart') or mem.get('boss_stock_cancelled'))
    if actions is None:
        actions = battle_menus_flow.orphan_battle_menu_step(
            screen, mem, owner_active=status_panel_owner)
    trade_guard_hold = False
    if actions is None:
        actions = prompts_flow.trade_guard_step(screen, mem, phase=phase)
        # The monthly event that carries the trade is phase 'concert' (red
        # curtain) or the classify() fallback 'event', so a held refusal must
        # suppress the no-input fallback there too; otherwise its legacy A
        # confirms the default upper row.
        trade_guard_hold = (phase in ('dialogue', 'concert', 'event') and actions == []
                            and (mem.get('trade_guard') or {}).get('held') is True)
    bijin_guard_hold = False
    if actions is None:
        actions = prompts_flow.bijin_guard_step(screen, mem, phase=phase)
        # The measured monthly-event scene is phase 'concert', so a held beauty
        # request must suppress the no-input fallback there too; the guard only
        # sets `held` on its own request frame.
        bijin_guard_hold = (actions == [] and (
            mem.get('bijin_gift_hold') is True or
            (mem.get('bijin_guard') or {}).get('held') is True))
    duel_guard_hold = False
    if actions is None:
        actions = prompts_flow.duel_guard_step(screen, mem, phase=phase)
        duel_guard_hold = (actions == []
                           and (mem.get('duel_guard') or {}).get('held') is True)
    if actions is None:
        actions = month_flow.army_count_pending_step(screen, mem)
    if actions is None and event_confirmation:
        # Owner (2026-10-06): trade refusal, the goninja cash floor and the
        # duel decline guard outrank a remembered monthly recruit/exit that
        # could accept this yes/no.
        # Only both explicit choices plus event wording can take precedence;
        # regular paid prompts and recruitment introductions keep their owner.
        month_flow.interrupt_month_payment(mem)
        actions = prompts_flow.yes_no_step(screen, mem)
    if actions is None and _post_month_menu_owns(mem):
        # docich#4658: while the monthly roster scan is walking the main
        # menu, its frames must not be handed to the monthly shop flow:
        # month_sub answered them with its own keys (and a B), so the scan
        # saw the menu for one frame and never reached roster.
        from .flows import post_month_status as _pm_flow
        actions = _pm_flow.step(screen, mem, frame, boss_dispatch=boss_dispatch_starved)
    if actions is None:
        actions = (recall_flow.camp_recall_step(screen, mem, frame)
                   if _recall_owns_dialog(kind, recall_dialog, ch9_field_recall)
                   else month_flow.month_sub_step(screen, mem, boss_dispatch=boss_dispatch_starved) if _flow(mem).get('month_sub') and (kind != 'month_menu' or month_dialog)
                   else None)
    # No house phase expects a red-curtain screen (concert/merchant backdrop):
    # every branch answers such a text frame with [] or B, which advances
    # neither the event nor input. On an outbound repair that starved the trip
    # until STEP_LIMIT (g530 2026-10-01 07:01/07:44/07:52 field_status stalls)
    # and the close phase's repeated B could not clear it either, so the
    # transaction aborted (07:53:43). Let the ordinary concert fallback advance
    # the event without consuming the bounded house budget; the house route
    # resumes on its own screen. This covers return and outbound flows alike.
    concert_house_event = (
        _flow(mem).get('house') is not None and phase == 'concert' and kind == 'text')
    if actions is None:
        from .flows import post_month_status
        actions = post_month_status.step(screen, mem, frame, boss_dispatch=boss_dispatch_starved)
        monthly = _flow(mem).get('post_month_status') or {}
        # Only this owner's freshly entered status stage may accelerate A.
        # A generic confirm, a pending/retried read, or another flow cannot
        # borrow an old marker. The next frame must still prove the panel.
        if (kind == 'text' and _single_pad(actions, 'a')
                and monthly.get('stage') == PostMonthStage.STATUS and monthly.get('phase_reads') == 0
                and monthly.get('selected') == screen.selected
                and navigation and navigation.get('menu') == 'global_roster'):
            updated['status_panel_feedback'] = {
                'step': step, 'kind': kind, 'transition': 'general_status_open'}
        elif (kind == 'text' and _single_pad(actions, 'b')
                and monthly.get('stage') == PostMonthStage.ROSTER_NEXT and monthly.get('phase_reads') == 0
                and monthly.get('close_probe_pending') is True):
            updated['status_panel_feedback'] = {
                'step': step, 'kind': kind, 'transition': 'general_status_close'}
    if actions is None:
        from .flows import arrival_status
        actions = arrival_status.step(screen, mem)
    # docich#5812: when the month scan yielded this exact map frame to a
    # startable order, dispatch owns it before boss pursuit or housekeeping.
    # The latch is re-armed only while the bounded floor yield repeats, so a
    # spent/reclaimed floor returns these owners to their normal priority.
    if (actions is None and kind == 'map' and mem.get('chapter')
            and strategy_orders.active_sortie_floor_dispatch(mem)):
        actions = map_flow.map_step(screen, mem, frame)
    if actions is None:
        # S3: the month's menu work is over and the floor dispatch yielded --
        # this is the fixed frame for the full inventory read. It runs before
        # boss pursuit / map registration / house so a due census completes
        # inside the month instead of starving behind them.
        actions = card_census_flow.start_step(screen, mem, frame)
    if actions is None:
        from .flows import boss_pursuit
        actions = boss_pursuit.step(screen, mem, frame)
    if actions is None:
        from .flows import map_registration
        actions = map_registration.step(screen, mem, frame)
    if actions is None and not concert_house_event:
        # docich#6159: while the unowned month-menu escape is driving the
        # measured exit, the monthly status scan must not take the frame.
        # Its menu_to('メインメニュー') step answered the hand-readable
        # confirm frame with pad('left'), the created house owner then made
        # the menu "bounded_wait" and the escape episode was dropped before
        # month_exit was set. month_step drives the same bounded
        # も〜おしまい! walk on these frames; the escape block below stays
        # the backstop when it returns [].
        escape = mem.get('month_menu_unowned_escape')
        if not (kind == 'month_menu' and isinstance(escape, dict)
                and int(escape.get('presses') or 0) >= MONTH_MENU_UNOWNED_BUDGET):
            actions = hanjuku_house.step(screen, mem, frame)
    if actions is None and menu_open_grace_active(mem) and kind in {'text', 'unknown'}:
        # The castle-menu open crosses unreadable/status-like transition frames.
        # They belong to the sortie owner until the bounded grace expires; the
        # generic text/unknown probes otherwise cancel the menu or move the
        # cursor before it can finish drawing (g1635 ch12 08:35).
        decision_log._record(mem, 'menu_open_wait', screen=kind, phase=phase,
                observed_metric={'reads': int(mem.get('expect_menu_reads') or 0),
                                 'limit': map_flow.MENU_OPEN_GRACE_READS},
                reason='城メニューの表示遷移を上限つきで待つため、汎用の読めない画面入力を保留する')
        actions = []
    if actions is not None:
        pass
    elif phase=='name' and kind!='name_entry':
        decision_log._record(mem,'name_wait',chart_step='name',
                       reason='状況判定保留: 名前入力画面の文字を読めないため入力を保留')
        actions=[]
    elif kind=='name_entry':
        if (mem.get('name') or {}).get('done'):
            # A second name screen means a new game: never carry the previous
            # game's orders, captures or cursor into it.
            stats=mem.get('stats')
            kept_experience=mem.get('_experience')
            records = mem['_records']
            mem.clear()
            mem.update(_records=records, previous_stats=stats, _experience=kept_experience)
            decision_log._record(mem,'new_game_detected',chart_step='name',
                           reason='名前入力画面を再度確認したため方策状態を初期化')
        actions=name_flow.name_step(screen,mem)
        if mem.get('name',{}).get('done') and not mem.get('chapter'):
            mem['chapter']=1
            # Pin the chart edition for this game only; hot-loaded config
            # changes never switch a game already in progress.
            mem['chart_edition']=edition.resolve(chart_edition,(identity or {}).get('runtime_id'))
            decision_log._record(mem,'chart_edition_pinned',chart_step='name',
                           strategy_variant=mem['chart_edition'],
                           observed_metric={'setting':edition.setting(chart_edition),
                                            'runtime_id':(identity or {}).get('runtime_id')},
                           reason='新しいゲームの開始時にチャート版を固定する')
            mem['variant']='chart' if campaign.chart.orders(1) else 'chart_unavailable'
            home=campaign.chart.home_castle(1)
            castles=campaign.chart.castles(1)
            if home in castles:
                mem['cursor']=list(castles[home])
    elif card_list:
        actions=battle_menus_flow.card_list_step(screen,mem)
    elif kind=='battle':
        actions=hold_battle_open(battle_flow.battle_step(screen,mem), screen)
    elif kind=='egg_choice_menu':
        actions=battle_menus_flow.egg_choice_step(screen,mem)
    elif kind=='monster_menu':
        actions=battle_menus_flow.monster_menu_step(screen,mem)
    elif kind=='monster_menu_pending':
        actions=battle_menus_flow.monster_menu_pending_step(screen,mem)
    elif kind=='egg_battle_menu_pending':
        actions=battle_menus_flow.egg_battle_menu_pending_step(screen,mem)
    elif kind=='egg_battle_menu' or (mem.get('egg_battle') and kind=='text'):
        actions=battle_menus_flow.egg_battle_step(screen,mem)
    elif kind=='okunote_menu':
        actions=battle_menus_flow.okunote_step(screen,mem)
    elif kind=='battle_menu_pending':
        actions=battle_menus_flow.battle_menu_pending_step(mem)
    elif kind=='battle_menu':
        actions=battle_menus_flow.battle_menu_step(screen,mem)
    elif kind in {'attack_started','defense_started','boss_attack_started','field_encounter_started'}:
        actions=battle_flow.message_step(screen,mem)
    elif kind=='barrier_removed':
        if mem.get('chapter') == 1:
            decision_log._record(mem,'barrier_removed',chart_step='1-barrier',
                           observed_metric={'message':screen.text},
                           resulting_event='barrier_removed',
                           reason='実測済みのいばら消滅確認文を読んだためAで閉じる')
            actions=[pad('a')]
        else:
            decision_log._record(mem,'situation_held',screen=kind,
                           reason='いばら消滅表示を確認したが章を確定できないため保留')
            actions=[]
    elif kind in deploy_flow.CHAPTER_PROBE_KINDS and not mem.get('chapter'):
        # docich#4530: with no chapter no chart plan can run, so the bounded
        # field -> interior menu -> status route is the only way to learn it.
        actions=deploy_flow.chapterless_status_step(screen,mem)
    elif kind=='month_menu':
        actions=month_flow.month_step(screen,mem)
    elif kind in {'shop_list','shop_quantity_prompt','shop_quantity','shop_exit_confirm'}:
        actions=shop_flow.shop_step(screen,mem)
    elif kind in {'castle_menu','general_list','card_select','sortie_confirm'} and mem.get('chapter'):
        # Only the card panel has scroll arrows; other menus keep the old call.
        actions=(deploy_flow.deploy_step(screen,mem,frame=frame) if kind=='card_select'
                 else deploy_flow.deploy_step(screen,mem))
    elif kind=='map_target' and mem.get('chapter'):
        actions=map_flow.target_step(screen,mem,frame)
    elif kind=='world_map' and mem.get('chapter'):
        actions=map_flow.world_map_step(screen,mem,frame)
    elif kind=='map' and mem.get('chapter'):
        actions=map_flow.map_step(screen,mem,frame)
    elif kind=='discharge_menu':
        actions=shop_flow.discharge_step(screen,mem,frame)
    elif kind=='gift_request':
        actions=prompts_flow.gift_step(screen,mem)
    elif kind=='summer_bonus':
        actions=prompts_flow.summer_bonus_step(screen,mem)
    elif kind=='summer_bonus_message':
        actions=[pad('a')]
    elif kind=='yes_no':
        actions=prompts_flow.yes_no_step(screen,mem)
    elif menu_owner_active:
        # docich#4748: a live X-menu owner that returned None for this frame
        # must not have its menu B-closed by the generic stray-panel rule.
        actions = []
    elif kind in {'castle_info','sealed_castle','main_menu'}:
        decision_log._record(mem,'close_panel',screen=kind,reason='意図しない情報画面を閉じる')
        actions=[pad('b')]
    elif kind=='field_card_list':
        # S3: nobody owns this list (the census finished or never ran). It is
        # still a closable panel, never a no-input hold: B returns to the
        # menu and the next frame's own owner closes the menu.
        actions=card_census_flow.field_card_list_step(screen,mem,frame)
    elif kind == 'text' and mem.get('shop') and shop_flow.holding_limit_message(screen):
        actions=shop_flow.shop_step(screen,mem)
    elif kind == 'text' and month_flow.chikujou_leftover(screen, mem):
        actions = [pad('b')]
    elif kind=='text' and readers.is_camp_menu(screen):
        # g436 22:04: an A after closing the Y view landed on the hero's tent
        # and opened いどう/ステータス/キャンプ/きかん with no recall in flight;
        # nothing handled it and the bot pressed nothing for over an hour.
        decision_log._record(mem,'close_panel',screen='camp_menu',reason='帰還指示中でない野営メニューを閉じる')
        actions=[pad('b')]
    elif kind=='text' and readers.is_fort_menu(screen):
        # g1097 2026-11-01 19:24 and 19:33: the same stray A landed on a 砦 and
        # its しゅつげき/こうかん stayed open for 101 observations each time.
        decision_log._record(mem,'close_panel',screen='fort_menu',reason='帰還指示中でない砦のメニューを閉じる')
        actions=[pad('b')]
    menu_escape = map_flow.boss_sortie_menu_escape_step(mem, kind, actions)
    if menu_escape is not None:
        # A boss sortie menu that keeps returning [] would otherwise hit the
        # 300 s input_stalled terminal (g1075 08:33). Bounded B, then retry.
        actions = menu_escape
    if actions is None:
        actions=legacy_actions(frame,phase,updated,mem)
        a_escape = phase_a_escape_step(mem, phase, kind, screen.text, actions, step=step)
        if a_escape is not None:
            actions = a_escape
        draw_hold = battle_draw_hold_step(screen, mem, state.get('screen_kind'), actions)
        if draw_hold is not None:
            actions = draw_hold
        jump_hold = y_jump_unknown_hold_step(screen, mem, state.get('screen_kind'), actions)
        if jump_hold is not None:
            actions = jump_hold
        survey_hold = world_survey_unknown_hold_step(screen, mem, actions)
        if survey_hold is not None:
            actions = survey_hold
        settle_hold = y_jump_target_settle_step(screen, mem, actions)
        if settle_hold is not None:
            actions = settle_hold
        close_hold = y_jump_close_settle_step(screen, mem, actions)
        if close_hold is not None:
            actions = close_hold
        plain_text = plain_text_hold(screen)
        # #4632: scripted event phases (concert/event/dialogue) already have a
        # bounded advance path (legacy confirm + event_text_advance + concert
        # picker guard). The generic unreadable-screen hold suppressed that
        # input and froze the corner for 100+ observations.
        # #6991: that exemption is not safe while a measured boss entry is still
        # unresolved. There the same unchecked legacy confirm can land in the
        # next egg/command box, so the bounded text/unknown hold owns pacing
        # even when an unrecognized hand cursor is visible.
        boss_window_guard = _boss_window_blind_a_guard(mem)
        event_phase = (phase in EVENT_TEXT_ADVANCE_PHASES
                       and not boss_window_guard)
        boss_window_text = boss_window_guard and kind == 'text'
        if (kind in {'unknown'} or plain_text or boss_window_text) \
                and not event_phase \
                and (mem.get('chapter') or mem.get('resume_chapter_pending')) \
                and (phase not in {'transition', 'title', 'title_or_intro'} or mem.get('battle')):
            hold_digest = frame.digest()
            if mem.get('held_phase')!=phase:
                mem['held_phase']=phase
                decision_log._record(mem,'situation_held',screen=kind,phase=phase,
                               observed_metric={'kind': kind, 'phase': phase,
                                                'variant': mem.get('variant'),
                                                'digest': hold_digest[:16]},
                               reason='状況判定保留: 文字・カーソル・戦闘表示を読めない画面')
            actions = unknown_hold_advance(screen, mem, actions, hold_digest, phase)
        else:
            mem['held_phase']=None
            mem.pop('unknown_hold_watch', None)
    actions=battle_menus_flow.summon_dialogue_pace(screen,mem,phase,kind,actions,frame.digest())
    hold_escape = battle_menu_hold_advance(screen, mem, actions, frame.digest())
    if hold_escape is not None:
        actions = hold_escape
    # The reanchor FSM only repairs coordinates; dispatch may now resume a
    # previously active order or explain why no safe action is available.
    map_flow.note_reanchor_followup(screen, mem, actions)
    # Bound B presses for the entire concert phase, regardless of blinking
    # pixels or alternating A/B detections. Once exhausted, keep advancing
    # with A until the phase actually changes; never re-arm on a new digest.
    digest=frame.digest()
    picker_watch=mem.get('concert_picker_watch') or {}
    instruction = concert_b_instruction_step(phase, kind, screen, mem, digest)
    if instruction is not None:
        actions = instruction
    elif phase!='concert':
        mem.pop('concert_picker_watch',None)
    else:
        b_count=int(picker_watch.get('b_count') or 0)
        total_b=int(picker_watch.get('total_b') or 0)
        exhausted=bool(picker_watch.get('exhausted'))
        # 画面内容が質的に変わった（kind/text の変化。blinking やアニメーションの
        # digest 変化ではない）なら、exit がBを要る別画面へ進んだ可能性があるため
        # 小幅に再武装する。通算のB総数が上限を超えた後は再武装しない。
        qualitative_key = (kind, screen.text or '')
        stored_key = picker_watch.get('qualitative_key')
        if (exhausted and total_b < CONCERT_PICKER_REARM_TOTAL_MAX
                and isinstance(stored_key, list)
                and stored_key != [qualitative_key[0], qualitative_key[1]]):
            b_count = 0
            exhausted = False
            decision_log._record(mem,'concert_picker_rearm',screen=kind,phase=phase,
                       observed_metric={'total_b':total_b,'frame_sha256':digest},
                       reason='画面内容が質的に変化したため、退出にBが要る画面へ進んだ可能性を考慮してB予算を小幅に再武装する')
        if not exhausted and _single_pad(actions, 'b'):
            b_count+=1
            total_b+=1
            if b_count>=CONCERT_PICKER_REPEAT_MAX:
                exhausted=True
                decision_log._record(mem,'concert_picker_escape',screen=kind,phase=phase,
                           observed_metric={'concert_b_presses':b_count,'frame_sha256':digest},
                           reason='コンサート中のB入力が上限に達したため、画面の明滅に関わらずAで進める')
        if exhausted:
            actions=[pad('a')]
        if b_count or exhausted or total_b:
            mem['concert_picker_watch']={'b_count':b_count,'exhausted':exhausted,
                    'total_b':total_b,'qualitative_key':list(qualitative_key)}
        else:
            mem.pop('concert_picker_watch',None)
    concert_key = (f'text:{screen.text}' if kind == 'text' and screen.text
                   else digest)
    # A battle's summon/monster dialogue has its own reviewed pacing
    # (battle_menus_flow.summon_dialogue_pace): never shortcut it here, or an
    # A lands on the skill box before the page settles.
    event_guarded = (trade_guard_hold or bijin_guard_hold or duel_guard_hold
                     or mem.get('bijin_gift_hold') is True
                     or (mem.get('trade_guard') or {}).get('held') is True
                     or bool(mem.get('battle'))
                     or bool(mem.get('summon_scene'))   # a summon fight without a record
                     or _boss_window_blind_a_guard(mem)
                     or menu_open_grace_active(mem))
    # A stale battle record must not block a plain narration line: the
    # reviewed battle menus are other kinds (yes_no/card/skill), while a
    # dialogue/text screen can be advanced with A even just after a battle
    # (ch2 3-x balloon-finch line held indefinitely). OCR can also fail on a
    # no-hand message panel; with no cursor there is still nothing to choose.
    named_hold = (trade_guard_hold or bijin_guard_hold or duel_guard_hold
                  or mem.get('bijin_gift_hold') is True
                  or (mem.get('trade_guard') or {}).get('held') is True)
    battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    # A live summon scene keeps its paced A: only a stale battle record is
    # allowed to be ignored for a plain dialogue line.
    summon_scene = bool(battle.get('summon_scene') or mem.get('summon_scene'))
    menu_open_wait = menu_open_grace_active(mem)
    boss_window_guard = _boss_window_blind_a_guard(mem)
    dome_recall = (recall if _dome_camp_menu_text_owned(recall, recall_dialog, kind)
                    else None)
    text_guarded = event_guarded and not (
        kind == 'text' and phase == 'dialogue'
        and (screen.text or screen.hand is None)
        and not named_hold and not summon_scene
        and not menu_open_wait and not boss_window_guard)
    if event_text_advance_step(mem, phase, kind, concert_key, actions, text_guarded,
                               dome_recall=dome_recall):
        decision_log._record(mem,'event_text_advance',screen=kind,phase=phase,
                       observed_metric={'unchanged_observations':EVENT_TEXT_ADVANCE_MAX,
                                        'frame_sha256':digest},
                       reason='イベント会話が同一文面のまま他担当の待機で止まっているため、Aで会話を進める')
        actions=[pad('a')]
    # 保留の廃止: a screen that froze while we planned no input must not stay
    # that way. The streak counts only observations whose frame digest is one of
    # the two most recent distinct images -- the same evidence
    # hanjuku_run.screen_stalled treats as one unchanged screen -- so a fade, an
    # animation or marching units are never cut short, and a real policy input
    # starts the count over. Past NO_INPUT_HOLD_MAX the phase's own default
    # input is sent; the five phases whose reviewed default is deliberately
    # empty get the key a player would reach for instead of another wait.
    # g1067 11:13-11:23: 「かんじゅくプリンスじょうは いっぽ かんせいに ちかづいた!!」
    # sat over the field for ten minutes; the water and the ▼ prompt changed
    # the digest on every observation, the streak never passed 1, and the run
    # ended input_stalled. A message box is the same screen while it reads the
    # same text.
    # 'text' keeps its historical key shape; menu/banner kinds get a semantic
    # key (see MENU_HOLD_KINDS) so background animation cannot restart the
    # count. Cursor position and hand location are part of the key, so moving
    # the selection still counts as a real change and restarts the streak.
    hold_key = _no_input_hold_key(kind, screen, digest)
    frozen=[d for d in (updated.get('no_input_frames') or []) if isinstance(d,str)][:2]
    # A raw digest in the recent list is still evidence of the same screen:
    # it keeps a blinking menu counted and stays compatible with state written
    # before semantic keys existed (the seeded digest key simply ages out).
    if actions:
        streak=0
    elif hold_key in frozen or digest in frozen:
        streak=int(updated.get('no_input_streak') or 0)+1
    else:
        streak=1
    bounded_wait=(any(_flow(mem).get(k) for k in ('recall','sortie_attempt'))
                  or any(owned_value(mem, k) for k in ('house','month_sub','y_jump',
                                           'resume_egg_ritual'))
                  or menu_open_grace_active(mem))
    # docich#4632: a scripted scene an owner holds with no input is nudged
    # after a few unchanged frames, and a hold that outlives the long bound
    # gets a forced answer. Guarded choices stay fail-closed: no blind key.
    scene_blocked = (bounded_wait or bool(mem.get('battle'))
                     or bool(mem.get('_map_registration_hold')))
    advance = scene_hold_advance(mem, phase, kind, digest, actions,
                                 event_guarded, blocked=scene_blocked)
    if advance is not None:
        actions = advance
    forced = scene_hold_forced_step(
        screen, mem, phase, kind, actions, guarded=named_hold,
        blocked=scene_forced_blocked(mem, kind))
    if forced is not None:
        actions = forced
    semantic_stall_observe(mem, phase, kind, screen, guarded=bounded_wait)
    if (not actions and not bounded_wait
            and not mem.get('_map_registration_hold')):
        nudge = map_unsteerable_nudge(screen, mem, kind, phase, streak, digest)
        if nudge is not None:
            actions = nudge
        if not actions:
            idle = field_idle_world_map_nudge(mem, phase, kind, streak)
            if idle is not None:
                actions = idle
    reads = int(mem.get('expect_menu_reads') or 0)
    expect_menu_expired = (bool(mem.get('expect_menu'))
                           and not menu_open_grace_active(mem)
                           and map_flow.MENU_OPEN_GRACE_READS <= reads
                           <= map_flow.MENU_OPEN_GRACE_READS + 20)
    hold_max = _no_input_hold_max(kind, phase, screen, bounded_wait,
                                  expect_menu_expired)
    army_owned = month_flow.army_count_owned(mem)
    recruit_guard = month_flow.recruit_input_guard(screen, mem)
    if (not actions and streak > hold_max and kind == 'month_menu'
            and (army_owned or recruit_guard is not None)):
        # Owner 2026-11-04: the free army/recruit checks must not own the
        # month menu forever. g1107 46-9 stalled 300 s with no input and the
        # run ended screen_stalled. Close the shop with B (never buy here),
        # release the check, and let the next observation re-read the menu.
        _flow(mem).pop('army_count_check', None)
        if isinstance(mem.get('shop'), dict) and not mem['shop'].get('soldier_receipt'):
            mem['shop']['soldiers_done'] = True
        decision_log._record(mem, 'month_menu_stall_release', screen=kind, phase=phase,
                observed_metric={'streak': streak, 'army_owned': army_owned,
                                 'recruit_guard': bool(recruit_guard)},
                reason='月一メニューで兵数・募集の確認が進まず無入力のまま停滞したため、購入せずBで閉じて再観測する')
        army_owned = False
        recruit_guard = None
    unowned_menu = (kind == 'month_menu' and not bounded_wait
            and not army_owned and recruit_guard is None
            and not trade_guard_hold and not bijin_guard_hold and not duel_guard_hold and not event_guarded
            and not mem.get('_map_registration_hold')
            and not isinstance(mem.get('orphan_battle_menu'), dict)
            and not _post_month_menu_owns(mem)
            and not (isinstance(mem.get('shop'), dict)
                     and (mem['shop'].get('soldier_receipt') or {}).get('status') == 'pending'))
    escape = mem.get('month_menu_unowned_escape')
    if isinstance(escape, dict):
        # docich#6163 (g1494): the episode used to require one exact digest,
        # so a screen blinking between two frames (the g1494 menu flipped
        # between two digests every observation) discarded the episode on
        # every flip and presses never reached the B budget. Match the
        # run-level stasis clock and the other unchanged-screen watches: the
        # last two distinct digests of the episode are one screen. A digest
        # outside that pair is admitted only provisionally - it joins the
        # pair once a known member returns (the alternation that proves a
        # blink); a foreign digest that keeps the frame without a return
        # ends the episode as a real screen change.
        recent = [d for d in (escape.get('recent') or [])
                  if isinstance(d, str)][:2]
        if not recent and isinstance(escape.get('digest'), str):
            recent = [escape['digest']]
        driving_exit = int(escape.get('presses') or 0) >= MONTH_MENU_UNOWNED_BUDGET
        if digest in recent:
            foreign = escape.get('foreign')
            escape['recent'] = ([digest] + [d for d in recent if d != digest])[:2]
            escape['digest'] = digest
            if isinstance(foreign, str):
                # A known member returned after the foreign sighting: the two
                # digests alternate, so the foreign frame is the blink's other
                # half and joins the ring.
                escape['recent'] = ([digest, foreign]
                                     + [d for d in escape['recent']
                                        if d not in (digest, foreign)])[:2]
                escape.pop('foreign', None)
                escape.pop('foreign_n', None)
        elif driving_exit and unowned_menu:
            # docich#6126: once the B budget is spent the escape drives the
            # measured exit, which moves the cursor and therefore changes the
            # digest on purpose. Keep the episode while this is still an
            # unowned month menu so the confirmation frame can accept the
            # cursor position; only a different screen (or a real owner) ends
            # it. A flickering screen is still bounded by the hard limit.
            escape['digest'] = digest
            escape['recent'] = [digest]
            escape.pop('foreign', None)
            escape.pop('foreign_n', None)
        else:
            foreign = escape.get('foreign')
            foreign_n = int(escape.get('foreign_n') or 0)
            if foreign == digest:
                foreign_n += 1
                if foreign_n >= MONTH_MENU_UNOWNED_BLINK_LIMIT:
                    mem.pop('month_menu_unowned_escape', None)
                    escape = None
                else:
                    escape['foreign_n'] = foreign_n
                    escape['digest'] = digest
            elif foreign is None and len(recent) < 2:
                escape['foreign'] = digest
                escape['foreign_n'] = 1
                escape['digest'] = digest
            else:
                mem.pop('month_menu_unowned_escape', None)
                escape = None
    if (not actions and unowned_menu and isinstance(escape, dict)):
        # docich#6100: the episode already fired once; while this exact
        # screen persists, keep cancelling every observation instead of
        # waiting another ~40-frame window, then drive the measured exit.
        presses = int(escape.get('presses') or 0)
        if presses < MONTH_MENU_UNOWNED_BUDGET:
            escape['presses'] = presses + 1
            actions = [pad('b')]
            streak = 0
        else:
            exit_actions = month_flow.unowned_exit_step(screen, mem)
            if exit_actions:
                # docich#6126: the exit steps are bounded too. Without this the
                # cursor move / A sequence could return actions forever and the
                # hard limit would never be reached.
                escape['presses'] = presses + 1
                actions = exit_actions
                streak = 0
            elif presses < MONTH_MENU_UNOWNED_HARD_LIMIT:
                escape['presses'] = presses + 1
                actions = [pad('b')]
                streak = 0
            else:
                mem.pop('month_menu_unowned_escape', None)
    elif (not actions and kind == 'month_menu' and streak > MONTH_MENU_UNOWNED_STALL
            and unowned_menu):
        # docich#6053 (g1373): every month_menu owner returned [] while the
        # launch latch deferred the house scan, and the 100-observation
        # backstop's lone B never freed the frame before screen_stalled. An
        # ownerless month menu gets its own exit key at the ~60 s bound,
        # including while a launch latch is held: the latch only suppresses
        # housekeeping, it is no reason to keep an unowned menu frozen.
        mem.pop('month_nav', None)
        mem.pop('house_nav', None)
        mem['month_menu_unowned_escape'] = {'digest': digest, 'presses': 1,
                                            'recent': [digest]}
        decision_log._record(mem, 'month_menu_unowned_escape', screen=kind, phase=phase,
                observed_metric={'streak': streak},
                reason='所有者のいない月一メニューが無入力で停滞したため、購入せずBで閉じて再観測する')
        actions = [pad('b')]
        streak = 0
    if (army_owned and kind == 'discharge_menu'
            and (type((screen.header or {}).get('gold')) is int
                 or streak > hold_max)):
        # Issue #4633 (g1190 ch1fresh 2-8): the forced-discharge scene is not
        # a month submenu the pending count/refill can finish on, and the
        # surviving ownership vetoed the no-input B for the whole stall
        # (removal_held + refill_requested 未receipt). A header gold read
        # means the balance is paid up and B leaves the scene; past the
        # no-input bound release the check either way so the fallback's exit
        # can fire. The game itself refuses B while the balance is negative,
        # so a still-negative release only re-enables the last-resort exit.
        check = _flow(mem).get('army_count_check')
        if isinstance(check, dict):
            check.update(stage=ArmyCheckStage.UNVERIFIED, result='unverified')
        if isinstance(mem.get('shop'), dict) and not mem['shop'].get('soldier_receipt'):
            month_flow.refill_outcome(mem, mem['shop'], 'cancelled', screen=kind,
                    reason='強制解雇画面が兵数確認・補充の完了場所ではないため当月の補充を中止。購入はしていない')
            mem['shop']['soldiers_done'] = True
        decision_log._record(mem, 'discharge_army_count_release', screen=kind, phase=phase,
                observed_metric={'streak': streak,
                                 'gold': (screen.header or {}).get('gold')},
                reason='強制解雇画面に残った兵数確認・補充の所有を、残高非負または停滞超過で開放し退出可能にする')
        army_owned = False
    if not actions:
        hint = shop_exit_unowned_input(
            kind, streak,
            guarded=(trade_guard_hold or bijin_guard_hold or bounded_wait
                     or event_guarded),
            army_owned=army_owned,
            map_registration_hold=bool(mem.get('_map_registration_hold')),
            orphan_battle_menu=isinstance(mem.get('orphan_battle_menu'), dict))
        if hint:
            decision_log._record(mem, 'shop_exit_unowned_confirm', screen=kind,
                phase=phase, observed_metric={'streak': streak},
                reason='商店の退出確認を所有者なしで検出したため、既定のAで閉じて再観測する')
            actions = [pad(hint)]
    if not actions:
        status_close = status_panel_close_step(screen, mem, phase, actions,
                                               bounded_wait=bounded_wait)
        if status_close is not None:
            actions = status_close
    if not actions:
        hint = shop_list_unowned_input(
            kind, streak,
            guarded=(trade_guard_hold or bijin_guard_hold or bounded_wait
                     or event_guarded),
            army_owned=army_owned,
            map_registration_hold=bool(mem.get('_map_registration_hold')),
            orphan_battle_menu=isinstance(mem.get('orphan_battle_menu'), dict),
            shop_plan_pending=_shop_list_plan_pending(mem))
        if hint:
            decision_log._record(mem, 'shop_list_unowned_exit', screen=kind,
                phase=phase, observed_metric={'streak': streak},
                reason='商店の一覧を所有者なしで検出したため、既定のBで退出して再観測する')
            actions = [pad(hint)]
    if not actions:
        hint = gift_request_unowned_input(
            kind, streak,
            guarded=(trade_guard_hold or bijin_guard_hold or bounded_wait
                     or event_guarded),
            bijin_gift_hold=mem.get('bijin_gift_hold') is True,
            army_owned=army_owned,
            map_registration_hold=bool(mem.get('_map_registration_hold')),
            orphan_battle_menu=isinstance(mem.get('orphan_battle_menu'), dict),
            gift_selection_pending=bool(mem.get('gift_selection_pending')))
        if hint:
            decision_log._record(mem, 'gift_request_unowned_accept', screen=kind,
                phase=phase, observed_metric={'streak': streak},
                reason='贈り物要求を所有者なしで検出したため、既定のAで受諾して再観測する')
            actions = [pad(hint)]
    if not actions:
        hint = map_unowned_input(
            kind, streak,
            guarded=(trade_guard_hold or bijin_guard_hold or bounded_wait
                     or event_guarded),
            army_owned=army_owned,
            map_registration_hold=bool(mem.get('_map_registration_hold')),
            orphan_battle_menu=isinstance(mem.get('orphan_battle_menu'), dict))
        if hint:
            _mark_unowned_map_recenter(mem)
            decision_log._record(mem, 'map_unowned_recenter', screen=kind,
                phase=phase, observed_metric={'streak': streak},
                reason='戦闘後の地図を所有者なしで検出したため、SELECTで再フォーカスして再観測する')
            actions = [pad(hint)]
    # The whole map never accumulates the no-input streak: its flags blink and
    # its units march, so the raw frame digest changes every observation even
    # while no owner steers it. Count kind-level no-input episodes instead.
    # Escape alternates B (cancels a left-open destination picker, the key a
    # player uses to abort いどう) with Y (closes the owner survey view);
    # neither key can confirm a destination or open a purchase.
    if kind != 'world_map':
        mem.pop('_world_map_no_input', None)
    elif not actions:
        episode = mem.get('_world_map_no_input')
        episode = episode if isinstance(episode, dict) else {}
        episode['count'] = int(episode.get('count') or 0) + 1
        mem['_world_map_no_input'] = episode
        threshold = (WORLD_MAP_NO_INPUT_RETRY if episode.get('escapes')
                     else WORLD_MAP_NO_INPUT_CLOSE)
        if episode['count'] >= threshold:
            episode['count'] = 0
            episode['escapes'] = int(episode.get('escapes') or 0) + 1
            press = 'b' if episode['escapes'] % 2 == 1 else 'y'
            decision_log._record(mem, 'world_map_no_input_escape', screen=kind,
                phase=phase,
                observed_metric={'escapes': episode['escapes'], 'key': press},
                reason='全体マップが無入力のまま停滞したため、帰還先ピッカーならBで中止し観測ビューならYで閉じて再観測する')
            actions = [pad(press)]
    elif isinstance(mem.get('_world_map_no_input'), dict):
        mem['_world_map_no_input']['count'] = 0
    if not actions:
        _victory = victory_menu_advance(screen, mem, kind, phase, actions)
        if _victory is not None:
            actions = _victory
    if not actions:
        _save = chapter_end_save_accept(screen, mem, kind, phase, actions)
        if _save is not None:
            actions = _save
    if not actions and kind == 'egg_battle_menu':
        escape = battle_menus_flow.egg_menu_escape(screen, mem)
        if escape is not None:
            actions = escape
    if (not actions and streak>hold_max and not trade_guard_hold and not bijin_guard_hold and not duel_guard_hold
            # docich#6394: an uncalibrated card announce/list is already owned
            # by card_list_step and has its own bounded exit. The generic text
            # fallback fires much sooner and presses A through the evidence
            # collection before that owner can finish.
            and not card_list
            and not battle_menus_flow.card_menu_open_transition_owned(screen, mem)
            and not (kind == 'gift_request' and mem.get('bijin_gift_hold') is True)
            and not (kind == 'gift_request' and bool(mem.get('gift_selection_pending')))
            and not (kind == 'shop_list' and _shop_list_plan_pending(mem))
            and not (sortie_cancel_hold or (kind == 'sortie_confirm'
                     and isinstance(mem.get('boss_stock_cancelled'), dict)))
            and not mem.get('_map_registration_hold')
            and not (kind == 'card_select' and isinstance(mem.get('boss_card_hold'), dict)
                     and mem['boss_card_hold'].get(_plan_region(mem).get('active')))
            and not isinstance(mem.get('resume_egg_ritual'), dict)
            and not isinstance(mem.get('orphan_battle_menu'), dict)
            and not (kind in ('egg_battle_menu', 'egg_battle_menu_pending')
                     and (battle_menus_flow._confused_enemy_left_command(screen)
                          or battle_menus_flow._enemy_general_command(screen) is not None
                          or battle_menus_flow._partial_enemy_general_command(screen) is not None
                          or isinstance(mem.get('enemy_general_menu'), dict)
                          or isinstance(mem.get('enemy_general_menu_pending'), dict)
                          or isinstance(mem.get('enemy_status_menu'), dict)))
            and not army_owned
            and recruit_guard is None):
        # Even this last-resort path must not confirm an unread summer option:
        # the cursor may be on the mass-dismissal row. Reobserve after one move.
        # These recognized events must never borrow a scripted scene's blind A.
        # discharge_menu gets B like the month menu: it is the screen's own
        # exit key, while a blind A could confirm the cursor row's dismissal.
        actions=([pad('up')] if kind=='summer_bonus'
                 else [pad('b')] if kind in ('month_menu', 'discharge_menu') or event_confirmation
                 else legacy_actions(frame,phase,updated,mem))
        if kind == 'month_menu':
            # The legacy monthly A repeatedly opened the merchant from a
            # held background row. Cancel and re-read the menu instead; only
            # an observed target selection may confirm or spend money.
            mem.pop('month_nav', None)
            mem.pop('house_nav', None)
        if not actions:
            if phase=='field':
                actions=field_fallback_actions(kind)
                if kind in {'unknown','map'}:
                    # Mirrors the bookkeeping map_step.select_focus does after
                    # the SELECT jump.
                    mem['nav_last']=None
                    mem['uncertain']=True
                    mem['select_focus_tick']=int(mem.get('tick') or 0)
            elif phase=='transition':
                actions=[pad('a')]          # a dark scene that stopped moving, not a fade
            elif phase=='name':
                actions=[pad('b')]          # only the readable name policy may type or confirm
            else:
                actions=[pad('b')]          # field_menu / battle: close, cancel or back out
        # Deliberately outside INPUT_CONTEXT_DECISIONS: the record that already
        # explains the hold (situation_held, chart_adjust_request, ...) stays the
        # input context, so strategy_variant and deviation_reason are not
        # replaced by this mechanical follow-up. And outside SPOKEN, like every
        # other wait: it is logged, not narrated.
        decision_log._record(mem,'no_input_fallback',screen=kind,phase=phase,
                       observed_metric={'frozen_observations':streak,'frame_sha256':digest},
                       reason='同一画面で入力0件の観測が上限を超えたため、フェーズ別の既定入力で保留を解消する')
        streak=0
    _note_input_silence(mem, kind, phase, actions, streak)
    updated['no_input_streak']=streak
    updated['no_input_frames']=[hold_key]+[d for d in frozen if d!=hold_key][:1]
    updated['screen_kind']=kind
    menu_feedback = mem.pop('_menu_navigation_feedback', None)
    if menu_feedback is not None:
        updated['menu_navigation_reading'] = {**menu_feedback, 'step': step}
    map_feedback = mem.pop('_map_cursor_feedback', None)
    if map_feedback is not None:
        updated['map_cursor_feedback'] = {**map_feedback, 'step': step}
    nav_feedback = mem.pop('_nav_hold_feedback', None)
    if nav_feedback is not None:
        updated['nav_hold_feedback'] = {**nav_feedback, 'step': step}
    _tally_observation(mem, kind, screen, actions)
    mem.pop('_adjusted',None)
    mem.pop('_interim',None)
    _journal(mem).pop('_recall_inputs',None)
    mem.pop('_card_scroll_input',None)
    _journal(mem).pop('_departure_input',None)
    actions = battle_menus_flow.summon_turn_hold(screen, mem, kind, actions)
    updated['_records']=mem.pop('_records')
    updated['_experience']=mem.pop('_experience',None)
    updated['policy']=mem
    return actions,updated
