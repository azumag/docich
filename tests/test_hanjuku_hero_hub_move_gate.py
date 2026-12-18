"""The once-a-month hero->hub move waits for complete rosters (#4546).

g1190 62-9 (chapter 11): タタール was retaken and held six generals while
どうし stayed at アルマムーン and no ``hero_hub_move`` was issued — the
gather orders went out and the hold left no trace. The move fires when the
latest proven rosters (complete, else the page lower bound — v1984: a
crowded home castle is never read complete between monthly scans) prove
the hub is ours and staffed and the hero is at home; an unread castle is
held, never guessed, and every held evaluation records
``hero_hub_move_skipped`` with its reason.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import replan
from docich.hanjuku.state.regions import world as _world, plan as _plan_region

FRONT = ['チリベット', 'タプロベイン', 'ジャンセニア', 'ゴンダル', 'マランマ']
HUB = 'タタール'


def decisions(mem, kind):
    return [r for r in mem.get('_records') or () if r['decision'] == kind]


def memory(garrison, partial=None, month='62-9'):
    mem = {'chapter': 11, 'month': month, 'tick': 100, '_records': [],
           'captured': [*FRONT, HUB], 'lost': [],
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = dict(garrison)
    if partial:
        _world(mem)['garrison_partial'] = dict(partial)
    return mem


def orders(mem):
    return [o for o in replan.interim_candidates(mem).values() if isinstance(o, dict)]


def hero_moves(mem):
    return [o for o in orders(mem) if o.get('hero_hub_move') is True]


def skipped(mem):
    return decisions(mem, 'hero_hub_move_skipped')


def test_the_hero_move_leads_the_plan_on_complete_rosters(monkeypatch):
    """62-9: hub ours, hero at home, six generals at the hub -> fire once."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし'] + [f'g{i}' for i in range(13)],
                  HUB: [f'h{i}' for i in range(6)]})
    # 先行将軍は卵持ちだけが選ばれるため、g* を卵持ちとして記録する。
    mem['egg_types'] = {f'g{i}': 'まねっこ' for i in range(13)}
    mem['egg_uses'] = {f'g{i}': 4 for i in range(13)}
    found = orders(mem)
    # 先行2名の移動指示が主人公移動より前に並ぶ。
    assert found[0].get('hero_escort_move') is True
    assert found[1].get('hero_escort_move') is True
    assert found[2].get('hero_hub_move') is True
    assert (found[2]['general'], found[2]['source'], found[2]['target'],
            found[2]['purpose']) == ('どうし', 'アルマムーン', HUB, 'move')
    assert len(hero_moves(mem)) == 1
    assert not skipped(mem)


def test_a_partial_home_page_proves_the_hero_at_home(monkeypatch):
    """A full page proves its names stand there (v1984).

    Production ch12: the crowded home castle (27 generals) is never read
    complete between monthly scans, so a complete-only gate held the move
    for whole months. The page lower bound proves the hero's presence and
    a keep-house count that can only grow beyond the page.
    """
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({HUB: [f'h{i}' for i in range(6)]},
                 partial={'アルマムーン': ['どうし'] + [f'g{i}' for i in range(7)]})
    [move] = hero_moves(mem)
    assert (move['general'], move['source'], move['target']) == ('どうし', 'アルマムーン', HUB)
    assert not skipped(mem)


def test_a_partial_hub_page_proves_the_hub_is_staffed(monkeypatch):
    """One proven name on the hub page satisfies the staffed-hub minimum."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし', 'g1', 'g2', 'g3']},
                 partial={HUB: ['h1']})
    [move] = hero_moves(mem)
    assert move['target'] == HUB
    assert not skipped(mem)


def test_ch12_partial_home_page_at_the_keep_holds_for_defense(monkeypatch):
    """Page lower bound at source_keep (ch12 home = 3) still holds."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = {'chapter': 12, 'month': '19-3', 'tick': 100, '_records': [],
           'captured': ['ヘリオポリス'], 'lost': [],
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {'ヘリオポリス': ['h1', 'h2']}
    _world(mem)['garrison_partial'] = {'アルマムーン': ['どうし', 'g1', 'g2']}
    assert not hero_moves(mem)
    [rec] = skipped(mem)
    assert rec['skip_reason'] == '守備不足'


