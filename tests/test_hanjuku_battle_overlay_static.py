"""Static regressions for the compact Hanjuku battle overlay renderer."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "overlays" / "direct_broadcast_overlay.html").read_text(encoding="utf-8")


def test_machine_rows_feed_the_compact_renderer():
    assert "hbParseJsonLines(lines, 'HANJUKU_EGG_JSON:', hbEggJson)" in HTML
    assert "hbParseJsonLines(lines, 'HANJUKU_MONSTER_JSON:', hbMonsterJson)" in HTML
    assert "hanjuku-use-compare" in HTML
    assert "hanjuku-monster-grid" in HTML


def test_long_battle_rows_are_not_reemitted_inside_the_compact_panel():
    assert "line('hanjuku-general', `敵将軍:" not in HTML
    assert "line('hanjuku-general', `味方将軍:" not in HTML
    assert "line('hanjuku-eggpredict', `卵落:" not in HTML
    assert "line('hanjuku-cardline', `切り札:" not in HTML


def test_battle_priority_and_sidebar_overflow_rules_are_present():
    assert 'document.documentElement.dataset.hanjukuBattle = hanjuku?.duel' in HTML
    assert 'html[data-hanjuku-battle="1"] .feed-panel.panel-g' in HTML
    assert 'html[data-hanjuku-battle="1"] .feed-panel.panel-s' in HTML
    assert '.hanjuku-compare { width: 100%; border-collapse: collapse; table-layout: fixed; }' in HTML
    assert '.hanjuku-use-compare { width: 100%;' in HTML
    assert 'overflow: hidden; text-overflow: ellipsis; white-space: nowrap;' in HTML


def test_pure_block_is_dom_free():
    begin = HTML.index('/* hanjuku-battle-overlay-pure:begin */')
    end = HTML.index('/* hanjuku-battle-overlay-pure:end */')
    block = HTML[begin:end]
    assert 'document' not in block
    assert 'window' not in block
