"""判断層: judgments for non-battle events (trade offers, monster skills).

Whether a traded general is weak enough to accept, and which monster skill
belongs to whom and helps or heals.
"""
from __future__ import annotations

from ... import hanjuku_chart as chart, hanjuku_reference as reference
from ..os_layer.readers import _fold_skill
from ..os_layer.world import NAME


TRADE_WEAK_MAX_HP = 50          # owner 2026-10-11: weak generals may be traded away
TRADE_WEAK_MAX_COMBAT = 10


def trade_accept_weak(mem, name):
    """(accept, evidence): only a clearly weak, non-chart, non-hero general.

    Owner (2026-10-11): 花いちもんめは強い将軍と弱い将軍が交換されがちなので、
    強い将軍が指定された時は断る / 弱い将軍なら受ける. Strength is the static
    gcgx shogun.html row (max HP, 戦闘). An unread or unknown name declines.
    """
    from ...hanjuku_reference import general_strength
    chart_generals = {o.get('general') for o in chart.all_orders(mem.get('chapter') or 0)}
    stats = general_strength(name)
    evidence = {'general': name, 'stats': list(stats[:2]) if stats else None,
                'max_hp_limit': TRADE_WEAK_MAX_HP, 'combat_limit': TRADE_WEAK_MAX_COMBAT}
    if not name or name == NAME or name in chart_generals or stats is None:
        evidence['rule'] = ('unread' if not name else 'hero' if name == NAME
                            else 'chart_general' if name in chart_generals else 'unknown')
        return False, evidence
    weak = stats[0] < TRADE_WEAK_MAX_HP and stats[1] < TRADE_WEAK_MAX_COMBAT
    evidence['rule'] = 'weak' if weak else 'strong'
    return weak, evidence
# Battle HP is represented on screen and throughout the policy as a four-digit
# value capped at 9999.  Balloon Finch's owner-directed tactic depends on the
# actual cap, not on the largest HP value observed so far in this battle.
BALLOON_FINCH_MAX_HP = 9999


_MONSTER_SKILLS = {name: frozenset(_fold_skill(s) for s in skills)
                   for name, skills in reference.MONSTER_SKILLS.items()}
# Exact observed display spellings (g747 native frames 8867/8868, g1153
# monster panels). Keep the reference name and unrelated monster policies
# unchanged; no fuzzy matching.
_MONSTER_DISPLAY_ALIASES = {
    'フリージボーイ': 'フリージーボーイ',
    'タマゴキャリー': 'たまごキャリー',
    'てつじん8ごう': 'てつじん８ごう',
}
_MONSTER_EFFECTS = frozenset(_fold_skill(s) for s in reference.MONSTER_EFFECT_SKILLS)
_MONSTER_HEALS = frozenset(_fold_skill(s) for s in reference.MONSTER_HEAL_SKILLS)
_MONSTER_INSTANT_DEATH = frozenset(_fold_skill(s)
                                   for s in reference.MONSTER_INSTANT_DEATH_SKILLS)
# Instant death against a general with soldiers present (or unread), and
# against a monster/boss, is only an unproven candidate (v2044): it ranks
# above a pure zero-effect/status row (0) but below every positive-damage
# row.  The self-damage check (-1) in ``_score_monster_attack`` runs first,
# so a self-damaging instant-death row is never promoted to this tier.
INSTANT_DEATH_CANDIDATE_SCORE = 0.5


# A status-locked summon is offered only this row in place of its techniques.
_STATUS_LOCKED_ROW = _fold_skill('じっとがまん')
# Our command box is drawn in the right half (rows at x=176), the enemy's in
# the left half (x=40). Same split as battle_menus.HUMAN_COMMAND_SCROLL_X_MIN.
_OWN_MENU_X_MIN = 168


def _menu_column_owner(skill_lines) -> str | None:
    """The side whose command box holds the rows, from their position."""
    xs = [spans[0][0] for spans in
          (line.spans() for line in skill_lines if hasattr(line, 'spans')) if spans]
    if not xs:
        return None
    if min(xs) >= _OWN_MENU_X_MIN:
        return 'ally'
    return 'enemy' if max(xs) < _OWN_MENU_X_MIN else None


def _monster_owner(skill_lines, ally, enemy) -> str | None:
    """Which side the visible skill rows belong to, or None when ambiguous.

    Two copies of one summon share their techniques, and a status-locked
    summon shows じっとがまん instead of them; the box position settles both.
    Live 2026-12-22 23:59 なると対なると: with no owner every rule for our own
    menu was off, so うずまき was sent again and again after it had landed.
    """
    shown = {_fold_skill(''.join(line.known.split())) for line in skill_lines}
    ally_set = _MONSTER_SKILLS.get(
        _MONSTER_DISPLAY_ALIASES.get(ally.name, ally.name)) if ally else None
    enemy_set = _MONSTER_SKILLS.get(
        _MONSTER_DISPLAY_ALIASES.get(enemy.name, enemy.name)) if enemy else None
    hit_ally = bool(shown & ally_set) if ally_set else False
    hit_enemy = bool(shown & enemy_set) if enemy_set else False
    if hit_ally and not hit_enemy:
        return 'ally'
    if hit_enemy and not hit_ally:
        return 'enemy'
    if hit_ally or shown == {_STATUS_LOCKED_ROW}:
        return _menu_column_owner(skill_lines)
    return None


