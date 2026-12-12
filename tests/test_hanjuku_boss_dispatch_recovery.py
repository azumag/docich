"""docich#5681/#5155: boss-phase dispatch starvation crosses screen owners.

The starvation check must run before monthly/camp/general-jump foreground
work, a starved boss dispatch must get the next free map back from the
post-month scan, and an unread recruitment-payment prompt must abort instead
of holding the monthly scene forever.
"""
import sys
from pathlib import Path
from docich.hanjuku.state.regions import flow as _flow

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku import orchestrator as O
from docich.hanjuku.flows import map as map_flow
from docich.hanjuku.flows import month as month_flow
from docich.hanjuku.flows import post_month_status
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku.strategy import orders
from test_hanjuku_boss_dispatch_starved import boss_phase_mem, BOSS, STARVE
from test_hanjuku_off_chart import map_screen
from test_hanjuku_recruit_paid_stall import recruit_memory
from test_hanjuku_chart_bot import Canvas
from docich.hanjuku_screen import Screen, parse


def test_general_jump_does_not_arm_while_boss_dispatch_is_starved():
    mem = boss_phase_mem(world={'sorties': {
        'S1': {'target': BOSS, 'status': 'overdue', 'general': 'ゼウス'}}})
    assert map_flow.general_jump_step(map_screen(80, 90), mem, None) is None
    assert 'general_jump' not in mem

    mem = boss_phase_mem(order_dispatch_since=10_000 - 5,
                         world={'sorties': {
                             'S1': {'target': BOSS, 'status': 'overdue', 'general': 'ゼウス'}}})
    assert map_flow.general_jump_step(map_screen(80, 90), mem, None) is not None
    assert isinstance(mem.get('general_jump'), dict)


def test_post_month_scan_yields_a_free_map_to_starved_boss_dispatch():
    mem = boss_phase_mem(month='1-1', _run_identity=None)
    _flow(mem)['post_month_status'] = {
        'scope': [1, '1-1'], 'identity': None, 'stage': 'process',
        'tasks': [{'kind': 'recall', 'name': 'ゼウス'}],
        'statuses': {}, 'steps': 0, 'phase_reads': 0,
    }
    assert post_month_status.step(map_screen(80, 90), mem, None,
                                  boss_dispatch=True) is None
    assert any(r['decision'] == 'post_month_boss_dispatch_floor'
               for r in mem['_records'])


def test_post_month_scan_does_not_yield_an_owned_menu_to_starved_boss_dispatch():
    """docich#6749: boss dispatch needs a free field map. Yielding while the
    scan itself is on the X menu cannot start the sortie; it only strands the
    menu with no owner input."""
    mem = boss_phase_mem(month='1-1', _run_identity=None)
    _flow(mem)['post_month_status'] = {
        'scope': [1, '1-1'], 'identity': None, 'stage': 'open_menu',
        'statuses': {}, 'steps': 0, 'phase_reads': 0,
    }
    menu = Screen([], None, 'ステータスしょうぐんしろきりふだセーブ', kind='main_menu')
    assert post_month_status.step(menu, mem, None, boss_dispatch=True) == [post_month_status.pad('up')]
    assert not any(r['decision'] == 'post_month_boss_dispatch_floor'
                   for r in mem['_records'])


