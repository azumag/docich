"""The monthly look down the sortie card list, in as few observations as possible."""
from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen

from .test_hanjuku_cattlemyu import memory

CARDS = ['イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース', 'グリンボー', 'ノリウツール', 'クースカン',
         'ゼンマイン', 'ミックミー', 'ころぼぐんだん', 'バグストーム', 'リューキーシ', 'ドデカヘー', 'マグネガキン']


def test_every_row_is_seen_and_the_cursor_comes_back(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    order, mem = memory()
    mem.pop('rare_card_kit')
    top, cursor, seen, looks = 0, 0, set(), 0
    while True:
        rows = [{'card': card, 'stock': 5, 'y': 55 + 16 * n} for n, card in enumerate(CARDS[top:top + 4])]
        seen.update(row['card'] for row in rows)
        inventory = {'rows': rows, 'selected_y': 55 + 16 * (cursor - top), 'remaining': 3,
                     'more_above': top > 0, 'more_below': top + 4 < len(CARDS),
                     'inventory_evidence': 'test', 'observed_rows': 4}
        actions = policy._rare_card_inventory(Screen([], None, '', kind='card_select'), mem, order, inventory)
        if not actions:
            break
        looks += 1
        assert looks < 20
        for action in actions:
            cursor = max(0, min(len(CARDS) - 1, cursor + (1 if action['buttons'] == ['down'] else -1)))
            top = min(max(top, cursor - 3), cursor)
    assert seen == set(CARDS) and (top, cursor) == (0, 0)
    assert looks <= 8       # 12 before


def test_the_closing_fade_of_the_survey_gets_no_a(monkeypatch):
    fade, press = Screen([], None, '', kind='unknown'), [policy.pad('a')]
    mem = {'world_map_tick': 10, 'tick': 14}
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    assert orchestrator.world_survey_unknown_hold_step(fade, mem, press) == []
    mem['tick'] = 17
    assert orchestrator.world_survey_unknown_hold_step(fade, mem, press) is None
