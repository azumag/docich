"""戦略層: 最終話のボスがいまどの形態かの記憶と、それに応じた将軍の並べ方。

第12話のボスは クーモン → スーモン → サナギボイルド → ボイルド と進み、倒した
形態には戻らない。クーモンとスーモンは切り札で削る（召喚獣は食べられる・
吸われる）ので弱い順のまま送り、ボイルドには卵を使える将軍から送る
(owner 2026-12-23)。
"""
from __future__ import annotations

import re

from ... import hanjuku_reference as reference
from ..decision_log import _record

FINAL_CHAPTER = 12
#: Position in the fixed order. ボイルド also makes summons of its own
#: (アマゾン, デス, ...), so any name outside this table is not a form.
FORM_ORDER = {'クーモン': 0, 'スーモン': 1, 'サナギボイルド': 2,
              'ボイルド': 3, 'シリアスボイルド': 3, 'ハイパーボイルド': 3}
EGG_FIRST_FROM = FORM_ORDER['サナギボイルド']
_APPEARED = re.compile('ボスモンスター('
                       + '|'.join(sorted(FORM_ORDER, key=len, reverse=True))
                       + ')しゅつげん')


def _seen_form(screen):
    """(form, hp or None) printed on this screen, or None."""
    for row in getattr(screen, 'egg_rows', None) or ():
        if row.side == 'enemy' and row.name in FORM_ORDER:
            return row.name, row.hp
    match = _APPEARED.search(re.sub(r'\s', '', getattr(screen, 'text', None) or ''))
    return (match.group(1), None) if match else None


def observe(screen, mem):
    """Remember the latest form met in the boss castle; it only moves forward."""
    if mem.get('chapter') != FINAL_CHAPTER:
        return
    seen = _seen_form(screen)
    if seen is None:
        return
    form, hp = seen
    old = mem.get('final_boss_form')
    old = old if isinstance(old, dict) else {}
    before = old.get('form')
    if before in FORM_ORDER and FORM_ORDER[form] < FORM_ORDER[before]:
        return
    tick = int(mem.get('tick') or 0)
    if form == before:
        if type(hp) is int:
            old.update(hp=hp, tick=tick)
        return
    mem['final_boss_form'] = {'form': form, 'hp': hp, 'tick': tick}
    if (FORM_ORDER[form] >= EGG_FIRST_FROM
            and (before is None or FORM_ORDER.get(before, 0) < EGG_FIRST_FROM)):
        # "Dealt nothing" was measured against an earlier form.
        mem.pop('boss_no_damage', None)
    _record(mem, 'final_boss_form_seen', enemy=form,
            observed_metric={'form': form, 'hp': hp, 'before': before,
                             'egg_first': egg_first(mem)},
            reason=('ボイルドの段階に入ったので、卵を使える将軍を弱い順に送る'
                    if egg_first(mem) else '最終ボスの形態を記録する（弱い順と切り札のまま）'))


def egg_first(mem) -> bool:
    """Whether boss sorties should start from the generals with a usable egg."""
    seen = mem.get('final_boss_form')
    return (mem.get('chapter') == FINAL_CHAPTER and isinstance(seen, dict)
            and FORM_ORDER.get(seen.get('form'), -1) >= EGG_FIRST_FROM)


assert set(FORM_ORDER) == set(reference.FINAL_BOSS_FORMS)
