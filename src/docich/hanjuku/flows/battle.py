"""手順層: the live battle loop and its end.

Reads the battle panel into the battle record, asks the judgment layer which
tactic or rescue is due, opens the command menu for it and settles the record
when the battle ends.
"""
from __future__ import annotations
from ..state import egg_memory
from ..state.recall_phases import RecallStage
from ..state.regions import world as _world, flow as _flow, journal as _journal, sorties as _sorties, plan as _plan_region

import re
import time
from collections import Counter
from dataclasses import asdict, replace as _replace

from ..judgment.battle import _general_egg_rescue_recheck, note_general_station, note_station_left
from . import egg_bait
from ..os_layer.screen import Battle, Screen, _card_picker_rows, panel_name_reads_as
from ..os_layer.font import UNKNOWN
from ... import hanjuku_chart as chart, hanjuku_experience as experience
from ... import hanjuku_reference as reference
from ...hanjuku_egg_reference import enemy_egg_triggers, general_max_hp
from ...hanjuku_egg_stock import observed_uses
from ..decision_log import _record, _tally
from ..judgment.battle import (EGG_WALL_DAMAGE, _egg_lethal_flow, DEFENDER_SUMMON_OPEN_LIMIT, CARD_LIST_OPEN_WAITS, COMMAND_OPEN_CONFIRM_SECONDS, COMMAND_OPEN_CRITICAL_MELEE, COMMAND_OPEN_CRITICAL_RETRY_SECONDS, COMMAND_OPEN_RETRY, DEFENDER_EGG_OPEN_LIMIT, DUEL_EVENT_TOKENS, DUEL_EVENT_WINDOW,
                               OPENING_RESOURCE_MENU_LIMIT,
                               CARD_CONTROL_SETUP,
                               _conserved_army_recheck,
                               ENTRY_RETURN_KINDS, GENERAL_CRITICAL_RETREAT_HP, HERO_RECALL_MIN_HP,
                               RETREAT_CARD_GRACE_LIMIT, CARD_OPEN_ATTEMPTS, CARD_SPEND_ATTEMPT_LIMIT,
                               _retreat_cards_to_spend, _retreat_immediate_loss,
                               HERO_RECALL_RATIO_TENTHS, MELEE_HOLD_LIMIT, MELEE_HP_HOLD_DIVISOR,
                               MELEE_HP_HOLD_FLOOR, _battle_context, _battle_labels, _card_actor_labels, _begin_card_flow, _bind_battle_strategy,
                               _bind_event_duel, _bind_substitute_defender, _boss_tactics_allowed,
                               _card_advantage_conservation, _card_chain_attempt_count, _card_damage_context, _card_damage_gate, _card_damage_key, _card_damage_recheck_resources,
                               _card_selection_copy_entries,
                               _card_healing_needed, _card_miss_evidence, _confirm_card_effect,
                               _card_melee_ready, _card_menu_open_retry_counters, _card_menu_open_retry_step,
                               _read_kit_menu_open_retry_step,
                               _card_use_unclassified, _card_usable_here, _charted_melee, _command_open_critical_egg_melee, _command_open_critical_melee, _command_open_dying_egg, _command_open_retry, _command_open_wait,
                               _copycat_egg_hold, _critical_safe_card, _critical_survival_needed, _defender_egg_window, _defender_last_resort,
                               _defender_summon_preempt, _defense_kit_read_unread, _defense_kit_read_window,
                               _egg_attempt_spent, _egg_before_retreat, _egg_rescue_pending, _egg_drop_evidence, _egg_drop_tactics,
                               _egg_drop_trace, _egg_plan, _hero_marching,
                                EGG_CAPTURE_CARDS, EGG_LETHAL_CARDS, _egg_capture_conditions, _egg_capture_tactics,
                                _egg_denial_lethal_tactics,
                               _egg_race_pressure, _score_pressure,
                               _monster_only_eggless_card_allowed,
                               _release_interrupted_card_flow, _remember_egg_preempted_card,
                               _hero_losing_melee, _hero_retreat_needed, _is_hero_general, _hold_general_loss_metric, _hold_melee_egg, _melee_balance,
                               _measured_boss_entry_context, _measured_boss_kit,
                               _boss_late_entry_ticks,
                               _launched_carried_snapshot, _note_card_used,
                               _dying_with_egg, _migrate_card_evidence, _observe_egg_drop_candidate, _one_hit_lethal,
                               _hp1_resource_hold, _opening_resource_menu, _single_digit_eggless_melee_finish,
                               _early_resource_rescue_needed, _own_egg_empty, _own_egg_positive, _strong_card_tactics, _strong_enemy, _survival_needed,
                               _survival_state, _tactic_enemy_ok, _unreadable_power_mash_ready,
                               reset_battle_controls,
                               HERO_SURVIVAL_REOPEN_LIMIT)
from ..judgment.retreat import retreat_allowed_general
from ..os_layer.commands import (BATTLE_TEXT_HOLD_A_FRAMES, _human_menu_open,
                                 hold_a, pad)
from ..os_layer.navigation import forget_target_placement
from ..os_layer.readers import STATUS_NAMES, _duel_named_opponent
from ..identity import run_identity
from ..os_layer.world import NAME, CAPTURE_READ_DELAY, garrison_lost
from ..strategy.campaign import _castle_label, observe_chapter_castle, observe_chapter_general
from ..strategy.kit import _is_boss_order
from ..strategy.bargains import held, note_cards_returned
from ..strategy.execution import bound_fields
from ..strategy.orders import (LONG_MARCH_TICKS, SITE_LATE_ENTRY_TICKS, _bind_sortie,
                                clear_sortie_launch_priority,
                                drop_retired_step_context,
                                _garrison_move, _match_sortie, _match_sortie_record, _order_for_step, _tactics)


def _remember_boss_entry(mem, general, castle, step):
    """Keep a measured boss entry keyed by its actor.

    Chapter boss waves can enter in parallel.  ``plan.attack`` necessarily
    names only the newest message, but each actor's later battle panel still
    needs the castle/step carried by its own measured entry.
    """
    if not isinstance(general, str) or not general or not isinstance(castle, str) or not castle:
        return
    entries = _world(mem).setdefault('boss_entry_last', {})
    entries.pop(general, None)
    entries[general] = {'general': general, 'castle': castle, 'side': 'attack', 'step': step,
                        'entry_evidence': 'measured_boss_entry',
                        'tick': int(mem.get('tick') or 0)}
    while len(entries) > 12:
        entries.pop(next(iter(entries)))


def _forget_boss_entry(mem, general):
    if not isinstance(general, str) or not general:
        return
    store = _world(mem)
    entries = store.get('boss_entry_last') or {}
    entries.pop(general, None)
    if not entries:
        store.pop('boss_entry_last', None)


def observe_entry_return(screen, mem):
    """A measured management menu ends an entry that never reached combat.

    A field/map frame can flash before combat, so it is not a receipt. Keep
    active battles and their pending first panel until battle_end finishes.
    Never manufacture a loss, death, or castle owner from a skipped entry.
    """
    entry = _plan_region(mem).get('attack')
    if not isinstance(entry, dict) or not entry or mem.get('battle'):
        return
    if screen.kind not in ENTRY_RETURN_KINDS:
        return
    _record(mem, 'battle_entry_expired', castle=entry.get('castle'),
            side=entry.get('side'), general=entry.get('general'), screen=screen.kind,
            resulting_event='unclassified_entry_closed',
            reason='戦闘未開始のまま管理画面へ戻ったため古い城情報を解除')
    _forget_boss_entry(mem, entry.get('general'))
    _plan_region(mem)['attack'] = None
    mem.pop('battle_seen', None)
    mem.pop('opening_menu_b_sent', None)


def _compact_screen_text(screen):
    """OCR text with layout whitespace removed for fixed-dialogue matching."""
    return re.sub(r'\s+', '', getattr(screen, 'text', '') or '')


def _compact_general_name(value):
    """General names as the game prints them, ignoring OCR/layout spacing."""
    return re.sub(r'\s+', '', value or '') if isinstance(value, str) else ''


# wiki「卵の変化」: アナウンスがある勝利/退却時の変化先。使用時変化には
# アナウンスがないため、カラフル/ワンダー等へこの行だけで確定しない。
ANNOUNCED_EGG_TRANSFORMATION_USES = {
    # いっぱつエッグ取得には専用の「ひろった!!」行があり、汎用の変化行ではない。
    'スーパーエッグ': 4,
    'エラベルエッグ': 4,
    'ベビーエッグ': 4,
    'おそなえエッグ': 4,
    'カボチャエッグ': 4,
    'かどまつエッグ': 4,
}


def note_ippatsu_egg_pickup(screen, mem):
    """Mark the battle-end one-shot egg pickup without changing battle-time evidence.

    The message 「なんと いっぱつエッグを ひろった!!」 does not name the general;
    while the battle record is live its ``ally`` is the only possible receiver.
    The ledger must not change yet: ``battle_result`` would otherwise read the
    newly picked egg as one that had been available during the fight. The record
    is applied by ``battle_end`` after that battle-time receipt is written.
    """
    cur = mem.get('battle')
    if not isinstance(cur, dict) or cur.get('ippatsu_egg_pickup'):
        return False
    compact = _compact_screen_text(screen)
    if 'なんといっぱつエッグをひろった' not in compact:
        return False
    ally = cur.get('ally')
    if not isinstance(ally, str) or not ally:
        return False
    cur['ippatsu_egg_pickup'] = {'general': ally, 'tick': int(mem.get('tick') or 0)}
    _record(mem, 'egg_pickup_seen', **_battle_labels(cur), general=ally,
            observed_metric={'egg': 'いっぱつエッグ', 'uses': 1,
                             'text': compact[-80:]},
            reason='戦闘終了時の卵拾得文言を確認。戦闘中の卵有無と混ぜないため、戦闘終了処理で台帳へ反映する')
    return True


def note_battle_egg_dialogue(screen, mem):
    """Record fixed egg dialogue from the wiki dialogue collection.

    These lines are event evidence, not guesses from HP movement or menu shape.
    Lines that do not name their general are accepted only while a live battle
    record supplies the sole possible ally. Type/loss changes are still applied
    after ``battle_result`` so the battle-time receipt keeps the pre-event egg.
    """
    cur = mem.get('battle')
    if not isinstance(cur, dict):
        return False
    compact = _compact_screen_text(screen)
    if not compact:
        return False
    found = False

    drop = re.search(r'どうやら(.+?)はタマゴをおとしてしまったようだ', compact)
    enemy = cur.get('enemy')
    if (drop and isinstance(enemy, str)
            and _compact_general_name(drop.group(1)) == _compact_general_name(enemy)):
        if cur.get('enemy_egg_drop_confirmed') is not True:
            cur['enemy_egg_drop_expected'] = True
            cur['enemy_egg_drop_confirmed'] = True
            cur.pop('egg_drop_watch', None)
            _record(mem, 'battle_egg_drop_confirmed', **_battle_labels(cur), enemy=enemy,
                    observed_metric={'confirmation': 'fixed_dialogue',
                                     'text': compact[-80:]},
                    reason='固定台詞で敵が卵を落としたことを確認。HP低下だけの推定とは区別する')
        found = True

    ally = cur.get('ally')
    if isinstance(ally, str) and ally:
        target = next((display for display in ANNOUNCED_EGG_TRANSFORMATION_USES
                       if f'たまごは{display}にへんかした' in compact), None)
        if target and not cur.get('egg_transformation'):
            # Announced transformations are victory/retreat events. The wiki's
            # transformation table gives four uses for every announced ordinary
            # target; the one-shot egg has its own pickup wording and one use.
            uses = ANNOUNCED_EGG_TRANSFORMATION_USES[target]
            cur['egg_transformation'] = {'general': ally, 'egg': target, 'uses': uses,
                                         'tick': int(mem.get('tick') or 0)}
            _record(mem, 'egg_transform_seen', **_battle_labels(cur), general=ally,
                    observed_metric={'egg': target, 'uses': uses,
                                     'text': compact[-80:]},
                    reason='固定台詞で卵変化を確認。戦闘中の卵種別と混ぜないため、戦闘終了処理で台帳へ反映する')
            found = True

        if 'たまごはくさってしまった' in compact and not cur.get('egg_rotten'):
            cur['egg_rotten'] = {'general': ally, 'tick': int(mem.get('tick') or 0)}
            _record(mem, 'egg_rotten_seen', **_battle_labels(cur), general=ally,
                    observed_metric={'text': compact[-80:]},
                    reason='固定台詞で卵が腐ったことを確認。参照表どおり残4回のゾンビ卵として戦闘終了後に反映する')
            found = True

    if 'のたまごはわれてしまった' in compact and not cur.get('egg_broken_dialogue'):
        known = next((name for name in (*reference.GENERAL_STATS.keys(), 'どうし')
                      if f'{_compact_general_name(name)}のたまごはわれてしまった' in compact), None)
        if known is not None:
            cur['egg_broken_dialogue'] = {'general': known, 'tick': int(mem.get('tick') or 0)}
            _record(mem, 'egg_broken_seen', **_battle_labels(cur), general=known,
                    observed_metric={'text': compact[-80:]},
                    reason='固定台詞でカボチャエッグが壊れたことを確認。戦闘終了処理で破損状態へ反映する')
            found = True
    return found


def _single_use_egg_type(mem, general):
    """The observed/static type when it is a use-once egg, else None."""
    canonical = 'しゅじんこう' if general == NAME else general
    egg = None
    names = []
    for name in (general, canonical):
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    measured_absent = False
    for name in names:
        rec = egg_memory.record(mem, name)
        if rec is None:
            continue
        if rec.get('egg') is not None:
            egg = rec.get('egg')
            break
        if rec.get('present') is False or rec.get('broken') is True:
            measured_absent = True
            break
    if measured_absent:
        return None                         # measured なし/こわれている must not fall back to pickup provenance
    if egg is None:
        for name in names:
            egg = (mem.get('egg_types') or {}).get(name)
            if egg is not None:
                break
    owners = mem.get('egg_pickup_owners') or ()
    if egg is None and any(name in owners for name in names):
        egg = 'いっぱつエッグ'
    if egg is None:
        profile = reference.general_profile(canonical)
        egg = (profile or {}).get('egg_type')
    kind = reference.normalize_egg_type(egg)
    return kind if kind in ('いっぱつ', 'キング') else None


def _initially_eggless(general):
    canonical = 'しゅじんこう' if general == NAME else general
    profile = reference.general_profile(canonical)
    return (profile or {}).get('egg_type') == '－'


def _clear_positive_egg_markers(mem, general):
    mem['egg_zero_owners'] = [name for name in (mem.get('egg_zero_owners') or []) if name != general]
    if isinstance(mem.get('egg_recheck'), list):
        mem['egg_recheck'] = [name for name in mem['egg_recheck'] if name != general]


def _apply_ippatsu_egg_use(mem, cur):
    """Settle a use-once egg after its measured summon.

    The egg-transformation reference states that a one-shot or king egg does
    not remain as the same egg with zero uses: after use it becomes
    「こわれている」, or 「なし」 for a general whose initial equipment is no
    egg. A menu selection alone is still not a receipt; the measured summon is.
    """
    if not isinstance(cur, dict) or cur.get('ally_egg_summoned') is not True:
        return False
    ally = cur.get('ally')
    if not isinstance(ally, str) or not ally:
        return False
    used_kind = _single_use_egg_type(mem, ally)
    if used_kind is None or egg_memory.current_uses(mem, ally) == 0:
        return False
    used_egg = reference.EGG_TYPE_RULES[used_kind]['display']
    eggless = _initially_eggless(ally)
    resulting_state = 'なし' if eggless else 'こわれている'
    canonical = 'しゅじんこう' if ally == NAME else ally
    owners = mem.get('egg_pickup_owners') or ()
    unrepairable = ally in owners or canonical in owners
    mem.setdefault('egg_types', {}).pop(ally, None)
    mem.setdefault('egg_uses', {}).pop(ally, None)
    _clear_positive_egg_markers(mem, ally)
    egg_memory.observe(mem, ally, egg=None, uses=None,
                       present=False, broken=not eggless,
                       source=egg_memory.BATTLE_USE,
                       unrepairable=unrepairable)
    _record(mem, 'egg_use_applied', **_battle_labels(cur), general=ally,
            observed_metric={'previous_egg': used_egg,
                             'resulting_state': resulting_state,
                             'unrepairable': unrepairable,
                             'evidence': 'ally_egg_summoned'},
            reason='味方の卵召喚を実測したため、使い切り卵を残0の同種卵ではなく破損またはなしへ更新する')
    return True


def _apply_ippatsu_egg_pickup(mem, cur):
    """Apply a measured one-shot egg pickup after the battle receipt is complete."""
    if not isinstance(cur, dict):
        return False
    pickup = cur.get('ippatsu_egg_pickup')
    if not isinstance(pickup, dict):
        return False
    ally = pickup.get('general')
    if not isinstance(ally, str) or not ally:
        return False
    mem.setdefault('egg_types', {})[ally] = 'いっぱつエッグ'
    mem.setdefault('egg_uses', {})[ally] = 1
    pickup_owners = mem.setdefault('egg_pickup_owners', [])
    if ally not in pickup_owners:
        pickup_owners.append(ally)
    mem['egg_zero_owners'] = [name for name in (mem.get('egg_zero_owners') or []) if name != ally]
    if isinstance(mem.get('egg_recheck'), list):
        mem['egg_recheck'] = [name for name in mem['egg_recheck'] if name != ally]
    egg_memory.observe(mem, ally, egg='いっぱつエッグ', uses=1,
                       present=True, source=egg_memory.BATTLE_PICKUP)
    _record(mem, 'egg_pickup_applied', **_battle_labels(cur), general=ally,
            observed_metric={'egg': 'いっぱつエッグ', 'uses': 1,
                             'source': egg_memory.BATTLE_PICKUP},
            reason='戦闘終了文言で確認した拾得卵を次回戦闘の卵種別・残回数として記録')
    return True


def _drop_pickup_owner(mem, general):
    owners = mem.get('egg_pickup_owners')
    if isinstance(owners, list) and general in owners:
        mem['egg_pickup_owners'] = [name for name in owners if name != general]


def _apply_egg_transformation(mem, cur):
    """Apply an announced victory/retreat egg transformation."""
    if not isinstance(cur, dict):
        return False
    change = cur.get('egg_transformation')
    if not isinstance(change, dict):
        return False
    general, egg, uses = change.get('general'), change.get('egg'), change.get('uses')
    if not isinstance(general, str) or not general or not isinstance(egg, str) or not egg:
        return False
    mem.setdefault('egg_types', {})[general] = egg
    if type(uses) is int:
        mem.setdefault('egg_uses', {})[general] = uses
    else:
        mem.setdefault('egg_uses', {}).pop(general, None)
    _clear_positive_egg_markers(mem, general)
    _drop_pickup_owner(mem, general)
    egg_memory.observe(mem, general, egg=egg, uses=uses if type(uses) is int else None,
                       present=True, broken=False, source=egg_memory.BATTLE_TRANSFORM)
    _record(mem, 'egg_transform_applied', **_battle_labels(cur), general=general,
            observed_metric={'egg': egg, 'uses': uses,
                             'source': egg_memory.BATTLE_TRANSFORM},
            reason='固定台詞で確認した卵変化を次回戦闘の卵種別・残回数として記録')
    return True


def _apply_egg_rotten(mem, cur):
    """Apply the fixed rotten-egg transformation line as the measured usable type."""
    if not isinstance(cur, dict):
        return False
    rotten = cur.get('egg_rotten')
    if not isinstance(rotten, dict):
        return False
    general = rotten.get('general')
    if not isinstance(general, str) or not general:
        return False
    uses = reference.EGG_TYPE_RULES['くさってる']['initial_uses']
    mem.setdefault('egg_types', {})[general] = egg_memory.ROTTEN
    mem.setdefault('egg_uses', {})[general] = uses
    _clear_positive_egg_markers(mem, general)
    _drop_pickup_owner(mem, general)
    egg_memory.observe(mem, general, egg=egg_memory.ROTTEN, uses=uses,
                       present=True, broken=False, source=egg_memory.BATTLE_TRANSFORM)
    _record(mem, 'egg_rotten_applied', **_battle_labels(cur), general=general,
            observed_metric={'egg': egg_memory.ROTTEN, 'uses': uses,
                             'usable': True, 'source': egg_memory.BATTLE_TRANSFORM},
            reason='固定台詞で腐敗変化を確認したため、参照表どおり残4回のゾンビ卵として記録する')
    return True


def _apply_egg_broken_dialogue(mem, cur):
    """Apply the named pumpkin-egg breakage line as a broken egg."""
    if not isinstance(cur, dict):
        return False
    broken = cur.get('egg_broken_dialogue')
    if not isinstance(broken, dict):
        return False
    general = broken.get('general')
    if not isinstance(general, str) or not general:
        return False
    mem.setdefault('egg_types', {}).pop(general, None)
    mem.setdefault('egg_uses', {}).pop(general, None)
    _clear_positive_egg_markers(mem, general)
    _drop_pickup_owner(mem, general)
    eggless = _initially_eggless(general)
    resulting_state = 'なし' if eggless else 'こわれている'
    egg_memory.observe(mem, general, egg=None, uses=None,
                       present=False, broken=not eggless, source=egg_memory.BATTLE_BROKEN)
    _record(mem, 'egg_broken_applied', **_battle_labels(cur), general=general,
            observed_metric={'resulting_state': resulting_state,
                             'source': egg_memory.BATTLE_BROKEN},
            reason='固定台詞で確認した卵破損を次回戦闘の卵状態として記録')
    return True


# The fight's own dialogue (the king's lines, the end message) is the only
# measured trace between the last stacked panel and the map; keep a few pages.
SEASON_KING_TEXT_LIMIT = 12


def _season_king_rows(screen):
    """The general's and the 四季王's rows of one stacked summon panel."""
    from ...hanjuku_map_sources import SEASON_KINGS
    kings = [r for r in screen.egg_rows if r.side == 'enemy' and r.name in SEASON_KINGS]
    allies = [r for r in screen.egg_rows if r.side == 'ally']
    if len(kings) != 1 or len(allies) != 1 or len(screen.egg_rows) != 2:
        return None
    return allies[0], kings[0]


def observe_season_king_panel(screen, mem):
    """#3063: a 四季王 fight never shows the two-general panel battle_step reads.

    g1075 2026-10-30 08:27:56 opened straight on the stacked summon panel
    (アルテミス 49 / サマカンテ 614) and 08:44-08:45 went ヴィーナス 82→26 /
    スプリミョーネ 425→382 on it; neither fight left battle_start or
    battle_result, so no 四季王 win could ever reach boss_victories. Only a
    measured boss entry of the same general opens the record, after two equal
    readings. The general's and the king's rows then keep its HP for
    battle_end's rule; an end that never draws a 0 stays unclassified. The
    fight's dialogue pages are recorded so its end message can be measured.
    """
    cur = mem.get('battle')
    seed = cur if _is_boss_entry_seed(cur) else None
    if cur and not seed and cur.get('panel') == 'season_king_stack':
        if screen.kind == 'text' and screen.text:
            texts = cur.setdefault('texts', [])
            if screen.text not in texts and len(texts) < SEASON_KING_TEXT_LIMIT:
                texts.append(screen.text)
                _record(mem, 'season_king_battle_text', **_battle_labels(cur), enemy=cur['enemy'],
                        ally=cur['ally'], castle=cur.get('castle'),
                        observed_metric={'text': screen.text, 'ally_hp': cur.get('ally_hp'),
                                         'enemy_hp': cur.get('enemy_hp')},
                        reason='四季王戦の台詞を勝敗の実測証拠として記録')
        rows = _season_king_rows(screen)
        if rows:
            ally, king = rows
            if king.name == cur['enemy']:
                cur['enemy_hp'] = king.hp
                cur['away'] = 0
                if ally.name == cur['ally']:
                    cur['ally_hp'] = ally.hp
        return
    attack = _plan_region(mem).get('attack') or {}
    rows = _season_king_rows(screen) if (not cur or seed) and mem.get('chapter') == 4 else None
    entry = _measured_boss_entry_context(mem, rows[0].name) if rows else None
    if entry is None and rows and rows[0].name == attack.get('general'):
        entry = attack
    if (not rows or not isinstance(entry, dict) or entry.get('side') != 'attack'
            or entry.get('entry_evidence') != 'measured_boss_entry'
            or rows[0].name != entry.get('general')):
        mem.pop('season_king_seen', None)
        return
    ally, king = rows
    reading = [king.name, ally.name]
    if mem.get('season_king_seen') != reading:
        mem['season_king_seen'] = reading
        return
    mem.pop('season_king_seen', None)
    cur = mem['battle'] = {'enemy': king.name, 'ally': ally.name, 'start_enemy_hp': king.hp,
                           'start_ally_hp': ally.hp, 'enemy_hp': king.hp, 'ally_hp': ally.hp,
                           'cards_used': [], 'plan': None, 'cards_selected': [], 'cards_missing': [],
                           'cards_unclassified': [], 'card_consumption_complete': True,
                           'card_evidence_version': 1, 'panel': 'season_king_stack', 'away': 0,
                           'precombat': False,
                           **_battle_context(mem, ally.name)}
    _bind_battle_strategy(mem, cur)
    if seed:
        cur['summon_scene'] = True
        cur['enemy_expected'] = seed.get('enemy_expected')
        cur['seed_panel'] = seed.get('panel')
        cur['planned_cards'] = list(seed.get('planned_cards') or [])
    else:
        cur['planned_cards'] = list(_planned_battle_cards(mem, cur, king.name))
    _record(mem, 'battle_start', **_battle_labels(cur), enemy=king.name, ally=ally.name,
            expected_metric=cur.get('strategy_expected'),
            observed_metric={'enemy_hp': king.hp, 'ally_hp': ally.hp, 'panel': 'season_king_stack'},
            context=cur.get('context', 'message'), enemy_hp=king.hp, ally_hp=ally.hp,
            castle=cur.get('castle'), reason='四季王戦の召喚獣戦パネルで将軍名と四季王のHPを確認')
    _tally(mem, 'battles_started')


def _opening_b_preempt_wanted(mem, b) -> bool:
    """Whether the first complete battle panel should pre-open the B menu.

    Opening battle records still wait for two identical name reads, so fades
    cannot fix a garbled general name.  Sending B on the first frame only opens
    the command menu (never selects a card/egg/retreat); frame 2 reuses its
    issued_at timestamp instead of sending a second toggling B.
    """
    if mem.get('egg_battle'):
        return False
    # A battle always opens above zero HP, so a 0 is a failed read and the
    # last measured HP stands in for it the same way as battle_start
    # (#5983).  Without the correction the guard below rejects exactly the
    # openings the preempt exists for: a successor chain's first frame can
    # read the carry-over ally as 0 while her real HP is critical, the raw
    # zero fails `ally_hp > 0`, and no menu ever opens (docich#7522:
    # ヘスティア entered the エッジ successor fight at HP 5 after the
    # マフィン fight, the opening frame read 0, and she died in 22 seconds
    # with every card held).
    ally_hp, _ally_hp_unread = _battle_start_ally_hp(mem, b.ally, b.ally_hp)
    if not (type(ally_hp) is int and ally_hp > 0
            and type(b.enemy_hp) is int and b.enemy_hp > 0):
        return False
    event = mem.get('duel_event')
    if isinstance(event, dict):
        now = mem.get('tick')
        tick = event.get('tick')
        if (type(now) is not int or type(tick) is not int
                or 0 <= now - tick <= DUEL_EVENT_WINDOW):
            return False
    if ally_hp <= GENERAL_CRITICAL_RETREAT_HP:
        return True
    if ally_hp * 10 <= b.enemy_hp * 7:
        return True
    return False


def _battle_start_ally_hp(mem, ally, ally_hp):
    """(hp, unread) for the battle panel's ally reading.

    A battle always opens above zero HP, so a panel reading of 0 is a failed
    read, not a wounded general (docich#5983: カシュー read ally_hp=0 at
    battle_start against the chapter-8 boss; every survival path needs
    hp > 0, so none of them ran and the general died with an unused egg).
    Keep the last measured HP for that general and mark the reading unread
    instead of trusting the zero.
    """
    if type(ally_hp) is not int or ally_hp > 0:
        return ally_hp, False
    known = ((_world(mem).get('general_hp') or {}).get(ally) or {})
    fallback = known.get('hp') if isinstance(known, dict) else None
    return (fallback if type(fallback) is int and fallback > 0 else None), True


def _ally_zero_unverified(cur):
    """A battle-panel ally HP of 0 is a failed read while this fight has
    never measured a positive ally HP (docich#6220).

    ``battle_start`` already refuses a zero opening reading
    (``_battle_start_ally_hp``, #5983), but the continued panel reading had
    no matching guard: the same misread 0 was written as a measurement and
    ``battle_step`` ended the fight's input every frame. A fight always
    opens above zero HP, so a 0 is only a real measurement once a positive
    HP was seen in this battle; until then it stays unread.
    """
    return (isinstance(cur, dict) and cur.get('ally_hp_unread') is True
            and cur.get('ally_hp_positive_seen') is not True)


