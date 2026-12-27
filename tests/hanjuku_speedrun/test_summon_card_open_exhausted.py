"""docich#8504: 召喚戦の切り札開封が上限で枯渇した時に決定記録が残ること."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus


class TestSummonCardOpenExhausted(unittest.TestCase):
    def _mem(self):
        return {'_records': []}

    def test_record_fires_exactly_at_limit(self):
        mem = self._mem()
        cur = {'enemy': 'ゼウス'}
        for _ in range(battle_menus.SUMMON_CARD_OPEN_LIMIT):
            battle_menus._note_summon_card_open(cur, 'ハリケーン')
            battle_menus._note_summon_card_open_exhausted(mem, cur, 'ハリケーン')
        kinds = [r.get('decision') for r in mem['_records']]
        self.assertEqual(kinds.count('summon_card_open_exhausted'), 1)
        rec = next(r for r in mem['_records'] if r.get('decision') == 'summon_card_open_exhausted')
        self.assertEqual(rec.get('card'), 'ハリケーン')

    def test_no_record_below_or_above_limit(self):
        mem = self._mem()
        cur = {}
        battle_menus._note_summon_card_open(cur, 'ファバード')
        battle_menus._note_summon_card_open_exhausted(mem, cur, 'ファバード')
        self.assertFalse([r for r in mem['_records']
                          if r.get('decision') == 'summon_card_open_exhausted'])
        # beyond the limit (defensive: candidates filter prevents this in practice)
        for _ in range(battle_menus.SUMMON_CARD_OPEN_LIMIT + 1):
            battle_menus._note_summon_card_open(cur, 'ファバード')
            battle_menus._note_summon_card_open_exhausted(mem, cur, 'ファバード')
        kinds = [r.get('decision') for r in mem['_records']]
        self.assertEqual(kinds.count('summon_card_open_exhausted'), 1)

    def test_malformed_inputs_are_noop(self):
        mem = self._mem()
        battle_menus._note_summon_card_open_exhausted(mem, None, 'ハリケーン')
        battle_menus._note_summon_card_open_exhausted(mem, {}, '')
        battle_menus._note_summon_card_open_exhausted(mem, {'summon_card_open_counts': None}, 'x')
        self.assertEqual(mem['_records'], [])


if __name__ == '__main__':
    unittest.main()