def _monster_menu_attackless(owner, ally, enemy, skills) -> bool:
    """Both visible skills are measured at zero damage against this opponent.

    A summon with two effect-only skills can spend every turn picking a
    command that cannot move the enemy panel: g1153 2026-11-08 17:45-17:47
    とうめいにんげん (イタズラがき / イナイイナイバア) faced a transformed
    ゼウス, kept it at 85 HP for seven own turns while its own HP fell
    44 -> 31 -> 21 -> 11 -> 1, and the summon was lost without damage.

    Only the transcribed 対モ/対将 table is accepted, and only for the exact
    two-skill display spelling of an owned menu. Unread labels, an unknown
    monster or a missing row keep the existing policy (fail closed).
    """
    if owner != 'ally' or ally is None or enemy is None or len(skills) != 2:
        return False
    attack_data = getattr(reference, 'MONSTER_ATTACK_DATA', None)
    if not isinstance(attack_data, dict):
        return False
    data = attack_data.get(ally.name) or attack_data.get(_monster_display_name(ally.name))
    if not (isinstance(data, dict) and 'skill1' in data and 'skill2' in data):
        return False
    rows = (data['skill1'], data['skill2'])
    if not all(isinstance(row, (tuple, list)) and len(row) >= 4 for row in rows):
        return False
    if [_fold_skill(s) for s in skills] != [_fold_skill(row[0]) for row in rows]:
        return False
    # 威力0 HP半減, 自爆 and HP吸収 do move the enemy panel (owner 2026-12-22).
    if (any(_zero_power_kind(row[0]) in ('halve', 'self_destruct', 'drain') for row in rows)
            and not any(_fold_skill(row[0]) in _MONSTER_INSTANT_DEATH for row in rows)):
        return False
    column = 1 if _is_monster_opponent(enemy) else 2
    return all(row[column] == 0 for row in rows)


def _monster_status_repeat_slots(owner, ally, enemy, skills) -> tuple[str, ...]:
    """Slots whose zero-damage effect skill must not be retried on this monster.

    v1948 attempt latch, as revised by v2044: against a known monster
    opponent, a skill that deals no 対モ damage, carries an effect
    (``_MONSTER_EFFECTS``), is not a heal, and whose partner scores strictly
    higher may be tried only once per battle — the caller records the send
    and blocks repeats without reading whether the effect landed.  The
    partner comparison is ``scores[partner] > score`` (not ``> 0``), so the
    instant-death candidate tier (0.5) counts as a higher partner for a
    pure-zero status row: the four instant-death + status monsters
    (とうめいにんげん / ダークエルフ / マミー / クーモン) latch their status
    skill after one try instead of both-zero menus escaping the latch,
    while an instant-death row itself (0.5) is not latched when its status
    partner scores 0.  Existing latches with a positively damaging partner
    (デス / エッグベビー 等) are unchanged.  Every guard fails closed to
    ``()`` (existing policy): general/unknown opponents keep the v1947
    general lock, pure both-zero menus (non-instant-death) keep the
    attackless budget, damaging effect skills (マリオネット等, 対モ威力 > 0)
    and self-damage rows
    (score -1) stay repeatable.
    """
    if owner != 'ally' or ally is None or enemy is None or len(skills) != 2:
        return ()
    if not _is_monster_opponent(enemy):
        return ()
    attack_data = getattr(reference, 'MONSTER_ATTACK_DATA', None)
    if not isinstance(attack_data, dict):
        return ()
    data = attack_data.get(ally.name) or attack_data.get(_monster_display_name(ally.name))
    if not (isinstance(data, dict) and 'skill1' in data and 'skill2' in data):
        return ()
    rows = (data['skill1'], data['skill2'])
    if not all(isinstance(row, (tuple, list)) and len(row) >= 4 for row in rows):
        return ()
    if [_fold_skill(s) for s in skills] != [_fold_skill(row[0]) for row in rows]:
        return ()
    scores = tuple(_score_monster_attack(row, 'monster', multiple=False) for row in rows)
    if not any(score > 0 for score in scores):
        return ()
    slots = []
    for index, (slot, row, score) in enumerate(
            zip(('skill1', 'skill2'), rows, scores)):
        if row[1] != 0 or score < 0:
            continue
        folded = _fold_skill(row[0])
        if folded not in _MONSTER_EFFECTS or folded in _MONSTER_HEALS:
            continue
        if (_zero_power_kind(row[0]) in ('halve', 'drain')
                and _fold_skill(rows[1 - index][0]) not in _MONSTER_INSTANT_DEATH):
            continue            # sure-hit HP loss, not a status that is spent by one try
        if scores[1 - index] > score:
            slots.append(slot)
    return tuple(slots)


def _monster_effectful(skill: str) -> bool:
    return _fold_skill(skill) in _MONSTER_EFFECTS


def _monster_heal(skill: str) -> bool:
    return _fold_skill(skill) in _MONSTER_HEALS


