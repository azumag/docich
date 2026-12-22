"""On-demand confirmed Hanjuku Hero facts for comment prompts.

Only names present in the caller-supplied text (and, when supplied, the live
monster/battle panels) are projected.  Every fact is derived from
``docich.hanjuku_reference``; unknown effects stay unstated instead of being
inferred from zero damage alone.
"""
from __future__ import annotations

import re

from .. import hanjuku_reference as reference

MAX_ITEMS = 4
MAX_CHARS = 350
MAX_INPUT_CHARS = 20_000
HEADING = "【言及された半熟英雄の確定データ】"

# Very short or everyday words are unsafe as standalone game references even
# while Hanjuku is active.  The owner explicitly asked for ゾンビ answers, so
# that one familiar creature name remains available; longer compounds such as
# ダークエルフ are unaffected by the エルフ exclusion.
_OWNER_CONFIRMED = frozenset({
    "ゾンビ", "ウゴカザル", "あけまつ", "しろまどうし", "エッグマン",
    "ダークエルフ", "バルーンフィンチ",
})
_AMBIGUOUS_EVERYDAY = frozenset({
    "ボルシチ", "やよい", "バール", "ニンフ", "エルフ", "なると", "アマゾン",
    "アレス", "ハデス", "マミー", "ブラックホール", "ハリケーン",
})
# Owner policy recorded in hanjuku/flows/battle_menus.py.  The comment side
# keeps this tiny fact local rather than importing the large input-control flow.
_MELEE_ONLY_MONSTERS = frozenset({"ゾンビ", "ウゴカザル"})


def safe_reference_name(name) -> bool:
    """True for names specific enough to recognize without hijacking chitchat."""
    return (isinstance(name, str) and len(name) >= 3
            and (name in _OWNER_CONFIRMED or name not in _AMBIGUOUS_EVERYDAY))


def _name_entries() -> list[tuple[str, str, str]]:
    """Return ``(surface, canonical, kind)`` rows, longest surface first."""
    rows: dict[str, tuple[str, str, str]] = {}
    for canonical in reference.MONSTER_SKILLS:
        if safe_reference_name(canonical):
            rows[canonical] = (canonical, canonical, "monster")
    for surface, canonical in reference.EGG_MONSTER_SCREEN_ALIASES.items():
        canonical = reference.egg_monster_key(canonical) or canonical
        if safe_reference_name(surface) and canonical in reference.MONSTER_SKILLS:
            rows[surface] = (surface, canonical, "monster")
    for name in reference.CARDS:
        if safe_reference_name(name):
            rows[name] = (name, name, "card")
    return sorted(rows.values(), key=lambda row: (-len(row[0]), row[0]))


_NAME_ROWS = _name_entries()
_NAME_RE = re.compile("|".join(re.escape(row[0]) for row in _NAME_ROWS))
_NAME_BY_SURFACE = {row[0]: row for row in _NAME_ROWS}


def classifier_names() -> list[str]:
    """Safe Hanjuku monster/card surfaces for the active-game classifier."""
    return [row[0] for row in _NAME_ROWS]


def extract_mentions(text, *, limit: int = MAX_ITEMS) -> list[tuple[str, str]]:
    """Return at most ``limit`` unique ``(canonical, kind)`` mentions in order."""
    if not isinstance(text, str) or not text:
        return []
    output: list[tuple[str, str]] = []
    seen = set()
    for match in _NAME_RE.finditer(text[:MAX_INPUT_CHARS]):
        row = _NAME_BY_SURFACE.get(match.group(0))
        if row is None:
            continue
        _surface, canonical, kind = row
        key = (canonical, kind)
        if key in seen:
            continue
        seen.add(key)
        output.append(key)
        if len(output) >= limit:
            break
    return output


def _effect_note(skill: str) -> str:
    """What a 威力0 technique does; 威力0 alone never means it fails to land."""
    if skill in reference.MONSTER_SELF_DESTRUCT_SKILLS:
        return "自爆。必中で将軍と兵士は全滅、エグモンには自分の残りHP分、ボスには最大HPの1/8"
    if skill in reference.MONSTER_HALVE_SKILLS:
        both = "自分も含め全員の" if skill in reference.MONSTER_HALVE_ALL_SKILLS else ""
        return f"{both}HP半減。必中、ボスには現在HPの1/8"
    if skill in reference.MONSTER_DRAIN_SKILLS:
        return "HP吸収。必中で攻撃力の4倍"
    status = reference.MONSTER_STATUS_ONLY_SKILLS.get(skill)
    if status:
        return f"状態異常「{status}」で動きを止める。成功率はエグモン1/2、将軍約4割、ボスはほぼ無効"
    if (skill in reference.MONSTER_EFFECT_SKILLS and skill not in reference.MONSTER_HEAL_SKILLS
            and skill not in reference.MONSTER_INSTANT_DEATH_SKILLS):
        return "ダメージはなく能力などを変える補助技"
    return ""