def _defender_successor(mem, cur, b):
    """Two stable living-general panels can continue a known castle defense.

    The successor may finish the attacker at once, so the confirming panels can
    show the enemy at 0 (g1075 14:20: クランベリー 51 vs カシュー 1, then 0;
    requiring HP left recorded the won defense as a lost home castle).
    """
    maximum = general_max_hp('しゅじんこう' if b.ally == NAME else b.ally)
    eligible = (cur.get('side') == 'defense' and bool(cur.get('castle'))
                and (cur.get('ally_hp') == 0 or _ally_zero_unverified(cur))
                and (cur.get('enemy_hp') or 0) > 0
                and b.enemy == cur.get('enemy') and b.ally != cur.get('ally')
                and maximum is not None and 0 < b.ally_hp <= maximum)
    reading = [b.enemy, b.ally]
    if not eligible:
        cur.pop('successor_seen', None)
        return False
    if cur.get('successor_seen') != reading:
        cur['successor_seen'] = reading
        return False
    context = {'castle': cur['castle'], 'side': 'defense', 'step': None,
               'entry_evidence': cur.get('entry_evidence')}
    predecessor = cur['ally']
    battle_end(mem, 'defender_successor', defense_continues=True)
    reset_battle_controls(mem)
    _plan_region(mem)['attack'] = context
    mem['battle_seen'] = reading
    _record(mem, 'defender_successor', ally=b.ally, enemy=b.enemy,
            castle=context['castle'], previous_ally=predecessor,
            observed_metric={'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp},
            reason='同じ敵と戦う次の守備将軍を連続した完全パネルで確認')
    return True


def _clear_attack_successor_capture_watch(mem, cur, castle):
    watch = mem.get('attack_successor_capture_watch')
    if (isinstance(watch, dict) and watch.get('castle') == castle
            and watch.get('ally') == cur.get('ally') and watch.get('enemy') == cur.get('enemy')
            and watch.get('chapter') == (mem.get('chapter') or 0)):
        mem.pop('attack_successor_capture_watch', None)


def _attack_defender_successor(mem, cur, b):
    """The castle's next defender meets the same attacker after a won fight.

    g1075 18:12:58 (#3028): ココット beat フヌイヌム's リースリング (37) and
    バーミセリ (89) came out next. No new battle was opened, so the loss to
    バーミセリ was judged from the old panel (24 vs 0) and recorded as
    captured:フヌイヌム. The new defender stands at HP above 0 where the
    beaten one read 0, so a misread of the old name cannot qualify.

    An unresolved new name still continues the attack (g1639 2026-12-15
    11:40: the panel read ラ ターシュ as 'ラ'). The old fight's 0 and the new
    HP above it already separate the two defenders; requiring a roster name
    only handed the panel to ``_finished_record_replaced``, which booked
    captured:ファンゴル and opened the new fight after キッシュ was at HP 0.
    A known name must still fit that general's max HP.
    """
    maximum = general_max_hp(b.enemy)
    eligible = (cur.get('side') == 'attack' and bool(cur.get('castle'))
                and type(cur.get('enemy_hp')) is int and cur['enemy_hp'] == 0
                and type(cur.get('ally_hp')) is int and cur['ally_hp'] > 0
                and b.ally == cur.get('ally') and b.enemy != cur.get('enemy')
                and 0 < b.enemy_hp and (maximum is None or b.enemy_hp <= maximum)
                and b.ally_hp <= cur['ally_hp'])
    reading = [b.enemy, b.ally]
    if not eligible:
        cur.pop('attack_successor_seen', None)
        return False
    if cur.get('attack_successor_seen') != reading:
        cur['attack_successor_seen'] = reading
        return False
    context = {'castle': cur['castle'], 'side': 'attack', 'general': cur['ally'],
               'step': cur.get('step'), 'entry_evidence': cur.get('entry_evidence'),
               'continuous_attack': True}
    beaten = cur['enemy']
    previous_egg = cur.get('predecessor_egg_evidence')
    egg_evidence = dict(previous_egg) if isinstance(previous_egg, dict) else {}
    if type(cur.get('egg_selected')) is int and cur['egg_selected'] > 0:
        egg_evidence['egg_selected'] = max(int(egg_evidence.get('egg_selected') or 0),
                                           cur['egg_selected'])
    for key in ('egg_summon_seen', 'egg_battle', 'egg_menu_unavailable_seen'):
        if cur.get(key) is True:
            egg_evidence[key] = True
    if egg_evidence:
        mem['attack_successor_egg_evidence'] = {
            'ally': cur.get('ally'), 'enemy': b.enemy, 'castle': cur.get('castle'),
            'evidence': egg_evidence}
    else:
        mem.pop('attack_successor_egg_evidence', None)
    if cur.get('cards_empty_observed') is True:
        mem['attack_successor_cards_empty'] = {
            'ally': cur.get('ally'), 'enemy': b.enemy, 'castle': cur.get('castle')}
    else:
        mem.pop('attack_successor_cards_empty', None)
    battle_end(mem, 'attack_defender_successor', attack_continues=True)
    reset_battle_controls(mem)
    _plan_region(mem)['attack'] = context
    mem['battle_seen'] = reading
    # docich#6220: the same ally continues and the just-ended record measured
    # ally_hp > 0, so the new record's opening panel may legitimately read 0
    # (the fight's death frame). Carry that verification into the next
    # battle record so the unread-zero guard does not mask a real loss.
    mem['battle_ally_hp_verified'] = b.ally
    if type(mem.get('tick')) is int:
        mem['attack_successor_capture_watch'] = {
            'castle': context['castle'], 'chapter': mem.get('chapter') or 0,
            'tick': mem['tick'], 'ally': b.ally, 'enemy': b.enemy,
            'previous_enemy': beaten}
    else:
        mem.pop('attack_successor_capture_watch', None)
    _record(mem, 'attack_defender_successor', ally=b.ally, enemy=b.enemy,
            castle=context['castle'], previous_enemy=beaten,
            observed_metric={'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp},
            reason='守備将軍を倒した直後に同じ城の次の守備将軍が出たため、城は奪っていないとして次の戦闘へ移行')
    return True


def _unlocated_scope(mem, cur):
    """Only this run's measured ordinary opening can bind a neutral handoff."""
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    if not all(isinstance(cur.get(k), str) for k in ('ally', 'enemy')):
        return None
    start, enemy_start = cur.get('start_ally_hp'), cur.get('start_enemy_hp')
    maximum, enemy_maximum = general_max_hp(cur.get('ally')), general_max_hp(cur.get('enemy'))
    if (identity is None or type(mem.get('tick')) is not int
            or type(mem.get('chapter')) is not int or mem['chapter'] <= 0
            or cur.get('side') is not None or cur.get('castle') is not None
            or cur.get('ally') in (NAME, 'しゅじんこう') or cur.get('event_duel')
            or any(type(n) is not int or n <= 0 for n in
                   (start, enemy_start, maximum, enemy_maximum))
            or start > maximum or enemy_start > enemy_maximum
            or cur.get('melee_opening_scope') != [identity, cur.get('ally'), cur.get('enemy'), start, enemy_start]):
        return None
    return [identity, mem['chapter'], cur['ally'], cur['enemy'], start, enemy_start]


def _observe_unlocated_zero(mem, cur, b):
    scope = _unlocated_scope(mem, cur)
    previous = cur.pop('unlocated_zero_candidate', None)
    if (scope is None or b.ally_hp != 0 or b.enemy_hp <= 0
            or b.enemy_hp > cur['start_enemy_hp']
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed')):
        cur.pop('unlocated_zero', None)
        return
    now = mem['tick']
    cur['unlocated_zero_candidate'] = [scope, now]
    if previous == [scope, now - 1]:
        cur['unlocated_zero'] = {'scope': scope, 'tick': now, 'enemy_hp': b.enemy_hp}


def _unlocated_successor(mem, cur, b):
    """Accept an observed replacement without manufacturing a castle defense.

    Two current HP0 panels, then two living known-general panels against the
    same enemy, bound to this run and opening. Old hotloaded/unbound records
    cannot acquire this receipt from their saved HP alone.
    """
    scope = _unlocated_scope(mem, cur)
    proof = cur.get('unlocated_zero')
    maximum = general_max_hp('しゅじんこう' if b.ally == NAME else b.ally)
    now = mem.get('tick')
    eligible = (scope is not None and isinstance(proof, dict) and proof.get('scope') == scope
                and type(proof.get('tick')) is int and 0 < now - proof['tick'] <= 32
                and type(proof.get('enemy_hp')) is int
                and (cur.get('ally_hp') == 0 or _ally_zero_unverified(cur))
                and type(cur.get('enemy_hp')) is int and cur['enemy_hp'] > 0
                and b.enemy == cur['enemy'] and b.ally != cur['ally']
                and type(maximum) is int and 0 < b.ally_hp <= maximum
                and 0 < b.enemy_hp <= proof['enemy_hp'] <= cur['start_enemy_hp']
                and not (cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed')))
    previous = cur.pop('unlocated_successor_seen', None)
    if not eligible:
        return False
    reading = [scope, b.ally, b.enemy, now]
    cur['unlocated_successor_seen'] = reading
    if previous != [scope, b.ally, b.enemy, now - 1]:
        return False
    predecessor = cur['ally']
    battle_end(mem, 'unlocated_successor', actor_continues=True)
    reset_battle_controls(mem)
    # Match only the new actor and deliberately carry no location or route.
    _plan_region(mem)['attack'] = {'general': b.ally, 'side': None, 'castle': None, 'step': None}
    mem['battle_seen'] = [b.enemy, b.ally]
    mem['melee_opening_candidate'] = [scope[0], b.ally, b.enemy]
    _record(mem, 'unlocated_successor', ally=b.ally, enemy=b.enemy,
            previous_ally=predecessor, castle=None, side=None,
            observed_metric={'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp},
            reason='同じランの実HP0と連続した新将軍パネルから操作対象を交代。城と攻守は未分類')
    return True


def _entered_battle_successor(mem, cur, b):
    """A measured new entry and two complete panels release a finished win.

    g510: only one attack-entry frame separated Gasupacho/Cinnamon from
    the hero/Venus. The old zero-enemy-HP record then blocked every input.
    Never infer a transition from changed names alone or from a living enemy.
    """
    entry = _plan_region(mem).get('attack')
    maximum = general_max_hp('しゅじんこう' if b.ally == NAME else b.ally)
    eligible = (isinstance(entry, dict) and entry.get('side') == 'attack'
                and entry.get('general') == b.ally and b.ally != cur.get('ally')
                and entry.get('castle') in chart.castles(mem.get('chapter') or 0)
                and type(cur.get('enemy_hp')) is int and cur['enemy_hp'] == 0
                and type(cur.get('ally_hp')) is int and cur['ally_hp'] > 0
                and type(cur.get('away')) is int and cur['away'] >= 1
                and maximum is not None and 0 < b.ally_hp <= maximum and b.enemy_hp > 0)
    reading = [b.enemy, b.ally]
    if not eligible:
        cur.pop('entry_successor_seen', None)
        return False
    if cur.get('entry_successor_seen') != reading:
        cur['entry_successor_seen'] = reading
        return False
    context = dict(entry)
    previous_ally, previous_enemy = cur['ally'], cur['enemy']
    battle_end(mem, 'confirmed_new_entry', panel_changed=True)
    reset_battle_controls(mem)
    _plan_region(mem)['attack'] = context
    mem['battle_seen'] = reading
    _record(mem, 'battle_entry_successor', ally=b.ally, enemy=b.enemy,
            castle=context['castle'], previous_ally=previous_ally, previous_enemy=previous_enemy,
            observed_metric={'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp},
            reason='前戦の敵HP0・新しい突入記録・連続した完全パネルから次の戦闘へ移行')
    return True


def _remember_general_for_summon(mem, cur, name, hp):
    """Bind a real general panel before a monster can hide its HP."""
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    full = mem.get('hero_max_hp') if name == NAME else general_max_hp(name)
    if (identity is None or name != cur.get('ally') or not cur.get('enemy')
            or type(hp) is not int or type(full) is not int or not 0 < hp <= full):
        cur.pop('summon_general_reading', None)
        return
    from ..os_layer.roster import observed_member
    observed_member(mem, [name])
    cur['summon_general_reading'] = {
        'identity': dict(identity), 'ally': name, 'enemy': cur['enemy'],
        'hp': hp, 'max_hp': full}


def _card_battle_reading(screen, cur, mem=None):
    """Refresh the inputs used by damage prediction, never soldier HP guesses.

    A menu may still expose the ordinary battle panel.  Use that panel when
    present; an unread ordinary frame invalidates previous counts.  A menu
    without a panel retains the last battle HP, not a general's maximum HP.
    Old hotloaded counts lack the current-reading marker and remain unknown.
    """
    b = screen.battle
    if b is None and screen.kind != 'battle':
        # 通常戦闘メニューでは HP パネルが隠れるが兵士はフィールドに残る。
        # パネル保持契約 (HP・文脈は直近の読みを保持) と同じく、実測できた
        # 側の兵士数だけを更新し、未読の側は前回の読みを保持する
        # (docich#4048)。部分読みで既存の計測を消すと、g745-1436 のように
        # (6,None) が直前の (4,1) を上書きして卵温存を壊す。誤読は採らない。
        counts = getattr(screen, 'field_soldiers', None)
        if (screen.kind == 'battle_menu'
                and isinstance(counts, (tuple, list)) and len(counts) == 2):
            measured = False
            for key, value in zip(('ally_soldiers', 'enemy_soldiers'), counts):
                if type(value) is int and 0 <= value <= 6:
                    cur[key] = value
                    measured = True
            # 「現在値として証明済み」の印は、実際にどちらかの側を計測
            # できたときだけ立てる。両側とも未読 (None, None) のフレームで
            # 立てると、未読前提の保護 (奥の手の温存など、#3358) が実測
            # ありと誤認して崩れる (g482 の回帰で検出)。
            if measured:
                cur['card_soldiers_current'] = True
        return
    if (b is None or b.enemy != cur.get('enemy') or b.ally != cur.get('ally')
            or any(type(hp) is not int or hp < 0 for hp in (b.enemy_hp, b.ally_hp))):
        cur['card_hp_unread'] = True
        cur['card_context_unclassified'] = True
        cur['card_combatants_changed'] = (b is not None and (b.enemy != cur.get('enemy')
                                                             or b.ally != cur.get('ally')))
        cur['card_soldiers_current'] = False
        if mem is not None:
            egg_bait.cancel(mem, cur, '本人HPまたは戦闘パネルが未確認になったため召喚待ちを終了')
        return
    # docich#6220: a battle that opened on an unread ally HP keeps treating a
    # continued 0 as unread — never as a measurement — until a positive HP
    # proves the panel trustworthy. enemy_hp stays live so card timings and
    # the enemy-0 finish still work while the ally side is unverified.
    ally_zero_unread = b.ally_hp == 0 and _ally_zero_unverified(cur)
    if ally_zero_unread and mem is not None and not cur.get('ally_hp_zero_unread_noted'):
        cur['ally_hp_zero_unread_noted'] = True
        _record(mem, 'battle_ally_hp_zero_unread', **_battle_labels(cur),
                enemy=cur.get('enemy'), ally=cur.get('ally'),
                observed_metric={'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp,
                                 'start_ally_hp': cur.get('start_ally_hp')},
                reason='開戦の味方HP未読が続く戦闘で味方HP=0を実測とせず、未読のまま戦闘判断を継続')
    previous = cur.get('enemy_hp')
    maximum = general_max_hp(cur.get('enemy'))
    if (cur.get('side') == 'defense' and type(previous) is int
            and type(maximum) is int and 0 < b.enemy_hp < previous <= maximum):
        # Preserve the v131 observation-delay margin even when the first
        # lower HP panel is already behind an open card/command menu.
        cur['defender_enemy_hp_drop'] = max(int(cur.get('defender_enemy_hp_drop') or 0),
                                            previous - b.enemy_hp)
    cur['card_hp_unread'] = ally_zero_unread
    cur['card_context_unclassified'] = False
    cur['card_combatants_changed'] = False
    cur['card_summon_observed'] = False
    cur['menu_shows_summon'] = False
    cur['egg_battle'] = False
    if mem is not None:
        mem['egg_battle'] = False
    prev_ally = cur.get('ally_hp')
    if not ally_zero_unread and type(prev_ally) is int and prev_ally > b.ally_hp:
        drop = prev_ally - b.ally_hp
        cur['last_ally_hp_drop'] = drop
        cur['max_ally_hp_drop'] = max(int(cur.get('max_ally_hp_drop') or 0), drop)
    else:
        cur['last_ally_hp_drop'] = 0
    cur['enemy_hp'] = b.enemy_hp
    if ally_zero_unread:
        if cur.get('ally_hp') == 0:
            # A stored 0 is the same unverified read (a pre-#6220 hotload).
            cur.pop('ally_hp', None)
    else:
        cur['ally_hp'] = b.ally_hp
        if b.ally_hp > 0:
            cur['ally_hp_positive_seen'] = True
    cur['enemy_panel_egg_seen'] = bool(getattr(b, 'enemy_egg', False))
    cur['ally_panel_egg_seen'] = bool(getattr(b, 'ally_egg', False))
    if mem is not None:
        _remember_general_for_summon(mem, cur, b.ally, b.ally_hp)
    # Trigger B: HP re-observation invalidates a stale conserve latch.
    rescue = cur.get('survival') if isinstance(cur, dict) else None
    if isinstance(rescue, dict) and rescue.get('conserving_melee'):
        try:
            from ..judgment.battle import _enemy_transformed as _et
            _enemy_transformed = _et
            finish_cur = cur
            counts = getattr(screen, 'field_soldiers', None)
            if isinstance(counts, (tuple, list)) and len(counts) == 2:
                finish_cur = dict(cur)
                measured = False
                for key, value in zip(('ally_soldiers', 'enemy_soldiers'), counts):
                    if type(value) is int and 0 <= value <= 6:
                        finish_cur[key] = value
                        measured = True
                finish_cur['card_soldiers_current'] = measured
            finish = _single_digit_eggless_melee_finish(mem, finish_cur) is not None
            broken = False
            if _enemy_transformed(mem, cur):
                broken = True
            elif _critical_survival_needed(cur):
                broken = True
            elif _own_egg_empty(mem, cur):
                broken = True
            elif cur.get('card_hp_unread') or cur.get('card_context_unclassified'):
                broken = True
            elif cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed'):
                broken = True
            else:
                enemy_name = cur.get('enemy')
                if enemy_name in chart.BOSSES.values() or enemy_name in reference.BOSS_GENERALS:
                    broken = True
                elif not finish:
                    if cur.get('card_soldiers_current') is not True:
                        broken = True
                    else:
                        hp = cur.get('ally_hp')
                        start = cur.get('start_ally_hp')
                        enemy_hp = cur.get('enemy_hp')
                        enemy_start = cur.get('start_enemy_hp')
                        if (type(hp) is int and type(start) is int and hp < start
                              and type(enemy_hp) is int and type(enemy_start) is int
                              and (enemy_hp >= enemy_start
                                   or (start - hp) * enemy_start > (enemy_start - enemy_hp) * start)):
                            broken = True
            if broken:
                rescue.pop('conserving_melee', None)
                rescue.pop('conserved_labels', None)
                rescue.pop('conserved_army_recheck', None)
        except Exception:
            pass
    cur['hp_observed_at'] = time.time()
    counts = getattr(screen, 'field_soldiers', None)
    if not isinstance(counts, (tuple, list)) or len(counts) != 2:
        counts = (None, None)
    ally_count, enemy_count = counts
    # Soldiers never join mid-battle.  An earlier measured zero therefore
    # remains a current zero even when overlap/clipping makes this frame's
    # sprite scan unread; positive stale counts stay unread instead.
    if ally_count is None and cur.get('ally_soldiers') == 0:
        ally_count = 0
    if enemy_count is None and cur.get('enemy_soldiers') == 0:
        enemy_count = 0
    cur['ally_soldiers'], cur['enemy_soldiers'] = ally_count, enemy_count
    cur['card_soldiers_current'] = True


def _card_gate_close(mem, cur, names):
    _release_interrupted_card_flow(
        mem, cur, '選択済み・消費未確認のまま切り札ゲートが閉じたため中断')
    cur['card_damage_list_blocked'] = {'key': _card_damage_key(mem, cur), 'cards': list(names)}
    rescue = _survival_state(mem, cur)
    # These cards still exist; they are unsafe for this observation.  This
    # flag only advances to a real egg/retreat.  It never proves おくのて exists.
    rescue['cards_exhausted'] = True
    rescue['cards_uncertain'] = False
    return [pad('b')]


def _observe_clash_gauge(mem, cur, screen):
    """Keep the measured 連打ゲージ beside the battle, and contrast its first
    visible timing cue with the predicted egg state.

    対比は記録だけ (docich#1553): 青窓と卵落予測の一致・矛盾の判定は、青の
    実機校正が済むまで 'unclassified' に留める。測定が予測を書き換えることは
    なく、power_mash / egg_safe_hold の切替も ASSIST_PULSE も追加しない
    (#1180 Phase 1 の契約)。confidence 基準: state 'blue' は校正済み
    CLASH_GAUGE_BLUE のパレットが枠内の最頻色であることだけを根拠にする。
    未校正 (表が空) の間は blue は一度も立たない。2章以降の実窓である dim
    も同じ記録に残し、連打タイミングを後から実画面と照合できるようにする。
    """
    gauges = getattr(screen, 'clash_gauges', None) or []
    cur['clash_gauge'] = ({g.side: {'state': g.state, 'filled': g.filled,
                                    'box': list(g.box), 'tones': [list(t) for t in g.tones]}
                           for g in gauges} or None)
    cue = next((g for g in gauges if g.state == 'blue'), None)
    cue_state = 'blue'
    if cue is None:
        cue = next((g for g in gauges if g.state == 'dim'), None)
        cue_state = 'dim'
    if cue is None or cur.get('clash_gauge_cue_seen'):
        return
    cur['clash_gauge_cue_seen'] = True
    _record(mem, 'battle_clash_gauge_cross_check', **_battle_labels(cur),
            enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'), ally_hp=cur.get('ally_hp'),
            observed_metric={'clash_gauge': cur['clash_gauge'],
                             'cue_state': cue_state, f'{cue_state}_side': cue.side},
            expected_metric={'enemy_egg_drop_expected': cur.get('enemy_egg_drop_expected') is True,
                             'egg_drop_watch': cur.get('egg_drop_watch'),
                             'dropper_plan': (cur.get('plan') or {}).get('egg_drop')},
            verdict='unclassified',
            reason='接触ゲージの実測タイミング窓を記録した。卵落予測との一致・矛盾は校正後に判定し、制御は変更しない')


def _observe_defender(mem, cur):
    """Remember who a castle's battle panel showed defending it (#1553).

    The sortie menus never display the opponent, so the only measured way a
    sortie can know its defender is a previous battle's panel at the same
    castle — typically the retry after a failed attack. Recording is
    display-only evidence for the deploy layer; the battle layer still
    decides from the enemy it observes (a mismatch just leaves the sortie
    plan unused and the record refreshed by this battle).
    """
    if (cur.get('side') != 'attack' or not cur.get('castle')
            or not isinstance(cur.get('enemy'), str)
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('enemy') in chart.BOSSES.values()
            or general_max_hp(cur.get('enemy')) is None
            or cur.get('castle') not in chart.castles(mem.get('chapter') or 0)):
        return
    record = {'general': cur['enemy'], 'chapter': mem.get('chapter') or 0,
              'evidence': 'battle_panel', 'step': cur.get('step'),
              # The panel also reads the defender's HP: keeping it lets the
              # march see which castle has a defender already worn down
              # (g1163 2026-11-13 01:1x オオキク read 74/74/3 across the wave).
              'hp': cur.get('enemy_hp')}
    defenders = mem.setdefault('castle_defenders', {})
    if defenders.get(cur['castle']) != record:
        defenders[cur['castle']] = record
        _record(mem, 'castle_defender_seen', **_battle_labels(cur), castle=cur['castle'],
                observed_metric=record,
                reason='戦闘パネルの対戦相手をこの城の守備将軍として記録し、再出撃の卵落計画に使う')


def battle_finished(cur):
    """A panel HP of 0 on either side: the fight this record was read from is over."""
    return (isinstance(cur, dict) and type(cur.get('enemy_hp')) is int
            and type(cur.get('ally_hp')) is int and 0 in (cur['enemy_hp'], cur['ally_hp']))


def _finished_record_replaced(mem, cur, b):
    """A new panel can close a finished record once two identical readings agree.

    g1075 15:13 (#3009): ヘパイストス fell to 0 and the 帰還先ピッカー covered the
    return. アポロン's next panel showed クランベリー, nothing closed the old
    record, and the new fight never opened. A new fight starts with both sides
    above 0, and two matching readings keep a misread zero-HP panel from
    closing a fight that is still on the field.
    """
    if not (isinstance(cur, dict)
            and type(cur.get('enemy_hp')) is int and cur['enemy_hp'] == 0
            and type(cur.get('ally_hp')) is int and cur['ally_hp'] > 0):
        return False
    if not (type(b.enemy_hp) is int and type(b.ally_hp) is int
            and b.enemy_hp > 0 and b.ally_hp > 0
            and isinstance(b.enemy, str) and isinstance(b.ally, str)
            and b.enemy and b.ally):
        cur.pop('finished_replacement_seen', None)
        return False
    reading = [b.enemy, b.ally]
    if cur.get('finished_replacement_seen') != reading:
        cur['finished_replacement_seen'] = reading
        return False
    battle_end(mem, 'battle', panel_changed=True)
    reset_battle_controls(mem)
    # The two agreeing readings that close the old fight are the new fight's
    # two-panel opening: open it on this frame like the successor handoffs.
    # Waiting for two more readings cost the window a melee needs (g1639
    # 2026-12-15 11:40/11:43: sprites over the names and fades kept the gate
    # from agreeing until the ally was already at HP 0).
    mem['battle_seen'] = reading
    return True


def _drop_defender_record(mem, castles):
    """Capture or loss makes a castle's remembered defender stale."""
    defenders = mem.get('castle_defenders') or {}
    for castle in castles:
        defenders.pop(castle, None)


def _egg_opening_preempt_active(mem, cur):
    """``_egg_opening_preempt`` の純粋判定部 (記録しない)。

    開幕一撃封じの due 判定が、記録前に「瀕死の卵持ちなので卵変身が先か」を
    副作用なく確かめるために使う。
    """
    if not isinstance(cur, dict) or not _dying_with_egg(mem, cur):
        return False
    rescue = cur.get('survival') or {}
    return not (cur.get('egg_selected') or cur.get('egg_battle') or mem.get('egg_battle')
                or cur.get('egg_menu_unavailable_seen') or cur.get('summon_egg_unavailable')
                or rescue.get('egg_wait_timed_out')
                or _egg_attempt_spent(rescue, cur.get('ally_hp')))


def _egg_opening_preempt(mem, cur):
    """True while a dying egg holder must reach the egg before any opening card.

    The preempt is a priority, not a permanent card ban: once the egg was
    selected, measured unavailable, or the bounded selection attempts were
    spent, the ordinary card tactics may continue.  Recording stays here so
    chart/override/opening-carried cards all share one receipt.
    """
    if not _egg_opening_preempt_active(mem, cur):
        return False
    if not cur.get('egg_opening_preempt_recorded'):
        cur['egg_opening_preempt_recorded'] = True
        _record(mem, 'battle_egg_opening_preempt', **_battle_labels(cur),
                observed_metric={'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')},
                reason='敵HPの半分以下で倒れかけの将軍は、開幕切り札を消費する前に卵の変身だけが生存を保つため、開幕札を撃たず卵を優先する')
    return True


def _resolve_opening_kit(mem, cur):
    """この戦闘で確認できる携行札の (残り, 消費帳簿の step)。確認できなければ None。

    出撃バインド → 第9話回廊の snapshot/order_context → 直近の発進 snapshot →
    予定・確認済み携行の残り、の順で解決する。確定消費 (``kit_spent``) は差し引く。
    """
    step = cur.get('step')
    ledger_step = step
    order = _order_for_step(mem, step)
    bound = bound_fields(order, mem)
    if not bound or bound['general'] != cur.get('ally'):
        # A chapter-9 cursor-picked sortie names nobody in the plan ("—"), and
        # its departure binding can be absent/unread even though the launch
        # was confirmed from the source list. The confirmation context carries
        # the measured actor and cards; use them so the carried cards are not
        # wasted in the castle attack (owner 2026-11-15: the castle attack
        # never used cards or eggs).
        snapshot = order if isinstance(order, dict) else {}
        if (snapshot.get('corridor') is True and snapshot.get('general') == cur.get('ally')
                and isinstance(snapshot.get('cards'), list) and snapshot['cards']):
            # The launched snapshot carries the measured actor and carried kit.
            bound = {'general': snapshot['general'], 'cards': list(snapshot['cards'])}
            ledger_step = snapshot.get('step') or ledger_step
        else:
            context = (_plan_region(mem).get('order_context') or {}).get(step) or {}
            observed = context.get('observed_metric')
            cards = observed.get('cards') if isinstance(observed, dict) else None
            if (snapshot.get('corridor') is True and isinstance(cards, list) and cards
                    and context.get('actual_general') == cur.get('ally')):
                bound = {'general': context['actual_general'], 'cards': list(cards)}
                ledger_step = snapshot.get('step') or ledger_step
            else:
                # The battle's step and the sortie's launch step can disagree
                # (a retry mints a new step; the march context may not be set
                # yet). Fall back to the newest launched snapshot of this exact
                # actor so the carried cards are not wasted (owner 2026-11-15:
                # the castle attack never used them).
                # #4879: Never reuse an earlier attack sortie snapshot during a
                # castle defense battle — defense battles read their real kit
                # via _defense_kit_read_window (#4456) instead of inventing
                # stale attack cards that cause repeated B-menu open/decline loops.
                if cur.get('side') == 'defense':
                    return None
                ally = cur.get('ally')
                snapshot_step, chosen = _launched_carried_snapshot(mem, ally)
                if (isinstance(chosen, dict) and isinstance(chosen.get('cards'), list)
                        and chosen['cards']):
                    ledger_step = snapshot_step or ledger_step
                    bound = {'general': ally, 'cards': list(chosen['cards'])}
    if not bound:
        # docich#5998/#5987: 出撃バインドが解決できない再試行・未確認発進でも、
        # planned_cards または確認済み携行キットから残りを実測できるなら
        # 開幕使用の対象にする。発明した札は入れない
        # (_remaining_carried_cards は確定分だけを返す)。
        from .battle_menus import _remaining_carried_cards
        remaining = _remaining_carried_cards(mem, cur)
        if remaining:
            bound = {'general': cur.get('ally'), 'cards': list(remaining)}
            ledger_step = step
    if not bound:
        return None
    carried = list(bound['cards'])
    for card in (mem.get('kit_spent') or {}).get(ledger_step) or ():
        if card in carried:
            carried.remove(card)
    return carried, ledger_step


def _opening_capture_tactics(mem, cur, enemy, plan):
    """卵奪取の開幕 tactic (0件か1件)。"""
    if not any(_egg_capture_conditions(mem, cur, card=c) is not None for c in EGG_CAPTURE_CARDS):
        return []
    available, ledger_step = _available_lethal_cards(mem, cur)
    return _egg_capture_tactics(mem, cur, enemy, plan, ledger_step=ledger_step,
                                carried=[c for c in available if c in EGG_CAPTURE_CARDS])


def _opening_denial_tactics(mem, cur, enemy, plan):
    """卵持ちの敵を一撃で倒す開幕 tactic (0件か1件)。"""
    if plan.get('kit_known'):
        return _egg_denial_lethal_tactics(mem, cur, enemy, plan)
    available, ledger_step = _available_lethal_cards(mem, cur)
    return _egg_denial_lethal_tactics(mem, cur, enemy, plan, carried=available,
                                      ledger_step=ledger_step)


def _available_lethal_cards(mem, cur):
    """確認済み携行に残る一撃札と、その消費帳簿の step。"""
    resolved = _resolve_opening_kit(mem, cur)
    carried, ledger_step = resolved if resolved else ([], None)
    # 解決した携行は確定消費だけを差し引くので、この戦闘の選択・未確認も引く。
    available = []
    for cap in EGG_LETHAL_CARDS:
        spent = max((cur.get('cards_selected') or []).count(cap),
                    [*(cur.get('cards_used') or []),
                     *(cur.get('cards_unclassified') or [])].count(cap))
        if carried.count(cap) > spent:
            available.append(cap)
    return available, ledger_step


def _reserved_dropper_useless_here(mem, cur, card, ledger_step=None):
    """Targeted egg-dropper reserved for another defender, against an eggless foe.

    The card is not an unspecified spare in that fight: it was carried for the
    measured castle defender, and the current enemy has no egg it can drop.
    Keep the reservation out of the generic opening/pressure use.  Survival
    rescue and a mismatch against an egg-carrying enemy are deliberately not
    narrowed here.
    """
    step = ledger_step or cur.get('step')
    kit = (mem.get('dropper_card_kit') or {}).get(step)
    if not isinstance(kit, dict) or kit.get('card') != card:
        return False
    defender = kit.get('defender')
    enemy = cur.get('enemy')
    if defender in (None, enemy):
        return False
    return enemy_egg_triggers(enemy).has_egg is False


def _carried_opening_tactics(mem, cur, existing, *, pressure=False, pressure_reason=None):
    """Spend otherwise-unused, *confirmed carried* cards at the fight opening.

    The battle chart still owns the timings of its named cards. An observed
    sortie kit may contain additional cards that otherwise sit unused until
    retreat. Never invent cards from the shop stock or an unconfirmed plan.

    Under ``pressure`` (own egg gone / enemy egg still usable, or the
    戦闘力×残HP×残兵士 score is behind; owner 2026-11-25), the chart's later
    timing does not hold a carried card back: a card whose charted tactic
    names another enemy is added here, and the caller opens any charted
    tactic that has not come due yet.
    """
    step = cur.get('step')
    if _egg_opening_preempt(mem, cur):
        return []
    # docich#5998/#5987: 自城防衛ではゲーム仕様上きりふだを選べず、一騎打ち
    # イベントにはコマンドメニューがない。確認済み携行札があっても開幕使用の
    # 対象にしない（既存の防衛・イベント除外を維持）。
    if not _card_usable_here(cur) or cur.get('event_duel'):
        return []
    resolved = _resolve_opening_kit(mem, cur)
    if resolved is None:
        return []
    carried, ledger_step = resolved
    order = _order_for_step(mem, step)
    boss_entry = _boss_tactics_allowed(mem, cur)
    if _is_boss_order(order, mem) and not boss_entry:
        return []  # reserve the boss kit on the road to the boss
    added = []
    ledger_tag = ledger_step or step
    indexed = list(enumerate(carried))
    healing_needed = _card_healing_needed(mem, cur)
    # Halve/control setup must precede fixed-damage cards: applying it first
    # also halves the pool that the follow-up damage has to remove.
    indexed.sort(key=lambda item: (
        item[1] != 'エンジェリン' if healing_needed else False,
        item[1] not in CARD_CONTROL_SETUP))
    for slot, card in indexed:
        if card in reference.BOSS_ONLY_CARDS and not boss_entry:
            continue
        if card == 'エンジェリン' and not healing_needed:
            continue
        if _reserved_dropper_useless_here(mem, cur, card, ledger_step):
            continue
        if not _monster_only_eggless_card_allowed(mem, cur, card):
            continue
        # docich#5998/#5987: チャートがこの敵へ適用する札はチャートの
        # 時期（after_clash/when_hp_at_most 等）が持ち主なので開幕札を
        # 重ねない。対象外の敵向け・未指定の携行札だけを開幕に使う。
        applies = any(_tactic_enemy_ok(tactic, cur.get('enemy'), cur)
                      for tactic in existing if tactic.get('card') == card)
        if applies:
            continue
        if pressure and not applies:
            tactic = {'enemy': cur.get('enemy'), 'card': card, 'open': True,
                      'step': step, 'egg_race': True,
                      'tactic_id': f'pressure:{ledger_tag}:{card}:{slot}',
                      'note': f'{pressure_reason or "切り札の押し込み"}のため、'
                              'チャートの対象外でも携行札を開幕に使用'}
        else:
            tactic = {'enemy': cur.get('enemy'), 'card': card, 'open': True,
                      'step': step, 'tactic_id': f'carried:{ledger_tag}:{card}:{slot}',
                      'note': ('実携行を確認した切り札を劣勢を待たず開幕に使用'
                               if applies else
                               '実携行を確認した未指定の切り札を温存せず開幕に使用')}
        if ledger_step:
            tactic['kit_step'] = ledger_step
        added.append(tactic)
    return added


def _planned_battle_cards(mem, cur, enemy):
    """The cards this fight can actually spend: the only rescue resources.

    A card the sortie left behind (the measured departure kit) or one the
    battle rules forbid before a measured boss entry (``BOSS_ONLY_CARDS``)
    cannot be spent. Counting it as a pending plan kept ``_resources_exhausted``
    false while the general fell with it in hand (g1153 2026-11-08 13:21
    ココット: 在庫0のイッテツーン2枚と使用禁止のバルムンクが planned_cards に
    残り、白兵9.8倍差でも退却しなかった).
    """
    planned = [t['card'] for t in _tactics(mem, cur.get('step'))
               if _tactic_enemy_ok(t, enemy, cur) and t.get('step') in (None, cur.get('step'))
               and not (t.get('boss_only')
                        and not _boss_tactics_allowed(mem, cur))]
    planned += list((_plan_region(mem).get('card_override') or {}).get(cur.get('step')) or ())
    bound = bound_fields(_order_for_step(mem, cur.get('step')), mem)
    if (isinstance(bound, dict) and isinstance(bound.get('cards'), list)
            and bound.get('general') in (None, cur.get('ally'))):
        planned = [card for card in planned if card in bound['cards']]
    if not _boss_tactics_allowed(mem, cur):
        planned = [card for card in planned if card not in reference.BOSS_ONLY_CARDS]
    return [card for card in planned
            if _monster_only_eggless_card_allowed(mem, cur, card)]


def _carried_cards_left(mem, cur):
    """Usable carried cards still in hand, shared by the chain/rearm checks.

    Boss battles use the owner-approved reopen ledger, which keeps settled
    use-unconfirmed copies eligible (#7469); other battles keep the
    conservative consumption ledger.
    """
    from .battle_menus import _carried_cards_for_reopen
    return list(_carried_cards_for_reopen(mem, cur) or [])


def _card_chain_needed(mem, cur):
    """Chain the next carried card right after a settled card attempt.

    A card spent through the survival list used to wait for a fresh
    HP-loss/劣勢 trigger before the next きりふだ open, so the second and
    later carried cards arrived after the fight was already lost. While the
    enemy general still stands (HP > 1) and a usable carried card remains,
    the next battle panel opens the command menu again without a melee
    re-trigger. The shared rescue open budget (opens/pending_opens) and the
    remaining-kit count keep the chain finite; _one_hit_finish/_hp1_hold
    already returned earlier for the no-waste cases.
    """
    if (not _card_usable_here(cur) or cur.get('event_duel') or cur.get('egg_battle')
            or mem.get('egg_battle')):
        return False
    if cur.get('card_flow') or cur.get('command_open_pending'):
        return False
    if _card_chain_attempt_count(cur) <= 0:
        return False
    enemy_hp = cur.get('enemy_hp')
    if type(enemy_hp) is not int or enemy_hp <= 1:
        return False
    return bool(_carried_cards_left(mem, cur))


def _post_summon_rescue_rearm(mem, cur):
    """Rearm the bounded rescue budget once after a summon battle ends.

    docich#5998/#5987: menu inspections spent before the egg summon left
    rescue['exhausted']/cards_checked/opens consumed, so the card menu could
    not reopen after returning to the normal battle panel. One rearm per
    battle, only while carried cards remain and the enemy general still
    stands; the summon battle itself (live egg_battle flags) is excluded.
    """
    if (cur.get('side') == 'defense' or cur.get('event_duel') or cur.get('cards_empty_observed')
            or mem.get('egg_battle') or cur.get('egg_battle')
            or cur.get('card_summon_observed')):
        return False
    # 敵召喚 (enemy_summon_observed/egg_summon_seen) と自軍召喚
    # (summon_enemy_hp に敵召喚獣HPが残る) の両方を「召喚戦を経た」証拠にする。
    if not (cur.get('enemy_summon_observed') or cur.get('egg_summon_seen')
            or type(cur.get('summon_enemy_hp')) is int):
        return False
    enemy_hp = cur.get('enemy_hp')
    if type(enemy_hp) is not int or enemy_hp <= 1:
        return False
    rescue = cur.get('survival')
    if (not isinstance(rescue, dict) or not rescue.get('exhausted')
            or rescue.get('post_summon_rearmed')):
        return False
    left = _carried_cards_left(mem, cur)
    if not left:
        return False
    rescue.update(exhausted=False, menu_ticks=0, pending_opens=0,
                  opens=0, cards_checked=0, cards_exhausted=False)
    rescue['post_summon_rearmed'] = True
    _record(mem, 'battle_post_summon_rescue_rearm', **_battle_labels(cur),
            observed_metric={'ally_hp': cur.get('ally_hp'), 'enemy_hp': enemy_hp,
                             'cards_left': left[:6]},
            reason='召喚戦から通常戦闘へ戻ったため、卵使用前に消費した救済予算を一度だけ戻して切り札使用を再開する')
    return True


def _mark_defense_seen(mem, cur):
    """A defence battle is the threat itself: record it like せめこまれました.

    g1163 2026-11-13 21:2x: the enemy attacked ドンドン while the finish
    sortie was out; only the toast set defense_seen, so an attack started
    without it kept the strongest general out front.
    """
    if isinstance(cur, dict) and cur.get('side') == 'defense' and cur.get('castle'):
        mem.setdefault('defense_seen', {})[cur['castle']] = int(mem.get('tick') or 0)


# docich#6213: the command-open confirmation wait lives past the
# unreadable-panel early return in battle_step, so a pending menu-open B
# used to leak for the rest of the fight (ch8 27-6: ~12 s of zero input
# after the retreat-open B, pending never aged, popped or recorded). Age
# the pending on the unreadable frames themselves; past the bound the
# unconfirmed open is settled and the reviewed unreadable-melee A burst
# may resume. Current pendings use their wall-clock ``issued_at`` against the
# measured B-to-menu latency (max ~5 s); this frame count is only the legacy
# fallback for a pending serialized before that clock existed.
COMMAND_OPEN_UNREADABLE_WAITS = 4


def _settle_unreadable_command_open(mem, cur, pending):
    """Expire a menu-open B whose panel never became readable again.

    The pending only records that a B was planned. For the retreat owner the
    dead open also releases the flow's in-flight mark (see below) so
    ``_unreadable_power_mash_ready`` is not pinned by a menu that was never
    confirmed; the other owners keep their own bounded ledgers.
    """
    owner = pending.get('owner')
    if owner == 'retreat':
        # hero_retreat has no "observation owed" counter: opens > 0 pins
        # _unreadable_power_mash_ready until exhausted/unavailable, and an
        # unconfirmed open would hold that gate for the rest of the fight.
        # The survival/defender flows keep their own pending_opens/menu_ticks
        # ledgers, which the menu path still resolves on a readable frame.
        flow = cur.get('hero_retreat')
        if isinstance(flow, dict):
            flow['unavailable'] = True
    cur.pop('command_open_pending', None)
    cur['command_open_unreadable_expired'] = True
    _record(mem, 'battle_command_open_unreadable_expired', **_battle_labels(cur),
            observed_metric={'owner': owner,
                             'unreadable_waits': pending.get('unreadable_waits'),
                             'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')},
            reason='開くBの確認が未読可パネルのまま上限を超えたため、未確認の開放待ちを清算して白兵へ戻す')


def _unreadable_battle_frame(screen, mem, cur, *, transition_screen='battle_unreadable'):
    """One 'battle'-classified frame whose HP panel cannot be read.

    ``_command_open_wait`` sits past this early return, so while the panel
    stays unreadable a pending open never aged, never popped and never
    reached the unreadable-melee fallback (docich#6213). A missing panel
    with no dead open still holds: only after an expired pending does the
    same reviewed A burst used for 'unknown' frames resume an established
    melee.
    """
    from . import battle_menus
    if battle_menus._is_empty_card_list_text(screen) or _card_picker_rows(screen):
        return battle_menus.card_list_step(screen, mem)
    flow = cur.get('card_flow')
    if isinstance(flow, dict):
        stage = flow.get('stage')
        selection_in_flight = _card_flow_has_selection(cur, flow)
        if stage == 'menu' and not flow.get('read_kit'):
            retry_state = _card_menu_open_retry_step(mem, cur, flow,
                                                     transition_screen=transition_screen)
            if retry_state == 'wait':
                return []
            if retry_state == 'retry':
                return [pad('b')]
            _card_use_unclassified(mem, cur, '実使用告知を確認できないまま白兵戦へ復帰')
            if selection_in_flight:
                cur['card_unreadable_released'] = True
            return []
        if stage in ('down', 'list'):
            waits = int(flow.get('list_open_battle_waits') or 0) + 1
            flow['list_open_battle_waits'] = waits
            if waits >= CARD_LIST_OPEN_WAITS:
                _card_use_unclassified(mem, cur, '切り札一覧が開かないまま白兵へ戻った')
                if selection_in_flight:
                    cur['card_unreadable_released'] = True
            return []
        if stage == 'announce' and selection_in_flight:
            waited = int(flow.get('battle_frames_without_receipt') or 0) + 1
            flow['battle_frames_without_receipt'] = waited
            if waited >= 2:
                _card_use_unclassified(mem, cur, '実使用告知を確認できないまま白兵戦へ復帰')
                cur['card_unreadable_released'] = True
            return []
    pending = cur.get('command_open_pending')
    if isinstance(pending, dict):
        issued_at = pending.get('issued_at')
        elapsed = (time.monotonic() - float(issued_at)
                   if type(issued_at) in (int, float) else None)
        critical, _, _ = _command_open_critical_egg_melee(mem, cur, pending)
        owner_critical, _, _ = _command_open_critical_melee(mem, cur, pending)
        if owner_critical:
            critical = True
        dying_with_egg = _command_open_dying_egg(mem, cur, pending)
        if ((critical or dying_with_egg) and not pending.get('critical_open_retry_used')
                and elapsed is not None and elapsed >= COMMAND_OPEN_CRITICAL_RETRY_SECONDS):
            retry = _command_open_retry(mem, cur, pending, screen.kind,
                                        evidence='critical_open_unconfirmed')
            if retry:
                pending['critical_open_retry_used'] = True
                return [pad('b')]
        waits = int(pending.get('unreadable_waits') or 0) + 1
        pending['unreadable_waits'] = waits
        if elapsed is not None:
            # The frame count is only a legacy no-clock fallback. At the
            # production cadence eight frames can be twice the measured draw
            # deadline and consume the whole lethal window (#6974).
            if elapsed < COMMAND_OPEN_CONFIRM_SECONDS:
                return []
        elif waits <= COMMAND_OPEN_UNREADABLE_WAITS:
            return []
        retry = _command_open_retry(mem, cur, pending, screen.kind,
                                    evidence='unreadable_panel_wait_exceeded')
        if retry:
            return [pad('b')]
        _settle_unreadable_command_open(mem, cur, pending)
    if ((cur.get('command_open_unreadable_expired') or cur.get('card_unreadable_released'))
            and _unreadable_power_mash_ready(mem, cur)):
        _record(mem, 'battle_melee', **_battle_labels(cur),
                enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'),
                ally_hp=cur.get('ally_hp'),
                observed_metric={'melee_balance': _melee_balance(cur),
                                 'screen': screen.kind},
                melee_control_mode='unreadable_power_mash',
                a_frames_sent=POWER_TAPS * 3,
                reason='未読可パネルの操作待ちを清算しても白兵が続くため、A連打入力を再開')
        return _power_mash(mem, cur)
    return []


def _clear_active_summon_state(cur):
    """A complete general melee panel means no summon monster is still on field."""
    if not isinstance(cur, dict):
        return
    for key in ('ally_monster', 'ally_monster_hp', 'ally_monster_observed_tick',
                'enemy_monster', 'enemy_monster_hp', 'enemy_monster_observed_tick'):
        cur.pop(key, None)
    cur['summon_active'] = False


def _end_allied_egg_on_melee(mem, cur):
    """A full general melee panel ends the allied egg monster stage."""
    if not isinstance(cur, dict) or not cur.get('ally_egg_summoned') or cur.get('ally_egg_lost'):
        return False
    cur['ally_egg_lost'] = True
    cur['ally_egg_lost_tick'] = int(mem.get('tick') or 0)
    rescue = cur.get('survival')
    if isinstance(rescue, dict):
        rescue['egg_pending'] = False
        rescue.pop('egg_wait', None)
    _record(mem, 'battle_ally_egg_ended', **_battle_labels(cur),
            observed_metric={'ally': cur.get('ally'), 'enemy': cur.get('enemy'),
                             'tick': cur['ally_egg_lost_tick'], 'evidence': 'melee_panel'},
            reason='味方卵モンスターの召喚後に将軍の白兵パネルへ戻ったため、卵段階の終了として切り札優先へ進む')
    return True


# One inspection per ended summon episode, bounded by the maximum egg count a
# general can carry.  The count is deliberately separate from the survival
# budget: an exhausted pre-summon menu probe must not hide the first chance to
# measure whether another egg remains.
POST_EGG_EGG_RECHECK_LIMIT = 5


def _post_egg_egg_recheck_needed(mem, cur):
    """True when the first post-egg melee panel owes one live egg-row inspection."""
    if (not isinstance(cur, dict) or not cur.get('ally_egg_summoned')
            or not cur.get('ally_egg_lost') or cur.get('egg_melee_only')
            or battle_finished(cur)):
        return False
    if cur.get('egg_menu_unavailable_seen') or cur.get('summon_egg_unavailable'):
        return False
    episode = int(cur.get('egg_selected') or 0)
    if cur.get('post_egg_egg_recheck_episode') == episode:
        return False
    if int(cur.get('post_egg_egg_rechecks') or 0) >= POST_EGG_EGG_RECHECK_LIMIT:
        return False
    ally = cur.get('ally')
    uses = observed_uses((mem.get('egg_uses') or {}).get(ally)) if ally else None
    selected_upper = (mem.get('egg_selection_upper_bounds') or {}).get(ally)
    if type(uses) is int and type(selected_upper) is int and uses <= selected_upper:
        return False
    if _own_egg_empty(mem, cur):
        return False
    return bool(cur.get('egg_white_seen') or _own_egg_positive(mem, cur))


# Readings a two-panel gate is waiting to see again, each [enemy, ally].
_PENDING_PANEL_READINGS = ('successor_seen', 'attack_successor_seen', 'entry_successor_seen',
                           'finished_replacement_seen')


def _known_panel_combatant(name):
    """A complete readable combatant spelling the game can legitimately show."""
    return (isinstance(name, str) and bool(name)
            and (general_max_hp(name) is not None
                 or name in reference.EGG_MONSTER_STATS
                 or name in reference.BOSS_GENERALS
                 or name in chart.BOSSES.values()))


def _occlusion_candidates(mem, side):
    """(record name, {candidate name: source}) a covered half of the panel may be."""
    index = 0 if side == 'enemy' else 1
    cur = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    pending = [mem.get('battle_seen'), *(cur.get(key) for key in _PENDING_PANEL_READINGS)]
    names = {}
    for reading in pending:
        if isinstance(reading, list) and len(reading) == 2 and isinstance(reading[index], str):
            names.setdefault(reading[index], 'pending')
    entry = _plan_region(mem).get('attack')
    entry = entry if isinstance(entry, dict) else {}
    battle_side = cur.get('side') or entry.get('side')
    castle = cur.get('castle') or entry.get('castle')
    if side == 'enemy':
        # In an attack the panel's enemy is the target castle's own garrison:
        # a sprite-covered defender name resolves against the same roster the
        # ally side already uses on defense. Symmetric with the ally branch —
        # the g1639 ラ ターシュ occlusion sat exactly here.
        if battle_side == 'attack' and isinstance(castle, str) and castle:
            members = (_world(mem).get('garrison') or {}).get(castle)
            if isinstance(members, list):
                for name in members:
                    if isinstance(name, str) and name:
                        names.setdefault(name, 'garrison')
        return cur.get(side), names

    if battle_side == 'attack':
        general = entry.get('general')
        if isinstance(general, str) and general:
            names.setdefault(general, 'attack_plan')
    elif battle_side == 'defense' and isinstance(castle, str) and castle:
        members = (_world(mem).get('garrison') or {}).get(castle)
        if isinstance(members, list):
            for name in members:
                if isinstance(name, str) and name:
                    names.setdefault(name, 'garrison')
    return cur.get(side), names


def _note_occlusion_readthrough(mem, names, match):
    """File the first accepted occluded-name read-through for one battle.

    The record is observability only. A match against the open battle is
    latched on that battle record; a match against a pending two-panel opening
    is carried into the battle when that opening completes. Neither latch
    affects recognition, inputs, or battle settlement.
    """
    if match is None:
        return
    pair = [names['enemy'], names['ally']]
    source = match['match_source']
    cur = mem.get('battle') if isinstance(mem.get('battle'), dict) else None
    if cur is not None and pair == [cur.get('enemy'), cur.get('ally')]:
        if cur.get('occlusion_readthrough_logged'):
            return
        cur['occlusion_readthrough_logged'] = True
    else:
        pending = mem.get('battle_occlusion_readthrough_pending')
        if isinstance(pending, dict) and pending.get('pair') == pair:
            return
        mem['battle_occlusion_readthrough_pending'] = {'pair': pair}
    _record(mem, 'battle_occlusion_readthrough', enemy=names['enemy'], ally=names['ally'],
            side=match['side'], fragment=match['fragment'], adopted_name=match['adopted_name'],
            match_source=source,
            observed_metric={'side': match['side'], 'fragment': match['fragment'],
                             'adopted_name': match['adopted_name'], 'match_source': source,
                             **({'evidence': match['evidence']} if match.get('evidence') else {})},
            reason='遮蔽・濁点落ちした戦闘パネル名を開いている記録・待機中の読み・戦闘文脈と照合して採用')


def _read_through_occlusion(mem, b):
    """(battle, unresolved) for a panel whose name field a sprite partly hides.

    g1639 2026-12-15: soldiers flying over the panel read ラ ターシュ as
    'ターシ'/'ラ'/'ターシュ' (11:40:39-41) and レモン as 'モン' (11:43:48).
    Every such frame was a "different battle": the live fight sent nothing
    while キッシュ fell 26->0, and two identical 'モン' readings would have
    bound a successor fight to a general who does not exist. A hidden half is
    the open record's name when its readable glyphs sit on that name's own
    cells (``panel_name_reads_as``), else the one name a two-panel gate is
    waiting for or the battle context supplies (the attacker's sortie general,
    or the attacked castle's garrison for the defender), so a sprite neither
    splits the live fight nor restarts a pending opening. Otherwise the
    reading is unresolved and no path may open or rebind a record from it.
    """
    names = {'enemy': b.enemy, 'ally': b.ally}
    readthrough = None
    for side, occluded, field in (('enemy', b.enemy_occluded, b.enemy_field),
                                  ('ally', b.ally_occluded, b.ally_field)):
        parsed = getattr(b, side)
        record, pending = _occlusion_candidates(mem, side)
        if not occluded and (not isinstance(parsed, str) or not parsed
                             or parsed == record or parsed in pending
                             or _known_panel_combatant(parsed)):
            continue
        adopted, match_source = None, None
        if panel_name_reads_as(field, record, side):
            adopted, match_source = record, 'record'
        else:
            fits = {name: source for name, source in pending.items()
                    if panel_name_reads_as(field, name, side)}
            if len(fits) != 1:
                # A hidden cell cannot open or rebind a fight. A complete but
                # merely faded/misread panel may still be a legitimate new
                # combatant, so without one context match it stays unchanged.
                if occluded:
                    return b, True
                continue
            adopted, match_source = next(iter(fits.items()))
        names[side] = adopted
        if readthrough is None and adopted != parsed:
            readthrough = {'side': side, 'fragment': parsed,
                           'adopted_name': adopted, 'match_source': match_source}
            if not occluded:
                readthrough['evidence'] = 'voiced_mark_fade'
    if (names['enemy'], names['ally']) == (b.enemy, b.ally):
        return b, False
    _note_occlusion_readthrough(mem, names, readthrough)
    return _replace(b, enemy=names['enemy'], ally=names['ally']), False


OPENING_PANEL_TICKS = 40


def _note_opening_panel(mem, b, screen):
    """Hold the first complete panel until its battle record exists.

    The record waits for a second identical reading. An enemy that spends its
    egg on the first turn never shows one: the summon dialogue replaces the
    panel for the rest of the fight (g1742 2026-12-21 23:28-23:47, chapter 12:
    four castles defended with no battle record and lost).
    """
    army = screen.field_soldiers
    mem['battle_opening_panel'] = {
        'enemy': b.enemy, 'ally': b.ally, 'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp,
        'army': list(army) if isinstance(army, (tuple, list)) else None,
        'tick': int(mem.get('tick') or 0)}


def adopt_opening_panel(screen, mem):
    """Open the record of a fight whose only panel preceded the enemy summon.

    Called from the summon command menu while no record exists. Without one
    the menu knows neither side nor general, so the defender attacks the
    monster until he dies: no おくのて, no egg judgment, and the lost castle is
    noticed only by a later full-map survey.
    """
    panel = mem.get('battle_opening_panel')
    if mem.get('battle') or not isinstance(panel, dict):
        return None
    rows = getattr(screen, 'egg_rows', None) or ()
    if not rows:
        return None         # nothing here can contradict the panel yet; keep it
    mem.pop('battle_opening_panel', None)
    age = int(mem.get('tick') or 0) - int(panel.get('tick') or 0)
    if not 0 <= age <= OPENING_PANEL_TICKS:
        return None
    if type(panel.get('enemy_hp')) is not int or panel['enemy_hp'] <= 0:
        return None         # a fight opens above zero HP; a misread 0 would book a win
    for side in ('ally', 'enemy'):
        # A general still named on the panel must be the one we saw open the
        # fight; a summoned monster in his place proves nothing either way.
        names = {r.name for r in rows if r.side == side and general_max_hp(
            'しゅじんこう' if r.name == NAME else r.name) is not None}
        if names and names != {panel['ally' if side == 'ally' else 'enemy']}:
            return None
    from ..os_layer.screen import Battle
    b = Battle(panel['enemy'], panel['enemy_hp'], panel['ally'], panel['ally_hp'])
    cur = _open_battle_record(mem, b, panel.get('army'))
    cur['opening_panel_adopted'] = True
    cur['enemy_hp'] = b.enemy_hp
    if b.ally_hp > 0:
        cur['ally_hp'] = b.ally_hp
        cur['ally_hp_positive_seen'] = True
    _record(mem, 'battle_opening_panel_adopted', **_battle_labels(cur),
            enemy=b.enemy, ally=b.ally, castle=cur.get('castle'), side=cur.get('side'),
            observed_metric={'age': age, 'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp},
            reason='開幕直後の敵召喚で2枚目の戦闘パネルが出ないため、最初に読めたパネルから戦闘記録を開く')
    return cur


OPENING_MENU_TICKS = 5


def adopt_opening_menu(screen, mem):
    """Judge a fight whose command box opened before its second panel.

    The B sent over the first panel opens the box, and the box hides the
    second reading a battle record waits for. The box then had no owner and was
    closed again (g1754 2026-12-22: eight of eighteen openings lost 3-6 s this
    way, each at low HP). Run the ordinary opening judgment on the panel that
    was read, so the open box belongs to the flow that asked for it.
    """
    sent, panel = mem.get('opening_menu_b_sent'), mem.get('battle_opening_panel')
    if (mem.get('battle') or not isinstance(sent, dict) or not isinstance(panel, dict)
            or getattr(screen, 'kind', None) not in ('battle_menu', 'battle_menu_pending')):
        return None
    reading = [panel.get('enemy'), panel.get('ally')]
    if (sent.get('reading') != reading or mem.get('battle_seen') != reading
            or not 0 <= int(mem.get('tick') or 0) - int(panel.get('tick') or 0)
            <= OPENING_MENU_TICKS):
        return None
    if any(general_max_hp('しゅじんこう' if name == NAME else name) is None for name in reading):
        return None         # a name garbled by the fade must not open a record
    if type(panel.get('enemy_hp')) is not int or panel['enemy_hp'] <= 0:
        return None
    b = Battle(panel['enemy'], panel['enemy_hp'], panel['ally'], panel['ally_hp'])
    army = panel.get('army')         # the box may cover a side of the field
    battle_step(_replace(screen, kind='battle', battle=b,
                         field_soldiers=tuple(army) if army else None), mem)
    cur = mem.get('battle')
    if not isinstance(cur, dict):
        return None
    cur['opening_panel_adopted'] = True
    _record(mem, 'battle_opening_menu_adopted', **_battle_labels(cur),
            observed_metric={'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp},
            reason='先行Bでメニューが先に開いたため、最初に読めたパネルで開幕の判断を行い、閉じずに使う')
    return cur


def _open_battle_record(mem, b, field_soldiers, *, identity=None, candidate=None,
                        critical_opening=False, seed_handoff=None):
    """Create ``mem['battle']`` from one accepted opening panel."""
    from ..os_layer.roster import run_identity
    mem.pop('battle_opening_panel', None)
    mem['battle_seen'] = None
    opening_b = mem.pop('opening_menu_b_sent', None)
    previous_candidate = mem.pop('melee_opening_candidate', None)
    # The panel's opponent is a chapter fact: a general whose debut
    # chapter is later than ours proves the game advanced (g454: ピオーネ/
    # ヘラ after the chapter 1 boss). This resets the chapter state, so it
    # runs before the new battle record is built.
    observe_chapter_general(mem, b.enemy)
    context = _battle_context(mem, b.ally)
    # A battle always opens above zero HP, so a panel reading of 0 is a
    # failed read, not a wounded general (docich#5983: カシュー read ally_hp=0
    # at battle_start against the chapter-8 boss, which silently disabled
    # every survival path -- those all require hp > 0 -- and the general
    # died with an unused egg). Keep the last measured HP and mark the
    # reading unread instead of trusting the zero.
    ally_hp, ally_hp_unread = _battle_start_ally_hp(mem, b.ally, b.ally_hp)
    cur = mem['battle'] = {'enemy': b.enemy, 'ally': b.ally, 'start_enemy_hp': b.enemy_hp,
                           'start_ally_hp': ally_hp, 'cards_used': [], 'plan': None,
                           'cards_selected': [], 'cards_missing': [], 'cards_unclassified': [],
                           'card_consumption_complete': True, 'card_evidence_version': 1,
                           **context}
    if critical_opening:
        cur['critical_opening_single_panel'] = True
    if (isinstance(opening_b, dict)
            and type(opening_b.get('issued_at')) in (int, float)
            and 0.0 <= time.monotonic() - float(opening_b['issued_at']) <= 5.0):
        cur['opening_menu_b_issued_at'] = float(opening_b['issued_at'])
        cur['opening_menu_b_tick'] = int(mem.get('tick') or 0)
    pending_readthrough = mem.pop('battle_occlusion_readthrough_pending', None)
    if (isinstance(pending_readthrough, dict)
            and pending_readthrough.get('pair') == [b.enemy, b.ally]):
        cur['occlusion_readthrough_logged'] = True
    if ally_hp_unread:
        cur['ally_hp_unread'] = True
    # docich#6220: a defender-successor handoff already measured this
    # ally above 0 in the fight it just closed; consume that receipt once.
    if mem.pop('battle_ally_hp_verified', None) == b.ally:
        cur['ally_hp_positive_seen'] = True
    successor_egg = mem.pop('attack_successor_egg_evidence', None)
    if (isinstance(successor_egg, dict)
            and successor_egg.get('ally') == b.ally
            and successor_egg.get('enemy') == b.enemy
            and successor_egg.get('castle') == cur.get('castle')):
        # docich#6757: keep predecessor evidence separate from the live
        # battle controls. It is terminal-receipt evidence for the same
        # continuous attack, not proof that this defender's menu was opened.
        cur['predecessor_egg_evidence'] = dict(successor_egg.get('evidence') or {})
    successor_cards_empty = mem.pop('attack_successor_cards_empty', None)
    if (isinstance(successor_cards_empty, dict)
            and successor_cards_empty.get('ally') == b.ally
            and successor_cards_empty.get('enemy') == b.enemy
            and successor_cards_empty.get('castle') == cur.get('castle')):
        cur['cards_empty_observed'] = True
    if seed_handoff is not None:
        cur['panel'] = 'boss_entry_measured'
        cur['precombat'] = False
        cur['summon_scene'] = True
        cur['enemy_expected'] = seed_handoff.get('enemy_expected')
        cur['seed_panel'] = seed_handoff.get('panel')
        # U5: a seed resolved through the hold (U1) carries the step the
        # standard context could not see; inherit it before binding.
        if cur.get('step') is None and seed_handoff.get('step'):
            cur['step'] = seed_handoff['step']
        if seed_handoff.get('kit_source'):
            cur['kit_source'] = seed_handoff['kit_source']
    if (identity is not None
            and (critical_opening
                 or (isinstance(previous_candidate, list)
                     and len(previous_candidate) == 3
                     and run_identity(previous_candidate[0]) == identity
                     and previous_candidate == candidate))):
        # Captured only at the battle opening. A hotloaded old battle
        # cannot invent an earlier healthy opening from current HP.
        cur['melee_opening_scope'] = [identity, b.ally, b.enemy, b.ally_hp, b.enemy_hp]
        army = field_soldiers
        if (isinstance(army, (tuple, list)) and len(army) == 2
                and all(type(n) is int and 0 <= n <= 6 for n in army)):
            cur['melee_opening_army'] = list(army)
    if b.ally == NAME and type(b.ally_hp) is int:
        # The hero's full strength, remembered across battles: a hero who
        # starts a fight already weak never looks "far down" against his
        # own start HP (g436 23:17: 14 HP after a road battle, then died).
        mem['hero_max_hp'] = max(int(mem.get('hero_max_hp') or 0), b.ally_hp)
        cur['ref_ally_hp'] = mem['hero_max_hp']
    _bind_battle_strategy(mem, cur)
    if cur.get('step') and cur.get('context') == 'unclassified_location':
        from .map import confirm_sortie_launch_from_field
        confirm_sortie_launch_from_field(mem, general=b.ally, step=cur.get('step'),
                                         evidence='battle_start', enemy=b.enemy)
    if cur.get('step') and not (_plan_region(mem).get('attack') or {}).get('step'):
        # The order id stayed unknown (ambiguous entry): only the marching
        # sortie's kit is bound, and the record says so.
        _record(mem, 'battle_step_resolved', **_battle_labels(cur), enemy=b.enemy, ally=b.ally,
                castle=cur.get('castle'), side=cur.get('side'),
                observed_metric={'sortie_step': cur['step']},
                reason='出撃注文を特定できない突入のため、同じ将軍の進軍中出撃の携行札だけを結び付け')
    _bind_substitute_defender(mem, cur, b)
    _bind_event_duel(mem, cur)
    planned = [] if cur.get('event_duel') is True else _planned_battle_cards(mem, cur, b.enemy)
    cur['planned_cards'] = list(planned)
    if (seed_handoff is not None and not planned
            and seed_handoff.get('planned_cards')):
        # U5: the recalculated plan came up empty, but the seed measured
        # the carried kit at entry; keep the seed's cards for this fight.
        planned = list(seed_handoff['planned_cards'])
        cur['planned_cards'] = list(planned)
    if isinstance(b.ally, str) and type(b.ally_hp) is int:
        # The HP this general brought into the fight is the only measured
        # strength the plan can see: g1163 2026-11-12 16:4x attacked オオキク
        # with 18/22/27-HP generals against a 50-68-HP defender fourteen
        # times and lost every one. Keeping the reading lets the attack
        # pick a healthy general instead of the highest maximum.
        name = 'しゅじんこう' if b.ally == NAME else b.ally
        known = _world(mem).setdefault('general_hp', {})
        row = known.get(b.ally) if isinstance(known.get(b.ally), dict) else {}
        maximum = row.get('max') or general_max_hp(name) or b.ally_hp
        known[b.ally] = {'hp': int(b.ally_hp), 'max': int(maximum),
                         'tick': int(mem.get('tick') or 0)}
    # 開戦時の兵士数も記録する (docich#4048)。フィールド計測が未読の
    # 側は None のまま残し、誤読を戦闘判断へ流さない。
    army = field_soldiers
    if not isinstance(army, (tuple, list)) or len(army) != 2:
        army = (None, None)
    _record(mem, 'battle_start', **_battle_labels(cur), enemy=b.enemy, ally=b.ally,
            expected_metric=cur['strategy_expected'],
            observed_metric={'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp,
                             'ally_hp_unread': ally_hp_unread,
                             'critical_opening_single_panel': bool(cur.get('critical_opening_single_panel')),
                             'ally_soldiers': army[0], 'enemy_soldiers': army[1]},
            planned_cards=planned, context=cur.get('context', 'message'),
            enemy_hp=b.enemy_hp, ally_hp=b.ally_hp, castle=cur['castle'],
            ally_soldiers=army[0], enemy_soldiers=army[1],
            reason='戦闘パネルの将軍名とHPを確認')
    _note_boss_panel_hp(mem, b)
    _mark_defense_seen(mem, cur)
    _tally(mem, 'battles_started')
    if seed_handoff is not None:
        _record(mem, 'boss_battle_seed_handoff', **_battle_labels(cur),
                enemy=b.enemy, ally=b.ally, castle=cur.get('castle'), side=cur.get('side'),
                observed_metric={'seed_panel': seed_handoff.get('panel'),
                                 'panel': cur.get('panel'),
                                 'enemy_expected': seed_handoff.get('enemy_expected'),
                                 'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp},
                reason='ボス突入の戦闘前記録を完全パネルの実測戦闘記録へ明示的に移行')
    # 将軍 (最大HP) と携行切り札 (卵落・ID合計) の組み合わせで、この戦闘の
    # 「卵を使わせない／落とさせる」方針を先に決めて記録する。思考0の敵は
    # 自発的には卵を使わないが、卵落としは成立するため、保有が分かる敵では
    # 方針を残す (卵の有無自体は battle_melee の egg_risk_flags が毎回残す)。
    egg_plan = _egg_plan(mem, cur)
    if egg_plan['has_egg'] is True:
        _record(mem, 'battle_egg_plan', **_battle_labels(cur), enemy=b.enemy, ally=b.ally,
                expected_metric='携行ID47以下による開幕卵の抑止と、卵落札での卵の落下',
                observed_metric={key: value for key, value in egg_plan.items()
                                 if key not in ('enemy_egg_table', 'ally_egg_table')},
                reason='将軍の最大HPと携行切り札の卵落・ID合計から卵ディニアル方針を決定')
    return cur


def battle_step(screen: Screen, mem):
    b = screen.battle
    unreadable = (b is None or not b.enemy or not b.ally or UNKNOWN in b.enemy or UNKNOWN in b.ally
                  or any(type(hp) is not int or hp < 0 for hp in (b.enemy_hp, b.ally_hp)))
    if not unreadable:
        healed, unreadable = _read_through_occlusion(mem, b)
        if healed is not b:
            b = healed
            screen = _replace(screen, battle=b)
    if unreadable:
        mem['battle_seen'] = None
        mem.pop('melee_opening_candidate', None)
        if mem.get('battle'):
            _card_battle_reading(screen, mem['battle'], mem)
            mem['battle'].pop('successor_seen', None)
            mem['battle'].pop('entry_successor_seen', None)
            mem['battle'].pop('attack_successor_seen', None)
            mem['battle'].pop('unlocated_successor_seen', None)
            mem['battle'].pop('unlocated_zero_candidate', None)
            mem['battle'].pop('finished_replacement_seen', None)
            return _unreadable_battle_frame(screen, mem, mem['battle'])
        return []  # partial panel must not replace the last clear HP/context
    # The measured battle foreground supersedes any castle-menu open that was
    # still inside its bounded post-A grace.  Keeping that grace into the fight
    # makes text/unknown battle transitions look like a castle menu owner and
    # can starve the opening card input (#6786).
    for key in ('expect_menu', 'expect_menu_reads', 'expect_menu_count_tick'):
        mem.pop(key, None)
    _migrate_card_evidence(mem)
    # U4: a held boss entry whose general now has a complete panel releases
    # here (after complete-panel verification, before the seed handoff).
    consume_boss_entry_hold(mem, screen)
    cur = mem.get('battle')
    seed_handoff = _prepare_boss_seed_handoff(mem, cur, b)
    seeded_opening = seed_handoff is not None or _is_boss_entry_seed(cur)
    if seeded_opening:
        cur = None
    if cur:
        cur.pop('defeat_owner', None)  # a later complete combat panel invalidates the post-combat flag
        # docich#4707: the announce banner covers the HP panel, so the drop a
        # card causes is only readable after the menu closes. A use that timed
        # out its announce therefore leaves a pending confirmation; the first
        # complete battle frame after it decides the question by measurement.
        pending = cur.get('card_pending_confirm')
        if isinstance(pending, dict):
            opening = pending.get('hp')
            tick = int(mem.get('tick') or 0)
            if type(opening) is int and type(b.enemy_hp) is int and b.enemy_hp < opening:
                card = pending.get('card')
                _note_card_used(cur, card)
                unclassified = cur.get('cards_unclassified')
                if isinstance(unclassified, list) and card in unclassified:
                    unclassified.remove(card)
                cur['card_consumption_complete'] = True
                _record(mem, 'battle_card_effect_confirmed',
                        **_card_actor_labels(cur), card=card,
                        observed_metric={'enemy_hp_at_open': opening, 'enemy_hp': b.enemy_hp},
                        expected_metric='敵HPの低下',
                        reason='告知が読めなかった切り札について、メニューが閉じた後の敵HP低下で使用を確定する')
                cur.pop('card_pending_confirm', None)
            elif tick - int(pending.get('tick') or 0) > 12:
                cur.pop('card_pending_confirm', None)   # no drop seen: keep it unclassified
    if cur and (b.enemy, b.ally) != (cur['enemy'], cur['ally']):
        if not (_entered_battle_successor(mem, cur, b) or _defender_successor(mem, cur, b)
                or _attack_defender_successor(mem, cur, b) or _unlocated_successor(mem, cur, b)):
            if not _finished_record_replaced(mem, cur, b):
                _card_battle_reading(screen, cur, mem)
                flow = cur.get('card_flow')
                if (isinstance(flow, dict) and flow.get('stage') == 'menu'
                        and not flow.get('read_kit')):
                    # The opening exchange can make a complete OCR read stale or
                    # wrong while the command menu is still drawing.  Keep that
                    # bounded open clock moving; otherwise no retry is ever sent
                    # even though every foreground frame is battle-classified
                    # (#6806).  The unchanged retry budget bounds a truly new battle.
                    return _unreadable_battle_frame(
                        screen, mem, cur, transition_screen='battle_context_mismatch')
                return []
        cur = None
    elif cur:
        cur.pop('successor_seen', None)
        cur.pop('entry_successor_seen', None)
        cur.pop('attack_successor_seen', None)
        cur.pop('unlocated_successor_seen', None)
        cur.pop('finished_replacement_seen', None)
        mem.pop('battle_seen', None)
        mem.pop('opening_menu_b_sent', None)
    if cur is None:
        # Fades dim the panel and can drop dakuten; open a battle record only
        # after two consecutive identical readings of both names.
        reading = [b.enemy, b.ally]
        from ..os_layer.roster import run_identity
        identity = run_identity(mem.get('_run_identity'))
        candidate = [identity, b.ally, b.enemy] if identity is not None else None
        critical_opening = False
        if mem.get('battle_seen') != reading:
            probe = {'ally': b.ally, 'enemy': b.enemy,
                     'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp}
            critical_opening = (not seeded_opening and type(b.ally_hp) is int
                                and 0 < b.ally_hp <= GENERAL_CRITICAL_RETREAT_HP
                                and _dying_with_egg(mem, probe))
            if not critical_opening:
                mem['battle_seen'] = reading
                mem['melee_opening_candidate'] = candidate
                if not seeded_opening:
                    _note_opening_panel(mem, b, screen)
                if (not seeded_opening and not mem.get('opening_menu_b_sent')
                        and _opening_b_preempt_wanted(mem, b)):
                    mem['opening_menu_b_sent'] = {
                        'reading': reading,
                        'issued_at': time.monotonic(),
                        'ally_hp': b.ally_hp,
                        'enemy_hp': b.enemy_hp,
                    }
                    evaluated_hp = _battle_start_ally_hp(mem, b.ally, b.ally_hp)[0]
                    _record(mem, 'battle_opening_b_preempt', enemy=b.enemy, ally=b.ally,
                            observed_metric={'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp,
                                             'ally_hp_evaluated': evaluated_hp},
                            reason='開幕1フレーム目の2回一致待ちを保ちつつ、低HP・不利局面のためメニュー開放Bを先行送信する')
                    return [pad('b')]
                return []
        cur = _open_battle_record(
            mem, b, screen.field_soldiers, identity=identity, candidate=candidate,
            critical_opening=critical_opening, seed_handoff=seed_handoff)
    if (b.enemy, b.ally) != (cur['enemy'], cur['ally']):
        return []            # faded/partial panel: keep the last clear reading
    cur['away'] = 0
    _clear_active_summon_state(cur)
    allied_egg_ended_now = _end_allied_egg_on_melee(mem, cur)
    # Keep the display projection on the same arithmetic as this observation:
    # consumed cards and the enemy-egg state must not stay at the opening
    # snapshot (#2364). This only rewrites cur['egg_plan']; it records nothing
    # new except the existing one-shot sortie mismatch.
    _egg_plan(mem, cur)
    _observe_clash_gauge(mem, cur, screen)
    _observe_defender(mem, cur)
    from . import okunote
    okunote.combat_return(screen, mem, cur)
    cur.pop('okunote_flow', None)  # the command finished; a later use is a new attempt
    if isinstance(cur.get('survival'), dict):
        cur['survival'].pop('egg_wait_timed_out', None)
    preempt_guard = cur.get('okunote_egg_preempt') or {}
    if preempt_guard.get('selected'):
        # A complete human-battle panel ends the menu episode. Keep the
        # one-lottery receipt, but never claim subsequent dialogue as pending.
        preempt_guard['stage'] = 'completed'
        preempt_guard.pop('close_pending', None)
        preempt_guard.pop('unread_ticks', None)
    _observe_unlocated_zero(mem, cur, b)
    _card_battle_reading(screen, cur, mem)
    terminal_panel = (b.enemy_hp == 0
                      or (b.ally_hp == 0 and not _ally_zero_unverified(cur)))
    if (allied_egg_ended_now and not terminal_panel
            and not cur.get('card_flow') and not cur.get('command_open_pending')
            and not _one_hit_lethal(cur) and not _hp1_resource_hold(cur)
            and _single_digit_eggless_melee_finish(mem, cur) is None):
        # Owner 2026-12-08: the boss egg keeps the general alive first, but the
        # carried boss kit belongs to the first general panel after that egg
        # stage ends.  Do not spend the short post-summon window re-entering
        # survival/resource probes; open the card row immediately and let the
        # ordinary card-flow bounds retry or settle the open.  The same panel's
        # measured one-hit/single-digit finishes still conserve the card.
        from .battle_menus import _boss_card_priority_cards, _egg_preempted_card_resume_candidates
        boss_cards = _boss_card_priority_cards(mem, cur)
        if boss_cards:
            card = boss_cards[0]
            rescue = cur.get('survival')
            if isinstance(rescue, dict):
                rescue['egg_pending'] = False
                rescue['egg_priority'] = False
            _begin_card_flow(mem, cur, {'card': card, 'stage': 'menu',
                                        'note': 'ボス戦の味方卵段階終了後に携行切り札を使用',
                                        'enemy_hp_at_open': b.enemy_hp,
                                        'enemy_soldiers_at_open': cur.get('enemy_soldiers'),
                                        'tactic_id': f"boss-after-egg:{cur.get('step')}:{card}"},
                             source='boss_after_egg')
            _record(mem, 'battle_card', **_card_actor_labels(cur), card=card, enemy=cur.get('enemy'),
                    enemy_hp=b.enemy_hp, ally_hp=b.ally_hp,
                    expected_metric='選択後の実使用告知と敵HP減少',
                    observed_metric={'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp,
                                     'cards_left': list(boss_cards[:6]),
                                     'trigger': 'ally_egg_ended'},
                    reason='ボス戦の味方卵段階が終了したため、白兵・救済確認より先に携行切り札を開く',
                    resulting_event='card_planned')
            return [pad('b')]
        resume_cards = _egg_preempted_card_resume_candidates(mem, cur)
        if resume_cards:
            card = resume_cards[0]
            pending = cur.pop('egg_preempted_card', {}) or {}
            rescue = cur.get('survival')
            if isinstance(rescue, dict):
                rescue['egg_pending'] = False
                rescue['egg_priority'] = False
            flow = {'card': card, 'stage': 'menu',
                    'note': pending.get('note') or '卵優先で中断した開幕切り札を卵段階終了後に再開',
                    'enemy_hp_at_open': b.enemy_hp,
                    'enemy_soldiers_at_open': cur.get('enemy_soldiers'),
                    'tactic_id': pending.get('tactic_id') or f"egg-preempt-resume:{cur.get('step')}:{card}"}
            for key in ('kit_step', 'egg_drop_only', 'egg_capture', 'egg_denial_lethal'):
                if key in pending:
                    flow[key] = pending[key]
            _begin_card_flow(mem, cur, flow, source='egg_preempt_resume')
            _record(mem, 'battle_card', **_card_actor_labels(cur), card=card, enemy=cur.get('enemy'),
                    enemy_hp=b.enemy_hp, ally_hp=b.ally_hp,
                    expected_metric='選択後の実使用告知と敵HP減少',
                    observed_metric={'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp,
                                     'trigger': 'ally_egg_ended',
                                     'resumed_after_egg_preempt': True},
                    reason='卵優先で中断した開幕切り札がまだ残っているため、味方卵段階の終了パネルで同じ札を再開する',
                    resulting_event='card_planned')
            return [pad('b')]
        if _post_egg_egg_recheck_needed(mem, cur):
            episode = int(cur.get('egg_selected') or 0)
            rechecks = int(cur.get('post_egg_egg_rechecks') or 0) + 1
            cur['post_egg_egg_recheck_episode'] = episode
            cur['post_egg_egg_rechecks'] = rechecks
            rescue = _survival_state(mem, cur)
            rescue['opens'] = int(rescue.get('opens') or 0) + 1
            rescue['pending_opens'] = int(rescue.get('pending_opens') or 0) + 1
            rescue['menu_ticks'] = 0
            _record(mem, 'battle_post_egg_egg_recheck', **_battle_labels(cur),
                    enemy=cur.get('enemy'), enemy_hp=b.enemy_hp, ally_hp=b.ally_hp,
                    observed_metric={'egg_selected': episode,
                                     'egg_white_seen': bool(cur.get('egg_white_seen')),
                                     'egg_uses': (mem.get('egg_uses') or {}).get(cur.get('ally')),
                                     'rechecks': rechecks,
                                     'limit': POST_EGG_EGG_RECHECK_LIMIT},
                    expected_metric='通常戦闘メニューで卵行の使用可否を実測',
                    reason='味方卵段階が終了し残卵の有無が未確定なため、白兵へ戻る前にこの卵episodeで一度だけ実メニューを確認する')
            return _human_menu_open(cur, 'survival', mem)
    flow = cur.get('card_flow')
    if isinstance(flow, dict):
        card = flow.get('card')
        selected = (flow.get('stage') == 'list'
                    and (flow.get('selection_planned') is True
                         or (isinstance(card, str) and card in (cur.get('cards_spend_retry') or []))))
        opening_hp = flow.get('enemy_hp_at_open')
        opening_soldiers = flow.get('enemy_soldiers_at_open')
        if selected and type(opening_hp) is int and type(b.enemy_hp) is int and b.enemy_hp < opening_hp:
            _confirm_card_effect(
                mem, cur, flow,
                observed={'evidence': 'enemy_hp_drop', 'enemy_hp_at_open': opening_hp,
                          'enemy_hp': b.enemy_hp},
                expected='敵HPの低下',
                reason='選択済み切り札の一覧待ち中に敵HP低下を実測したため、使用を確定して戦闘判断へ戻る')
        elif (selected and type(opening_soldiers) is int and type(cur.get('enemy_soldiers')) is int
              and cur.get('enemy_soldiers') < opening_soldiers):
            _confirm_card_effect(
                mem, cur, flow,
                observed={'evidence': 'enemy_soldiers_drop',
                          'enemy_soldiers_at_open': opening_soldiers,
                          'enemy_soldiers': cur.get('enemy_soldiers')},
                expected='敵の兵士数の減少',
                reason='選択済み切り札の一覧待ち中に敵兵士の減少を実測したため、使用を確定して戦闘判断へ戻る')
    cur['own_egg_zero_observed'] = _own_egg_empty(mem, cur)
    cur['own_egg_positive_observed'] = _own_egg_positive(mem, cur)
    from ..os_layer.roster import dirty_status
    dirty_status(mem, [cur.get('ally')])
    if b.enemy_hp is not None and cur.get('start_enemy_hp') is not None and b.enemy_hp < cur['start_enemy_hp']:
        cur['clashed'] = True
    if (_boss_tactics_allowed(mem, cur) and type(b.ally_hp) is int
            and type(cur.get('start_ally_hp')) is int and b.ally_hp < cur['start_ally_hp']):
        # The first clash can hurt only our general (g506 Queen 70 stays
        # unchanged while hero 66->55). Do not wait for an enemy HP drop
        # before starting the carried post-clash boss sequence.
        cur['clashed'] = True
    if b.enemy_hp == 0 or (b.ally_hp == 0 and not _ally_zero_unverified(cur)):
        if (cur.get('card_flow') or {}).get('stage') == 'menu':
            # A panel at zero is the end of the fight: drop the opening card
            # that has not reached the command menu yet instead of pushing B
            # after a resolution the chart cannot follow up on.
            _release_interrupted_card_flow(
                mem, cur, '選択済み・消費未確認のまま戦闘終了パネルへ進んだため中断')
        return []
    # The opening taunt can coexist with a complete HP panel. B is ignored
    # while it is visible, so do not spend any opening budget or pending wait.
    # Match only the reported phrase (including its typing prefix); other
    # dialogue and unread OCR do not establish this particular foreground.
    # The wait is bounded per stay: the counter restarts only after a complete
    # panel shows no taunt. At the cap the existing judgment runs again, so a
    # taunt that never leaves the OCR text cannot hold input forever.
    if (not cur.get('egg_battle') and not mem.get('egg_battle')
            and 'ここがおまえ' in screen.text.replace(' ', '').replace('\n', '')):
        waits = cur.get('opening_dialogue_waits', 0) + 1
        cur['opening_dialogue_waits'] = waits
        if waits == 1:
            _record(mem, 'battle_opening_dialogue_wait', **_battle_labels(cur),
                    observed_metric={'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp},
                    reason='敵の開始台詞を読めたため、消えるまで戦闘入力を保留')
        if waits <= OPENING_DIALOGUE_WAIT_LIMIT:
            return [{'type': 'wait', 'ms': 50}]
        if waits == OPENING_DIALOGUE_WAIT_LIMIT + 1:
            _record(mem, 'battle_opening_dialogue_exhausted', **_battle_labels(cur),
                    observed_metric={'waits': waits - 1, 'limit': OPENING_DIALOGUE_WAIT_LIMIT},
                    reason='開始台詞の保留が上限に達したため、既存の戦闘判断へ戻す')
    else:
        cur.pop('opening_dialogue_waits', None)
    if cur.get('event_duel') is True:
        # A monthly event duel has no command menu.  Cards/eggs/retreat all
        # begin with B, and the card planner can otherwise reuse a stale
        # sortie kit snapshot: in the g1342 Cassis duel the opening plan sent
        # B for eight seconds while どうし fell 90 -> 25, then he lost 0 -> 3.
        # Drop only an unopened menu flow and keep any already-announced use
        # unclassified; the duel itself must spend every controllable frame
        # on the clash A burst.
        flow = cur.get('card_flow')
        if flow:
            if flow.get('stage') == 'announce':
                _card_use_unclassified(mem, cur, '一騎打ちにコマンドメニューはなく、未確認の切り札使用を待てない')
            else:
                _release_interrupted_card_flow(
                    mem, cur, '選択済み・消費未確認のまま一騎打ちへ置き換わったため中断')
        return _melee_step(mem, cur)
    # Card selection and subsequent damage do not prove that the card hit:
    # the A input may not have reached the game, and melee also lowers HP.
    _observe_egg_drop_candidate(mem, cur)
    _card_damage_recheck_resources(mem, cur)
    egg_bait.observe_melee(screen, mem, cur)
    melee_followup = _card_melee_ready(mem, cur)
    # 卵奪取は今回の読み (HP未読フラグ・卵の観測) を反映した計画で判定する。
    egg_plan = _egg_plan(mem, cur)
    capture_tactics = _opening_capture_tactics(mem, cur, b.enemy, egg_plan)
    # Owner 2026-12-22: 卵持ちの敵を一撃で倒せる札は、倒れかけでも自軍の卵より先。
    # 同じメニューから選べ、倒せば敵の召喚も被弾も無くなる。
    denial_tactics = _opening_denial_tactics(mem, cur, b.enemy, egg_plan)
    # 未着手の間だけ最優先にする。開いた後や解放後は通常の救済判断へ戻す。
    capture_due = (bool(capture_tactics) and not cur.get('card_flow')
                   and capture_tactics[0]['tactic_id'] not in cur.get('tactics_done', []))
    denial_due = (bool(denial_tactics) and not cur.get('card_flow')
                  and denial_tactics[0]['tactic_id'] not in cur.get('tactics_done', []))
    if capture_due or denial_due:
        # 監視ごと終える。ローカル変数だけ落とすと、メニュー描画待ちの次の
        # 読みで白兵追撃が復活し、開いた奪取フローを未確認扱いで閉じる。
        cur.pop('card_melee_followup', None)
        melee_followup = False
    # An open B already in flight belongs to the command-open owner before
    # melee/resource policy. HP1 conservation and one-hit finish still close
    # the fully opened menu unused; letting those melee branches run first
    # only starves the pending clock without recording why (#6974).
    opening_wait = _command_open_wait(mem, cur, screen.kind)
    if opening_wait is not None:
        if opening_wait == COMMAND_OPEN_RETRY:
            return [pad('b')]
        if opening_wait == COMMAND_OPEN_CRITICAL_MELEE:
            _record(mem, 'battle_melee', **_battle_labels(cur),
                    enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'),
                    ally_hp=cur.get('ally_hp'),
                    observed_metric={'melee_balance': _melee_balance(cur),
                                     'screen': screen.kind},
                    melee_control_mode='critical_command_open_power_mash',
                    a_frames_sent=POWER_TAPS * 3,
                    reason='メニュー未確認のまま致死ペースの被弾が続くため、このフレームはBを再送せず白兵A連打で耐える')
            return _power_mash(mem, cur)
        return opening_wait
    # An eligible carried egg-drop card opens before an easy melee finish:
    # the owner's rule is unconditional once the enemy egg and max-HP
    # remainder are known. A prior selection is not a new opening. At enemy
    # HP1 outside a boss battle the 2026-11-25 conservation rule always wins:
    # no card, okunote or egg is spent, even when soldiers still stand.
    hold = _hp1_resource_hold(cur)
    single_digit_finish = _single_digit_eggless_melee_finish(mem, cur) is not None
    if _one_hit_lethal(cur) and (hold or not _egg_plan(mem, cur).get('dropper')):
        return _one_hit_finish_step(mem, cur)
    if hold:
        return _hp1_hold_step(mem, cur)
    if _egg_rescue_pending(cur):
        return [{'type': 'wait', 'ms': 50}]
    # The menu takes a few looks to draw; the flow keeps its turn until then.
    dropper_due = (_egg_lethal_flow(cur)
                   or (bool((cur.get('egg_plan') or {}).get('dropper') or capture_due or denial_due)
                       and not cur.get('card_flow')))
    if (not single_digit_finish and not dropper_due and not melee_followup
            and _general_egg_rescue_recheck(mem, cur)):
        return _human_menu_open(cur, 'survival', mem)
    if (not single_digit_finish and not dropper_due and not melee_followup
            and _egg_before_retreat(mem, cur)):
        from .battle_menus import _egg_drop_card_priority_pending
        card_flow = cur.get('card_flow') or {}
        active_card_path = bool(card_flow) and not card_flow.get('read_kit')
        if not (active_card_path and _egg_drop_card_priority_pending(mem, cur, include_card_flow=True)):
            if card_flow.get('stage') == 'announce':
                _card_use_unclassified(mem, cur, '危険HPで本人の卵を確認するため、未確認の切り札使用は未分類として保持')
            elif card_flow:
                _remember_egg_preempted_card(cur, card_flow)
                _release_interrupted_card_flow(
                    mem, cur, '選択済み・消費未確認のまま本人卵の救済確認へ置き換わったため中断')
            rescue = _survival_state(mem, cur)
            rescue.update(egg_priority=True, opens=rescue['opens'] + 1,
                          pending_opens=rescue.get('pending_opens', 0) + 1, menu_ticks=0)
            _record(mem, 'battle_egg_before_retreat', **_battle_labels(cur),
                    general=cur.get('ally'), enemy=cur.get('enemy'),
                    observed_metric={'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp'),
                                     'egg_uses': (mem.get('egg_uses') or {}).get(cur.get('ally')),
                                     'dying_with_egg': _dying_with_egg(mem, cur)},
                    reason='本人の卵残数が正数で未試行のため、退却より先に実メニューの召喚可否を確認')
            return _human_menu_open(cur, 'survival', mem)
    # #5157: do not wait for the old 40%-of-opening-HP/critical gate when a
    # measured losing trade has already consumed 30% and a real resource remains.
    if (not single_digit_finish and not dropper_due and not melee_followup
            and _early_resource_rescue_needed(mem, cur)):
        rescue = _survival_state(mem, cur)
        rescue['early_resource_triggered'] = True
        rescue['opens'] = int(rescue.get('opens') or 0) + 1
        rescue['pending_opens'] = int(rescue.get('pending_opens') or 0) + 1
        rescue['menu_ticks'] = 0
        hp, start = cur.get('ally_hp'), cur.get('start_ally_hp')
        _record(mem, 'battle_survival_early_resource', **_battle_labels(cur),
                general=cur.get('ally'), enemy=cur.get('enemy'),
                observed_metric={'ally_hp': hp, 'start_ally_hp': start,
                                 'hp_lost': start - hp,
                                 'remaining_tenths': hp * 10 // start,
                                 'threshold_remaining_tenths': 7,
                                 'melee_balance': _melee_balance(cur)},
                expected_metric='damage gateを通る実携行札または本人の正数卵',
                reason='白兵劣勢かつ開始HPから30%以上減少し、即死帯より前に実資源の救済メニューを確認')
        return _human_menu_open(cur, 'survival', mem)
    retreat = None if melee_followup or dropper_due else _hero_retreat_open(mem, cur)
    if retreat is not None:
        return retreat
    if (_critical_survival_needed(cur) and cur.get('side') == 'defense'
            and (cur.get('card_flow') or {}).get('stage') == 'announce'):
        # Defense has no retreat. An uncalibrated card-use receipt cannot
        # keep a critically wounded general waiting in live melee.
        _card_use_unclassified(mem, cur, '危険HPの防衛戦では未確認の使用告知を待たず、実救済メニューを確認')
        return [pad('b')]
    if cur.get('card_flow'):
        flow = cur['card_flow']
        if flow.get('read_kit'):
            # Open the command menu with bounded, spaced B retries; no
            # selection is ever made from a read-only kit flow.  B toggles the
            # menu, so consecutive presses cancel the open they wait for.
            # The read-only inspection also stays off the critical-open
            # shortcut and its card-use retry receipt: no consumption is
            # pending here, so only the conservative frame-spaced retry applies.
            retry_state = _read_kit_menu_open_retry_step(flow)
            if retry_state == 'wait':
                return []
            if retry_state == 'retry':
                return [pad('b')]
            _defense_kit_read_unread(mem, cur, 'コマンドメニューが開かないため上限')
            return [pad('b')]
        opening_hp = flow.get('enemy_hp_at_open')
        # g484: Queen 68->34 after selected クースカン, but two idle
        # observations before reopening B let the Queen summon. A measured
        # HP drop after selection is enough to continue an existing chain;
        # the uncalibrated consumption receipt remains unclassified.
        fast_chain = (flow.get('stage') == 'announce'
                      and flow.get('card') in cur.get('cards_selected', [])
                      and type(opening_hp) is int and type(b.enemy_hp) is int
                      and b.enemy_hp < opening_hp
                      and _boss_tactics_allowed(mem, cur)
                      and any(t.get('after_card') == flow.get('card')
                              and t.get('enemy') in (None, b.enemy)
                              and t.get('step') in (None, cur.get('step'))
                              for t in _tactics(mem, cur.get('step'))))
        if fast_chain or melee_followup:
            _card_use_unclassified(mem, cur, ('選択後の敵HP低下と白兵復帰を実測したため、使用告知は未確認のまま白兵で追撃'
                                             if melee_followup else
                                             '選択後の敵HP低下と白兵復帰を実測したため、使用告知は未確認のまま後続札へ進む'))
        else:
            stage = flow.get('stage')
            from . import battle_menus
            if (battle_menus._is_empty_card_list_text(screen)
                    or (stage != 'menu' and _card_picker_rows(screen))):
                # 実切り札一覧がHPパネルと併存して battle 分類のまま残る実画面
                # がある。空表示は札行を持たないので、行検出だけでは取りこぼす。
                return battle_menus.card_list_step(screen, mem)
            if stage in ('down', 'list'):
                # きりふだ行への確定から一覧の描画までは数観測掛かる。間の実
                # 戦闘パネルは白兵復帰ではなく開き途中なので有界に待つ
                # (g1190-local ch1: 描画途中の battle 観測2回でフローが閉じ、
                # 開いた一覧を selection_planned=False のまま捨てていた)。
                waits = int(flow.get('list_open_battle_waits') or 0) + 1
                flow['list_open_battle_waits'] = waits
                if waits >= CARD_LIST_OPEN_WAITS:
                    _card_use_unclassified(mem, cur, '切り札一覧が開かないまま白兵へ戻った')
                return []
            opening = stage == 'menu'
            if opening:
                # docich#6202: B toggles the command menu.  Firing the retry
                # on consecutive battle frames cancels the open that is still
                # drawing (measured B-to-menu latency up to ~5 s, #6213), so
                # the menu never appears and the confirmation wait burns the
                # rescue window of a fast lethal battle (g1502 2026-12-05
                # 01:42: B,B in the first two seconds, melee frame at the
                # selection press, death 15 s later with the card unused).
                # Wait out the draw window after each B before concluding the
                # press was not received.  A losing low-HP/burst-danger opening
                # gets one shorter timed retry first; otherwise the full window
                # itself consumes the rescue window (#6806).
                retry_state = _card_menu_open_retry_step(mem, cur, flow)
                if retry_state == 'wait':
                    return []
                if retry_state == 'retry':
                    return [pad('b')]
                _card_use_unclassified(mem, cur, '実使用告知を確認できないまま白兵戦へ復帰')
                return []
            waited, _since_b, _retries = _card_menu_open_retry_counters(flow, increment=True)
            if waited >= 2:
                _card_use_unclassified(mem, cur, '実使用告知を確認できないまま白兵戦へ復帰')
            return []
    if melee_followup:
        watch = cur['card_melee_followup']
        watch['bursts'] += 1
        _record(mem, 'battle_card_melee_followup', **_battle_labels(cur),
                observed_metric={'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp,
                                 'ally_soldiers': cur['ally_soldiers'], 'enemy_soldiers': cur['enemy_soldiers'],
                                 'bursts': watch['bursts'], 'limit': MELEE_HOLD_LIMIT,
                                 'effect_confirmation': 'unclassified'},
                reason='クースカン選択後の敵HP低下と健全な白兵優位を実測したため、保持予算内でA連打して追撃')
        return _power_mash(mem, cur)
    extra = [{'enemy': b.enemy, 'card': card, 'open': True, 'step': cur.get('step'),
              'note': '再攻撃の開幕切り札(チャート逸脱)'}
             for card in ([] if (mem.get('rare_card_kit') or {}).get(cur.get('step')) is not None
                          else _plan_region(mem).get('card_override', {}).get(cur.get('step')) or [])]
    # 元の並びはtactic ID用に保ち、実行順は成立する開幕卵落→
    # 再攻撃extra→チャート/強敵札（2026-11-06オーナー指定）。
    egg_plan = _egg_plan(mem, cur)
    # Owner 2026-11-25: 卵なし・敵卵あり、または戦闘力×残HP×残兵士の総合
    # スコアで劣勢なら、ピンチでなくても切り札で押し切る。卵落が成立する札は
    # 従来どおり最優先（この圧力より前）。
    if _egg_race_pressure(mem, cur):
        pressure_reason = '卵なし・敵に卵あり'
    elif _score_pressure(mem, cur):
        pressure_reason = '総合戦力で劣勢'
    else:
        pressure_reason = None
    pressure = pressure_reason is not None
    tactics = [] if cur.get('cards_empty_observed') else [
        *extra, *_tactics(mem, cur.get('step')),
        *_egg_drop_tactics(mem, cur, b.enemy, egg_plan),
        *_strong_card_tactics(mem, cur, b.enemy)]
    # チャート札の tactic ID (index) を動かさないよう末尾へ足し、順位で先頭にする。
    if not cur.get('cards_empty_observed'):
        tactics.extend(capture_tactics)
        tactics.extend(denial_tactics)
    tactics.extend(_carried_opening_tactics(mem, cur, tactics, pressure=pressure,
                                            pressure_reason=pressure_reason))
    tactics = [tactic for tactic in tactics
               if not (tactic.get('open')
                       and _reserved_dropper_useless_here(
                           mem, cur, tactic['card'], tactic.get('kit_step')))]
    # Even old chart/override tactics cannot spend a boss-only card on an ordinary foe.
    if not _boss_tactics_allowed(mem, cur):
        tactics = [t for t in tactics if t['card'] not in reference.BOSS_ONLY_CARDS]
    done = cur.setdefault('tactics_done', [])

    # Preserve original indexes (chart tactic IDs) while prioritizing egg drop.
    # The unverified default "use any carried card at the opening" (tactic id
    # 'd:') is a last resort: ranked above the strong-only tactic it opened
    # with the dropper and the carried strong card never fired against a strong
    # general (g1133 2026-11-04 16:00:50, キール vs マンゴスチン).
    # 通常キット (kit_policy) の注文だけ、未検証開幕戦術 (d:/carried:/pressure:)
    # の中を「現在致死 → 要回復時のエンジェリン → 制御札 → 統一優先順」で並べる。
    # marker 戦闘では d:/carried: を同一tier(2)に統合し、pressure: (egg_race) は
    # tier 1 を維持する。卵捕獲/卵落/extra/チャート/strong のtierは不変で、
    # marker 無し注文は従来の tier のみで完全不変。
    _normal_kit_order = _order_for_step(mem, cur.get('step')) or {}
    _normal_kit_battle = (_normal_kit_order.get('kit_policy') == 'normal_sortie'
                          and not _boss_tactics_allowed(mem, cur))
    _damage_context = _card_damage_context(mem, cur) if _normal_kit_battle else None
    _healing_needed = _card_healing_needed(mem, cur) if _normal_kit_battle else False
    _lethal_now_cache = {}
    _carry_priority_index = {c: i for i, c in enumerate(reference.CARRY_PRIORITY_CARDS)}

    def _lethal_now(card):
        if card not in _lethal_now_cache:
            _lethal_now_cache[card] = (
                reference.card_damage_estimate(card, **_damage_context).get('lethal') is True)
        return _lethal_now_cache[card]

    def _tactic_rank(item):
        index, tactic = item
        if tactic.get('egg_capture'):
            tier = -2                  # 卵を落とさせず拾う一撃が最優先
        elif tactic.get('egg_denial_lethal'):
            tier = -2                  # 卵持ちを一撃で倒す札も同じく最優先
        elif tactic.get('egg_drop_only'):
            tier = -1                  # any measured carried egg drop opens first
        elif index < len(extra):
            tier = 1                   # retry/override opener only after egg drop
        elif tactic.get('egg_race'):
            tier = 1                   # 卵なし・敵卵ありの押し込みも卵落の次
        elif str(tactic.get('tactic_id') or '').startswith('d:'):
            tier = 3                   # unverified default: only when nothing else is due
        else:
            tier = 2                   # verified chart tactic / strong card
        if not _normal_kit_battle:
            return tier
        if str(tactic.get('tactic_id') or '').startswith(('d:', 'carried:', 'pressure:')):
            # marker戦闘では d:/carried: を同一tier(2)で致死順に統合する
            # (従来は carried:=2 < d:=3 で制御札が常時先行し、致死札が開幕に回らない)。
            # pressure: は egg_race として従来どおり tier 1 を維持する。
            card = tactic.get('card')
            sub = (0 if _lethal_now(card) else 1,
                   0 if (_healing_needed and card == 'エンジェリン') else 1,
                   0 if card in CARD_CONTROL_SETUP else 1,
                   _carry_priority_index.get(card, len(_carry_priority_index)))
            return (1 if tactic.get('egg_race') else 2, 1, sub, index)
        return (tier, 0, (1, 1, 1, len(_carry_priority_index)), index)

    ordered = sorted(enumerate(tactics), key=_tactic_rank)
    egg_opening_preempt = _egg_opening_preempt(mem, cur)
    for index, tactic in ordered:
        if egg_opening_preempt and not tactic.get('egg_denial_lethal'):
            continue
        tid = tactic.get('tactic_id') or f"{'x' if index < len(extra) else 'c'}{index}:{tactic['card']}"
        if not _tactic_enemy_ok(tactic, b.enemy, cur) or tid in done:
            continue
        if tactic.get('step') and tactic['step'] != cur.get('step'):
            continue
        # A card consumed by the opening tactic cannot be spent again by the
        # later chart; another carried copy remains eligible.
        inventory = next((row for row in egg_plan.get('cards', [])
                          if row['name'] == tactic['card']), None)
        ledger_step = tactic.get('kit_step') or cur.get('step')
        consumed = [*(cur.get('cards_selected') or []),
                    *((mem.get('kit_spent') or {}).get(ledger_step) or [])]
        if (tactic['card'] in consumed and egg_plan.get('kit_known')
                and (inventory is None or inventory.get('available') == 0)):
            continue
        if (tactic.get('boss_only')
                and not _boss_tactics_allowed(mem, cur)):
            continue          # do not spend the boss kit in an unmeasured road fight
        strong_evidence = None
        if tactic.get('strong_only'):
            # Owner 2026-11-04: 切り札はピンチの救済ではなく、状況を有利にする
            # ために使う。不利でなくても、携行した強い札は開幕で使う。強い
            # 将軍かどうかは判断の根拠として記録するだけで、使用の条件にしない。
            _, strong_evidence = _strong_enemy(mem, cur)
        # No calibrated use receipt exists, so a selected-then-unclassified card
        # is the best evidence there is. Without chaining on it the charted boss
        # strategy never fires its second card (1-B1: クースカン→ノリウツール)
        # and the queen summons. The chain is recorded as a deviation.
        attempted = [*cur['cards_used'], *[card for card in (cur.get('cards_unclassified') or [])
                                          if card in cur.get('cards_selected', [])]]
        due = (tactic.get('open')
               or (tactic.get('when_hp_at_most') is not None and b.enemy_hp is not None
                   and b.enemy_hp <= tactic['when_hp_at_most'])
               or (tactic.get('after_clash') and cur.get('clashed'))
               or (tactic.get('after_card') and tactic['after_card'] in attempted))
        # Owner 2026-11-25: 卵なし・敵卵あり、または総合スコアで劣勢なら、
        # チャートのHP/激突の時期を待たずに携行札を開く。連鎖の後続
        # (after_card) は前札の実行を待つ。
        forced = bool(pressure and not due and not tactic.get('after_card')
                      and egg_plan.get('kit_known') and inventory is not None
                      and type(inventory.get('available')) is int
                      and inventory['available'] > 0)
        if forced:
            due = True
        if due:
            # A prior rejection may be retried only after the measured HP or
            # soldier counts change.  A planned card is not proof that it can
            # finish the enemy, and B is only an inventory inspection.
            refused = (cur.get('card_damage_refusals') or {}).get(tactic['card'])
            signature = _card_damage_key(mem, cur)
            # 奪取・開幕封じは最大HPで致死が分かるので、過去の札拒否の記録では止めない。
            if refused is not None and not (tactic.get('egg_capture')
                                            or tactic.get('egg_denial_lethal')) and (refused == signature
                    or (cur.get('card_damage_rescue_needed') and cur.get('card_damage_list_blocked')
                        and cur.get('card_damage_recheck_key') != signature)):
                continue  # both chart and survival retries share the recheck budget
            damage_gate = _card_damage_gate(mem, cur, tactic['card'])
            explicit_egg_tactic = (tactic.get('egg_capture') or tactic.get('egg_denial_lethal')
                                   or tactic.get('egg_drop_only'))
            conservation = (None if explicit_egg_tactic else
                            _card_advantage_conservation(mem, cur, tactic['card'], gate=damage_gate))
            if conservation is not None:
                held = cur.setdefault('card_advantage_conserved', {})
                if held.get(tactic['card']) != signature:
                    held[tactic['card']] = signature
                    _record(mem, 'battle_card_advantage_conserved', **_card_actor_labels(cur),
                            card=tactic['card'], enemy=b.enemy,
                            expected_metric='HP・戦闘力・兵数の実測優位が崩れること',
                            observed_metric={**conservation, 'card_damage_gate': damage_gate},
                            resulting_event='card_not_selected',
                            reason='実測でHP・戦闘力・兵数が圧倒的に優位なため、強い切り札を温存して白兵を継続')
                continue
            done.append(tid)
            chained_unconfirmed = (tactic.get('after_card')
                                   and tactic['after_card'] not in cur['cards_used']
                                   and tactic['after_card'] in (cur.get('cards_unclassified') or []))
            note = tactic['note']
            if forced:
                note = f"{note}（{pressure_reason}のため、チャートの時期を待たず使用）"
            if chained_unconfirmed:
                note = f"{note}（前札の実使用告知は未校正のため選択記録で連続使用）"
                if not cur.get('deviation_reason'):
                    cur['strategy_variant'] = 'after_card_unconfirmed'
                    cur['deviation_reason'] = '前の切り札の実使用告知が未校正のため、選択記録を根拠に連続使用を継続'
            _begin_card_flow(mem, cur, {'card': tactic['card'], 'stage': 'menu', 'note': note,
                                        'enemy_hp_at_open': b.enemy_hp, 'tactic_id': tid,
                                         'enemy_soldiers_at_open': cur.get('enemy_soldiers'),
                                         'egg_drop_only': bool(tactic.get('egg_drop_only')),
                                         **({'egg_capture': True} if tactic.get('egg_capture') else {}),
                                         **({'egg_denial_lethal': True} if tactic.get('egg_denial_lethal') else {}),
                                         'kit_source': egg_plan.get('kit_source'),
                                        **({'kit_step': tactic['kit_step']} if tactic.get('kit_step') else {})},
                             source='chart_tactic')
            # 卵落が最大HP合計の余りを超える札は、命中すれば敵の卵を落とす。
            # どの札が落ちさせても同じなので、チャート札も同じ根拠で監視する。
            drop_evidence = _egg_drop_evidence(cur, tactic['card'])
            if drop_evidence and not drop_evidence['drops']:
                drop_evidence = None
            _record(mem, 'battle_card', **_card_actor_labels(cur), card=tactic['card'], enemy=b.enemy,
                    enemy_hp=b.enemy_hp, ally_hp=b.ally_hp, reason=note,
                    expected_metric='選択後の実使用告知と敵HP減少',
                    observed_metric={'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp,
                                     'card_damage_gate': damage_gate},
                    **({'strong_enemy': strong_evidence} if strong_evidence is not None else {}),
                     **({'egg_capture': damage_gate.get('egg_capture')}
                        if tactic.get('egg_capture') else {}),
                     **({'egg_denial_lethal': tactic.get('egg_denial_evidence')}
                        if tactic.get('egg_denial_lethal') else {}),
                     **({'egg_race_pressure': True}
                       if (forced or tactic.get('egg_race')) and pressure_reason == '卵なし・敵に卵あり' else {}),
                    **({'card_pressure': pressure_reason} if pressure else {}),
                    **({'egg_drop': drop_evidence,
                        'egg_plan': {key: egg_plan.get(key) for key in
                                     ('threat', 'deny_opening_egg', 'id_sum', 'droppers',
                                      'dropper', 'max_hp_sum', 'kit_source',
                                      'remainder', 'egg_state')}}
                       if drop_evidence else {}),
                    resulting_event='card_planned')
            return [] if (cur.get('card_flow') or {}).pop('opening_b_reused', None) else [pad('b')]
    preempt = _defender_egg_open(mem, cur)
    if preempt is None:
        preempt = _defender_summon_open(mem, cur)
    if preempt is not None:
        return preempt
    if (_defender_last_resort(mem, cur)
            and not cur.get('okunote_last_resort_reopened')
            and not cur.get('okunote_last_resort_recorded')
            and (cur.get('survival') or {}).get('exhausted')):
        # An earlier healthy menu may have rejected the lottery. Recheck the
        # live menu once when later complete HP panels prove losing melee.
        cur['okunote_last_resort_reopened'] = True
        rescue = _survival_state(mem, cur)
        rescue['exhausted'] = False
        rescue['pending_opens'] = 0
        rescue['menu_ticks'] = 0
        _record(mem, 'battle_okunote_recheck', **_battle_labels(cur),
                observed_metric={'ally_hp': cur['ally_hp'], 'enemy_hp': cur['enemy_hp']},
                reason='先の使用不能メニューを確認後、押し負けが実測されたため一度だけ再確認')
        return [pad('b')]
    chain = _card_chain_needed(mem, cur)
    post_summon = _post_summon_rescue_rearm(mem, cur)
    if (not single_digit_finish
            and (_survival_needed(cur) or chain or post_summon)):
        rescue = _survival_state(mem, cur)
        chain_attempts = _card_chain_attempt_count(cur)
        if (chain and not cur.get('cards_empty_observed') and rescue.get('exhausted')
                and rescue.get('chain_rearmed_for') != chain_attempts):
            # docich#5998/#5987: 確定使用または選択済み・告知未確認の決着1件
            # ごとに一度だけ、使い切り判定を戻して次の携行札へ進める。
            # 決着数が増えない空振りでは戻らないため有限。
            rescue.update(exhausted=False, menu_ticks=0, pending_opens=0,
                          cards_exhausted=False)
            rescue['chain_rearmed_for'] = chain_attempts
            _record(mem, 'battle_card_chain_rearm', **_battle_labels(cur),
                    observed_metric={'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp'),
                                     'cards_used': len(cur.get('cards_used') or []),
                                     'cards_unclassified': len(cur.get('cards_unclassified') or []),
                                     'card_chain_attempts': chain_attempts,
                                     'cards_left': _carried_cards_left(mem, cur)[:6]},
                    reason='切り札の使用または選択済みの未確認決着が1件進んだため、残りの携行札へ有限の追加枠で連続使用を再開する')
        if (_critical_survival_needed(cur) and not rescue.get('critical_open_recheck')
                and not _egg_attempt_spent(rescue, cur.get('ally_hp'))
                and (rescue.get('exhausted') or rescue['opens'] >= 12
                     or rescue.get('pending_opens', 0) >= 3)):
            # g749 hero/Athena: three unacknowledged B requests exhausted
            # pending_opens at opens=3. That is also a failed opening budget,
            # so it must allow the existing single critical live inspection.
            rescue.update(critical_open_recheck=True, exhausted=False,
                          pending_opens=3, menu_ticks=0, opens=rescue['opens'] + 1)
            _record(mem, 'battle_survival_critical_recheck', **_battle_labels(cur),
                    observed_metric={'ally_hp': cur['ally_hp'], 'enemy_hp': cur['enemy_hp'],
                                     'open_attempt': rescue['opens']},
                    reason='救済メニューの未確認表示予算を使い切った後、危険HPで一度だけ再確認')
            return _human_menu_open(cur, 'survival', mem)  # one final live inspection
        conserving = (rescue.get('conserving_melee') is True
                      and _hold_melee_egg(mem, cur, set(rescue.get('conserved_labels') or ())))
        if ((cur.get('side') == 'defense' or rescue.get('cards_exhausted'))
                and _copycat_egg_hold(mem, cur) is not None):
            # A defence offers no card row and no おくのて while the egg is
            # usable, and an attacker's kit is spent: the menu holds nothing
            # this fight may choose yet.
            conserving = True
        if not conserving and _conserved_army_recheck(mem, cur):
            _record(mem, 'battle_conserved_army_recheck', **_battle_labels(cur),
                    observed_metric={'ally_hp': cur['ally_hp'], 'enemy_hp': cur['enemy_hp'],
                                     'ally_soldiers': cur.get('ally_soldiers'),
                                     'enemy_soldiers': cur.get('enemy_soldiers'),
                                     'observations': cur['conserved_army_recheck']['observations'],
                                     'limit': 2, 'army_advantage': 'unconfirmed'},
                    reason='実メニューで温存した健全な将軍の兵数が一時未読のため、旧兵数を使わず有限で再観測')
            return [{'type': 'wait', 'ms': 50}]
        if (not conserving and not rescue.get('exhausted') and rescue['opens'] < 12
                and rescue.get('pending_opens', 0) < 3):
            rescue['opens'] += 1
            rescue['pending_opens'] = rescue.get('pending_opens', 0) + 1
            rescue['menu_ticks'] = 0
            return _human_menu_open(cur, 'survival', mem)
    # #4456: a defense battle has no sortie kit. Read the real きりふだ list
    # once (bounded) before falling back to melee; existing rescue/retreat and
    # chart-card priorities above have already had their turn. No selection.
    kit_read = _defense_kit_read_open(mem, cur)
    if kit_read is not None:
        return kit_read
    opening_menu = _opening_resource_menu_open(mem, cur)
    if opening_menu is not None:
        return opening_menu
    return _melee_step(mem, cur)


def _hp1_hold_step(mem, cur):
    """Melee a non-boss HP1 enemy without spending a card, okunote or egg.

    Owner 2026-11-25: ボス戦以外では、相手のHPが1なら切り札や奥の手や卵を
    使わない. Enemy soldiers may still stand, so this deliberately has its own
    record instead of claiming ``battle_one_hit_finish``: the next push is
    not guaranteed to be the last one. The card flow is dropped before any
    list selection; an already-announced use stays unclassified.
    """
    flow = cur.get('card_flow')
    if flow:
        if flow.get('stage') == 'announce':
            _card_use_unclassified(
                mem, cur, '相手HP1で資源を使わないため、未確認の切り札使用告知は未分類のまま白兵へ戻る')
        else:
            _release_interrupted_card_flow(
                mem, cur, '選択済み・消費未確認のまま相手HP1の資源温存へ切り替わったため中断')
    cur['melee_holds'] = 0
    if not cur.get('hp1_hold'):
        cur['hp1_hold'] = True
        _record(mem, 'battle_hp1_resource_hold', **_battle_labels(cur),
                enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'), ally_hp=cur.get('ally_hp'),
                observed_metric={'enemy_hp': cur.get('enemy_hp'), 'ally_hp': cur.get('ally_hp'),
                                 'enemy_soldiers': cur.get('enemy_soldiers'), 'boss': False},
                reason='ボス戦以外で相手HPが1のため、切り札・奥の手・卵を使わず白兵で押し切る')
    return _power_mash(mem, cur)


def _one_hit_finish_step(mem, cur):
    """Push through a one-hit-lethal enemy; open no menu and hold no input."""
    flow = cur.get('card_flow')
    if flow:
        if flow.get('stage') == 'announce':
            _card_use_unclassified(mem, cur, '敵が一撃で倒れるため、未確認の切り札使用告知は未分類のまま白兵へ戻る')
        else:
            _release_interrupted_card_flow(
                mem, cur, '選択済み・消費未確認のまま一撃撃破の白兵へ切り替わったため中断')
    cur['melee_holds'] = 0
    if not cur.get('one_hit_finish'):
        cur['one_hit_finish'] = True
        _record(mem, 'battle_one_hit_finish', **_battle_labels(cur),
                enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'), ally_hp=cur.get('ally_hp'),
                observed_metric={'enemy_hp': cur.get('enemy_hp'), 'ally_hp': cur.get('ally_hp'),
                                 'wall_damage': EGG_WALL_DAMAGE},
                reason='敵HPが一撃で倒せる値のため、奥の手・卵・切り札を使わず白兵で押し切る')
    return _power_mash(mem, cur)


def _melee_step(mem, cur):
    side = cur.get('side')
    defense = True if side == 'defense' else False if side == 'attack' else None
    triggers = enemy_egg_triggers(cur.get('enemy'), player_castle_defense=defense)
    charted = _charted_melee(mem, cur)
    probing = cur.get('card_damage_rescue_needed') is True
    probe_ticks = max(int(cur.get('melee_holds') or 0),
                      int(cur.get('card_damage_probe_ticks') or 0) if probing else 0)
    holds = probe_ticks + (int(cur.get('card_damage_rechecks') or 0) if probing else 0)
    # The count bound cannot see the bleed: hold reads that stay under
    # MELEE_HOLD_LIMIT can still spend most of the fight's opening HP.
    start_hp, hp = cur.get('start_ally_hp'), cur.get('ally_hp')
    if type(start_hp) is int and type(hp) is int and hp > 0:
        hp_budget = max(MELEE_HP_HOLD_FLOOR, start_hp // MELEE_HP_HOLD_DIVISOR)
        hp_bled = start_hp - hp
    else:
        hp_budget = hp_bled = None      # fail closed to the count bound alone
    # Only a hold that is actually in charge can be cut by the budget; an
    # eggless, clash-free or charted melee already mashes regardless.
    hold_cut = (hp_bled is not None and hp_bled >= hp_budget
                and triggers.has_egg is not False and triggers.clash_position is not False
                and not charted)
    forced = (bool(cur.get('melee_forced')) or holds >= MELEE_HOLD_LIMIT
              or hold_cut)
    probe = probing and not forced
    # An unbounded hold is a passive death: after the bound the melee proceeds
    # for the rest of the fight even at the clash egg risk (the rescue already
    # had its chances).
    # There is no calibrated egg-loss receipt yet. A selected dropper plus
    # lower HP is only a candidate, including True flags saved by older bots.
    # The existing HP/count budgets still end a passive hold boundedly.
    duel = cur.get('event_duel') is True
    safe = (triggers.has_egg is False or triggers.clash_position is False
            or charted or forced or probe or duel)
    cur['melee_forced'] = forced
    # A probe is in `safe`, so melee_holds stays zero.  Only probe_ticks is
    # incremented below; inventory rechecks are not copied into either count.
    cur['melee_holds'] = 0 if safe else holds + 1
    if probe:
        cur['card_damage_probe_ticks'] = probe_ticks + 1
    if safe and not probe and not duel and _hero_losing_melee(cur):
        # Mashing a hero trade we are measurably losing ends the run: after
        # the hold budget the melee would push to HP 0 (g749 hero/Athena).
        # The command menu is the only way out of a defense, so reopen it
        # while its result is still unobserved, bounded per fight.  A monthly
        # event duel has no B menu at all, so this recheck must not displace
        # its A input there.
        rescue = _survival_state(mem, cur)
        reopens = int(rescue.get('hero_reopens') or 0)
        # 選択したが召喚が成立しなかった試行は #5143/#5144 の試行予算で判定し、
        # egg_attempted フラグだけでは再開を閉じない。選択直後の暗転待ち
        # (egg_pending) の間は開き直さない。
        if (rescue.get('menu_ticks', 0) == 0 and not _egg_attempt_spent(rescue, hp) and not rescue.get('egg_pending')
                and not rescue.get('critical_open_recheck')
                and not cur.get('command_open_pending')
                and reopens < HERO_SURVIVAL_REOPEN_LIMIT):
            rescue.update(hero_reopens=reopens + 1, exhausted=False,
                          pending_opens=0, menu_ticks=0)
            _record(mem, 'battle_hero_survival_recheck', **_battle_labels(cur),
                    enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'),
                    ally_hp=cur.get('ally_hp'),
                    observed_metric={'melee_balance': _melee_balance(cur),
                                     'episode': reopens + 1, 'limit': HERO_SURVIVAL_REOPEN_LIMIT,
                                     'egg_attempts': rescue.get('egg_attempts'),
                                     'ally_hp_bled': ((start_hp - hp)
                                                      if type(start_hp) is int and type(hp) is int
                                                      else None),
                                     'enemy_hp': cur.get('enemy_hp'),
                                     'enemy_opening_hp': cur.get('start_enemy_hp')},
                    reason='主人公だけが押し負けている白兵のため、未確認の戦闘メニューを再び開いて卵・切り札を探す')
            return _human_menu_open(cur, 'survival', mem)
    mode = 'card_damage_probe' if probe else 'power_mash' if safe else 'egg_safe_hold'
    egg_window = _defender_egg_window(mem, cur)
    # Owner 2026-11-22: a monthly duel is always accepted (a betrayal event can
    # start one anyway).  The blue window exists only in the chapter-1
    # tutorial; later the red bar instead dims briefly.  When that dim is on
    # screen, press inside it; otherwise keep a denser released burst across
    # the whole 500 ms melee observation so the short window is not missed.
    ally_gauge = (cur.get('clash_gauge') or {}).get('ally')
    duel_dim = isinstance(ally_gauge, dict) and ally_gauge.get('state') == 'dim'
    if duel:
        taps = DUEL_DIM_TAPS if duel_dim else DUEL_POWER_TAPS
        frames = DUEL_POWER_FRAMES
        wait_ms = DUEL_POWER_WAIT_MS
    else:
        taps = 1 if probe or egg_window and egg_window['short_burst'] else POWER_TAPS
        frames = 3
        wait_ms = 50
    actions = _power_mash(mem, cur, taps=taps, frames=frames, wait_ms=wait_ms) if safe else []
    # Per returned action batch, not just the first use in a fight. These are
    # requested A frames; the executor's fence/delivery result remains separate.
    _record(mem, 'battle_melee', **_battle_labels(cur),
            enemy=cur.get('enemy'), enemy_hp=cur.get('enemy_hp'), ally_hp=cur.get('ally_hp'),
            observed_metric={'melee_balance': _melee_balance(cur)},
            egg_risk_flags=asdict(triggers), melee_control_mode=mode,
            enemy_egg_dropped=None,
            enemy_egg_drop_expected=cur.get('enemy_egg_drop_expected') is True,
            a_frames_sent=taps * frames if safe else 0,
            clash_gauge=cur.get('clash_gauge'),
            duel_gauge_dim=duel_dim if duel else None,
            **({'defender_egg_window': egg_window} if egg_window else {}),
            hold_hp_budget=hp_budget, hold_hp_bled=hp_bled,
            reason=('札での撃破を未保証のため、保持予算内の短い入力で実HP・兵数を再観測' if probe
                    else '月一イベントの一騎打ちは保留せず、ぶつかり合いの青ゲージでA連打' if duel
                    else 'チャートのぶつかり合いに向けて押し込む' if charted
                    else '保持中のHP劣化が予算に達したため押し込む' if hold_cut
                    else '卵の激突リスクの保留上限に達したため押し込む' if holds >= MELEE_HOLD_LIMIT
                    else '保持の打ち切り後はこの戦闘を通しで押し込む' if forced
                    else '卵の激突判定なし' if safe
                    else '卵の激突リスクあり・戦線位置未校正のため入力保留'))
    return actions


# Short, released A bursts cover the POWER window without relying on an old
# screenshot to time its leading edge. Reobserve after 400 ms of planned input;
# card/egg menus still use their own policies. Six taps without release waits
# lost the isolated RetroArch tutorial, despite winning a frame-stepped replay.
POWER_TAPS = 4
# A duel can end the run: spread released A presses across the 500 ms melee
# observation, and press once immediately when the red bar's dim window is on
# screen.  The ordinary 4-tap burst spends most of the interval idle and can
# miss a short window.
DUEL_POWER_TAPS = 6
DUEL_DIM_TAPS = 1
DUEL_POWER_FRAMES = 3          # 50 ms press; pad() takes frames, not ms
DUEL_POWER_WAIT_MS = 30


def _power_mash(mem, cur, *, taps=POWER_TAPS, frames=3, wait_ms=50):
    if not cur.get('power_mash'):
        cur['power_mash'] = True
        _record(mem, 'battle_power', **_battle_labels(cur),
                expected_metric={'taps': taps, 'frames': frames,
                                 'hold_ms': max(16, round(frames * 1000 / 60)),
                                 'release_ms': wait_ms},
                observed_metric={'enemy_hp': cur.get('enemy_hp'), 'ally_hp': cur.get('ally_hp')},
                reason='白兵のぶつかり合いで押し負けないようA連打で踏ん張る')
    # xdotool's keyup/next keydown can fall between emulator polls. An
    # explicit release is necessary for distinct presses, not a hold.
    return [action for _ in range(taps)
            for action in (pad('a', frames), {'type': 'wait', 'ms': wait_ms})]


DUEL_DECLINE_FAREWELL = 'しつれいつかまつる'
DUEL_EVENT_CLEAN_KINDS = frozenset({'month_menu', 'map', 'map_target', 'world_map'})


def note_duel_event(screen, mem):
    flat = ''.join((screen.text or '').split())
    if DUEL_DECLINE_FAREWELL in flat:
        mem.pop('duel_event', None)
        mem.pop('duel_guard', None)
        return
    if (screen.kind in DUEL_EVENT_CLEAN_KINDS
            and (screen.kind != 'month_menu' or getattr(screen, 'hand', None) is not None)
            and not any(tok in flat for tok in DUEL_EVENT_TOKENS)):
        mem.pop('duel_event', None)
        mem.pop('duel_guard', None)
        return
    if not (flat and any(tok in flat for tok in DUEL_EVENT_TOKENS)):
        return
    raw_tick = mem.get('tick')
    tick = raw_tick if type(raw_tick) is int and raw_tick >= 0 else 0
    betrayal = 'うらぎ' in flat
    identity = run_identity(mem.get('_run_identity'))
    chapter = mem.get('chapter')
    opponent = None if betrayal else _duel_named_opponent(screen)
    opponent_tick = tick if opponent is not None else None
    if opponent is None and not betrayal:
        prev = mem.get('duel_event')
        if (isinstance(prev, dict) and not prev.get('betrayal')
                and isinstance(prev.get('opponent'), str)
                and prev.get('chapter') == chapter
                and prev.get('identity') == identity):
            prev_tick = prev.get('opponent_tick', prev.get('tick'))
            if type(prev_tick) is int and 0 <= tick - prev_tick <= DUEL_EVENT_WINDOW:
                opponent = prev['opponent']
                opponent_tick = prev_tick
    event = {'tick': tick, 'text': flat[-40:], 'chapter': chapter, 'identity': identity}
    if betrayal:
        event['betrayal'] = True
    if opponent is not None:
        event['opponent'] = opponent
        event['opponent_tick'] = opponent_tick
    mem['duel_event'] = event


def _card_flow_has_selection(cur, card_flow):
    card = card_flow.get('card')
    return bool(card_flow.get('selection_planned')) or (
        isinstance(card, str) and card in (cur.get('cards_selected') or []))


def _retreat_waits_for_card_path(cur):
    """Let an already bounded card path finish before opening the retreat row.

    The card flow itself has the menu/list/announce bounds, a failed opening
    retry uses CARD_OPEN_ATTEMPTS, and a damage-gate recheck uses the survival
    menu's existing opens/cards_checked bounds.  The immediate-loss floor is
    the only exception: waiting there reproduces g460.
    """
    if _retreat_immediate_loss(cur):
        return False
    card_flow = cur.get('card_flow') or {}
    if card_flow:
        selected = _card_flow_has_selection(cur, card_flow)
        if not selected:
            return True
        # docich#5799: an announce retry resets selection_planned and returns
        # the flow to list/menu/down, but the card is still a bounded
        # selection whose consumption receipt is unresolved.  Above the
        # critical retreat HP (or while HP is unread) let that existing,
        # bounded card path finish instead of superseding it with retreat.
        hp = cur.get('ally_hp')
        if type(hp) is not int or hp > GENERAL_CRITICAL_RETREAT_HP:
            return True
    retry = cur.get('card_open_retry_pending')
    if isinstance(retry, dict):
        waits = int(retry.get('waits') or 0)
        if waits < CARD_OPEN_ATTEMPTS:
            retry['waits'] = waits + 1
            return True
        cur.pop('card_open_retry_pending', None)
    if (cur.get('card_damage_rescue_needed') is not True
            or not isinstance(cur.get('card_damage_list_blocked'), dict)):
        return False
    rescue = cur.get('survival') or {}
    if rescue.get('exhausted') or rescue.get('cards_exhausted'):
        return False
    return (int(rescue.get('opens') or 0) < 12
            and int(rescue.get('pending_opens') or 0) < 3
            and int(rescue.get('cards_checked') or 0) < CARD_SPEND_ATTEMPT_LIMIT)


def _hero_retreat_open(mem, cur):
    if cur.get('event_duel'):
        return None
    if _single_digit_eggless_melee_finish(mem, cur) is not None:
        return None
    if not (egg_bait.retreat_due(mem, cur) or _hero_retreat_needed(cur)):
        return None
    if cur.get('side') == 'defense':
        # docich#5177 (owner 2026-11-23): a castle defense has no retreat row,
        # but the general's own egg is still usable. Open the survival menu
        # while the danger is real instead of fighting to zero with eggs left.
        if not _egg_before_retreat(mem, cur):
            return None
        rescue = _survival_state(mem, cur)
        if (int(rescue.get('opens') or 0) >= 12
                or int(rescue.get('pending_opens') or 0) >= 3):
            return None
        rescue.update(opens=rescue['opens'] + 1,
                      pending_opens=rescue.get('pending_opens', 0) + 1,
                      menu_ticks=0)
        _record(mem, 'battle_defense_egg_rescue', **_battle_labels(cur),
                general=cur.get('ally'), enemy=cur.get('enemy'),
                observed_metric={'ally_hp': cur.get('ally_hp'),
                                 'enemy_hp': cur.get('enemy_hp'),
                                 'egg_attempts': rescue.get('egg_attempts')},
                reason='防衛戦は退却できないため、危険時に卵の救済メニューを先に開く')
        return _human_menu_open(cur, 'survival', mem)
    if not retreat_allowed_general(cur.get('ally')):
        # Ordinary or weak generals must not open a retreat menu they cannot
        # use; eggs, cards and おくのて stay with the survival path.
        return None
    if _critical_safe_card(mem, cur, cur.get('survival') or {}, for_retreat=True):
        return None
    if _egg_before_retreat(mem, cur):
        return None
    if _retreat_waits_for_card_path(cur):
        return None
    flow = cur.get('hero_retreat') or {}
    if flow.get('unavailable') or flow.get('exhausted') or flow.get('opens', 0) >= 3:
        return None
    card_flow = cur.get('card_flow') or {}
    if card_flow.get('stage') == 'announce':
        # Preserve a selected card's receipt while HP is above the critical
        # threshold. Unknown card use stays unknown; survival takes
        # precedence over continuing that selection.
        hp = cur.get('ally_hp')
        if type(hp) is not int or hp > GENERAL_CRITICAL_RETREAT_HP:
            return None
        # docich#4999 (owner 2026-11-22): spend the card before retreating.
        # A committed selection keeps its bounded announce lifecycle for up
        # to RETREAT_CARD_GRACE_LIMIT battle observations instead of an
        # instant preemption. The g460 counterweight stays: below
        # RETREAT_RESOURCE_FLOOR_HP, or once the grace is spent, the wait is
        # cut and the retreat preempts (24 -> 12 -> 0 while stuck in card
        # menus). Unknown card use stays unknown.
        if (card_flow.get('selection_planned') and not _retreat_immediate_loss(cur)
                and int(cur.get('retreat_card_grace') or 0) < RETREAT_CARD_GRACE_LIMIT):
            cur['retreat_card_grace'] = int(cur.get('retreat_card_grace') or 0) + 1
            if cur['retreat_card_grace'] == 1:
                _record(mem, 'battle_retreat_card_wait', **_battle_labels(cur),
                        general=cur.get('ally'), enemy=cur.get('enemy'),
                        card=card_flow.get('card'),
                        observed_metric={'ally_hp': hp, 'enemy_hp': cur.get('enemy_hp'),
                                         'grace_limit': RETREAT_CARD_GRACE_LIMIT},
                        reason='選択済み切り札の有界な使用確認を待ってから退却する (#4999)')
            return None
        pending_card = card_flow.get('card')
        _card_use_unclassified(mem, cur, '危険HPに達したため未確認の切り札を保留し、退却を優先')
        _record(mem, 'battle_retreat_preempted_card', **_battle_labels(cur),
                general=cur.get('ally'), enemy=cur.get('enemy'), card=pending_card,
                observed_metric={'ally_hp': hp, 'enemy_hp': cur.get('enemy_hp'),
                                 'card_confirmation': 'unclassified',
                                 'cards_selected': cur.get('cards_selected', []),
                                 'cards_used': cur.get('cards_used', []),
                                 # docich#5192/#5194: export the unclassified
                                 # selection so the audit's cards_unconfirmed_only
                                 # downgrade fires on the retreat path too. #5158/
                                 # #5181 covered only the loss (battle_result) path.
                                 'cards_unclassified': cur.get('cards_unclassified', [])},
                resulting_event='retreat_preempted_card_use',
                reason='切り札の使用確認を待つ間に将軍を失わず、主人公の敗北も避けるため退却を優先')
    elif (_card_flow_has_selection(cur, card_flow)
            and not _retreat_immediate_loss(cur)
            and int(cur.get('retreat_card_grace') or 0) < RETREAT_CARD_GRACE_LIMIT):
        # docich#5799: an announce retry resets the stage/selection flag, but
        # it is still the same bounded selection.  Give that non-announce
        # flow the same critical-HP grace instead of preempting it at once.
        cur['retreat_card_grace'] = int(cur.get('retreat_card_grace') or 0) + 1
        if cur['retreat_card_grace'] == 1:
            _record(mem, 'battle_retreat_card_wait', **_battle_labels(cur),
                    general=cur.get('ally'), enemy=cur.get('enemy'),
                    card=card_flow.get('card'),
                    observed_metric={'ally_hp': cur.get('ally_hp'),
                                     'enemy_hp': cur.get('enemy_hp'),
                                     'grace_limit': RETREAT_CARD_GRACE_LIMIT,
                                     'stage': card_flow.get('stage')},
                    reason='選択済み切り札の有界な再試行・使用確認を待ってから退却する (#5799)')
        return None
    elif (not _retreat_immediate_loss(cur) and _retreat_cards_to_spend(cur)):
        # docich#4999: selected-but-unconfirmed cards get one bounded spend
        # retry through the survival menu before the retreat menu opens.
        # The same opens/pending_opens bounds as the egg path apply.
        rescue = _survival_state(mem, cur)
        if int(rescue.get('opens') or 0) < 12 and int(rescue.get('pending_opens') or 0) < 3:
            rescue.update(opens=rescue['opens'] + 1,
                          pending_opens=rescue.get('pending_opens', 0) + 1,
                          menu_ticks=0)
            _record(mem, 'battle_cards_before_retreat', **_battle_labels(cur),
                    general=cur.get('ally'), enemy=cur.get('enemy'),
                    observed_metric={'ally_hp': cur.get('ally_hp'),
                                     'enemy_hp': cur.get('enemy_hp'),
                                     'cards_selected': cur.get('cards_selected', []),
                                     'cards_used': cur.get('cards_used', []),
                                     'cards_unclassified': cur.get('cards_unclassified', [])},
                    reason='使用未確認の切り札が残るため、退却より先に救済メニューで1回だけ使用を試行 (#4999)')
            return _human_menu_open(cur, 'survival', mem)
    if (cur.get('retreat_banned_noted')
            and (cur.get('survival') or {}).get('exhausted')
            and int((cur.get('hero_retreat') or {}).get('opens') or 0) > 0):
        return None
    flow = cur.setdefault('hero_retreat', {})
    flow['opens'] = flow.get('opens', 0) + 1
    interrupted_card_flow = cur.get('card_flow') or {}
    selected_interrupted = (isinstance(interrupted_card_flow.get('card'), str)
                            and interrupted_card_flow.get('card') in (cur.get('cards_selected') or []))
    pending_card = interrupted_card_flow.get('card') if selected_interrupted else None
    if selected_interrupted:
        _release_interrupted_card_flow(
            mem, cur, '選択済み・消費未確認のまま退却確認へ置き換わったため中断')
        _record(mem, 'battle_retreat_preempted_card', **_battle_labels(cur),
                general=cur.get('ally'), enemy=cur.get('enemy'), card=pending_card,
                observed_metric={'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp'),
                                 'card_confirmation': 'unclassified',
                                 'selected_interrupted': True,
                                 'cards_selected': cur.get('cards_selected', []),
                                 'cards_used': cur.get('cards_used', []),
                                 'cards_unclassified': cur.get('cards_unclassified', [])},
                resulting_event='retreat_preempted_card_use',
                reason='選択済み・消費未確認の切り札 flow を抱えたまま退却を優先')
    else:
        _release_interrupted_card_flow(
            mem, cur, '選択済み・消費未確認のまま退却確認へ置き換わったため中断')
    _record(mem, 'battle_hero_retreat_open', **_battle_labels(cur),
            general=cur.get('ally'), enemy=cur.get('enemy'),
            castle=cur.get('castle'), side=cur.get('side'),
            observed_metric={'ally_hp': cur['ally_hp'], 'enemy_hp': cur['enemy_hp'],
                             'start_ally_hp': cur.get('start_ally_hp'),
                             'egg_uses': (mem.get('egg_uses') or {}).get(cur.get('ally')),
                             'cards_selected': cur.get('cards_selected', []),
                             'cards_used': cur.get('cards_used', []),
                             'cards_unclassified': cur.get('cards_unclassified', []),
                             'card_pending': (cur.get('card_flow') or {}).get('card')
                             if isinstance(cur.get('card_flow'), dict) else None,
                             'melee_balance': _melee_balance(cur),
                             'retreat_assessment': dict(cur.get('retreat_assessment') or {})},
            reason='主人公または強い将軍の敗北を避けるため退却の可否を確認')
    return _human_menu_open(cur, 'retreat', mem)


def _defender_summon_open(mem, cur):
    window = _defender_summon_preempt(mem, cur)
    if not window:
        return None
    guard = cur.setdefault('okunote_summon_preempt', {'opens': 0})
    if guard['opens'] >= DEFENDER_SUMMON_OPEN_LIMIT:
        guard['exhausted'] = True
        _record(mem, 'battle_okunote_summon_open_failed', **_battle_labels(cur),
                observed_metric=window,
                reason='敵召喚への奥の手メニューを有限回試したが確認できず、入力を止めず既存戦闘へ戻る')
        return None
    guard.update(opens=guard['opens'] + 1, reason=window['reason'], stage='opening')
    _record(mem, 'battle_okunote_summon_open', **_battle_labels(cur),
            observed_metric={**window, 'open_attempt': guard['opens']},
            expected_metric='実メニューの奥の手と現在カーソルを確認して選択',
            reason='敵の召喚獣が出ていて味方の卵・札が使えないため、連打を止めて奥の手を確認する')
    return _human_menu_open(cur, 'defender_summon', mem)


def _defender_egg_open(mem, cur):
    window = _defender_egg_window(mem, cur)
    if not window or not window['due']:
        return None
    guard = cur.setdefault('okunote_egg_preempt', {'opens': 0})
    if guard['opens'] >= DEFENDER_EGG_OPEN_LIMIT:
        guard['exhausted'] = True
        _record(mem, 'battle_okunote_egg_open_failed', **_battle_labels(cur),
                observed_metric=window,
                reason='召喚前の奥の手メニューを有限回試したが確認できず、入力を止めず既存戦闘へ戻る')
        return None
    guard.update(opens=guard['opens'] + 1, reason=window['reason'], stage='opening')
    _record(mem, 'battle_okunote_egg_open', **_battle_labels(cur),
            observed_metric={**window, 'open_attempt': guard['opens']},
            expected_metric='実メニューの奥の手と現在カーソルを確認して選択',
            reason='味方の卵・札が使えず敵の召喚危険が目前のため、連打を止めて奥の手を確認する')
    return _human_menu_open(cur, 'defender_egg', mem)


def _defense_kit_read_open(mem, cur):
    """#4456: open the real きりふだ list once, bounded, for a defense kit.

    Uses the existing card_flow menu-open path (and the existing defense open
    budget); no parallel menu mechanism and no selection/consumption. The read
    itself is done by battle_menus.card_list_step.
    """
    window = _defense_kit_read_window(mem, cur)
    if not window or not window['due']:
        return None
    guard = cur.setdefault('defense_egg_kit_read', {'opens': 0})
    if guard.get('exhausted') or guard.get('read_done'):
        return None
    if guard['opens'] >= DEFENDER_EGG_OPEN_LIMIT:
        guard['exhausted'] = True
        _record(mem, 'battle_defense_kit_read_failed', **_battle_labels(cur),
                observed_metric={**window, 'open_attempt': guard['opens'],
                                 'limit': DEFENDER_EGG_OPEN_LIMIT},
                reason='防衛の実切り札一覧を有限回試したが読めず、kit_unknown のまま fail-closed で戻る')
        return None
    guard['opens'] += 1
    # A read-only flow: card is None, so no tactic/list selection can consume a
    # card. The existing card_flow branch sends the bounded B to open the menu.
    _begin_card_flow(mem, cur, {'card': None, 'stage': 'menu', 'read_kit': True,
                                'enemy_hp_at_open': cur.get('enemy_hp')},
                     source='defense_kit_read')
    _record(mem, 'battle_defense_kit_read_open', **_battle_labels(cur),
            observed_metric={**window, 'open_attempt': guard['opens'],
                             'limit': DEFENDER_EGG_OPEN_LIMIT},
            expected_metric='実切り札一覧の札名を読む（選択・消費なし）',
            reason='防衛戦の開幕卵落は携行不明のため、実メニューの札名を有界で読む')
    return [] if (cur.get('card_flow') or {}).pop('opening_b_reused', None) else [pad('b')]


def _opening_resource_menu_open(mem, cur):
    """#5959: bounded opening menu inspection for a wounded resource holder.

    The judgment window only opens while the enemy still shows its opening
    HP, so the B lands before our first melee damage. The survival dict is
    created here so battle_menu_step's existing ``cur.get('survival')`` route
    owns the observed menu (egg/cards/conserve) instead of the plain attack
    box; resource selection and its bounds stay with that existing path.
    """
    window = _opening_resource_menu(mem, cur)
    if window is None:
        return None
    guard = cur.setdefault('opening_resource_menu', {'opens': 0})
    opens = guard.get('opens')
    if (guard.get('exhausted') or type(opens) is not int
            or opens < 0 or opens >= OPENING_RESOURCE_MENU_LIMIT):
        return None
    guard['opens'] = opens + 1
    if guard['opens'] >= OPENING_RESOURCE_MENU_LIMIT:
        guard['exhausted'] = True
    rescue = _survival_state(mem, cur)
    if not isinstance(rescue, dict):
        return None
    rescue['opens'] = int(rescue.get('opens') or 0) + 1
    rescue['pending_opens'] = int(rescue.get('pending_opens') or 0) + 1
    rescue['menu_ticks'] = 0
    _record(mem, 'battle_opening_resource_menu', **_battle_labels(cur),
            general=cur.get('ally'), enemy=cur.get('enemy'),
            castle=cur.get('castle'), side=cur.get('side'),
            observed_metric={**window, 'open_attempt': guard['opens'],
                             'limit': OPENING_RESOURCE_MENU_LIMIT},
            expected_metric='実メニューで卵・切り札の使用可否を確認',
            reason='戦闘開始時に低HPの将軍が卵・切り札を所持するため、敵へダメージを与える前に救済メニューを開く')
    return _human_menu_open(cur, 'survival', mem)


def _defense_summon_without_okunote(mem, cur):
    """owner 2026-11-26: 自城の防御戦・敵召喚獣あり・卵なし・おくのて未使用か。

    自城では切り札が使えないため、この状況で おくのて を選ばないと
    資源なしで押し切られる。issue 側（fault_issue）がこの証拠を拾う。
    """
    if not isinstance(cur, dict) or cur.get('side') != 'defense':
        return False
    if not (cur.get('enemy_summon_observed') or cur.get('card_summon_observed')):
        return False
    uses = ((mem or {}).get('egg_uses') or {}).get(cur.get('ally'))
    egg_empty = bool(cur.get('summon_egg_unavailable')) or uses == 0
    if not egg_empty:
        return False
    guard = cur.get('okunote_summon_preempt') or cur.get('okunote_egg_preempt') or {}
    return not (guard.get('selected') or cur.get('okunote_draws'))


def _egg_available_unused(mem, cur):
    """owner 2026-11-26: 実測で「使える卵」があったのに卵戦に入らず終わったか。

    The white-row latch is the measured availability, and ``egg_selected`` is
    the measured use. A selection makes the remaining egg evidence irrelevant
    even when the summon panel later resets ``egg_battle``; a melee-only
    summon is a deliberate no-egg battle. ``own_egg_positive_observed`` comes
    from the count ledger, so in a summon battle it only counts when the same
    battle also observed a white row. ``mem['_records']`` is not read: the
    orchestrator clears it every frame, so scanning it was unreliable.
    """
    if not isinstance(cur, dict):
        return False
    predecessor_egg = (cur.get('predecessor_egg_evidence')
                       if isinstance(cur.get('predecessor_egg_evidence'), dict) else {})
    ally = cur.get('ally')
    if ally and observed_uses((mem.get('egg_uses') or {}).get(ally)) == 0:
        return False
    if cur.get('egg_melee_only'):
        return False
    unavailable = (cur.get('egg_menu_unavailable_seen') is True
                   or cur.get('summon_egg_unavailable') is True)
    white_available = bool(cur.get('egg_white_seen')) and not unavailable
    selected = cur.get('egg_selected')
    if type(selected) is int and selected > 0:
        return white_available
    if white_available:
        return True
    if unavailable:
        return False
    # ``own_egg_positive_observed`` is derived from the per-general count
    # ledger, not from a white row. In a summon battle the command menu is the
    # place that measures availability; without a white-row observation the
    # ledger alone must not turn the battle into a measured leftover. Match the
    # summon evidence the battle_result metric records (the flag can be reset
    # by a panel re-read, so egg_summon_seen and mem's latch also count).
    if (cur.get('egg_summon_seen') or cur.get('egg_battle')
            or predecessor_egg.get('egg_summon_seen') or predecessor_egg.get('egg_battle')
            or (isinstance(mem, dict) and mem.get('egg_battle'))):
        return False
    return bool(cur.get('own_egg_positive_observed'))


def _launched_kit_cards(mem, step):
    """The card list carried by this launch record, or None when unrecorded."""
    if not step:
        return None
    snapshot = (_world(mem).get('launched_orders') or {}).get(step)
    if isinstance(snapshot, dict) and isinstance(snapshot.get('cards'), list):
        return snapshot['cards']
    sortie = _sorties(mem).get(step)
    if not isinstance(sortie, dict):
        return None
    evidence = sortie.get('evidence') if isinstance(sortie.get('evidence'), dict) else {}
    metric = evidence.get('observed_metric') if isinstance(evidence.get('observed_metric'), dict) else {}
    for source in (sortie.get('cards'), evidence.get('cards'), metric.get('cards')):
        if isinstance(source, list):
            return source
    return None


def _launch_spent_detail(mem, cur, step):
    """Per-sortie consumption inputs without double-counting copy episodes."""
    sortie = _sorties(mem).get(step)
    own = sortie.get('kit_spent') if isinstance(sortie, dict) else None
    ledger_rows = own if isinstance(own, list) else ((mem.get('kit_spent') or {}).get(step) or ())
    ledger = Counter(card for card in ledger_rows if isinstance(card, str))
    selected = Counter(card for card in _card_selection_copy_entries(cur)
                       if isinstance(card, str))
    used = Counter(card for card in (cur.get('cards_used') or ())
                   if isinstance(card, str))
    unclassified = Counter(card for card in (cur.get('cards_unclassified') or ())
                           if isinstance(card, str))
    unbooked = Counter(card for card in (cur.get('cards_unbooked_unclassified') or ())
                       if isinstance(card, str))
    booked_here = used + (unclassified - unbooked)
    before_this_battle = ledger - booked_here
    settled = used + unclassified
    counts = Counter(before_this_battle)
    for card in set(selected) | set(settled):
        # A collapsed selection entry is the distinct physical copy episode.
        # Confirmed/unconfirmed rows describe that same episode; only a
        # selection-less legacy row adds consumption of its own.
        counts[card] += selected[card] or settled[card]
    return {'counts': counts, 'ledger': ledger, 'selected': selected,
            'used': used, 'unclassified': unclassified, 'unbooked': unbooked,
            'booked_here': booked_here, 'before_this_battle': before_this_battle}


def _launch_spent_counts(mem, cur, step):
    """Per-sortie consumption without double-counting this battle's copy episodes."""
    return _launch_spent_detail(mem, cur, step)['counts']


def _launched_leftover_cards(mem, cur):
    cards = _launched_kit_cards(mem, cur.get('step'))
    if cards is None:
        return None
    from .battle_menus import _card_usable_in_battle
    missing = {card for card in (cur.get('cards_missing') or ()) if isinstance(card, str)}
    spent = _launch_spent_counts(mem, cur, cur.get('step'))
    remaining = []
    for card in cards:
        if not isinstance(card, str) or card in missing:
            continue
        if spent.get(card, 0) > 0:
            spent[card] -= 1
            continue
        if _card_usable_in_battle(mem, cur, card):
            remaining.append(card)
    return remaining


def _sortie_return_binding(mem, cur, step):
    """The departure receipt owned by this exact sortie attempt, if consistent.

    A step can be re-launched while an earlier unit is still marching.  The
    step's ``launched_orders`` snapshot then belongs to the newer unit, while
    the arriving battle may belong to the older one.  New sortie records carry
    their own receipt so retirement/promotion keeps the correct kit; legacy
    records may fall back to the step snapshot only when its actor, source and
    confirmation serial still match the sortie being closed.
    """
    sortie = _sorties(mem).get(step)
    if not isinstance(sortie, dict):
        return None
    binding = sortie.get('departure_binding')
    if not isinstance(binding, dict):
        snapshot = (_world(mem).get('launched_orders') or {}).get(step)
        binding = snapshot.get('departure_binding') if isinstance(snapshot, dict) else None
    if not isinstance(binding, dict):
        return None
    confirm = sortie.get('confirmation_tick')
    if (binding.get('step') != step or binding.get('general') != cur.get('ally')
            or binding.get('general') != sortie.get('general')
            or binding.get('source') != sortie.get('source')
            or type(binding.get('confirm_tick')) is not int
            or type(confirm) is not int or binding['confirm_tick'] != confirm):
        return None
    return binding


def _counter_metric(counter):
    return {card: count for card, count in sorted(counter.items()) if count > 0}


def _launched_return_detail(mem, cur, step):
    """The physical unused card multiset plus its bounded audit inputs."""
    binding = _sortie_return_binding(mem, cur, step)
    cards = binding.get('cards') if isinstance(binding, dict) else None
    if not isinstance(cards, list):
        return [], None
    missing = {card for card in (cur.get('cards_missing') or ()) if isinstance(card, str)}
    spent_detail = _launch_spent_detail(mem, cur, step)
    spent = Counter(spent_detail['counts'])
    remaining = []
    for card in cards:
        if not isinstance(card, str) or card in missing:
            continue
        if spent.get(card, 0) > 0:
            spent[card] -= 1
            continue
        remaining.append(card)
    audit = {
        'receipt_confirm_tick': binding.get('confirm_tick'),
        'carried_cards': list(cards),
        'carried_counts': _counter_metric(Counter(card for card in cards if isinstance(card, str))),
        'ledger_counts': _counter_metric(spent_detail['ledger']),
        'selected_counts': _counter_metric(spent_detail['selected']),
        'used_counts': _counter_metric(spent_detail['used']),
        'unclassified_counts': _counter_metric(spent_detail['unclassified']),
        'unbooked_unclassified_counts': _counter_metric(spent_detail['unbooked']),
        'spent_counts': _counter_metric(spent_detail['counts']),
        'missing_cards': sorted(missing),
    }
    return remaining, audit


def _launched_returning_cards(mem, cur, step):
    """The physical unused card multiset a finished launch can return.

    Unlike ``_launched_leftover_cards`` this is not battle-tactic evidence, so
    a card unusable in this battle still counts. Only the receipt-backed
    departure binding owned by this exact sortie attempt is authoritative
    enough to credit back; a planned card list can include copies that were
    never taken. Uncertain selected or unclassified copies stay spent: failing
    to credit a copy is safe, while crediting a used copy makes the merchant
    ask past the per-kind cap again.
    """
    return _launched_return_detail(mem, cur, step)[0]


def _leftover_cards(mem, cur):
    """owner 2026-11-26: 携行していて未使用の切り札（実測の携行元から）。

    A battle that never opened the card list has no selection history, so the
    audit saw no remaining card. Reuse battle_menus' carried union (plan,
    confirmed kit, kit ledgers) and keep the still-unused names.
    """
    if not isinstance(cur, dict) or cur.get('cards_used') or cur.get('cards_empty_observed'):
        return []
    from .battle_menus import _remaining_carried_cards
    left = list(dict.fromkeys(_remaining_carried_cards(mem, cur)))[:6]
    if left:
        return left
    launched = _launched_leftover_cards(mem, cur)
    if launched is not None:
        return launched[:6]
    # owner 2026-11-26 (クランベリー): 出撃確定の binding が読めない戦闘は
    # 確定キットが無いため上の経路が空になる。計画札（_deploy_cards）を
    # 代替の実測元として使い、未選択・未使用の札だけを残す。
    order = _plan_region(mem).get('active')
    order = order if isinstance(order, dict) else None
    if order is None:
        chart_plan = _plan_region(mem).get('chart_plan') or {}
        for row in chart_plan.get('orders') or ():
            if isinstance(row, dict) and row.get('step') == cur.get('step'):
                order = row
                break
    if not isinstance(order, dict):
        return []
    from ..strategy.kit import _deploy_cards
    try:
        planned = [card for card in _deploy_cards(order, mem) if isinstance(card, str)]
    except Exception:
        return []
    used = set(cur.get('cards_used') or ()) | set(cur.get('cards_selected') or ())
    return [card for card in planned if card not in used][:6]


def _boss_card_left_unused(mem, cur):
    """owner 2026-11-26: ボス戦で携行切り札を使わずに戦闘が終わったか。

    The summon-battle menu files its own ``battle_boss_card_missed``; a boss
    fight that never opened that menu (normal melee) had no such evidence,
    so a carried card was silently unused. This is the same signal, filed
    once per battle.
    """
    if not isinstance(cur, dict) or cur.get('boss_card_missed_noted'):
        return None
    if cur.get('cards_used'):
        return None
    # The boss identity can be lost in the final frame (OCR reads 不明), so the
    # boss castle and the battle's own boss latch also count. Live ノブナーガ:
    # the fight ended with the enemy unread and the carried card never used,
    # which stayed invisible while only cur['enemy'] was trusted.
    enemy = cur.get('enemy')
    boss = (enemy in chart.BOSSES.values() or enemy in reference.BOSS_GENERALS
            or bool(cur.get('boss_battle')) or bool(cur.get('boss'))
            or chart.is_boss_castle(cur.get('castle')))
    if not boss:
        return None
    # The carried kit can come from the sortie plan, a confirmed panel kit or
    # the rare/strong/dropper ledgers; battle_menus owns that union, so reuse
    # it instead of looking only at planned_cards.
    from .battle_menus import _boss_egg_priority_pending, _carried_card_left
    if _boss_egg_priority_pending(mem, cur):
        return None
    leftover = _carried_card_left(mem, cur)
    if leftover:
        return leftover
    attempted = {*(cur.get('cards_selected') or ()), *(cur.get('cards_used') or ()),
                 *(cur.get('cards_unclassified') or ()), *(cur.get('cards_missing') or ())}
    carried = [card for card in (cur.get('planned_cards') or ())
               if isinstance(card, str) and card not in attempted]
    return carried[0] if carried else None


def _boss_entry_hold_general(mem):
    """The general named by the live boss-entry hold, if any."""
    held = mem.get('boss_entry_hold') if isinstance(mem, dict) else None
    if not isinstance(held, dict):
        return None
    general = held.get('general') or held.get('ally')
    if isinstance(general, str) and general:
        return general
    text = held.get('text')
    if isinstance(text, str):
        found = re.search(r'([^\ufffd\s]+)しょうぐんがボスじょうにせめこんだ', text)
        if found:
            return found.group(1)
    return None


def _pop_boss_entry_hold_for(mem, general):
    """Drop the held boss entry only when it names this same general."""
    if general and _boss_entry_hold_general(mem) == general:
        mem.pop('boss_entry_hold', None)
        return True
    return False


def _close_boss_entry_seed(mem, cur, screen_kind, reason, *, preserve_attack=False):
    # A boss_attack_started frame while this general's entry hold is still
    # alive must not close the pre-seed created for that hold (U3): the same
    # entry text is still being held, and the seed is the context the later
    # panel/egg menu will consume.
    if (screen_kind == 'boss_attack_started' and isinstance(cur, dict)
            and cur.get('ally')
            and _boss_entry_hold_general(mem) == cur.get('ally')):
        return
    mem['battle_seen'] = None
    mem.pop('melee_opening_candidate', None)
    mem.pop('boss_seed_handoff', None)
    mem.pop('battle', None)
    if screen_kind in ENTRY_RETURN_KINDS:
        _pop_boss_entry_hold_for(mem, cur.get('ally'))
        _forget_boss_entry(mem, cur.get('ally'))
    if not preserve_attack:
        _plan_region(mem)['attack'] = None
    _record(mem, 'boss_battle_seed_closed', **_battle_labels(cur),
            ally=cur.get('ally'), castle=cur.get('castle'), side=cur.get('side'),
            screen_kind=screen_kind,
            observed_metric={'panel': cur.get('panel'), 'precombat': True,
                             'enemy': cur.get('enemy'), 'enemy_expected': cur.get('enemy_expected'),
                             'start_ally_hp': cur.get('start_ally_hp'),
                             'start_enemy_hp': cur.get('start_enemy_hp')},
            reason=reason)


# docich#7370: consecutive text/unknown frames without any battle evidence
# while a battle record is open. 80 observations is about two minutes at the
# normal cadence. A live battle shows its panel, a battle menu, or a battle
# kind long before that; a record that old on pure narration is the starved
# end detection of a finished fight (g1706 ch7 4-12: the year-end present
# line held 300 s while the leftover record -- with summon_scene latched --
# disabled phase_a_escape, the scene holds, and event text advance, and the
# corner died screen_stalled).
BATTLE_TEXT_STALE_MAX = 80


def note_battle_text_stale(mem, kind, panel_present):
    """Count battle-evidence-free text/unknown frames on the open record.

    Returns True once the count reaches BATTLE_TEXT_STALE_MAX, when the caller
    must close the record. Any other kind -- or a frame whose battle panel is
    still visible -- is live evidence and restarts the count. The count is
    deliberately kind-only: a long summon scene that keeps interleaving menus
    or the panel never accumulates, while pure narration with no panel at all
    is exactly the shape whose escape paths the leftover record suppresses.
    """
    cur = mem.get('battle')
    if not isinstance(cur, dict):
        return False
    if kind not in ('text', 'unknown') or panel_present:
        cur.pop('text_stale_n', None)
        return False
    cur['text_stale_n'] = int(cur.get('text_stale_n') or 0) + 1
    return cur['text_stale_n'] >= BATTLE_TEXT_STALE_MAX


def close_stale_text_battle(mem, screen_kind):
    """Close a battle record whose end detection starved on pure narration.

    Unlike battle_end there is no outcome to settle: the fight is not
    observable any more, so no win/loss is recorded and no general is marked
    defeated. Card evidence migrates exactly as in battle_end so the monthly
    audit still sees what was selected. The attack plan entry is dropped with
    the record -- the sortie this battle belonged to is over either way.
    """
    cur = mem.get('battle')
    if not isinstance(cur, dict):
        return False
    if _is_boss_entry_seed(cur):
        _close_boss_entry_seed(
            mem, cur, screen_kind,
            '戦闘前記録のまま戦闘証拠のない文体画面が上限まで続いたため、生存不能な記録として閉じる')
        return True
    _migrate_card_evidence(mem)
    labels = _battle_labels(cur)
    stale_n = int(cur.get('text_stale_n') or 0)
    mem['battle_seen'] = None
    mem.pop('melee_opening_candidate', None)
    mem.pop('boss_seed_handoff', None)
    mem.pop('battle', None)
    _plan_region(mem)['attack'] = None
    _record(mem, 'battle_stale_text_expired', **labels,
            ally=cur.get('ally'), enemy=cur.get('enemy'), castle=cur.get('castle'),
            side=cur.get('side'), screen_kind=screen_kind,
            observed_metric={'text_stale_observations': stale_n,
                             'limit': BATTLE_TEXT_STALE_MAX,
                             'summon_scene': bool(cur.get('summon_scene')),
                             'ally_hp': cur.get('ally_hp'),
                             'enemy_hp': cur.get('enemy_hp')},
            reason='戦闘パネル・メニューを伴わない文体/unknown画面が上限まで続いたため、終了検出を逃した戦闘記録を勝敗なしで閉じて会話の脱出経路を回復する')
    # A pickup/use measured before the starvation close is still direct
    # evidence. There is no battle_result here, so apply it while closing.
    _apply_ippatsu_egg_use(mem, cur)
    _apply_egg_transformation(mem, cur)
    _apply_egg_rotten(mem, cur)
    _apply_egg_broken_dialogue(mem, cur)
    _apply_ippatsu_egg_pickup(mem, cur)
    return True


def battle_end(mem, next_kind, *, defense_continues=False, actor_continues=False,
               attack_continues=False, panel_changed=False):
    _hold_general_loss_metric(mem)
    _migrate_card_evidence(mem)
    cur = mem.get('battle')
    if not cur:
        mem.pop('boss_seed_handoff', None)
        return
    # A panel can blink during the melee; end only on the second
    # consecutive observation without it.
    cur['away'] = cur.get('away', 0) + 1
    if cur['away'] < 2 and not (defense_continues or actor_continues or attack_continues or panel_changed):
        return
    if _is_boss_entry_seed(cur):
        _close_boss_entry_seed(mem, cur, next_kind,
                               '実測戦闘パネルへ移行しないままボス突入の戦闘前記録が終わったため、勝敗と切り札未使用は記録しない')
        return
    from ..os_layer.roster import dirty_status
    dirty_status(mem, [cur.get('ally')])
    flow = cur.get('card_flow') or {}
    selected_interrupted = (isinstance(flow.get('card'), str)
                            and flow.get('card') in (cur.get('cards_selected') or []))
    if flow.get('stage') == 'announce' or selected_interrupted:
        _card_use_unclassified(mem, cur, '実使用告知がないまま戦闘が終了',
                               selected_interrupted=selected_interrupted)
    mem['battle_seen'] = None
    mem.pop('battle_opening_panel', None)
    mem.pop('battle', None)
    if not attack_continues:
        _forget_boss_entry(mem, cur.get('ally'))
    _plan_region(mem)['attack'] = None
    enemy_hp, ally_hp = cur.get('enemy_hp'), cur.get('ally_hp')
    # docich#6220: a 0 that was never verified by a positive ally HP reading
    # (the battle opened on the #5983 unread-zero) is not a defeat receipt.
    ally_zero_unverified = _ally_zero_unverified(cur)
    if ally_hp == 0 and not ally_zero_unverified:
        from ..os_layer.roster import defeated
        defeated(mem, cur.get('ally'))  # uncertain for this general; not proof of death
    if enemy_hp == 0 and ally_hp not in (None, 0):
        outcome = 'win'
    elif ally_hp == 0 and enemy_hp not in (None, 0) and not ally_zero_unverified:
        outcome = 'loss'
    else:
        outcome = 'unclassified'
    if type(ally_hp) is int and ally_hp > 0 and isinstance(cur.get('ally'), str):
        # general_hp is otherwise written only with the entry HP at
        # battle_start, so after a grind the fallback read is stale exactly
        # when a successor chain needs it: the next fight's opening frame
        # can misread the carry-over ally as 0 and the correction then
        # restores the HP she entered the *previous* fight with, not the
        # HP she ended it at (docich#7522: ヘスティア beat マフィン at 5 HP
        # and the エッジ opening read 0).  The closing measurement is the
        # freshest known HP; sortie/deploy readers already prefer recency
        # and a regenerated HP is stale either way.
        name = 'しゅじんこう' if cur.get('ally') == NAME else cur.get('ally')
        known = _world(mem).setdefault('general_hp', {})
        row = known.get(cur['ally']) if isinstance(known.get(cur['ally']), dict) else {}
        maximum = row.get('max') or general_max_hp(name) or ally_hp
        known[cur['ally']] = {'hp': int(ally_hp), 'max': int(maximum),
                              'tick': int(mem.get('tick') or 0)}
    from ..strategy.campaign import canonical_castle_name
    castle = canonical_castle_name(mem, cur.get('castle'))
    from ...hanjuku_map_sources import SEASON_KINGS
    seasonal_boss = (mem.get('chapter') == 4 and
                     (cur.get('enemy') in SEASON_KINGS or chart.is_boss_castle(castle)))
    season_win = (seasonal_boss and outcome == 'win' and cur.get('side') == 'attack'
                  and cur.get('enemy') in SEASON_KINGS
                  and castle in (chart.boss_castle(4), *chart.boss_sites(4))
                  and cur.get('entry_evidence') == 'measured_boss_entry')
    receipt = cur.get('defeat_owner') or {}
    observed_owner = (receipt.get('owner') if isinstance(receipt, dict)
                      and receipt.get('castle') == castle
                      and receipt.get('chapter') == (mem.get('chapter') or 0)
                      and castle in chart.castles(mem.get('chapter') or 0)
                      and receipt.get('owner') in ('own', 'enemy')
                      and type(ally_hp) is int and type(enemy_hp) is int
                      and cur.get('side') == 'defense' and outcome == 'loss' else None)
    defense_retained = observed_owner == 'own'
    if (outcome == 'win' and castle and cur.get('side') == 'attack' and not seasonal_boss
            and not attack_continues and not chart.is_boss_castle(castle)):
        _clear_attack_successor_capture_watch(mem, cur, castle)
        (mem.get('castle_income') or {}).pop(STATUS_NAMES.get(castle, castle), None)
        captured = mem.setdefault('captured', [])
        if castle not in captured:
            captured.append(castle)
        mem['lost'] = [c for c in mem.get('lost') or [] if c != castle]
        # The winner occupies the castle it took.
        _world(mem).setdefault('garrison', {})[castle] = []
        _garrison_move(mem, cur.get('ally'), target=castle)
        # Our own general stands there now: the remembered defender is stale.
        _drop_defender_record(mem, [castle])
        # Read the taken castle's own list: residents that retreated come
        # back, and the capture is the receipt for who is really there.
        mem.setdefault('roster_read_due', {})[castle] = (
            int(mem.get('tick') or 0) + CAPTURE_READ_DELAY)
    if (outcome == 'win' and castle and cur.get('side') == 'defense' and not seasonal_boss
            # g1075 2026-10-29 23:58: a recruit had cleared アルマムーン's list
            # and the joiner's win made it [ビシソワーズ]; the hero's castle
            # then looked one-general and retakes waited 37 minutes. A
            # defender is one resident, not the list: unread stays unread.
            and (_world(mem).get('garrison') or {}).get(castle) is not None):
        _garrison_move(mem, cur.get('ally'), target=castle)
    if (outcome == 'loss' and castle and cur.get('side') == 'defense' and not seasonal_boss
            and not (defense_continues or defense_retained)):
        (mem.get('castle_income') or {}).pop(STATUS_NAMES.get(castle, castle), None)
        mem['captured'] = [c for c in mem.get('captured', []) if c != castle]
        # Snapshot the garrison before it is dropped: a defense loss is the
        # only loss path that never recorded castle_lost_observed (g1163
        # chapter 7 2026-11-09: マンシー and リデンブロック fell with no loss
        # record at all), and the garrison is what a later fix needs.
        _garrison_row = (_world(mem).get('garrison') or {}).get(castle)
        _garrison_before = list(_garrison_row or ())
        garrison_lost(mem, castle)
        lost = mem.setdefault('lost', [])
        if castle not in lost:
            lost.append(castle)
            _record(mem, 'castle_lost_observed', castle=castle,
                    observed_metric={'cause': 'defense_loss',
                                     'garrison': _garrison_before[:8],
                                     # g1163 2026-11-09 19:49 フィロメラ: a
                                     # defender fought while the bookkeeping
                                     # held no row at all, so the empty list
                                     # alone reads as "undefended" when it was
                                     # only unread.
                                     'garrison_known': isinstance(_garrison_row, list),
                                     'ally': cur.get('ally'), 'enemy': cur.get('enemy')},
                    resulting_event=f'lost:{castle}',
                    reason='守備戦で敗れて城を失ったため、守備人数と相手を残して奪還対象にする')
        # g1075 15:42:43: パタゴーヌ fell, the survey Y closed before its
        # enemy flag was read, and the roof streak built while it was ours
        # (164 readings) took it back 3 s later. The loss is the newest flag.
        mem.setdefault('world_flags', {})[castle] = {
            'kind': 'enemy', 'tick': int(mem.get('tick') or 0), 'chapter': mem.get('chapter') or 0}
        (mem.get('owner_streak') or {}).pop(castle, None)
        # The attacking enemy general moved into the castle he took, so a
        # retake sortie can plan against the panel we just saw (#1553).
        if (isinstance(cur.get('enemy'), str) and cur['enemy'] not in reference.BOSS_GENERALS
                and cur['enemy'] not in chart.BOSSES.values()
                and general_max_hp(cur['enemy']) is not None
                and castle in chart.castles(mem.get('chapter') or 0)):
            mem.setdefault('castle_defenders', {})[castle] = {
                'general': cur['enemy'], 'chapter': mem.get('chapter') or 0,
                'evidence': 'defense_loss_capture', 'step': cur.get('step')}
    if outcome == 'loss' and (cur.get('side') == 'attack' or defense_continues or defense_retained or actor_continues) and cur.get('ally'):
        general = cur['ally']
        for source in list(_world(mem).get('garrison') or {}):
            _garrison_move(mem, general, source=source)
        unknown = _world(mem).setdefault('general_location_unknown', [])
        if general not in unknown:
            unknown.append(general)
        _record(mem, 'general_location_unclassified', general=general, castle=castle,
                reason='敗北した将軍の所在は未確認のため古い駐留情報を破棄し、一覧での再確認を待つ')
    stats = mem.setdefault('stats', {'wins': 0, 'losses': 0, 'unclassified': 0, 'cards_used': 0,
                                     'generals_lost': None, 'cards_confirmed': 0, 'card_evidence_version': 1,
                                     'attack_wins': 0})
    stats[{'win': 'wins', 'loss': 'losses'}.get(outcome, 'unclassified')] += 1
    if outcome == 'win' and (cur.get('side') == 'attack'
                             or cur.get('march_purpose') in ('attack', 'retake')):
        attack_wins = stats.get('attack_wins')
        stats['attack_wins'] = (attack_wins if type(attack_wins) is int and attack_wins >= 0 else 0) + 1
    confirmed = len(cur.get('cards_used', []))
    stats['cards_confirmed'] = stats.get('cards_confirmed', 0) + confirmed
    # A card spent in battle does not move the field inventory: the carried
    # copy left the field when the sortie panel took it (S0b), and a battle
    # spends the carried copy. The ledger is not touched here.
    if stats.get('cards_used') is not None and cur.get('card_consumption_complete') is True:
        stats['cards_used'] += confirmed
    else:
        stats['cards_used'] = None
    indep = cur.get('independent')
    if isinstance(indep, dict) and outcome in ('win', 'loss'):
        experience.record(mem, indep.get('key'), indep.get('action'), outcome)
        _record(mem, 'experience_result', experience_key=indep.get('key'),
                experience_action=indep.get('action'), outcome=outcome,
                reason='独自判断の結果を経験記憶へ反映')
    step = cur.get('step')
    boss_order = _order_for_step(mem, step)
    chapter = mem.get('chapter') or 0
    boss_name = chart.BOSSES.get(chapter)
    boss_cell = chart.boss_castle(chapter)
    boss_attempt = (_is_boss_order(boss_order, mem)
                    and ((cur.get('enemy') == boss_name and cur.get('castle') == boss_cell)
                         # a 四季王 site lost is sent again like any boss
                         or (chapter == 4 and cur.get('enemy') in SEASON_KINGS
                             and cur.get('castle') in chart.boss_sites(4)))
                    and cur.get('side') == 'attack'
                    and cur.get('entry_evidence') == 'measured_boss_entry')
    # An unclassified end also leaves no measured defeat (g1075 2026-10-30:
    # 4-B3 キッシュ closed his ウイナッツォ fight 26/537 with neither HP at 0;
    # 4-B1・4-B4's site fights never left a result at all). Retrying it like a
    # measured loss is the only way a launched boss step comes back: the same
    # bounded budget applies.
    if outcome in ('loss', 'unclassified') and boss_attempt:
        retries = mem.setdefault('retries', {})
        retries[step] = retries.get(step, 0) + 1
        for key in ('rare_card_kit', 'strong_card_kit', 'dropper_card_kit', 'sortie_actor_miss'):
            mem.setdefault(key, {}).pop(step, None)
        for key in ('general_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        _plan_region(mem).setdefault('order_context', {}).pop(step, None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
        if retries[step] <= 3:
            _plan_region(mem).setdefault('orders', {})[step] = 'pending'
            context = {'strategy_variant': 'retry_chart_boss_kit',
                       'deviation_reason': ('ボス戦のHP敗北を確認。出撃将軍と既定切り札を再確認して再試行'
                                            if outcome == 'loss' else
                                            'ボス戦が決着HPなしに終わり撃破の実測がないため、出撃将軍と既定切り札を再確認して再試行'),
                       'expected_metric': {'general': boss_order['general'],
                                           'cards': list(boss_order['cards']),
                                           'goal': f'{boss_name or "ボス"}戦勝利'}}
            mem.setdefault('retry_context', {})[step] = context
            _record(mem, 'order_retry', chart_step=step, **context,
                    observed_metric={'outcome': outcome, 'enemy_hp': enemy_hp, 'ally_hp': ally_hp},
                    resulting_event=f'retry:{retries[step]}',
                    reason=('既定のチャート装備を確認してボスへ再挑戦' if outcome == 'loss' else
                            '決着が実測できないままボス戦が終わったため、チャート装備を確認してボスへ再挑戦'))
        else:
            _plan_region(mem).setdefault('orders', {})[step] = 'failed'
            drop_retired_step_context(mem)
            _record(mem, 'situation_held', chart_step=step, strategy_variant='boss_retry_exhausted',
                    observed_metric={'retries': retries[step]}, reason='ボス再試行の上限に到達したため保留')
    elif outcome == 'loss' and (_is_boss_order(boss_order, mem) or cur.get('enemy') == boss_name):
        _record(mem, 'situation_held', chart_step=step, strategy_variant='boss_entry_unclassified',
                observed_metric={'castle': castle, 'side': cur.get('side'),
                                 'entry_evidence': cur.get('entry_evidence')},
                reason='実測ボス突入の証拠がないため再出撃を保留')
    elif (outcome == 'loss' and cur.get('side') == 'attack' and step
            and castle not in mem.get('captured', [])):
        retries = mem.setdefault('retries', {})
        retries[step] = retries.get(step, 0) + 1
        if retries[step] <= 2:
            _plan_region(mem).setdefault('orders', {})[step] = 'pending'
            # Better than repeating a lost melee: open with up to two イッテツーン
            # (10 general damage each per the chart's card table). Only copies
            # the measured stock holds: a card at 0 cannot be carried, and
            # planning it anyway kept the retreat gate open as if a resource
            # remained (g1153 2026-11-08 13:21 ココット: 在庫0のイッテツーン2枚を
            # 計画し、使用も携行もできず白兵で敗北した).
            stock = mem.get('card_stock') or {}
            copies = min(2, max(0, int(stock.get('イッテツーン', 0) or 0)))
            opening = ['イッテツーン'] * copies
            if opening:
                _plan_region(mem).setdefault('card_override', {})[step] = opening
                reason = f'チャートの白兵で敗北したため、開幕イッテツーン{len(opening)}枚で再攻撃'
                expected = {'enemy_hp_after_open': max(0, (enemy_hp or 0) - 10 * len(opening))}
            else:
                # A stale override would keep planning cards the stock cannot
                # carry; the next sortie starts from the chart kit again.
                _plan_region(mem).get('card_override', {}).pop(step, None)
                reason = 'チャートの白兵で敗北したため、実在庫の切り札なしでチャート装備のまま再攻撃'
                expected = {'enemy_hp_after_open': None}
            mem.setdefault('retry_context', {})[step] = {
                'deviation_reason': reason, 'expected_metric': expected}
            _record(mem, 'order_retry', chart_step=step, strategy_variant='retry_with_opening_cards',
                    deviation_reason=reason, expected_metric=expected,
                    observed_metric={'outcome': outcome, 'enemy_hp': enemy_hp, 'ally_hp': ally_hp},
                    resulting_event=f'retry:{retries[step]}', reason='城を取らないと後続手順とボスへ進めない')
        else:
            # Leaving the exhausted step 'launched' made it look like a march
            # still heading for the target: steps waiting on that capture and
            # the off-chart planner kept waiting on a sortie that had ended.
            _plan_region(mem).setdefault('orders', {})[step] = 'failed'
            drop_retired_step_context(mem)
            order = boss_order if isinstance(boss_order, dict) else {}
            identity = {
                'general': order.get('general') or cur.get('ally'),
                'source': order.get('source'),
                'target': order.get('target') or castle,
                'purpose': order.get('purpose'),
            }
            identity = {key: value for key, value in identity.items()
                        if isinstance(value, str) and value}
            _record(mem, 'situation_held', chart_step=step, strategy_variant='attack_retry_exhausted',
                    **identity,
                    observed_metric={'retries': retries[step], 'outcome': outcome,
                                     'enemy_hp': enemy_hp, 'ally_hp': ally_hp},
                    reason='攻撃の再試行上限に到達したため、この手順を打ち切って計画外の判断へ渡す')
    boss = chart.BOSSES.get(mem.get('chapter') or 0)
    resulting = None
    if season_win:
        victories = mem.setdefault('boss_victories', {})
        previous = victories.get(cur['enemy'])
        # A repeated/generic ボス entry proves the king's defeat again,
        # but cannot erase the corner already measured for that king.
        site = castle if castle in chart.boss_sites(4) else None
        if not (site is None and isinstance(previous, dict)
                and previous.get('site') in chart.boss_sites(4)):
            victories[cur['enemy']] = {
                'enemy': cur['enemy'], 'chapter': 4, 'site': site,
                'evidence': 'measured_boss_entry_hp_win', 'tick': mem.get('tick')}
        resulting = f"season_king_defeated:{cur['enemy']}"
        if SEASON_KINGS <= set(victories):
            mem['boss_defeated'] = 4
            resulting = 'chapter_4_boss_defeated'
    elif outcome == 'win' and boss and cur.get('enemy') == boss and mem.get('chapter') != 4:
        resulting = f"chapter_{mem['chapter']}_boss_defeated"
        # A boss HP reading proves this battle result, not the next chapter.
        # Only a visible chapter header or a next-chapter fact (castle name,
        # enemy general debut) may advance and reset route state; the defeat
        # is the context a further-jump general needs (observe_chapter_general).
        mem['boss_defeated'] = mem.get('chapter')
    elif (outcome == 'win' and castle and cur.get('side') == 'attack' and not seasonal_boss
          and not chart.is_boss_castle(castle)):
        resulting = f'captured:{castle}'
    elif (outcome == 'loss' and castle and cur.get('side') == 'defense' and not seasonal_boss
          and not (defense_continues or defense_retained)):
        resulting = f'lost:{castle}'
    if defense_continues:
        resulting = f'defense_continues:{castle}'
    elif attack_continues:
        resulting = f'attack_continues:{castle}'
    elif defense_retained:
        resulting = f'defense_retained:{castle}'
    if outcome == 'win' and (cur.get('side') == 'defense' or resulting == f'captured:{castle}'):
        note_general_station(mem, cur.get('ally'), castle, captured=cur.get('side') != 'defense')
    elif outcome != 'win':
        note_station_left(mem, cur.get('ally'))
    predecessor_egg = cur.get('predecessor_egg_evidence')
    predecessor_egg = predecessor_egg if isinstance(predecessor_egg, dict) else {}
    # owner 2026-11-26: ボス戦で携行切り札を使わずに終わった戦闘は issue にする
    # （召喚獣戦メニューを通らない白兵のボス戦でも同じ証拠を残す）。
    _boss_card = _boss_card_left_unused(mem, cur)
    if _boss_card:
        cur['boss_card_missed_noted'] = True
        _record(mem, 'battle_boss_card_missed', **_battle_labels(cur), card=_boss_card,
                ally=cur.get('ally'), enemy=cur.get('enemy'), castle=castle,
                side=cur.get('side'), screen_kind='battle_end',
                observed_metric={'cards_left': [card for card in (cur.get('planned_cards') or ())
                                               if isinstance(card, str)],
                                 'screen': 'battle_end',
                                 **_card_miss_evidence(mem, cur, _boss_card, outcome=outcome)},
                reason='ボス戦で携行切り札を使わないまま戦闘が終了した')
    _record(mem, 'battle_result', **_battle_labels(cur), enemy=cur.get('enemy'),
            expected_metric=cur.get('strategy_expected'),
            ally=cur.get('ally'), castle=castle, side=cur.get('side'), outcome=outcome,
            observed_metric={'enemy_hp': enemy_hp, 'ally_hp': ally_hp,
                             'march_purpose': cur.get('march_purpose'),
                             'egg_uses': (mem.get('egg_uses') or {}).get(cur.get('ally')),
                             # docich#5542/#5551: this is the last observed
                             # ledger value, not a battle-time remaining count.
                             # Mark the provenance so the audit does not read a
                             # stale positive as a spendable egg (repeated
                             # false "eggs left" incidents).
                             'egg_uses_source': 'ledger',
                             # owner 2026-11-26: 台帳値を無効にした結果「卵を
                             # 使わずに負けた」まで消えていた。実画面で卵が
                             # 使えると観測できていた（own_egg_positive_observed）
                             # のに卵戦に入っていない場合だけ、実測の証拠として
                             # 「使える卵を残した」を立てる。
                             'egg_available_unused': _egg_available_unused(mem, cur),
                             # owner 2026-11-26 (B): 卵メニューを観測できなくても、
                             # 卵戦に入っていないことを証拠として残す（監査は
                             # 台帳と合わせて「未使用の可能性」を判定する）。
                             # egg_summon_seen はパネル再読で egg_battle が
                             # False に戻っても、この戦闘が召喚戦に入った証拠。
                             'egg_battle': bool(cur.get('egg_summon_seen')
                                                or cur.get('egg_battle')
                                                or mem.get('egg_battle')
                                                or predecessor_egg.get('egg_battle')),
                             'egg_selected': max(int(cur.get('egg_selected') or 0),
                                                 int(predecessor_egg.get('egg_selected') or 0)),
                             'egg_summon_seen': bool(cur.get('egg_summon_seen')
                                                     or predecessor_egg.get('egg_summon_seen')),
                             # docich#7432: 卵を残して敗北した戦闘で、total_cap
                             # の救済再召喚（last resort）がどのゲートで止まった
                             # かの内訳。None は block 未発生または未評価。
                             'egg_last_resort_gates': (cur.get('egg_last_resort_gates')
                                                       or predecessor_egg.get('egg_last_resort_gates')),
                             # owner (F2): 白行の実測。台帳由来の
                             # own_egg_positive_observed だけでは「使える卵を
                             # 見た」証拠にならないため、監査が両者を区別
                             # できるよう実測フラグを残す。
                             'egg_white_seen': bool(cur.get('egg_white_seen')),
                             'egg_menu_unavailable_seen': bool(cur.get('egg_menu_unavailable_seen')
                                                               or predecessor_egg.get('egg_menu_unavailable_seen')),
                             'egg_menu_unread_seen': bool(cur.get('egg_menu_unread_seen')),
                             'command_open_pending': isinstance(cur.get('command_open_pending'), dict),
                             'command_open_owner': ((cur.get('command_open_pending') or {})
                                                    .get('owner')),
                             'resource_menu_observed': bool(cur.get('resource_menu_observed')),
                             'resource_menu_after_egg': bool(cur.get('resource_menu_after_egg')),
                             'egg_broken_known': bool(
                                 (egg_memory.record(mem, cur.get('ally')) or {}).get('broken') is True),
                             'egg_absent_known': bool(
                                 (egg_memory.record(mem, cur.get('ally')) or {}).get('present') is False),
                             # owner 2026-11-26: 携行した切り札を一度も開かずに
                             # 負けた戦闘は、選択履歴が空なので監査の残存札
                             # 判定に掛からなかった。携行の実測（計画・確定キット）
                             # から未使用の1枚を証拠として残す。
                             'cards_left_unused': _leftover_cards(mem, cur),
                             'cards_used': cur.get('cards_used', []),
                             'cards_selected': cur.get('cards_selected', []),
                             'cards_missing': cur.get('cards_missing', []),
                             'cards_unclassified': cur.get('cards_unclassified', []),
                             # docich#5198: survival-list attempts and bounded
                             # re-selections are the same "tried, unconfirmed"
                             # receipts the old retreat records carried; a
                             # defeat must expose them so the audit can tell a
                             # detection-limit remnant from a card that was
                             # never given a chance.
                             'cards_attempted': list((cur.get('survival') or {})
                                                     .get('cards_attempted') or []),
                             'cards_spend_retry': list(cur.get('cards_spend_retry') or ()),
                             'cards_retry_selected': list(cur.get('cards_retry_selected') or ()),
                             'cards_spend_attempts': dict(cur.get('cards_spend_attempts') or {}),
                             'cards_uncertain': bool((cur.get('survival') or {})
                                                     .get('cards_uncertain')),
                             'card_consumption_complete': cur.get('card_consumption_complete', False),
                             'hero_retreat_selected': bool((cur.get('hero_retreat') or {}).get('selected')),
                             # owner 2026-11-26: 自城の防御戦で敵の召喚獣が出て、
                             # 卵も無いのに おくのて を一度も使わなかった戦闘は
                             # issue にする（fault_issue.note_decision_faults が拾う）。
                             'defense_summon_no_okunote': _defense_summon_without_okunote(mem, cur),
                             'general_loss': 'unclassified',
                             **({'castle_owner_after_defeat': observed_owner} if observed_owner else {})},
            resulting_event=resulting or outcome, resulting_stage=None, next_screen=next_kind,
            reason='戦闘終了時のHP表示から判定' if outcome != 'unclassified'
            else '最終HPが0/非0で確定しないため未分類')
    # Owner 2026-11-05: an attack that ended at its destination closes the
    # sortie record. It used to stay 'en_route' after a defeat, so the left
    # status chart kept showing a march that was already over and the ledger
    # never learned win/loss/retreat by diff. A battle on the road (castle
    # different from the sortie target) leaves the march running.
    sortie = (_sorties(mem).get(step)) if step else None
    if isinstance(sortie, dict) and cur.get('side') == 'attack':
        target = sortie.get('target') or sortie.get('planned_target')
        retreat = bool((cur.get('hero_retreat') or {}).get('selected'))
        lost_battle = outcome == 'loss' or retreat
        won_battle = outcome == 'win' and (enemy_hp == 0)
        if (castle and target and castle == target and (won_battle or lost_battle)
                and not attack_continues and cur.get('ally') == sortie.get('general')):
            result = 'won' if won_battle else ('retreated' if retreat else 'lost')
            returned = []
            credited = {}
            return_audit = None
            stock_before = {}
            if result == 'won':
                returned, return_audit = _launched_return_detail(mem, cur, step)
                stock_before = {name: held(mem, name) for name in sorted(set(returned))}
                credited = note_cards_returned(mem, returned)
            _sorties(mem).pop(step, None)
            clear_sortie_launch_priority(mem, step)
            history = mem.setdefault('sortie_history', [])
            history.append({'step': step, 'general': sortie.get('general'),
                            'source': sortie.get('source'), 'target': target,
                            'outcome': result, 'tick': int(mem.get('tick') or 0),
                            'castle': castle, 'ally_hp': ally_hp, 'enemy_hp': enemy_hp})
            del history[:-40]
            stock = mem.get('card_stock') if isinstance(mem.get('card_stock'), dict) else {}
            _record(mem, 'sortie_outcome', chart_step=step, general=sortie.get('general'),
                    castle=castle,
                    observed_metric={'outcome': result, 'ally_hp': ally_hp,
                                     'enemy_hp': enemy_hp,
                                     **({'cards_returned': list(returned),
                                         'card_return_audit': return_audit,
                                         'card_stock_before': dict(stock_before),
                                         'card_stock_credit': dict(credited),
                                         'card_stock_uncredited': _counter_metric({
                                             name: qty - credited.get(name, 0)
                                             for name, qty in Counter(returned).items()
                                             if qty > credited.get(name, 0)}),
                                         'card_stock_after': {name: stock.get(name)
                                                              for name in sorted(set(returned))}}
                                        if returned else {})},
                    reason='戦闘結果で出撃の終了を差分記録し、行軍中の表示から外す')
    # g1163 2026-11-10 23:24: キール fell to 0 HP in a field encounter on the
    # way to おかざき (side None, castle None: a road battle bound to his
    # step); the order stayed 'launched' until the march deadline at 23:47
    # and nobody was sent there for 23 minutes. A general at 0 HP leaves the
    # roster (g1097 2026-11-02) and a retreating one turns back, so the march
    # is over: mark it and let the overdue settlement run now. It keeps the
    # location recheck, the relaunch budget and the blocked-path rule instead
    # of a second settlement. Defense battles and the target's own battle
    # (closed above) are not road battles.
    sortie = (_sorties(mem).get(step)) if step else None
    if isinstance(sortie, dict) and cur.get('side') in (None, 'attack'):
        target = sortie.get('target') or sortie.get('planned_target')
        retreat = bool((cur.get('hero_retreat') or {}).get('selected'))
        if (target and castle != target and cur.get('ally') == sortie.get('general')
                and (retreat or (outcome == 'loss' and ally_hp == 0))
                and sortie.get('status') in ('en_route', 'launched_unconfirmed')
                and type(sortie.get('road_defeat')) is not int):
            sortie['road_defeat'] = int(mem.get('tick') or 0)
            clear_sortie_launch_priority(mem, step)
            # The outcome ledger is what the march and the attack rules read
            # (``sortie_history`` consumers). A road defeat
            # that only lived on the sortie record was invisible to them:
            # g1163 2026-11-12 15:1x-15:5x lost :11-:15 on the road to オオキク
            # and ``sortie_history`` still ended at :11, so nothing could see
            # that the exchange kept losing.
            history = mem.setdefault('sortie_history', [])
            history.append({'step': step, 'general': sortie.get('general'),
                            'source': sortie.get('source'), 'target': target,
                            'outcome': 'lost', 'tick': int(mem.get('tick') or 0),
                            'castle': castle, 'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
                            'road': True})
            del history[:-40]
            _record(mem, 'sortie_road_defeat', chart_step=step, general=sortie.get('general'),
                    castle=castle,
                    observed_metric={'target': target, 'retreat': retreat,
                                     'ally_hp': ally_hp, 'enemy_hp': enemy_hp},
                    reason='目的地に着く前の戦闘で出撃した将軍が敗北・退却したため、行軍の期限を待たずに出撃を決着させる')
        elif (target and castle != target and cur.get('ally') == sortie.get('general')
                and outcome == 'unclassified'
                and sortie.get('status') in ('en_route', 'launched_unconfirmed')
                and type(sortie.get('road_defeat')) is not int):
            # g1190-ch1v4 #4927 ch10 47-9: an interception that closes with
            # neither HP at 0 (a draw or a forced separation) leaves the
            # march 'en_route', and the two units re-collide on the next
            # map frames. Chained unresolved road fights keep the battle
            # count climbing while the march ages past the stuck bound, so
            # the month can close with zero new sorties. A single unclosed
            # end is ambiguous — the unit may still be advancing — but a
            # chain means the march is pinned, so the next one settles it
            # the way the measured road defeat above does.
            sortie['road_stalemates'] = int(sortie.get('road_stalemates') or 0) + 1
            if sortie['road_stalemates'] >= ROAD_STALEMATE_LIMIT:
                sortie['road_defeat'] = int(mem.get('tick') or 0)
                history = mem.setdefault('sortie_history', [])
                history.append({'step': step, 'general': sortie.get('general'),
                                'source': sortie.get('source'), 'target': target,
                                'outcome': 'lost', 'tick': int(mem.get('tick') or 0),
                                'castle': castle, 'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
                                'road': True, 'stalemates': sortie['road_stalemates']})
                del history[:-40]
                _record(mem, 'sortie_road_stalemate_settled', chart_step=step,
                        general=sortie.get('general'), castle=castle,
                        observed_metric={'target': target, 'ally_hp': ally_hp,
                                         'enemy_hp': enemy_hp,
                                         'stalemates': sortie['road_stalemates']},
                        reason='道上の戦闘が決着なく繰り返されて行軍が進まないため、敗北と同様に出撃を決着させる')
            else:
                _record(mem, 'sortie_road_stalemate', chart_step=step,
                        general=sortie.get('general'), castle=castle,
                        observed_metric={'target': target, 'ally_hp': ally_hp,
                                         'enemy_hp': enemy_hp,
                                         'stalemates': sortie['road_stalemates']},
                        reason='道上の戦闘が決着なく終わったため、行軍の継続か再戦の可能性を残して回数を記録する')
    # One judged battle per started battle, whatever the verdict. The gap
    # against battles_started is the set the status panel must disclose.
    _tally(mem, 'battles_judged')
    from . import camp_recheck as hanjuku_camp_recheck
    hanjuku_camp_recheck.capture(mem, cur)
    # A field encounter that interrupted a march leaves anchor/near_goal
    # pointing at the pre-battle camera cell; without the reset nav_step
    # steers from that stale position and walks to a wrong coordinate.
    for key in ('anchor', 'near_goal', 'goal_anchor_lock', 'select_used',
                'nav_search', 'nav_search_leg', 'nav_last', 'nav_pressed', 'nav_still'):
        mem.pop(key, None)
    # A battle can also take the destination picker: the marker comes back
    # wherever the game left it, while the cursor and the Y-jump receipt still
    # name the pre-battle cell. Keep those and target_step confirms the
    # restored marker at the old cell, so the sortie goes somewhere offset
    # from the plan. Forget the placement; the next picker re-finds its cell
    # with a fresh Y jump.
    forget_target_placement(mem)
    mem['uncertain'] = True
    _maybe_recall_weak_hero(mem, cur, outcome, ally_hp)
    # Egg use/pickup belong to the next battle. Apply them only after every
    # receipt for the battle that produced the evidence has been written.
    _apply_ippatsu_egg_use(mem, cur)
    _apply_egg_transformation(mem, cur)
    _apply_egg_rotten(mem, cur)
    _apply_egg_broken_dialogue(mem, cur)
    _apply_ippatsu_egg_pickup(mem, cur)
    # A battle result may return straight to the map while the post-month
    # status owner is still expecting its pre-battle roster or SELECT menu.
    # Restore that owner before the next observation can select a sortie.
    from . import post_month_status
    if not (defense_continues or actor_continues or attack_continues or panel_changed):
        post_month_status.resume_after_battle(mem, cur)


def _maybe_recall_weak_hero(mem, cur, outcome, ally_hp):
    """Pull the hero back to a castle after a win that left him weak.

    g436 23:15-23:18: the hero, marching on ゴーメン (1-A2), won a road battle
    90 -> 14 HP with no soldiers left, marched on, and fell there within two
    seconds of the next battle opening (14 -> 9 -> 0): too fast for any
    in-battle retreat. The march itself has to be called off. The unit menu
    SELECT + A opens is the camp menu (g436 22:04), so the camp recall's
    きかん path is reused.
    """
    if cur.get('ally') != NAME or outcome != 'win' or type(ally_hp) is not int or _flow(mem).get('recall'):
        return
    full = int(mem.get('hero_max_hp') or 0)
    limit = max(HERO_RECALL_MIN_HP, full * HERO_RECALL_RATIO_TENTHS // 10)
    marching = _hero_marching(mem)
    if ally_hp > limit or not marching:
        return
    _flow(mem)['recall'] = {'stage': RecallStage.HERO_FOCUS, 'hero': True, 'steps': 0, 'sorties': marching}
    (mem.get('y_jumps') or {}).pop('RECALL:target', None)
    (mem.get('y_jumped') or {}).pop('RECALL', None)
    _record(mem, 'hero_recall_start', observed_metric={'ally_hp': ally_hp, 'full_hp': full,
                                                        'sorties': marching},
            reason=f'主人公がHP{ally_hp}まで減って進軍中のため、次の戦闘で倒れる前に自軍城へ帰還させる')


ATTACK = re.compile(r'(\S+?)しょうぐんが(\S+?)じょうにのりこんだ')
DEFENSE = re.compile(r'(\S+?)じょうがてきにせめこまれ')
BOSS_ENTRY_HOLD_LIMIT = 8   # unmatched boss entry messages before the screen is closed anyway
ROAD_STALEMATE_LIMIT = 2    # unclosed road engagements on one march before it is settled as stopped
OPENING_DIALOGUE_WAIT_LIMIT = 6   # consecutive taunt-visible panels before the existing judgment resumes (chosen bound, not measured)


def _boss_entry_cell(mem, general):
    """The boss castle an entry text names: chapter 4's 「ボスじょう」 is one of
    four 四季王 sites, the one this general is marching on (no site, no guess)."""
    chapter = mem.get('chapter') or 0
    current = _plan_region(mem).get('attack') or {}
    if (chapter == 4 and current.get('general') == general and current.get('castle') in chart.boss_sites(4)
            and current.get('entry_evidence') == 'measured_boss_entry'):
        # The same entry text on the next frame: its march is arrived by now
        # (g1075 08:41:12-22: ヴィーナス's 4-B4 entry, bound once, was held
        # 7 times and then rewritten to ボス without a step).
        return current['castle']
    if chapter == 4:
        # An unconfirmed launch keeps its site as planned_target only (g1075
        # 08:34:57: カペリーニ's 4-B2 entry matched nothing and was held 7 times).
        now = int(mem.get('tick') or 0)
        sorties = [s for s in _sorties(mem).values()
                   if isinstance(s, dict) and s.get('general') == general
                   and (s.get('target') or s.get('planned_target')) in chart.boss_sites(4)]
        # A re-sent step replaces its sortie; the retired attempt still names
        # the site this general is marching to.
        retired = _world(mem).get('retired_sorties')
        for rows in (retired.values() if isinstance(retired, dict) else ()):
            sorties.extend(s for s in rows or ()
                           if isinstance(s, dict) and s.get('general') == general
                           and (s.get('target') or s.get('planned_target')) in chart.boss_sites(4))
        active = [s for s in sorties if s.get('status') in ('en_route', 'launched_unconfirmed')]
        sites = {s.get('target') or s.get('planned_target') for s in active}
        if len(sites) == 1:
            return sites.pop()
        if not active:
            overdue = [s for s in sorties if s.get('status') == 'overdue'
                       and type(s.get('tick')) is int
                       and 0 <= now - s['tick'] < SITE_LATE_ENTRY_TICKS]
            if overdue:
                newest = max(s['tick'] for s in overdue)
                sites = {s.get('target') or s.get('planned_target') for s in overdue if s['tick'] == newest}
                if len(sites) == 1:
                    return sites.pop()
    return chart.boss_castle(chapter)


def _friendly_general(mem, general):
    """This run's own receipts mark the general as ours.

    Only measured evidence counts: a sortie record (even one whose march
    bound expired), a garrison/general-list row, this month's roster
    receipt, or a launched record. Enemy generals never enter these stores.
    """
    if not isinstance(general, str) or not general or general in (NAME, 'しゅじんこう'):
        return general in (NAME, 'しゅじんこう')
    for pool in (_world(mem).get('sorties'), _world(mem).get('retired_sorties')):
        if not isinstance(pool, dict):
            continue
        for row in pool.values():
            items = row if isinstance(row, list) else (row,)
            if any(isinstance(s, dict) and s.get('general') == general for s in items):
                return True
    for present in (_world(mem).get('garrison') or {}).values():
        if isinstance(present, (list, tuple)) and general in present:
            return True
    for info in (_world(mem).get('launched') or {}).values():
        if isinstance(info, dict) and info.get('general') == general:
            return True
    try:
        from ..os_layer import roster
        receipt = roster.fresh(mem)
    except Exception:
        receipt = None
    return isinstance(receipt, dict) and general in (receipt.get('names') or ())


def _boss_entry_seed(mem, general, castle, step):
    """Open the pre-combat record measured by a boss-entry message.

    The message proves the actor, castle, side and entry evidence only.  HP
    and the opponent stay unknown until a measured combat panel explicitly
    hands the seed off; never backfill them from reference maxima.
    """
    current = mem.get('battle')
    if isinstance(current, dict) and current.get('panel') != 'boss_entry_seed':
        return current
    if (isinstance(current, dict) and current.get('panel') == 'boss_entry_seed'
            and current.get('ally') == general and current.get('castle') == castle):
        if current.get('step') is None:
            # A hold pre-seed created before the launch snapshot was readable
            # may only gain its kit context now (U2 resolution, idempotent).
            resolved_step, resolved_cards = _measured_boss_kit(mem, general, castle)
            if resolved_step is not None:
                current['step'] = resolved_step
                current['kit_source'] = 'measured_boss_kit'
                if not current.get('planned_cards') and resolved_cards:
                    current['planned_cards'] = list(resolved_cards)
        return current
    if isinstance(current, dict) and current.get('panel') == 'boss_entry_seed':
        _close_boss_entry_seed(
            mem, current, 'boss_attack_started',
            '連続したボス突入文で戦闘前記録を置き換えるため、旧seedを未実測のまま閉じる',
            preserve_attack=True)
    kit_step, kit_cards, kit_source = None, None, None
    if step is None:
        kit_step, kit_cards = _measured_boss_kit(mem, general, castle)
        if kit_step is not None:
            step = kit_step
            kit_source = 'measured_boss_kit'
    enemy_expected = chart.BOSSES.get(mem.get('chapter') or 0)
    cur = mem['battle'] = {
        'enemy': None, 'enemy_expected': enemy_expected, 'ally': general,
        'start_enemy_hp': None, 'start_ally_hp': None,
        'enemy_hp': None, 'ally_hp': None,
        'cards_used': [], 'plan': None, 'cards_selected': [], 'cards_missing': [],
        'cards_unclassified': [], 'card_consumption_complete': True,
        'card_evidence_version': 1, 'card_hp_unread': True,
        'panel': 'boss_entry_seed', 'precombat': True, 'summon_scene': True,
        'castle': castle, 'side': 'attack', 'step': step,
        'entry_evidence': 'measured_boss_entry',
    }
    if kit_source is not None:
        cur['kit_source'] = kit_source
    _bind_battle_strategy(mem, cur)
    cur['planned_cards'] = list(_planned_battle_cards(mem, cur, enemy_expected))
    if not cur['planned_cards'] and kit_cards:
        cur['planned_cards'] = list(kit_cards)
    _record(mem, 'boss_battle_seeded', **_battle_labels(cur), ally=general,
            enemy_expected=enemy_expected, castle=castle, side='attack',
            planned_cards=list(cur.get('planned_cards') or []),
            observed_metric={'general': general, 'castle': castle,
                             'enemy_expected': enemy_expected,
                             'kit_step': kit_step if kit_source is not None else step,
                             'kit_source': kit_source,
                             'start_ally_hp': None, 'start_enemy_hp': None},
            reason='実測ボス突入文から戦闘前記録を作り、HPと敵名は実測パネルまで空のまま保持')
    return cur


def _is_boss_entry_seed(cur):
    return (isinstance(cur, dict) and cur.get('panel') == 'boss_entry_seed'
            and cur.get('precombat') is True)


def _prepare_boss_seed_handoff(mem, cur, b):
    """Explicitly carry seed context through the standard two-reading opening.

    The first complete panel is only the first reading: never pre-approve
    ``battle_seen`` or ``melee_opening_candidate``.  The seed stays in
    ``mem['battle']`` until the second identical measured reading, so its
    summon pacing and card context remain live while only the standard latch
    advances; that second reading is what lets the normal opening builder own
    HP bookkeeping and battle_start.
    """
    reading = [b.enemy, b.ally]
    if _is_boss_entry_seed(cur):
        if b.ally != cur.get('ally'):
            _close_boss_entry_seed(
                mem, cur, 'battle',
                'ボス突入の戦闘前記録と別将軍の完全パネルが観測されたため、seedを吸収せず閉じて標準の2回同一読みへ戻す')
            return None
        pending = mem.get('boss_seed_handoff')
        if isinstance(pending, dict) and mem.get('battle_seen') == reading:
            mem.pop('boss_seed_handoff', None)
            seed = dict(cur)
            mem.pop('battle', None)
            return seed
        if not isinstance(pending, dict):
            mem['boss_seed_handoff'] = {'seed': dict(cur)}
        mem['battle_seen'] = None
        mem.pop('melee_opening_candidate', None)
        return None
    pending = mem.get('boss_seed_handoff')
    if cur is None and isinstance(pending, dict):
        seed = pending.get('seed')
        if not isinstance(seed, dict) or b.ally != seed.get('ally'):
            mem.pop('boss_seed_handoff', None)
            return None
        if mem.get('battle_seen') == reading:
            mem.pop('boss_seed_handoff', None)
            return dict(seed)
    return None


def _screen_own_general(screen):
    """The own general uniquely readable on this screen, or None."""
    names = []
    panel = getattr(screen, 'battle', None)
    ally = getattr(panel, 'ally', None) if panel is not None else None
    if isinstance(ally, str) and ally and UNKNOWN not in ally:
        names.append(ally)
    for row in getattr(screen, 'egg_rows', None) or ():
        if getattr(row, 'side', None) != 'ally':
            continue
        name = getattr(row, 'name', None)
        if not isinstance(name, str) or not name or UNKNOWN in name:
            continue
        mapped = 'しゅじんこう' if name == NAME else name
        if general_max_hp(mapped) is not None and name not in names:
            names.append(name)
    return names[0] if len(names) == 1 else None


def expire_boss_entry_hold(mem):
    """Tick-based expiry for a boss entry hold whose general never reappears.

    ``consume_boss_entry_hold`` only evaluates expiry when this general's
    own panel is observed; under month-processing foreground ownership the
    panel may not come for hundreds of ticks, leaving the seed hanging
    (#6837: 600s of zero battle decisions until the month audit noticed).
    Apply the same late-entry window every tick so bot-side recovery does
    not wait for the audit.  Legacy tick-less holds stay on the fail-closed
    pull path in ``consume_boss_entry_hold``.
    """
    held = mem.get('boss_entry_hold') if isinstance(mem, dict) else None
    if not isinstance(held, dict) or not held:
        return False
    hold_tick, now = held.get('tick'), mem.get('tick')
    if type(hold_tick) is not int or type(now) is not int:
        return False
    general = _boss_entry_hold_general(mem)
    if not general:
        return False
    castle = held.get('castle')
    if not (isinstance(castle, str) and castle):
        castle = _boss_entry_cell(mem, general)
    if not (isinstance(castle, str) and castle):
        castle = chart.boss_castle(mem.get('chapter') or 0)
    limit = _boss_late_entry_ticks(mem, castle)
    if 0 <= now - hold_tick < limit:
        return False
    mem.pop('boss_entry_hold', None)
    cur = mem.get('battle')
    if _is_boss_entry_seed(cur) and cur.get('ally') == general:
        _close_boss_entry_seed(
            mem, cur, 'battle',
            'ボス突入保留の遅延窓をtick基準で超えたため、保留中seedを閉じる')
    _record(mem, 'situation_held', screen='tick_expiry',
            observed_metric={'general': general, 'castle': castle,
                             'message': held.get('text'),
                             'hold_tick': hold_tick, 'tick': now,
                             'window_ticks': limit,
                             'release_trigger': 'tick_expiry'},
            reason='実測ボス突入文の保留が遅延窓を超えたためtick基準で破棄'
                   '（将軍のパネルが出現しないまま期限切れ）')
    return True


def consume_boss_entry_hold(mem, screen):
    """Release a held boss entry when this same general's fight is measured (U4).

    Called after ``battle_step``'s complete-panel verification (before
    ``_prepare_boss_seed_handoff``) and right after ``egg_battle_step``'s kind
    check — never from ``observe_entry_return``.  A management-screen return
    discards the hold.  A matching general with a live real battle keeps the
    hold; inside the late-entry window the seed is ensured, the hold popped,
    ``plan.attack``/``_remember_boss_entry`` restored and the release recorded;
    past the window no seed is made and ``situation_held`` is recorded.
    A live real (non-seed) battle releases only when it is this boss
    castle's attack; defense/other battles keep the hold untouched. A
    legacy hold without an integer ``tick`` never releases: it is treated
    as expired and discarded fail-closed.
    """
    held = mem.get('boss_entry_hold') if isinstance(mem, dict) else None
    if not isinstance(held, dict) or not held:
        return False
    kind = getattr(screen, 'kind', None)
    if kind in ENTRY_RETURN_KINDS:
        mem.pop('boss_entry_hold', None)
        return False
    general = _boss_entry_hold_general(mem)
    if not general or _screen_own_general(screen) != general:
        return False
    cur = mem.get('battle')
    if (isinstance(cur, dict) and cur.get('ally') and cur.get('ally') != general
            and not _is_boss_entry_seed(cur)):
        return False  # another general's real battle is still alive
    if isinstance(cur, dict) and cur and not _is_boss_entry_seed(cur):
        # A live real battle is released only for this general's own boss-
        # castle attack; a defense (or another castle's) fight must never
        # have plan.attack overwritten by the held boss entry. Keep the
        # hold intact while that fight is alive.
        if not (cur.get('side') == 'attack'
                and chart.is_boss_castle(cur.get('castle') or '')):
            return False
    castle = held.get('castle')
    if not (isinstance(castle, str) and castle):
        castle = _boss_entry_cell(mem, general)
    if not (isinstance(castle, str) and castle):
        castle = chart.boss_castle(mem.get('chapter') or 0)
    hold_tick, now = held.get('tick'), mem.get('tick')
    limit = _boss_late_entry_ticks(mem, castle)
    # Fail-closed for the legacy tick-less hold: without an integer tick the
    # late-entry window cannot be verified, so treat it as expired instead
    # of releasing it without bound.
    expired = type(hold_tick) is not int or (
        type(now) is int and not 0 <= now - hold_tick < limit)
    if expired:
        mem.pop('boss_entry_hold', None)
        if _is_boss_entry_seed(cur) and cur.get('ally') == general:
            _close_boss_entry_seed(
                mem, cur, kind or 'battle',
                'ボス突入保留の遅延窓を超えたため、保留中seedを閉じる')
        _record(mem, 'situation_held', screen=kind,
                observed_metric={'general': general, 'castle': castle,
                                 'message': held.get('text'),
                                 'hold_tick': hold_tick, 'tick': now,
                                 'window_ticks': limit,
                                 'release_trigger': kind},
                reason=('整数tickの無い旧形式のボス突入保留のため期限切れとして破棄'
                        if type(hold_tick) is not int else
                        '実測ボス突入文の保留が遅延窓を超えたため、seedを作らず保留を破棄'))
        return False
    seed = _boss_entry_seed(mem, general, castle, None)
    if not isinstance(seed, dict) or seed.get('ally') != general:
        return False
    step = seed.get('step')
    if step is None:
        kit_step, kit_cards = _measured_boss_kit(mem, general, castle)
        if kit_step is not None:
            step = kit_step
            seed['step'] = step
            seed['kit_source'] = 'measured_boss_kit'
            if not seed.get('planned_cards') and kit_cards:
                seed['planned_cards'] = list(kit_cards)
    if step is None:
        matched_step, match, _matched = _match_sortie_record(mem, castle, general)
        if (match == 'matched' and matched_step
                and _is_boss_order(_order_for_step(mem, matched_step), mem)):
            step = matched_step
            if seed.get('step') is None:
                seed['step'] = step
            if not seed.get('planned_cards'):
                planned = _planned_battle_cards(
                    mem, seed, seed.get('enemy_expected')
                    or chart.BOSSES.get(mem.get('chapter') or 0))
                if planned:
                    seed['planned_cards'] = list(planned)
    mem.pop('boss_entry_hold', None)
    _plan_region(mem)['attack'] = {'general': general, 'castle': castle, 'side': 'attack',
                                   'step': step, 'entry_evidence': 'measured_boss_entry'}
    _remember_boss_entry(mem, general, castle, step)
    _record(mem, 'attack_observed', chart_step=step, general=general, castle=castle,
            expected_metric=None, release_trigger=kind,
            observed_metric={'general': general, 'message': held.get('text'),
                             'release_trigger': kind, 'screen_kind': kind,
                             'kit_step': step},
            deviation_reason='boss_entry_hold_released',
            reason='保留した実測ボス突入文と同一将軍の戦闘画面が一致したため保留を解放する')
    return True


def _confirm_boss_probe(mem, step, boss_cell, general):
    """Fix the chapter's boss candidate on the one a measured entry used.

    Read after ``_bind_sortie``: it may have promoted a retired attempt, whose
    candidate is the one this general actually marched on.
    """
    if not chart.BOSS_CELL_PROBES.get(mem.get('chapter') or 0):
        # A measured boss cell has no candidates to fix. A march launched by
        # older code still carries its ``aimed_probe`` (chapter 12's waves at
        # [482, 253] crossed the temple); recording that pin again would
        # only mislead the logs.
        return
    if chart.confirmed_boss_probe(mem) is not None:
        return
    sortie = _sorties(mem).get(step)
    if not isinstance(sortie, dict) or sortie.get('general') != general:
        return
    index = sortie.get('aimed_probe')
    if not isinstance(index, int) or isinstance(index, bool):
        return
    aimed = sortie.get('aimed_probe_cell')
    if (isinstance(aimed, (list, tuple)) and len(aimed) == 2
            and all(type(item) is int for item in aimed)):
        cell = (aimed[0], aimed[1])
    else:
        cell = chart.boss_probe_cell(mem.get('chapter') or 0, boss_cell, index)
    mem['boss_probe_confirmed'] = index
    mem.pop('boss_probe_confirmed_misses', None)
    if cell is not None:
        mem['boss_probe_confirmed_cell'] = list(cell)
    _record(mem, 'boss_probe_confirmed', chart_step=step, general=general,
            observed_metric={'probe_index': index, 'cell': list(cell or ())},
            reason='実測の突入文と一致した出撃の候補セルを、この章のボス行き先に固定する')


def message_step(screen: Screen, mem):
    text = screen.text
    encounter = re.fullmatch(r'([^\ufffd\s]+)しょうぐんがてきとそうぐうしました!!', text)
    if encounter:
        general = encounter[1]
        if general != NAME and general_max_hp(general) is None:
            return []
        _record(mem, 'field_encounter_observed', general=general, castle=None,
                observed_metric={'message': text, 'location': 'field'},
                reason='実測の敵との遭遇告知を確認したため会話を進める')
        from .map import confirm_sortie_launch_from_field
        confirm_sortie_launch_from_field(mem, general=general,
                                         evidence='field_encounter_observed')
        return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    boss_entry = re.fullmatch(r'([^\ufffd\s]+)しょうぐんがボスじょうにせめこんだ!!', text)
    if boss_entry:
        general = boss_entry.group(1)
        boss_cell = _boss_entry_cell(mem, general)
        current = _plan_region(mem).get('attack') or {}
        step, match, matched_sortie = _match_sortie_record(mem, boss_cell, general)
        if (match != 'matched' and current.get('castle') == boss_cell
                and current.get('general') == general
                and current.get('entry_evidence') == 'measured_boss_entry'):
            _pop_boss_entry_hold_for(mem, general)
            return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]              # same entry text still on screen
        # Base boss order or an adjusted/interim boss order (generation-scoped id):
        # the launched order itself must target this chapter's boss castle.
        if not _is_boss_order(_order_for_step(mem, step), mem):
            if match == 'ambiguous':
                # Two sorties of this general are still heading for the boss
                # castle (g460 17:10: the base order and its adjusted wave), so
                # the order id is unknown. Never bind either of them - but the
                # message is measured and the screen must keep moving.
                _boss_entry_seed(mem, general, boss_cell, None)
                _record(mem, 'attack_observed', chart_step=None, general=general, castle=boss_cell,
                        expected_metric=None,
                        observed_metric={'general': general, 'message': text, 'sortie_match': match},
                        deviation_reason='ambiguous_sortie',
                        reason='ボス城への出撃が複数在途のため注文は特定せず、実測文のみで進行')
                _plan_region(mem)['attack'] = {'general': general, 'castle': boss_cell, 'side': 'attack',
                                 'step': None, 'entry_evidence': 'measured_boss_entry'}
                _remember_boss_entry(mem, general, boss_cell, None)
                _pop_boss_entry_hold_for(mem, general)
                return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
            held = mem.get('boss_entry_hold') or {}
            same_text = held.get('text') == text
            held_n = held.get('n')
            misses = (held_n + 1 if type(held_n) is int else 1) if same_text else 1
            hold_tick = int(mem.get('tick') or 0)
            if misses < BOSS_ENTRY_HOLD_LIMIT:
                mem['boss_entry_hold'] = {'text': text, 'n': misses, 'tick': hold_tick}
                chapter = mem.get('chapter')
                if (type(chapter) is int and 1 <= chapter <= 12
                        and chart.is_boss_castle(boss_cell)):
                    # U3: 先行 seed を保留中から作る (冪等)。画面は閉じず
                    # plan.attack は立てないまま、後の完全パネル/卵メニューで
                    # consume_boss_entry_hold が文脈を引き継ぐ。
                    _boss_entry_seed(mem, general, boss_cell, None)
                _record(mem, 'situation_held', screen='boss_attack_started',
                        observed_metric={'message': text, 'sortie_match': match,
                                         'hold_count': misses, 'tick': hold_tick},
                        reason='実測ボス突入文を読んだが出撃注文と一致しないため保留')
                return []
            # Unmatched for the whole limit: the game already committed this
            # attack, so holding the message freezes the screen forever
            # (g460 16:43-). Close it and let the battle be measured.
            mem.pop('boss_entry_hold', None)
            _boss_entry_seed(mem, general, boss_cell, step)
            _record(mem, 'attack_observed', chart_step=step, general=general, castle=boss_cell,
                    expected_metric=None,
                    observed_metric={'general': general, 'message': text, 'sortie_match': match},
                    deviation_reason='boss_entry_hold_released',
                    reason=f'出撃注文と一致しない突入文を{BOSS_ENTRY_HOLD_LIMIT}回保留したため表示を閉じる')
            _plan_region(mem)['attack'] = {'general': general, 'castle': boss_cell, 'side': 'attack',
                             'step': step, 'entry_evidence': 'measured_boss_entry'}
            _remember_boss_entry(mem, general, boss_cell, step)
            return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
        _bind_sortie(mem, step, boss_cell, general, preferred=matched_sortie)
        if match == 'matched':
            _confirm_boss_probe(mem, step, boss_cell, general)
        from .camp_recheck import observe_bound_departure
        observe_bound_departure(mem, step, general)
        _plan_region(mem)['attack'] = {'general': general, 'castle': boss_cell, 'side': 'attack', 'step': step,
                         'entry_evidence': 'measured_boss_entry'}
        _remember_boss_entry(mem, general, boss_cell, step)
        _boss_entry_seed(mem, general, boss_cell, step)
        _pop_boss_entry_hold_for(mem, general)
        _record(mem, 'attack_observed', chart_step=step, general=general, castle=boss_cell,
                expected_metric={'general': general}, observed_metric={'general': general, 'message': text},
                reason='実測済みのボス城突入文と出撃将軍が一致')
        return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    m = ATTACK.search(text)
    if m:
        general, castle = m.groups()
        observe_chapter_castle(mem, castle)
        castle = _castle_label(mem, castle)
        launched = (_world(mem).get('launched') or {}).get(castle) or {}
        current = _plan_region(mem).get('attack') or {}
        step, match, matched_sortie = _match_sortie_record(mem, castle, general)
        if match != 'matched' and current.get('castle') == castle and current.get('general') == general:
            return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]              # same entry text still on screen
        # 'legacy' is our own launched record for this general and castle; it
        # may carry no step (g839 step 4210: アマンディーヌ read as side='enemy',
        # which switched off the value-aware retreat policy). A sortie record,
        # garrison row or roster receipt proves ours even when the march bound
        # expired (g1133 2026-11-05: ピスタチオ's 1651-tick march to ユージア
        # matched nothing, ran as side 'enemy', and he retreated at 9 vs 7).
        ours = (step is not None or match in ('ambiguous', 'legacy')
                or general in (NAME, 'ヴィーナス', 'ココット', 'ゼウス')
                or _friendly_general(mem, general))
        side = 'attack' if ours else 'enemy'
        _bind_sortie(mem, step, castle, general, preferred=matched_sortie)
        from .camp_recheck import observe_bound_departure
        observe_bound_departure(mem, step, general)
        _record(mem, 'attack_observed', chart_step=step, general=general, castle=castle,
                expected_metric=launched.get('general'), observed_metric=general,
                deviation_reason=(None if step or not ours
                                  else 'ambiguous_sortie' if match == 'ambiguous' else 'unplanned_attack'),
                reason='のりこんだ表示')
        mem.pop('battle_opening_panel', None)
        _plan_region(mem)['attack'] = {'general': general, 'castle': castle, 'side': side, 'step': step}
        return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    m = DEFENSE.search(text)
    if m:
        castle = m.group(1)
        observe_chapter_castle(mem, castle)
        castle = _castle_label(mem, castle)
        if (_plan_region(mem).get('attack') or {}).get('castle') != castle or (_plan_region(mem).get('attack') or {}).get('side') != 'defense':
            _record(mem, 'defense_observed', castle=castle, reason='せめこまれました表示')
            # Keep the threat on the books: the corridor keeps two residents
            # home at a front that has just been attacked (g1163 2026-11-13:
            # オオキク was retaken at 14:05, counter-attacked from 14:15, and
            # lost again while the attack on ナッテ held only one defender).
            mem.setdefault('defense_seen', {})[castle] = int(mem.get('tick') or 0)
            mem['world_map_due'] = True      # the castle may have fallen without a battle
        mem.pop('battle_opening_panel', None)     # a new fight: its own panel is still to come
        _plan_region(mem)['attack'] = {'general': None, 'castle': castle, 'side': 'defense', 'step': None}
        return [hold_a(BATTLE_TEXT_HOLD_A_FRAMES)]
    return None


def _note_boss_panel_hp(mem, battle):
    """Remember the boss HP shown on an opening battle panel.

    The ch9 boss (ハデス) is met by a field ambush, not a charted boss sortie,
    so ``battle_menus.note_boss_monster_hp`` — which keys off
    ``plan.attack.castle`` being a boss castle — never records the reading
    (live g1288 2026-11-20 20:46: the first boss battle happened but
    ``boss_hp_seen`` stayed None). Key off the enemy name instead so the
    remaining HP, and whether a wave hurt the boss, is measurable.
    """
    enemy, hp = getattr(battle, 'enemy', None), getattr(battle, 'enemy_hp', None)
    if not isinstance(enemy, str) or type(hp) is not int or not 0 < hp <= 9999:
        return
    names = set(chart.BOSSES.values()) | set(reference.BOSS_GENERALS)
    names.add(chart.boss_castle(mem.get('chapter') or 0))
    if enemy not in names and not reference.is_boss_target(enemy):
        return
    seen = {'monster': enemy, 'hp': hp, 'general': getattr(battle, 'ally', None),
            'tick': int(mem.get('tick') or 0)}
    mem['boss_hp_seen'] = seen
    history = mem.get('boss_hp_history')
    history = history if isinstance(history, list) else []
    last = history[-1] if history else None
    if not isinstance(last, dict) or any(last.get(key) != seen[key] for key in ('monster', 'hp', 'general')):
        history.append(seen)
        mem['boss_hp_history'] = history[-8:]