def _monster_damage_second(owner, ally, enemy, skills) -> bool:
    """Prefer an owned regular attack to instant death against a known monster.

    Preserve Excalibur's existing rule. Unicorn needs positive measured HP
    on both sides and its complete two-skill pair; unknown ownership or HP
    never enables the new rule. Retreat remains the caller's priority.
    """
    if (owner != 'ally' or ally is None or enemy is None
            or ally.name not in ('エクスカリバー', 'ユニコーン')
            or enemy.name not in _MONSTER_SKILLS):
        return False
    if ally.name == 'ユニコーン' and not (
            type(ally.hp) is int and ally.hp > 0
            and type(enemy.hp) is int and enemy.hp > 0):
        return False
    return (len(skills) == 2
            and [_fold_skill(s) for s in skills]
            == [_fold_skill(s) for s in reference.MONSTER_SKILLS[ally.name]])


def _monster_damage_first(owner, ally, enemy, skills) -> bool:
    """Naruto's owned complete menu attacks instead of repeating confusion.

    g749 Venus/Queen: repeated swirl selections left Hydra at 367 while
    Naruto fell 330 -> 146 -> 8. Require both current living monster panels;
    a general, unknown owner, partial menu or unread HP keeps existing policy.
    Returning to the egg remains the caller's decision.
    """
    return (owner == 'ally' and ally is not None and enemy is not None
            and ally.name == 'なると' and enemy.name in _MONSTER_SKILLS
            and type(ally.hp) is int and ally.hp > 0
            and type(enemy.hp) is int and enemy.hp > 0
            and len(skills) == 2
            and [_fold_skill(s) for s in skills]
            == [_fold_skill(s) for s in reference.MONSTER_SKILLS['なると']])


def _monster_chikyu_choice(owner, ally, enemy, skills):
    """ちきゅうちゃん's skill by opponent: 'skill2', 'skill1' or None (#3071).

    wikiwiki hjksfc 攻撃データ: a self-destruct wipes a general and his
    soldiers outright, hits a monster for the user's remaining HP and a boss
    for 1/8 of its max HP. おめでとり's あたためる (g1075 10-29 14:13 to
    10-30 06:05) won all six times against a lone general and left
    スプリミョーネ alive at 08:44. ハルマゲドン at HP 1 and 47 left
    ドラゴンフライ and ニンフ alive (10-30 08:08, 09:22) while だいじしん
    halves both sides, so a known general takes ハルマゲドン and a monster or
    boss だいじしん until the blast finishes it or the next turn is not safe
    (``_self_destruct_choice``), and an unknown or unread panel keeps the old policy.
    """
    if not (owner == 'ally' and ally is not None and enemy is not None
            and ally.name == 'ちきゅうちゃん'
            and type(ally.hp) is int and ally.hp > 0
            and type(enemy.hp) is int and enemy.hp > 0
            and len(skills) == 2
            and [_fold_skill(s) for s in skills]
            == [_fold_skill(s) for s in reference.MONSTER_SKILLS['ちきゅうちゃん']]):
        return None
    if _is_monster_opponent(enemy):
        return 'skill2' if _self_destruct_choice(ally, enemy, ('だいじしん',)) else 'skill1'
    if reference.general_strength(enemy.name) is not None:
        return 'skill2'
    return None


def _lampkin_menu(owner, ally, skills):
    """Our ランプキン with its owned two-skill menu (へんなおどり, かぼちゃ)."""
    return bool(owner == 'ally' and ally is not None and ally.name == 'ランプキン'
                and len(skills) == 2
                and [_fold_skill(s) for s in skills]
                == [_fold_skill(s) for s in reference.MONSTER_SKILLS['ランプキン']])


def _lampkin_forced_kind(enemy):
    """Why かぼちゃ is pointless this turn: 'boss' or 'hp1', else None.

    Owner 2026-11-02: ボスモンスターに「かぼちゃ」はきかないので「へんなおどり」
    一択。相手のHPが1なら、そのまま押し切れるので「へんなおどり」一択。

    Owner 2026-11-05: a boss castle's monster keeps changing form (第6話
   ハードマン→ハードロボ, 第12話 クーモン→スーモン→ボイルド), and the later
    forms are not the chapter boss name in ``chart.BOSSES``.  Missing them sent
    かぼちゃ to ハードロボ (live g1133, enemy HP 1127).  Use the reference
    tables' boss classification so every known boss monster counts.
    """
    if enemy is None:
        return None
    name = _monster_display_name(enemy.name)
    if name in chart.BOSSES.values() or reference.is_boss_target(name):
        return 'boss'
    if type(enemy.hp) is int and enemy.hp == 1:
        return 'hp1'
    return None


def _monster_lampkin_choice(owner, ally, enemy, skills):
    """ランプキン takes へんなおどり (skill1) when かぼちゃ is pointless.

    A chapter boss, a named boss general or boss monster, or an opponent left
    at 1 HP always takes skill1. Only an owned complete two-skill menu enables
    the override; any other turn follows the かぼちゃ cycle in ``battle_menus``.
    """
    if not _lampkin_menu(owner, ally, skills) or _lampkin_forced_kind(enemy) is None:
        return None
    return 'skill1'


def _monster_display_name(name):
    return _MONSTER_DISPLAY_ALIASES.get(name, name)