def _skill_note(skill: str, row) -> str:
    notes = []
    if isinstance(row, tuple) and len(row) >= 3:
        vs_monster, vs_general = row[1], row[2]
        effect = _effect_note(skill)
        if effect and vs_monster == vs_general == 0:
            notes.append(effect)
        elif vs_monster == vs_general:
            notes.append(f"威力{vs_monster}")
        else:
            notes.append(f"威力対モ{vs_monster}/対将{vs_general}")
    if skill in reference.MONSTER_HEAL_SKILLS:
        notes.append("HP回復")
    if skill in reference.MONSTER_INSTANT_DEATH_SKILLS:
        notes.append("即死")
    if skill in reference.MONSTER_SELF_DESTRUCT_SKILLS:
        return "、".join(notes)
    if (skill in reference.MONSTER_SELF_DAMAGE_SKILLS
            or (isinstance(row, tuple) and len(row) >= 6 and row[5] is True)):
        notes.append("自傷")
    return "、".join(notes)


def _monster_memo(name: str) -> str:
    key = reference.egg_monster_key(name) or name
    stats = reference.egg_monster_stats(key)
    skills = reference.MONSTER_SKILLS.get(key)
    attack = reference.MONSTER_ATTACK_DATA.get(key)
    if not isinstance(skills, tuple) or not skills:
        return ""
    parts = [f"{key}: エッグモンスター"]
    if stats is not None:
        parts.append(f"基礎HP{stats[0]}、基礎攻撃{stats[1]}")
    skill_texts = []
    zero_powered = []
    no_effect = []
    for index, skill in enumerate(skills[:2], start=1):
        row = attack.get(f"skill{index}") if isinstance(attack, dict) else None
        note = _skill_note(skill, row)
        skill_texts.append(f"「{skill}」（{note}）" if note else f"「{skill}」")
        if isinstance(row, tuple) and len(row) >= 3:
            zero_powered.append(row[1] == 0 and row[2] == 0)
            no_effect.append(skill not in reference.MONSTER_EFFECT_SKILLS)
    parts.append("技は" + "と".join(skill_texts))
    powerless_noted = False
    if len(zero_powered) == len(skills[:2]) and all(zero_powered):
        if all(no_effect):
            if key in reference.EGG_POWERLESS_MONSTERS:
                parts.append("両技威力0で効果なし")
                parts.append("何もしない無力枠")
                powerless_noted = True
            else:
                parts.append("両技威力0で効果なし")
        elif not all(_effect_note(skill) for skill in skills[:2]):
            parts.append("両技とも直接威力0")
    if key in reference.EGG_POWERLESS_MONSTERS and not powerless_noted:
        parts.append("無力枠")
    memo = "。".join(parts) + "。"
    if key in _MELEE_ONLY_MONSTERS:
        memo += "BOTは味方召喚時はすぐ「たまごにもどれ」、敵召喚時は卵を温存して白兵で対処。"
    return memo


def _card_memo(name: str) -> str:
    row = reference.CARDS.get(name)
    if not isinstance(row, dict):
        return ""
    parts = [f"{name}: 切り札"]
    damage = []
    for key, label in (("general_damage", "将軍"), ("monster_damage", "エッグモンスター"),
                       ("boss_damage", "ボス")):
        value = row.get(key)
        if type(value) is int:
            damage.append(f"{label}{value}")
    if damage:
        parts.append("ダメージは" + "、".join(damage))
    soldier_damage = row.get("soldier_damage")
    if type(soldier_damage) is int and soldier_damage > 0:
        parts.append(f"兵士1人あたりダメージ増加{soldier_damage}")
    price = row.get("price")
    if type(price) is int:
        parts.append(f"価格{price}G")
    effect = row.get("effect")
    if isinstance(effect, str) and effect.strip():
        parts.append("効果: " + effect.strip())
    return "。".join(parts) + "。"


def fact_memo(name: str, kind: str) -> str:
    """One bounded confirmed fact for a canonical reference name."""
    if kind == "monster":
        return _monster_memo(name)
    if kind == "card":
        return _card_memo(name)
    return ""


def build_memo(comments_text="", *, state_names=()) -> str:
    """Build the bounded heading + facts memo, or ``""`` when nothing is mentioned.

    ``state_names`` is the small list of names read from the live battle or
    monster panel.  It is concatenated after the comment text, so a comment
    mention always precedes context-only screen names.
    """
    pieces = []
    if isinstance(comments_text, str) and comments_text:
        pieces.append(comments_text[:MAX_INPUT_CHARS])
    if state_names:
        pieces.extend(str(name)[:32] for name in state_names if isinstance(name, str) and name)
    if not pieces:
        return ""
    mentions = extract_mentions("\n".join(pieces))
    if not mentions:
        return ""
    output = HEADING
    count = 0
    for canonical, kind in mentions:
        if count >= MAX_ITEMS:
            break
        fact = fact_memo(canonical, kind)
        if not fact:
            continue
        candidate = output + fact
        if len(candidate) > MAX_CHARS:
            break
        output = candidate
        count += 1
    return output if count else ""


def state_panel_names(policy) -> list[str]:
    """Small validated list of names visible in the measured monster/battle panels."""
    if not isinstance(policy, dict):
        return []
    names = []
    for key in ("monster_panel", "battle"):
        panel = policy.get(key)
        if not isinstance(panel, dict):
            continue
        for side in ("ally", "enemy"):
            name = panel.get(side)
            if isinstance(name, str) and name.strip():
                names.append(name.strip()[:32])
    return names
