"""The drawn chart covers every rule and leaves handwritten notes alone."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart  # noqa: E402
from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import FIGHTS, PARAMS, RULES  # noqa: E402
from tools.hanjuku_local import chart_doc as doc  # noqa: E402


def test_every_condition_and_switch_has_words():
    assert set(doc.WHEN) == set(rta_chart.WHEN)
    assert set(doc.SET) == set(PARAMS)


@pytest.mark.parametrize('chapter', sorted(RULES))
def test_every_rule_and_fight_is_drawn(chapter):
    text = doc.render(chapter)
    assert all(rule['id'] in text for rule in RULES[chapter])
    assert all(row['note'] in text for row in FIGHTS.get(chapter, ()))


@pytest.mark.parametrize('chapter', sorted(RULES))
def test_every_attacked_castle_is_on_the_map(chapter):
    diagram = '\n'.join(doc.route_diagram(chapter))
    named = '\n'.join(doc.undrawn(chapter))
    for rule in RULES[chapter]:
        for wish in rule.get('send', ()):
            assert wish['target'] in diagram
            assert wish['target'] not in named


def test_only_the_marked_part_is_rewritten(tmp_path):
    page = tmp_path / '1.md'
    page.write_text(f'# 題\n\n前書き\n\n{doc.START}\n古い\n{doc.END}\n\n実測メモ\n', encoding='utf-8')
    assert doc.main(['--out', str(tmp_path), '--check']) == 1
    assert '古い' in page.read_text(encoding='utf-8')
    assert doc.main(['--out', str(tmp_path)]) == 0
    text = page.read_text(encoding='utf-8')
    assert text.startswith('# 題\n\n前書き\n') and text.endswith('\n\n実測メモ\n') and '古い' not in text
    assert doc.main(['--out', str(tmp_path), '--check']) == 0