def _is_monster_opponent(enemy):
    """Egg monsters and chapter bosses both use the 対モ damage column."""
    if enemy is None:
        return False
    name = _monster_display_name(enemy.name)
    return (name in _MONSTER_SKILLS or name in reference.BOSS_GENERALS
            or name in chart.BOSSES.values() or name in reference.FINAL_BOSS_FORMS)


def _is_self_damage_skill(skill):
    """Whether a skill damages the user itself.

    Primary source of truth is MONSTER_SELF_DAMAGE_SKILLS (wiki attack-data
    table rows explicitly marked 自爆 / 自分にNダメージ).  The text
    heuristics below are a conservative safety net for skills whose table
    row has not yet been transcribed or whose OCR spelling drifts; they only
    match obvious self-destruct wording and never turn a normal attack into
    self-damage.  Upstream label matching is fail-closed, so this only ever
    sees skill names actually read from the menu.
    """
    if not skill:
        return False
    if _fold_skill(skill) in {_fold_skill(s) for s in reference.MONSTER_SELF_DAMAGE_SKILLS}:
        return True
    text = skill
    return ('ばくはつ' in text or 'じばく' in text or '自爆' in text
            or '自滅' in text or '自己ダメージ' in text)


def _general_damage_total(entry):
    """対将威力×攻撃回数の合計。不正な行・自傷行・威力0行は0。

    ``vs_general`` は実HPダメージではなく威力ランク（2〜15）であり、
    ``_score_monster_attack`` の将軍戦ダメージと同一スケールで比べる。
    実HP（敵将軍HP・兵士HP10）で頭打ちすると人工的な同点が生まれるため、
    ここではクランプしない（v1966、Neonレビュー必須指摘1）。
    """
    if not isinstance(entry, (tuple, list)) or len(entry) < 4:
        return 0
    if len(entry) > 5 and entry[5]:
        return 0
    base = entry[2]
    if type(base) is not int:
        return 0
    hits = entry[3] if type(entry[3]) is int and entry[3] > 0 else 1
    return base * hits


_MONSTER_HALVE = frozenset(_fold_skill(s) for s in reference.MONSTER_HALVE_SKILLS)
_MONSTER_HALVE_ALL = frozenset(_fold_skill(s) for s in reference.MONSTER_HALVE_ALL_SKILLS)
_MONSTER_SELF_DESTRUCT = frozenset(_fold_skill(s)
                                   for s in reference.MONSTER_SELF_DESTRUCT_SKILLS)
_MONSTER_DRAIN = frozenset(_fold_skill(s) for s in reference.MONSTER_DRAIN_SKILLS)
_MONSTER_STATUS_ONLY = {_fold_skill(s): status
                        for s, status in reference.MONSTER_STATUS_ONLY_SKILLS.items()}
# ALL技 against one monster lands a random number of times (live: 5.1 for
# けむにまく, 5.3 for しょうかえき, 1.2 for ドラゴンアタック). Our own damage is
# estimated low and the enemy's high, so a race is never called won too early.
ALL_HITS_OURS, ALL_HITS_THEIRS = 3, 5
# FC2 解析: every general fights a monster with 防御4 and 速さ4.
GENERAL_DEFENSE, GENERAL_SPEED = 4, 4
# FC2 解析: クーモン/スーモン start the fight hardened to 防御14.
_HARDENED_BOSSES = frozenset({'クーモン', 'スーモン'})
HARDENED_DEFENSE = 14
UNKNOWN_DAMAGE = 40          # neither side's stats known: an ordinary single hit


def _zero_power_kind(skill) -> str | None:
    """What a 威力0 technique really does (owner 2026-12-22), else None."""
    folded = _fold_skill(skill)
    if folded in _MONSTER_HALVE:
        return 'halve'
    if folded in _MONSTER_SELF_DESTRUCT:
        return 'self_destruct'
    if folded in _MONSTER_DRAIN:
        return 'drain'
    if folded in _MONSTER_STATUS_ONLY:
        return 'status'
    return None


def _monster_stats(name):
    name = _monster_display_name(name)
    return reference.egg_monster_stats(name) or reference.EGG_MONSTER_STATS.get(name)


def _is_boss_panel(enemy) -> bool:
    name = _monster_display_name(enemy.name)
    return (name in chart.BOSSES.values() or name in reference.FINAL_BOSS_FORMS
            or reference.is_boss_target(name))


def _boss_max_hp(enemy) -> int:
    """The boss's reference maximum, never below the HP on the panel."""
    name = _monster_display_name(enemy.name)
    stats = reference.EGG_MONSTER_STATS.get(name)
    return max(enemy.hp, reference.BOSS_HP.get(name) or 0, stats[0] if stats else 0)


def _expected_skill_damage(user_name, target_name, row, *, all_hits) -> int | None:
    """FC2 式: (攻撃−防御)×威力＋乱数(0〜命中−1), 命中 (命中−速さ)×8＋乱数>128."""
    user, target = _monster_stats(user_name), _monster_stats(target_name)
    if row[1] <= 0:
        return 0
    if user is None:
        return None
    defense, speed = (target[2], target[4]) if target else (GENERAL_DEFENSE, GENERAL_SPEED)
    if _monster_display_name(target_name) in _HARDENED_BOSSES:
        defense = HARDENED_DEFENSE
    hits = all_hits if len(row) > 4 and row[4] is True else max(1, row[3])
    chance = min(1.0, max(0.0, (127 + (user[3] - speed) * 8) / 256))
    return int((max(0, user[1] - defense) * row[1] + (user[3] - 1) / 2) * hits * chance)


