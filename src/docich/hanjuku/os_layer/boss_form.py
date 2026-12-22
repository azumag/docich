"""OS層: 最終話のボスの形態名を画面から読む（出現文と戦闘中のHP欄）。"""
from __future__ import annotations

import re

from ... import hanjuku_reference as reference

_APPEARED = re.compile('ボスモンスター('
                       + '|'.join(sorted(reference.FINAL_BOSS_FORMS, key=len, reverse=True))
                       + ')しゅつげん')


def read(screen):
    """(form, hp or None) printed on this screen, or None."""
    for row in getattr(screen, 'egg_rows', None) or ():
        if row.side == 'enemy' and row.name in reference.FINAL_BOSS_FORMS:
            return row.name, row.hp
    match = _APPEARED.search(re.sub(r'\s', '', getattr(screen, 'text', None) or ''))
    return (match.group(1), None) if match else None
