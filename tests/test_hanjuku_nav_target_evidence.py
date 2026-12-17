"""docich#7262: bounded navigation/target evidence in audit decision rows.

The ch9 タオ>サヌト march looped ``arrival_unverified`` /
``target_not_under_marker`` for a whole progress_stalled_30m window while the
audit row window dropped every observed metric, so the roof geometry that
decides the mismatch never reached the issue evidence. The whitelisted
navigation decisions now carry bounded geometry and retry counters.
"""
import unittest

from docich.hanjuku import month_audit


def target_not_under_marker_row():
    return {
        'decision': 'target_not_under_marker',
        'chart_step': 'I:c9:タオ>サヌト:7',
        'target': 'サヌト',
        'reason': '出撃先マーカーの位置に目的の城の屋根が無いため決定せず位置を取り直す',
        'observed_metric': {
            'cursor': [512, 336],
            'marker': [120, 88],
            'want': 'own',
            'misses': 2,
            'roofs': [
                {'kind': 'enemy', 'target': [96.0, 80.0], 'clipped': False},
                {'kind': 'own', 'target': [400.5, 200.25], 'clipped': True},
                {'kind': 'own', 'target': [99999, 0], 'clipped': False},
                'junk',
            ] + [{'kind': 'own', 'target': [i, i], 'clipped': False}
                 for i in range(8)],
            'secret_blob': 'x' * 500,
        },
    }


class TestNavTargetEvidence(unittest.TestCase):

    def test_target_not_under_marker_keeps_bounded_roof_geometry(self):
        [row] = month_audit._decision_rows([target_not_under_marker_row()], 30)
        metric = row['observed_metric']
        self.assertEqual(metric['cursor'], [512, 336])
        self.assertEqual(metric['marker'], [120, 88])
        self.assertEqual(metric['want'], 'own')
        self.assertEqual(metric['misses'], 2)
        roofs = metric['roof_list']
        self.assertEqual(roofs[0], {'kind': 'enemy', 'target': [96.0, 80.0], 'clipped': False})
        self.assertEqual(roofs[1], {'kind': 'own', 'target': [400.5, 200.2], 'clipped': True})
        # An out-of-range point drops the whole target pair but keeps the rest.
        self.assertEqual(roofs[2], {'kind': 'own', 'clipped': False})
        # The source list is truncated at six entries before filtering
        # (3 dicts + 'junk' + 2 generated), and non-dict entries drop out.
        self.assertEqual(len(roofs), 5)
        self.assertNotIn('secret_blob', metric)
        self.assertNotIn('roofs', metric)

    def test_arrival_unverified_keeps_the_roof_count_not_a_list(self):
        row_in = {
            'decision': 'arrival_unverified',
            'chart_step': 'I:c9:タオ>サヌト:7',
            'observed_metric': {'cursor': [512, 336], 'screen_cursor': [120.0, 88.0],
                                'roofs': 1, 'held': 3},
        }
        [row] = month_audit._decision_rows([row_in], 30)
        metric = row['observed_metric']
        self.assertEqual(metric['roofs'], 1)
        self.assertEqual(metric['held'], 3)
        self.assertEqual(metric['screen_cursor'], [120.0, 88.0])
        self.assertNotIn('roof_list', metric)

    def test_y_jump_confirm_keeps_the_residual(self):
        row_in = {
            'decision': 'y_jump_confirm',
            'observed_metric': {'world_cursor': [64.0, 46.5], 'residual': [0.0, -11.5],
                                'moves': 8},
        }
        [row] = month_audit._decision_rows([row_in], 30)
        metric = row['observed_metric']
        self.assertEqual(metric['residual'], [0.0, -11.5])
        self.assertEqual(metric['moves'], 8)

    def test_unlisted_decisions_still_drop_the_metric(self):
        row_in = {
            'decision': 'situation_held',
            'observed_metric': {'cursor': [1, 2], 'roofs': 3},
        }
        [row] = month_audit._decision_rows([row_in], 30)
        self.assertNotIn('observed_metric', row)

    def test_empty_or_invalid_metrics_project_nothing(self):
        for metric in (None, {}, {'cursor': 'junk'}, {'cursor': [1]}):
            row_in = {'decision': 'nav_stuck', 'observed_metric': metric}
            [row] = month_audit._decision_rows([row_in], 30)
            self.assertNotIn('observed_metric', row)


if __name__ == '__main__':
    unittest.main()