def test_unread_recruit_payment_confirmation_aborts_after_a_bound():
    mem = recruit_memory()
    c = Canvas()
    c.text(24, 183, '50Gかかりますが よろしいでしょうか?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    screen = parse(c.frame())
    for _ in range(month_flow.MONTH_SUB_UNREAD_CONFIRM_HOLD):
        assert month_flow.month_sub_step(screen, mem) == []
    assert month_flow.month_sub_step(screen, mem) == [month_flow.pad('b')]
    assert _flow(mem)['month_sub'].get('aborted') is True
    assert any(r['decision'] == 'month_sub_unread_confirm_abort'
               for r in mem['_records'])


def _yield_mem(**overrides):
    """A recruit month_sub mid-transaction while boss dispatch is starved."""
    mem = boss_phase_mem(month='1-6',
                         shop={'key': '1-6', 'recruit': 'opened'},
                         month_sub={'kind': 'recruit', 'key': '1-6', 'presses': 2})
    mem.update(overrides)
    return mem


def test_yielded_unpaid_recruit_sub_requeues_instead_of_orphaning_opened():
    # docich#6209: 27-4 ch8 — the yield popped month_sub but left
    # shop['recruit']='opened', so nothing settled or retried it and the
    # month's extras never ran.
    mem = _yield_mem()
    screen = Screen([], None, '', kind='month_menu')
    assert month_flow.month_sub_step(screen, mem, boss_dispatch=True) is None
    assert mem['shop']['recruit'] == 'pending'
    assert 'month_sub' not in _flow(mem)
    assert any(r['decision'] == 'month_sub_yielded_to_dispatch'
               for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_requeued'
               for r in mem['_records'])


def _payment_confirm_screen():
    c = Canvas()
    c.text(24, 183, '50Gかかりますが よろしいでしょうか?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    return parse(c.frame())


def test_yield_defers_on_a_payment_confirmation_frame():
    # docich#6242: ch9 30-6 — the yield popped the recruit sub on the payment
    # confirmation frame and the same frame's yes/no fell through to
    # month_step, which pressed うむッ! untracked: 50G was paid while the
    # requeue had already filed the slot 'pending', opening a double-payment
    # path on retry. The yield must defer while うむッ/いかんッ is up so the
    # sub itself owns the confirmation answer.
    mem = _yield_mem()
    screen = _payment_confirm_screen()
    month_flow.month_sub_step(screen, mem, boss_dispatch=True)
    # The yield itself must not fire: the sub keeps owning the confirmation
    # frame (what the sub then decides on it is the ordinary recruit logic's
    # job, covered by the unpaid/paid cases above).
    assert 'month_sub' in _flow(mem)
    assert not any(r['decision'] == 'month_sub_yielded_to_dispatch'
                   for r in mem['_records'])
    assert not any(r['decision'] == 'month_sub_requeued'
                   for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_yield_deferred'
               for r in mem['_records'])


def test_yield_fires_on_the_next_non_confirm_frame_after_a_deferral():
    mem = _yield_mem(month_sub={'kind': 'recruit', 'key': '1-6', 'presses': 2,
                                'yield_deferred_confirm': True})
    plain = Screen([], None, '', kind='month_menu')
    assert month_flow.month_sub_step(plain, mem, boss_dispatch=True) is None
    assert mem['shop']['recruit'] == 'pending'
    assert any(r['decision'] == 'month_sub_yielded_to_dispatch'
               for r in mem['_records'])


def test_yield_is_suppressed_once_the_recruit_fee_is_observed():
    # docich#6242 review + docich#6293: a paid recruit whose fee receipt was
    # already seen must not be popped by the yield — the pop could only close
    # the slot 'unverified' while the paid introduction still needed its
    # tracker. Live g1506 2026-12-06: confirm_sent recruits were yielded
    # mid-introduction and closed month_sub_unverified twice.
    mem = _yield_mem(month_sub={'kind': 'recruit', 'key': '1-6', 'presses': 2,
                                'recruit_paid_gold': 50})
    screen = Screen([], None, '', kind='month_menu')
    month_flow.month_sub_step(screen, mem, boss_dispatch=True)
    assert 'month_sub' in _flow(mem)
    assert mem['shop']['recruit'] == 'opened'
    assert not any(r['decision'] == 'month_sub_yielded_to_dispatch'
                   for r in mem['_records'])
    assert not any(r['decision'] == 'month_sub_unverified'
                   for r in mem['_records'])
    assert not any(r['decision'] == 'month_sub_requeued'
                   for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_yield_suppressed'
               for r in mem['_records'])


def test_yield_is_suppressed_for_a_confirm_sent_recruit():
    # docich#6242 D3 + docich#6293: the fee confirm was answered
    # (confirm_sent) — payment may already have left, so interrupting the
    # introduction can only lose the paid transaction's tracker. The yield
    # must not fire; the bounded sub keeps ownership until it settles.
    mem = _yield_mem(month_sub={'kind': 'recruit', 'key': '1-6', 'presses': 3,
                                'confirm_sent': True})
    screen = Screen([], None, '', kind='month_menu')
    month_flow.month_sub_step(screen, mem, boss_dispatch=True)
    assert 'month_sub' in _flow(mem)
    assert mem['shop']['recruit'] == 'opened'
    assert not any(r['decision'] == 'month_sub_yielded_to_dispatch'
                   for r in mem['_records'])
    assert not any(r['decision'] == 'month_sub_unverified'
                   for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_yield_suppressed'
               for r in mem['_records'])


def test_confirmed_recruit_survives_the_yield_and_settles_paid():
    # docich#6293 regression: a confirm_sent recruit keeps tracking through
    # boss_dispatch starvation and the monthly recruit completes as paid on
    # the return to the month menu instead of closing month_sub_unverified.
    mem = _yield_mem(month_sub={'kind': 'recruit', 'key': '1-6', 'presses': 3,
                                'confirm_sent': True, 'gold_before': 144,
                                'recruit_paid_gold': 94})
    intro = Screen([], None, 'しょうぐんのしょうかいのもよう。', kind='text')
    month_flow.month_sub_step(intro, mem, boss_dispatch=True)
    assert 'month_sub' in _flow(mem)
    assert any(r['decision'] == 'month_sub_yield_suppressed'
               for r in mem['_records'])
    menu = Screen([], (100, 40, 120, 60), '', kind='month_menu',
                  header={'year': 1, 'month': 6, 'gold': 94})
    shop = mem['shop']
    assert month_flow._finish_month_sub(menu, mem, shop) is True
    assert shop['recruit'] == 'done'
    assert 'month_sub' not in _flow(mem)
    assert not any(r['decision'] == 'month_sub_unverified'
                   for r in mem['_records'])
    assert any(r['decision'] == 'recruit'
               and (r.get('observed_metric') or {}).get('payment_verified') is True
               for r in mem['_records'])


def test_recruit_sub_marks_confirm_sent_when_it_answers_the_fee_prompt():
    # docich#6242 D3 補完: the sub itself sending うむッ! on the fee confirm
    # must set confirm_sent — #6243 only marked the month_step-mediated
    # answer, so a later yield/loss could still re-queue 'pending' and pay
    # the 50G twice.
    mem = _yield_mem(month_sub={'kind': 'recruit', 'key': '1-6', 'presses': 2,
                                'gold_before': 144, 'recruit_paid_gold': 94})
    screen = Screen([], None, '50Gかかりますが よろしいでしょうか? うむッ! いかんッ!',
                    kind='yes_no', header={'year': 1, 'month': 6, 'gold': 94})
    assert month_flow.month_sub_step(screen, mem) == [month_flow.pad('a')]
    assert _flow(mem)['month_sub']['confirm_sent'] is True


def test_yielded_to_dispatch_records_the_armed_flags_and_prompt():
    # docich#6242 D4: the yield record must name which month flags were armed
    # and what the screen's yes/no context was, so the next incident can tell
    # which flag made a stray うむッ! succeed.
    mem = _yield_mem(month_exit=True, month_merchant_confirm=True)
    # No yes/no pair -> the yield still fires; the metric keeps the context.
    screen = Screen([], None, '月初メニューの本文', kind='month_menu',
                    selected=None)
    assert month_flow.month_sub_step(screen, mem, boss_dispatch=True) is None
    record = next(r for r in mem['_records']
                  if r['decision'] == 'month_sub_yielded_to_dispatch')
    metric = record['observed_metric']
    assert metric['month_exit'] is True
    assert metric['month_merchant_confirm'] is True
    assert metric['yes_no_prompt'] is False
    assert metric['kind'] == 'recruit'
    assert record.get('month') == '1-6'


def test_yielded_egg_sub_requeues_the_same_way():
    mem = _yield_mem(shop={'key': '1-6', 'egg': 'opened'},
                     month_sub={'kind': 'egg', 'key': '1-6', 'presses': 1})
    screen = Screen([], None, '', kind='month_menu')
    assert month_flow.month_sub_step(screen, mem, boss_dispatch=True) is None
    assert mem['shop']['egg'] == 'pending'
    assert any(r['decision'] == 'month_sub_requeued'
               for r in mem['_records'])


def test_yield_is_suppressed_for_a_confirm_sent_egg_sub():
    # docich#6242 review round 2 + docich#6293: an egg recovery whose
    # confirmation was already sent must keep its tracker through the yield —
    # popping it could only close 'unverified' while the paid ritual still
    # needed the sub (and its gold_before/quoted_cost receipt baseline).
    mem = _yield_mem(shop={'key': '1-6', 'egg': 'opened'},
                     month_sub={'kind': 'egg', 'key': '1-6', 'presses': 1,
                                'confirm_sent': True, 'left_menu': True,
                                'gold_before': 500, 'quoted_cost': 100})
    screen = Screen([], None, '', kind='month_menu')
    month_flow.month_sub_step(screen, mem, boss_dispatch=True)
    assert 'month_sub' in _flow(mem)
    assert mem['shop']['egg'] == 'opened'
    assert not any(r['decision'] == 'month_sub_yielded_to_dispatch'
                   for r in mem['_records'])
    assert not any(r['decision'] == 'month_sub_unverified'
                   for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_yield_suppressed'
               for r in mem['_records'])


def _chikujou_yield_mem(**overrides):
    """A chikujou month_sub mid-transaction while boss dispatch is starved."""
    mem = _yield_mem(shop={'key': '1-6', 'chikujou': 'opened',
                           'chikujou_tried': ['ジョンリギ']},
                     month_sub={'kind': 'chikujou', 'key': '1-6', 'presses': 3,
                                'chosen': 'アルマムーン',
                                'rows_tried': ['アルマムーン', 'ファルゲ']})
    mem.update(overrides)
    return mem


def test_yielded_unpaid_chikujou_sub_requeues_to_check():
    # docich#6240: the yield popped the chikujou sub but left
    # shop['chikujou']='opened', which _month_chikujou never revisits —
    # the month's build slot died and chikujou_cancelled_with_resources
    # filed at high confidence. An unpaid sub goes back to 'check'.
    mem = _chikujou_yield_mem()
    screen = Screen([], None, '', kind='month_menu')
    assert month_flow.month_sub_step(screen, mem, boss_dispatch=True) is None
    assert mem['shop']['chikujou'] == 'check'
    assert mem['shop']['chikujou_yielded'] is True
    assert 'month_sub' not in _flow(mem)
    assert 'アルマムーン' in mem['shop']['chikujou_tried']
    assert 'ファルゲ' in mem['shop']['chikujou_tried']
    assert any(r['decision'] == 'month_sub_yielded_to_dispatch'
               for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_requeued'
               for r in mem['_records'])


def test_yield_is_suppressed_for_a_confirm_sent_chikujou_sub():
    # docich#6293: the うむッ confirm was already sent — payment may have
    # happened, so interrupting the build result wait could only close the
    # slot 'unverified'. The bounded sub keeps tracking instead.
    mem = _chikujou_yield_mem(month_sub={'kind': 'chikujou', 'key': '1-6',
                                         'presses': 5, 'chosen': 'アルマムーン',
                                         'confirm_sent': True,
                                         'quoted_cost': 16,
                                         'confirm_gold': 200})
    screen = Screen([], None, '', kind='month_menu')
    month_flow.month_sub_step(screen, mem, boss_dispatch=True)
    assert 'month_sub' in _flow(mem)
    assert mem['shop']['chikujou'] == 'opened'
    assert not any(r['decision'] == 'month_sub_yielded_to_dispatch'
                   for r in mem['_records'])
    assert not any(r['decision'] == 'month_sub_unverified'
                   for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_yield_suppressed'
               for r in mem['_records'])


def test_yielded_interrupted_chikujou_sub_closes_unverified():
    mem = _chikujou_yield_mem(month_sub={'kind': 'chikujou', 'key': '1-6',
                                         'presses': 2, 'chosen': 'アルマムーン',
                                         'payment_interrupted': True})
    screen = Screen([], None, '', kind='month_menu')
    assert month_flow.month_sub_step(screen, mem, boss_dispatch=True) is None
    assert mem['shop']['chikujou'] == 'unverified'
    assert any(r['decision'] == 'month_sub_unverified'
               for r in mem['_records'])


def test_lost_unpaid_chikujou_sub_requeues_the_same_way():
    # MONTH_SUB_EXIT_KINDS (month ended mid-sub) applies the same settlement:
    # an unpaid chikujou slot must not stay 'opened' with no tracker.
    mem = _chikujou_yield_mem()
    screen = Screen([], None, '', kind='map')
    assert month_flow.month_sub_step(screen, mem) is None
    assert mem['shop']['chikujou'] == 'check'
    assert mem['shop']['chikujou_yielded'] is True
    assert 'month_sub' not in _flow(mem)
    assert any(r['decision'] == 'month_sub_lost' for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_requeued'
               for r in mem['_records'])


def test_month_sub_continues_when_a_sortie_already_launched():
    mem = _yield_mem(month_sorties={'scope': [1, '1-6'], 'launches': 1})
    screen = Screen([], None, '', kind='month_menu')
    month_flow.month_sub_step(screen, mem, boss_dispatch=True)
    assert 'month_sub' in _flow(mem)
    assert not any(r['decision'] == 'month_sub_yielded_to_dispatch'
                   for r in mem['_records'])


def test_decide_measures_dispatch_starvation_before_screen_owners(monkeypatch):
    calls = []
    real = orders.order_dispatch_starved

    def probe(mem):
        calls.append(int(mem.get('tick') or 0))
        return real(mem)

    monkeypatch.setattr(O.strategy_orders, 'order_dispatch_starved', probe)
    frame = Frame(256, 224, bytes(256 * 224 * 3))
    mem = boss_phase_mem(order_dispatch_since=10_000 - STARVE - 1)
    O.decide(frame, {'policy': mem})
    assert calls == [10_001]  # decide() increments tick before dispatch



def _egg_list_canvas():
    c = Canvas()
    c.text(32, 47, 'ぜんかいふく')
    c.text(32, 71, 'ココット'); c.text(104, 71, '2')
    c.text(24, 183, 'どのしょうぐんのたまごを おはらいしますか?')
    c.hand(10, 41)
    return c


def _egg_quote_over_list_canvas():
    c = Canvas()
    c.text(48, 15, '2ねん 3のつき 42G')
    c.text(32, 47, 'ぜんかいふく')
    c.text(32, 71, 'ココット'); c.text(104, 71, '2')
    c.text(24, 183, '1こで50Gになりまんな! よろしいでっか?')
    c.text(184, 183, 'うむッ!'); c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    return c


def test_yield_on_the_egg_list_closes_it_with_b():
    # g1639 2-3 (2026-12-12): the yield returned None on the egg list, the
    # legacy A opened the 50G full-recovery quote with 42G in hand, and the
    # list/quote/「おかねがたりませんぞ」 loop never ended.
    mem = _yield_mem(shop={'key': '1-6', 'egg': 'opened'},
                     month_sub={'kind': 'egg', 'key': '1-6', 'presses': 1})
    screen = parse(_egg_list_canvas().frame())
    assert month_flow.month_sub_step(screen, mem, boss_dispatch=True) == [month_flow.pad('b')]
    assert 'month_sub' not in _flow(mem)
    assert mem['shop']['egg'] == 'pending'
    assert mem['shop']['egg_dispatch_yielded'] == '1-6'


def test_reopened_egg_sub_is_not_yielded_twice_in_one_month():
    mem = _yield_mem(shop={'key': '1-6', 'egg': 'opened', 'egg_dispatch_yielded': '1-6'},
                     month_sub={'kind': 'egg', 'key': '1-6', 'presses': 1})
    month_flow.month_sub_step(parse(_egg_list_canvas().frame()), mem, boss_dispatch=True)
    assert 'month_sub' in _flow(mem)
    assert mem['shop']['egg'] == 'opened'
    assert not any(r['decision'] == 'month_sub_yielded_to_dispatch'
                   for r in mem['_records'])
    assert any(r['decision'] == 'month_sub_yield_suppressed'
               and r['observed_metric'].get('repeat') for r in mem['_records'])


def _unowned_egg_state():
    from test_hanjuku_partial_egg_recovery import memory as egg_memory
    mem = egg_memory(gold=42)
    _flow(mem).pop('month_sub', None)
    return {'policy': mem}


def test_unowned_egg_list_closes_with_b_instead_of_a():
    actions, state = O.decide(_egg_list_canvas().frame(), _unowned_egg_state())
    assert actions == [O.pad('b')]
    assert any(r['decision'] == 'egg_recovery_unowned_close' for r in state['_records'])


def test_unowned_egg_quote_is_declined_not_accepted():
    actions, state = O.decide(_egg_quote_over_list_canvas().frame(), _unowned_egg_state())
    assert actions == [O.pad('b')]
    decisions = [r['decision'] for r in state['_records']]
    assert 'egg_recovery_unowned_close' in decisions
    assert 'quantity_confirm_accept' not in decisions