def _incoming_damage(ally, enemy) -> int | None:
    """The enemy monster's strongest technique against our summon, all hits."""
    data = (reference.MONSTER_ATTACK_DATA.get(enemy.name)
            or reference.MONSTER_ATTACK_DATA.get(_monster_display_name(enemy.name)))
    if not isinstance(data, dict):
        return None
    values = [_expected_skill_damage(enemy.name, ally.name, row, all_hits=ALL_HITS_THEIRS)
              for row in data.values()]
    return None if any(v is None for v in values) else max(values)


def _self_destruct_choice(ally, enemy, partner_row) -> tuple[bool, str] | None:
    """Whether to spend the summon on its 自爆 now, with the reason.

    The blast always lands: a general and his soldiers are wiped out, a
    monster loses the user's remaining HP and a boss 1/8 of its maximum. The
    summon is gone afterwards, so apart from a killing blow it waits for the
    last turn on which it is still sure to be alive. Live 2026-12-18 09:48:
    ちきゅうちゃん (HP343) kept using だいじしん on エッグママ (HP261) and was
    lost; the blast (2345/8 = 293) would have won.
    """
    known = _monster_stats(ally.name)
    if not _is_monster_opponent(enemy):
        if (known and ally.hp * 3 <= known[0]
                and reference.general_strength(enemy.name) is not None):
            return True, '残りHPが少なく倒される前に、将軍と兵士を確定で全滅させる自爆で決着させる'
        return None
    boss = _is_boss_panel(enemy)
    blast = _boss_max_hp(enemy) // 8 if boss else ally.hp
    kills = blast >= enemy.hp + reference.ENDURE_HEADROOM + 1
    if len(partner_row) >= 4:
        ours = _expected_skill_damage(ally.name, enemy.name, partner_row, all_hits=ALL_HITS_OURS)
        if ours is not None and ours >= enemy.hp + reference.ENDURE_HEADROOM + 1:
            return None         # the ordinary technique finishes it and keeps the summon
    if boss and kills:
        return True, f'ボスへの自爆は最大HPの1/8（{blast}）で必中のため、残りHP{enemy.hp}を倒し切る'
    incoming = _incoming_damage(ally, enemy)
    if incoming is None:
        return None
    left = max(1, ally.hp // 2) if _fold_skill(partner_row[0]) in _MONSTER_HALVE_ALL else ally.hp
    if left - incoming > incoming:
        return None             # another turn is safe
    if boss:
        return True, f'次のターンまで持たないため、倒される前に最大HPの1/8（{blast}）の自爆を当てる'
    if kills:
        return True, f'次のターンまで持たないため、残りHP分（{blast}）の自爆で敵の召喚獣（HP{enemy.hp}）を倒す'
    return None


def _zero_power_tactic(ally, enemy, rows, soldiers) -> tuple[str, str, str] | None:
    """(slot, rule, reason) for a menu holding a 威力0 technique, else None.

    ``rows`` are the two measured attack rows. Techniques are compared by the
    HP they really take; None keeps the ordinary damage ranking.
    """
    kinds = [_zero_power_kind(row[0]) for row in rows]
    if not any(kinds) or any(_fold_skill(row[0]) in _MONSTER_INSTANT_DEATH for row in rows):
        return None             # 即死 rows keep their own ranking (v2044)
    slots = ('skill1', 'skill2')
    against_monster = _is_monster_opponent(enemy)
    boss = against_monster and _is_boss_panel(enemy)
    if 'self_destruct' in kinds:
        index = kinds.index('self_destruct')
        blast = _self_destruct_choice(ally, enemy, rows[1 - index])
        if blast:
            return slots[index], 'self_destruct', blast[1]
        return None
    column = 1 if against_monster else 2
    known = _monster_stats(ally.name)
    damaging = [i for i in (0, 1) if rows[i][column] > 0]
    if not against_monster:
        if 'halve' not in kinds:
            return None
        index = kinds.index('halve')
        if not damaging:
            return slots[index], 'halve_only', '必中のHP半減で敵将軍を削る'
        partner = rows[1 - index]
        # An ALL technique takes only 攻撃力 from a lone general; a single
        # target one usually kills him outright, so it stays preferred.
        if (soldiers == 0 and len(partner) > 4 and partner[4] is True and known
                and enemy.hp // 2 > known[1]):
            return slots[index], 'halve_lone_general', (
                f'将軍1人への全体攻撃は約{known[1]}しか減らないため、必中のHP半減（{enemy.hp // 2}）を選ぶ')
        return None
    values = []
    for row, kind in zip(rows, kinds):
        if kind == 'halve':
            values.append((enemy.hp + 7) // 8 if boss else enemy.hp // 2)
        elif kind == 'drain' and known:
            values.append(min(known[1] * 4, max(0, known[0] - ally.hp), enemy.hp))
        else:
            value = _expected_skill_damage(ally.name, enemy.name, row, all_hits=ALL_HITS_OURS)
            values.append(UNKNOWN_DAMAGE if value is None else value)
    if 'halve' in kinds or 'drain' in kinds:
        if values[0] == values[1]:
            return None
        if enemy.hp <= 10 and damaging:
            best = damaging[0]
        else:
            best = 0 if values[0] > values[1] else 1
        label = {'halve': ('ボスの現在HPの1/8' if boss else '現在HPの半分'),
                 'drain': 'HP吸収の固定ダメージ'}
        texts = [f'「{row[0]}」{label.get(kind, "予想ダメージ")}{value}'
                 for row, kind, value in zip(rows, kinds, values)]
        return slots[best], 'effective_damage', 'と'.join(texts) + 'を比べ、多く削れる方を選ぶ'
    index = kinds.index('status')
    if len(damaging) != 1 or damaging[0] == index:
        return None
    ours = values[1 - index]
    if boss:
        return slots[1 - index], 'boss_resists_status', (
            '状態異常はボスに4/256しか効かないため、ダメージ技を選ぶ')
    if ours >= enemy.hp + reference.ENDURE_HEADROOM + 1:
        return slots[1 - index], 'damage_finishes', f'予想ダメージ{ours}で倒し切れるためダメージ技を選ぶ'
    incoming = _incoming_damage(ally, enemy)
    if not incoming or ours <= 0:
        return None
    losing = -(-ally.hp // incoming) <= -(-enemy.hp // ours)
    status = _MONSTER_STATUS_ONLY[_fold_skill(rows[index][0])]
    # The timer loses 10 a turn and every point of damage we deal.
    held = -(-reference.STATUS_DURATION[status] // (10 + ours))
    if losing and ally.hp > incoming and held >= 2:
        return slots[index], 'status_when_losing', (
            f'殴り合いでは先に倒されるため、成功率1/2の「{status}」で約{held}ターン動きを止める')
    return None


def _score_monster_attack(entry, opponent_kind, multiple):
    """Expected-damage rank of one menu row (wiki 対モ/対将威力 x 攻撃回数).

    Owner policy for issue #2835: a general battle prefers the skill with more
    attacks (and an ALL attack while enemy soldiers remain); a monster battle
    ranks the 対モ damage column.  The measured soldier *count* comparison
    between the ALL row and a damaging single target lives in
    ``_monster_attack_policy_default``: this row score alone cannot see the
    partner row, so the caller demotes the ALL tier when its total power over
    the soldier line does not reach the single target's total power (v1966).
    The earlier general branch returned the per-hit power alone, so
    multi-hit skills never won against a general:
    ラビットサタン kept デスのカマ (11 x1) over ラビットキック (6 x4), and the
    whole 召喚獣 menu looked unchanged even after a damage table existed.
    """
    if not isinstance(entry, (tuple, list)) or len(entry) < 4:
        return 0
    _name, vs_monster, vs_general, hits = entry[0], entry[1], entry[2], entry[3]
    is_all = entry[4] if len(entry) > 4 else False
    self_damage = entry[5] if len(entry) > 5 else False
    if self_damage:
        return -1
    # 即死 is guaranteed against a measured lone general, so it outranks any
    # damage total there.  In every other case — a general with soldiers
    # present, an unread soldier line (``multiple is None``, never treated
    # as measured zero), and against monsters/bosses — it is only the
    # low candidate ``INSTANT_DEATH_CANDIDATE_SCORE`` (0.5): above a
    # zero-effect/status row, below every positive-damage row, and it must
    # not displace a damaging skill (existing Excalibur/Unicorn policy).
    # Ranking it above the pure-zero status row is what lets a summon such
    # as とうめいにんげん (owner report: only いないいないばあ was used,
    # いたずら書き never) prefer its instant-death skill over the status
    # skill when the partner deals no damage at all (v2044).
    if _fold_skill(_name) in _MONSTER_INSTANT_DEATH:
        if opponent_kind == 'general' and multiple is False:
            return 10 ** 6
        return INSTANT_DEATH_CANDIDATE_SCORE
    base = vs_monster if opponent_kind == 'monster' else vs_general
    h = hits if isinstance(hits, int) and hits > 0 else 1
    dmg = base * h
    # Owner 2026-12-12: ALL attacks are for breaking a general's soldier line.
    # Single-target general attacks prefer hit count before total damage;
    # against monsters/bosses (no soldier line) their total power decides.
    # Zero-damage rows receive no bonus, so a damaging ALL row still beats a
    # status/halving/self-destruct partner when no positive single-target row exists.
    if dmg <= 0:
        return 0
    if is_all:
        return (200000 + dmg) if opponent_kind == 'general' and multiple is True else dmg
    if opponent_kind == 'general':
        return 100000 + h * 1000 + dmg
    return 100000 + dmg


def _monster_attack_policy_default(owner, ally, enemy, skill_lines, first, second,
                                    ally_hp, enemy_hp, mem, evidence=None, *, enemy_soldiers=None):
    """Choose from verified attack data; unread/unknown menus keep old default.

    ``evidence`` is an optional mutable dict filled with the scored rows so the
    decision log can tell a data-driven pick from the generic first-skill
    fallback.  Production ran the #2835 policy for weeks without any such
    proof, which hid that only two monsters had attack rows.
    """
    if (owner != 'ally' or ally is None or enemy is None or not second
            or not (type(ally_hp) is int and ally_hp > 0
                    and type(enemy_hp) is int and enemy_hp > 0)):
        return None
    attack_data = getattr(reference, 'MONSTER_ATTACK_DATA', None)
    if not isinstance(attack_data, dict):
        return None
    data = attack_data.get(ally.name) or attack_data.get(_monster_display_name(ally.name))
    if not (isinstance(data, dict) and 'skill1' in data and 'skill2' in data):
        # The panel's monster name can differ from the table's key (a kana
        # variant, a truncation, or an extra る), while the menu's two skill
        # labels are the table's own strings. Match on those when exactly one
        # entry fits: g1163 2026-11-09 21:26 showed エクスカリバる/マサムネる
        # with no policy because the ally was not found by name.
        wanted = {_fold_skill(first), _fold_skill(second)}
        if all(wanted):
            matches = [row for row in attack_data.values()
                       if isinstance(row, dict) and row.get('skill1') and row.get('skill2')
                       and {_fold_skill(row['skill1'][0]), _fold_skill(row['skill2'][0])} == wanted]
            if len(matches) == 1:
                data = matches[0]
    if not (isinstance(data, dict) and 'skill1' in data and 'skill2' in data):
        return None

    # Fail closed unless both visible menu labels match the row we are about to
    # score. OCR/read drift must never turn the reference table into a guessed
    # button press.
    expected_first = data['skill1'][0] if data['skill1'] else None
    expected_second = data['skill2'][0] if data['skill2'] else None
    if (_fold_skill(first) != _fold_skill(expected_first)
            or _fold_skill(second) != _fold_skill(expected_second)):
        return None

    opponent_kind = 'monster' if _is_monster_opponent(enemy) else 'general'
    soldiers = enemy_soldiers if type(enemy_soldiers) is int else None
    battle_for_source = mem.get('battle') if isinstance(mem, dict) else None
    soldiers_stored = None
    soldiers_expired = bool(isinstance(battle_for_source, dict)
                            and battle_for_source.get('enemy_soldiers_expired') is True)
    if isinstance(battle_for_source, dict) and type(battle_for_source.get('enemy_soldiers')) is int:
        soldiers_stored = battle_for_source['enemy_soldiers']
    if soldiers is None and type(soldiers_stored) is int and not soldiers_expired:
        soldiers = soldiers_stored
    # ``multiple`` is tri-state: True/False only when the soldier line was
    # measured, None while unread. Instant death is guaranteed only for a
    # measured lone general; an unread line must not be treated as zero.
    multiple = (soldiers > 0) if type(soldiers) is int else None
    has_all_attack = any(len(row) > 4 and row[4] is True
                         for row in (data['skill1'], data['skill2']))
    has_multi_hit_attack = any(len(row) > 3 and type(row[3]) is int and row[3] > 1
                               and not (len(row) > 4 and row[4] is True)
                               for row in (data['skill1'], data['skill2']))

    s1 = _score_monster_attack(data['skill1'], opponent_kind, multiple)
    s2 = _score_monster_attack(data['skill2'], opponent_kind, multiple)

    # Owner 2026-12-14: 兵士がいるかどうかだけでは全体攻撃ばかりを繰り返す。
    # 実測した兵士数で、将軍1体＋兵士N体への対将威力の総和と単体技の総威力を
    # 同一スケールで比べ、全体技が届かないときは単体技へ降ろす。
    # 対将威力は実HPダメージではなく威力ランクのため、敵将軍HPや兵士HP10
    # （実HP）で頭打ちしない。頭打ちすると低HP局面で同点化し全体技へ
    # 逆戻りする（v1966、Neonレビュー必須指摘1）。
    # 兵士数が未読 (None) のときは従来どおりで、推測で全体技を促さない。
    # 兵士数が「今フレーム実測」か「直近実測の保持」かは証拠に残す。
    # 保持値の鮮度判定は手順層が済ませ、失効時は正の人数を実測し続けて
    # いるかのように扱わない。
    soldiers_source = None
    soldiers_field = None
    if type(soldiers) is int or type(soldiers_stored) is int:
        stamped = (battle_for_source.get('enemy_soldiers_source')
                   if isinstance(battle_for_source, dict) else None)
        if stamped in ('frame', 'cached'):
            soldiers_source = stamped
        else:
            # 引数がintで明示されたときだけ実測扱いにする（bool等は保持値側）。
            soldiers_source = 'frame' if type(enemy_soldiers) is int else 'cached'
        if isinstance(battle_for_source, dict):
            soldiers_field = battle_for_source.get('enemy_soldiers_field')
    all_total_power = None
    single_total_power = None
    pool_rule = 'damage_rank'
    if opponent_kind == 'general' and type(soldiers) is int and soldiers > 0:
        def _is_all_row(row):
            return isinstance(row, (tuple, list)) and len(row) > 4 and row[4] is True

        rows_by_slot = (('skill1', data['skill1']), ('skill2', data['skill2']))
        all_rows = [(slot, row) for slot, row in rows_by_slot
                    if _is_all_row(row) and _general_damage_total(row) > 0]
        single_rows = [(slot, row) for slot, row in rows_by_slot
                       if not _is_all_row(row) and _general_damage_total(row) > 0]
        if len(all_rows) == 1 and len(single_rows) == 1:
            all_slot, all_row = all_rows[0]
            _single_slot, single_row = single_rows[0]
            all_total_power = _general_damage_total(all_row) * (1 + soldiers)
            single_total_power = _general_damage_total(single_row)
            if all_total_power < single_total_power:
                # 単体技スコア 100000 + h*1000 + single_total_power より必ず
                # 小さい（all_total_power < single_total_power のとき）。
                demoted = 100000 + all_total_power
                if all_slot == 'skill1':
                    s1 = demoted
                else:
                    s2 = demoted
                pool_rule = 'soldier_count_pool'

    frost_lone_general = bool(soldiers == 0 or soldiers_expired)
    tactic = _zero_power_tactic(ally, enemy, (data['skill1'], data['skill2']), soldiers)

    def _decide(choice, rule):
        # Against a general, a positively scored choice is locked in: the
        # behind fallback, experience exploration and the stall switch must
        # not escape to a zero-damage (status) row. The zero slots are the
        # rows scoring == 0 (excluding self-damage rows at -1) against this
        # general, so the stall switch blocks status rows while still allowing
        # damaging or self-destruct stall escapes.  An instant-death row
        # (with the opponent-column damage <= 0) locks a general battle when
        # soldiers are measured at 0, or — v2044 — when its partner scores
        # exactly 0 (``instant_death_over_zero``): in that case it also locks
        # with soldiers present or unread, because the only alternative is a
        # pure-zero status row.  When the partner deals positive damage the
        # instant-death candidate (0.5) is not the chosen row, so no new
        # lock arises there.  ``instant_death_over_zero`` is reported in the
        # evidence so the menu layer can also lock experience exploration
        # against monsters (``policy_lock`` in battle_menus).
        chosen_row = data[choice] if choice in ('skill1', 'skill2') else None
        dmg_col = 1 if opponent_kind == 'monster' else 2
        chosen_is_instant_death = bool(
            chosen_row
            and _fold_skill(chosen_row[0]) in _MONSTER_INSTANT_DEATH
            and chosen_row[dmg_col] <= 0
        )
        other_score = ((s2 if choice == 'skill1' else s1)
                       if choice in ('skill1', 'skill2') else None)
        instant_death_over_zero = bool(chosen_is_instant_death and other_score == 0)
        positive_general = (opponent_kind == 'general'
                            and choice in ('skill1', 'skill2')
                            and (s1 if choice == 'skill1' else s2) > 0)
        general_locked = (positive_general
                          and (not chosen_is_instant_death or soldiers == 0
                               or instant_death_over_zero))
        zero_slots = ([slot for slot, s, partner in (('skill1', s1, s2), ('skill2', s2, s1))
                       if s == 0 and (_zero_power_kind(data[slot][0]) != 'halve'
                                      or partner == INSTANT_DEATH_CANDIDATE_SCORE
                                      or partner == 10 ** 6)]
                      if opponent_kind == 'general' else [])
        if isinstance(evidence, dict):
            evidence.update({
                'monster': ally.name,
                'opponent': enemy.name,
                'opponent_kind': opponent_kind,
                'enemy_soldiers': soldiers,
                'enemy_soldiers_cached': soldiers_stored,
                'enemy_soldiers_expired': soldiers_expired,
                'frost_lone_general': frost_lone_general,
                'multiple': multiple,
                'has_all_attack': has_all_attack,
                'has_multi_hit_attack': has_multi_hit_attack,
                'general_attack_lock': general_locked,
                'general_zero_slots': zero_slots,
                'instant_death_over_zero': instant_death_over_zero,
                'use_policy_while_behind': (has_all_attack or positive_general
                                            or instant_death_over_zero or bool(tactic)),
                'zero_power_tactic': tactic[1] if tactic else None,
                'zero_power_reason': tactic[2] if tactic else None,
                'skill1': expected_first,
                'skill2': expected_second,
                'score1': s1,
                'score2': s2,
                'enemy_soldiers_source': soldiers_source,
                'enemy_soldiers_field': soldiers_field,
                'all_total_power': all_total_power,
                'single_total_power': single_total_power,
                'choice': choice,
                'rule': rule,
            })
        return choice

    if tactic:
        return _decide(tactic[0], tactic[1])
    if 0 < enemy_hp <= 10 and (s1 > 0 or s2 > 0):
        # A finisher still follows the ALL/single-target and damage/no-damage
        # ranking; it must never spend the last hit on a zero-effect row just
        # because that row happens to occupy a menu slot.
        return _decide('skill1' if s1 >= s2 else 'skill2', 'low_hp_finisher')
    if s1 < 0 and s2 >= 0:
        return _decide('skill2', 'self_damage')
    if s2 < 0 and s1 >= 0:
        return _decide('skill1', 'self_damage')
    if (opponent_kind == 'monster'
            and _monster_display_name(ally.name) == 'フロストベビー'
            and _fold_skill(expected_second) == _fold_skill('オギャー')):
        # Owner 2026-12-20: in a monster duel Frost Baby may simply keep
        # using オギャー; バブー is optional rather than a lone-general
        # requirement. The finisher/self-damage branches above still win.
        return _decide('skill2', 'frost_baby_ogyaa')
    if s1 != s2:
        return _decide('skill1' if s1 > s2 else 'skill2', pool_rule)
    return _decide(None, 'tie')