def test_an_unread_hub_roster_holds_the_move(monkeypatch):
    """The hero is never dropped into a hub whose roster is not confirmed."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし', 'g1', 'g2', 'g3']})
    assert not hero_moves(mem)
    [rec] = skipped(mem)
    assert rec['skip_reason'] == 'partial 名簿'


def test_the_move_is_planned_once_a_month(monkeypatch):
    """Issued once, held for the rest of the month, re-planned the next."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    garrison = {'アルマムーン': ['どうし', 'g1', 'g2', 'g3'], HUB: ['h1', 'h2']}
    mem = memory(garrison)
    assert len(hero_moves(mem)) == 1
    # The issuance path marks the month while its order lives in the plan.
    _plan_region(mem)['chart_plan'] = {'orders': [
        {'step': 'A:x:M1', 'local_step': 'M1', 'general': 'どうし',
         'source': 'アルマムーン', 'target': HUB, 'purpose': 'move',
         'hero_hub_move': True}]}
    replan._note_hero_hub_move(mem)
    assert not hero_moves(mem)
    [rec] = skipped(mem)
    assert rec['skip_reason'] == '計画競合'
    assert not hero_moves(mem)
    assert len(skipped(mem)) == 1          # the same hold is not re-recorded
    mem['month'] = '62-10'
    _plan_region(mem).pop('chart_plan', None)
    assert len(hero_moves(mem)) == 1


def test_a_planned_mark_without_a_live_plan_does_not_spend_the_month(monkeypatch):
    """A dropped plan must not keep the month spent (v1984).

    The stored plan is dropped on stale rebuilds and situation changes
    without clearing ``hero_hub_move_eval.planned``; with no pending hero
    order and no hero sortie evidencing the issuance, the mark is stale
    and the move is planned again in the same month.
    """
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    garrison = {'アルマムーン': ['どうし', 'g1', 'g2', 'g3'], HUB: ['h1', 'h2']}
    mem = memory(garrison)
    replan._note_hero_hub_move(mem)        # mark only: no plan carries it
    [move] = hero_moves(mem)
    assert move['hero_hub_move'] is True
    assert not skipped(mem)


def test_a_flagged_order_already_in_the_plan_is_not_duplicated(monkeypatch):
    """A stored plan row carrying the flag is the month's move already."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし', 'g1', 'g2', 'g3'], HUB: ['h1', 'h2']})
    _plan_region(mem)['chart_plan'] = {'orders': [
        {'step': 'A:x:M1', 'local_step': 'M1', 'general': 'どうし',
         'source': 'アルマムーン', 'target': HUB, 'purpose': 'move',
         'hero_hub_move': True}]}
    assert not hero_moves(mem)
    [rec] = skipped(mem)
    assert rec['skip_reason'] == '計画競合'


def test_a_marching_hero_holds_the_move(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし', 'g1', 'g2', 'g3'], HUB: ['h1', 'h2']})
    _world(mem)['sorties'] = {'S1': {'general': 'どうし', 'target': HUB,
                                    'status': 'en_route', 'tick': 50}}
    assert not hero_moves(mem)
    [rec] = skipped(mem)
    assert rec['skip_reason'] == '計画競合'


def test_a_hero_already_at_the_hub_is_not_moved(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['g1'], HUB: ['どうし', 'h1', 'h2']})
    assert not hero_moves(mem)
    assert not skipped(mem)


def test_a_hero_confirmed_elsewhere_moves_from_that_castle(monkeypatch):
    """A complete roster outside the home castle is a valid transfer source."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['g1', 'g2'], 'ゴンダル': ['どうし', 'g3'],
                  HUB: ['h1', 'h2']})
    [move] = hero_moves(mem)
    assert (move['general'], move['source'], move['target']) == ('どうし', 'ゴンダル', HUB)
    assert not skipped(mem)


def test_oversized_full_chart_is_trimmed_and_keeps_the_hero_move(monkeypatch):
    """An oversized plan is trimmed, never refused, and keeps the month's hero move.

    Owner 2026-12-09: refusing a generated plan after the fact only stalls
    the game, so the rows past MAX_ORDERS are cut with the hero move protected.
    """
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし'] + [f'g{i}' for i in range(12)],
                  HUB: [f'h{i}' for i in range(8)]})
    assert len(orders(mem)) > 16
    state = mem.setdefault('chart_adjust', {})
    replan._mechanical_chart(mem, state, 'a' * 16, 'b' * 64)
    plan = _plan_region(mem)['chart_plan']
    assert 1 <= len(plan['orders']) <= 16
    [hero] = [o for o in plan['orders'] if o.get('hero_hub_move') is True]
    assert hero['general'] == 'どうし'
    assert mem['hero_hub_move_eval']['planned'] is True


def test_adopted_full_chart_preserves_hero_permission_and_month(monkeypatch):
    """Validation must not discard trusted mechanical-only move permission."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし', 'g1', 'g2', 'g3'], HUB: ['h1', 'h2']})
    candidates = orders(mem)
    assert 0 < len(candidates) <= 16
    assert any(o.get('hero_hub_move') is True for o in candidates)
    state = mem.setdefault('chart_adjust', {})
    replan._mechanical_chart(mem, state, 'a' * 16, 'b' * 64)
    plan = _plan_region(mem)['chart_plan']
    [hero] = [o for o in plan['orders'] if o.get('hero_hub_move') is True]
    assert (hero['general'], hero['purpose']) == ('どうし', 'move')
    assert mem['hero_hub_move_eval']['planned'] is True
    # Dropping the plan before its order runs no longer spends the month
    # (v1984): the stale planned mark is re-synced and the move replans.
    _plan_region(mem).pop('chart_plan')
    assert len(hero_moves(mem)) == 1


def test_a_settled_hero_order_in_the_plan_does_not_spend_the_month(monkeypatch):
    """A failed hero order row is not 'already planned' (v1985).

    Ch12 19-4 production: the stored plan carried the hero move, its step
    settled without the hero marching, and ``planned: true`` plus the
    status-blind pending check held ``計画競合`` for the rest of the month.
    Only a live order counts as carrying the month's move.
    """
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory({'アルマムーン': ['どうし', 'g1', 'g2', 'g3'], HUB: ['h1', 'h2']})
    _plan_region(mem)['chart_plan'] = {'orders': [
        {'step': 'A:x:M1', 'local_step': 'M1', 'general': 'どうし',
         'source': 'アルマムーン', 'target': HUB, 'purpose': 'move',
         'hero_hub_move': True}]}
    _plan_region(mem)['orders'] = {'A:x:M1': 'failed'}
    replan._note_hero_hub_move(mem)
    [move] = hero_moves(mem)
    assert move['hero_hub_move'] is True
    assert not skipped(mem)


def _pending_plan_mem():
    mem = memory({'アルマムーン': ['どうし'] + [f'g{i}' for i in range(13)],
                  HUB: [f'h{i}' for i in range(6)]})
    # 先行将軍は卵持ちだけが選ばれるため、g* を卵持ちとして記録する。
    mem['egg_types'] = {f'g{i}': 'まねっこ' for i in range(13)}
    mem['egg_uses'] = {f'g{i}': 4 for i in range(13)}
    return mem


def test_a_pending_plan_without_the_hero_move_replans_for_it(monkeypatch):
    """A pending stored plan must not hide a due hero move all month (v1985).

    The pending plan was built before the move became due; while it stays
    pending (and the situation digest is frozen by a long battle) the
    mechanical entry point used to return before evaluating candidates at
    all. The rebuild now drops it when today's candidates carry the move.
    """
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = _pending_plan_mem()
    _plan_region(mem)['chart_plan'] = {
        'source': 'adjusted', 'request_id': 'a' * 16,
        'orders': [{'step': 'A:x:M1', 'local_step': 'M1', 'general': 'g0',
                    'source': 'アルマムーン', 'target': HUB, 'purpose': 'move',
                    'after': None, 'cards': [], 'note': 'housekeeping'}]}
    _plan_region(mem)['orders'] = {'A:x:M1': 'pending'}
    state = mem.setdefault('chart_adjust', {})
    replan._off_chart_mechanical(mem, state, 'a' * 16, None)
    plan = _plan_region(mem)['chart_plan']
    [hero] = [o for o in plan['orders'] if o.get('hero_hub_move') is True]
    assert (hero['general'], hero['source'], hero['target']) == ('どうし', 'アルマムーン', HUB)
    assert mem['hero_hub_move_eval']['planned'] is True


def test_a_pending_plan_already_carrying_the_hero_move_is_kept(monkeypatch):
    """A live hero order in the pending plan needs no forced rebuild."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = _pending_plan_mem()
    stored = {'source': 'adjusted', 'request_id': 'a' * 16,
              'orders': [
                  {'step': 'A:x:E1', 'local_step': 'E1', 'general': 'g0',
                   'source': 'アルマムーン', 'target': HUB, 'purpose': 'move',
                   'after': None, 'cards': [], 'hero_escort_move': True},
                  {'step': 'A:x:E2', 'local_step': 'E2', 'general': 'g1',
                   'source': 'アルマムーン', 'target': HUB, 'purpose': 'move',
                   'after': None, 'cards': [], 'hero_escort_move': True},
                  {'step': 'A:x:M1', 'local_step': 'M1', 'general': 'どうし',
                   'source': 'アルマムーン', 'target': HUB, 'purpose': 'move',
                   'after': None, 'cards': [], 'hero_hub_move': True}]}
    _plan_region(mem)['chart_plan'] = stored
    _plan_region(mem)['orders'] = {'A:x:E1': 'pending', 'A:x:E2': 'pending',
                                   'A:x:M1': 'pending'}
    state = mem.setdefault('chart_adjust', {})
    replan._off_chart_mechanical(mem, state, 'a' * 16, None)
    assert _plan_region(mem)['chart_plan'] is stored
