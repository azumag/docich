"""Recruitment return ownership, with original v206 RGB/input evidence."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku.flows.month import month_sub_step, recruit_input_guard, RECRUIT_RETURN_LIMIT
from docich.hanjuku_bot import decide, NO_INPUT_HOLD_MAX
from docich.hanjuku_pixels import read_png
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku_screen import parse, Screen
from test_hanjuku_chart_bot import Canvas, paid_recruit_screen, month_canvas
from docich.hanjuku.state.regions import flow as _flow

ROOT = Path(__file__).parent / 'fixtures/hanjuku'
EVIDENCE = json.loads((ROOT / 'g749-recruit-return-evidence.json').read_text())


def native(uid):
    row = next(r for r in EVIDENCE['frames'] if r['uid'] == uid)
    f = read_png(ROOT / row['fixture'])
    assert f.digest() == row['rgb_sha256'] == row['decision']['frame_sha256']
    assert any(i['decision_id'] == row['decision']['decision_id'] and
               i['decision_frame_sha256'] == i['frame_sha256'] == f.digest()
               for i in row['input_receipts'])
    return f


def memory(paid=True):
    sub = {'kind': 'recruit', 'key': '1-7', 'gold_before': 232,
           'left_menu': True, 'presses': 15}
    if paid:
        sub.update(recruit_paid_gold=182, paid_candidates=True,
                   candidate_names=['ロックフォール'], joined_names=['ロックフォール'])
    return {'chapter': 1, 'month': '1-7', 'month_sub': sub,
            'shop': {'key': '1-7', 'recruit': 'opened', 'items': [['イッテツーン', 1]],
                     'merchant_done': False, 'soldiers': 50, 'soldiers_done': False,
                     'reserve': 50, 'repair_reserve': 50, 'recruit_reserve': 50},
            'egg_zero_owners': ['ココット'], 'egg_uses': {'ココット': 0}}


@pytest.mark.parametrize('uid', [1885, 1886])
@pytest.mark.parametrize('paid', [True, False])
def test_native_blank_or_fade_does_not_confirm_or_erase_receipt(uid, paid):
    m = memory(paid); old = deepcopy(m)
    assert month_sub_step(parse(native(uid)), m) == []
    assert _flow(m)['month_sub'].get('recruit_paid_gold') == _flow(old)['month_sub'].get('recruit_paid_gold')
    assert m['shop'] == old['shop'] and m['egg_zero_owners'] == old['egg_zero_owners']
    assert _flow(m)['month_sub']['presses'] == 15
    assert not _flow(m)['month_sub'].get('paid_receipt_recovered')


def test_native_paid_dance_stage_fast_forwards_with_payment_evidence():
    m = memory(False)
    _flow(m)['month_sub']['presses'] = 0
    screen = parse(native(1883))
    assert screen.red_curtain_scene is True
    assert screen.header['gold'] == 182
    assert recruit_input_guard(screen, m) is None
    assert month_sub_step(screen, m) == [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)]
    assert _flow(m)['month_sub']['recruit_paid_gold'] == 182


def test_native_dance_stage_without_payment_evidence_stays_fail_closed():
    m = memory(False)
    _flow(m)['month_sub']['gold_before'] = 182
    screen = parse(native(1883))
    assert screen.red_curtain_scene is True
    assert recruit_input_guard(screen, m) == 'unread'
    assert month_sub_step(screen, m) == []


@pytest.mark.parametrize('uid', [1885, 1886, 1927, 1936])
def test_non_dance_recruit_return_frames_are_not_red_curtain_scenes(uid):
    assert parse(native(uid)).red_curtain_scene is False


def test_native_merchant_cancels_before_paid_receipt_can_revive_old_recruitment():
    m = memory(); _flow(m)['month_sub']['aborted'] = True; oldshop = deepcopy(m['shop'])
    assert month_sub_step(parse(native(1927)), m) == [policy.pad('b')]
    assert _flow(m)['month_sub']['aborted'] and _flow(m)['month_sub']['recruit_foreign_screen']
    assert not _flow(m)['month_sub'].get('paid_receipt_recovered')
    assert _flow(m)['month_sub']['recruit_paid_gold'] == 182
    assert m['shop'] == oldshop  # no fabricated buy receipt or removed card reservation


@pytest.mark.parametrize('kind', ['shop_quantity_prompt', 'shop_quantity'])
def test_unrelated_quantity_and_purchase_confirmation_cannot_take_a(kind):
    m = memory()
    s = Screen([], (10, 10, 20, 20), 'おいくつよろしいでっかうむッ!いかんッ!', kind=kind)
    assert month_sub_step(s, m) == [policy.pad('b')]
    assert not _flow(m)['month_sub'].get('paid_receipt_recovered')


def test_unrelated_soldier_editor_does_not_use_recruit_confirmation():
    m = memory(); s = Screen([], None, 'じゅうじキー', kind='month_menu')
    assert month_sub_step(s, m) == [policy.pad('b')]
    assert not m['shop'].get('soldier_receipt')


def shop_exit(cursor=True):
    c = Canvas(); c.text(16, 175, 'みせじまいでよろしいでっか?')
    c.text(32, 191, 'うむッ!'); c.text(144, 191, 'いかんッ!')
    if cursor: c.hand(12, 185)
    return parse(c.frame())


def test_only_readable_shop_closing_confirmation_may_take_a():
    m = memory(); assert month_sub_step(parse(native(1927)), m) == [policy.pad('b')]
    assert month_sub_step(shop_exit(False), m) == []
    s = shop_exit(); assert s.kind == 'shop_exit_confirm'
    assert month_sub_step(s, m) == [policy.pad('a')]
    assert m['shop']['items'] == [['イッテツーン', 1]]


@pytest.mark.parametrize('bad_count', [-1, True, '2', None, 999])
def test_invalid_or_exhausted_persisted_budget_does_not_send_keys(bad_count):
    m = memory(); _flow(m)['month_sub']['return_observations'] = bad_count
    assert month_sub_step(parse(native(1927)), m) == []
    assert _flow(m)['month_sub']['return_observations'] == RECRUIT_RETURN_LIMIT


def test_json_roundtrip_keeps_finite_budget_and_no_blind_orchestrator_fallback():
    f = native(1886); state = {'policy': memory(), 'name_entered': True,
                              'no_input_streak': NO_INPUT_HOLD_MAX,
                              'no_input_frames': [f.digest()]}
    for _ in range(40):
        actions, state = decide(f, json.loads(json.dumps(state)))
        assert actions == []
        assert not any(r['decision'] == 'no_input_fallback' for r in state['_records'])
    assert _flow(state['policy'])['month_sub']['return_observations'] == RECRUIT_RETURN_LIMIT


def test_real_quiet_return_settles_receipt_before_pending_merchant_navigation():
    m = memory(); month_sub_step(parse(native(1927)), m)
    policy.month_step(parse(native(1936)), m)
    assert 'month_sub' not in _flow(m)
    assert m['shop']['recruit'] == 'done' and m['shop']['recruit_reserve'] == 0
    assert m['recruit_verification']['candidates'] == ['ロックフォール']
    assert m['recruit_verification']['placement'] == 'unclassified'
    assert m['egg_zero_owners'] == ['ココット'] and m['egg_uses']['ココット'] == 0


def test_fade_then_readable_paid_candidate_still_advances():
    m = memory(False); _flow(m)['month_sub']['gold_before'] = 158
    assert month_sub_step(parse(native(1885)), m) == []
    assert month_sub_step(paid_recruit_screen(gold=108), m) == [policy.hold_a(policy.PAGE_TURN_HOLD_A_FRAMES)]
    assert _flow(m)['month_sub']['recruit_paid_gold'] == 108


def test_old_paid_intro_abort_recovery_is_preserved_outside_foreign_shop():
    m = memory(False); _flow(m)['month_sub'].update(gold_before=158, aborted=True)
    c = Canvas(); c.text(16, 15, '1ねん7のつき108G')
    c.text(16, 175, 'おめにかかれてこうえいです')
    assert month_sub_step(parse(c.frame()), m) == [policy.hold_a(policy.PAGE_TURN_HOLD_A_FRAMES)]
    assert _flow(m)['month_sub']['paid_receipt_recovered']


def test_other_flow_and_real_battle_keep_their_own_owner():
    s = parse(native(1885)); m = memory(); _flow(m)['month_sub']['kind'] = 'egg'
    assert recruit_input_guard(s, m) is None
    m = memory(); assert month_sub_step(Screen([], None, '', kind='battle'), m) is None
    assert 'month_sub' not in _flow(m)


def test_repeated_blank_logs_only_first_and_bound_and_readable_intro_recovers():
    m = memory(); s = parse(native(1885))
    for _ in range(100):
        m = json.loads(json.dumps(m))
        assert month_sub_step(s, m) == []
    assert len([r for r in m['_records'] if r['decision'] == 'recruit_return_guard']) == 2
    assert month_sub_step(paid_recruit_screen(gold=182), m) == [policy.hold_a(policy.PAGE_TURN_HOLD_A_FRAMES)]


def test_bright_month_background_without_restored_cursor_also_waits():
    # Missing hand is a synthetic boundary variant of the original quiet menu.
    s = parse(native(1936)); s.hand = None; s.selected = None
    # Remove the selected merchant's help; it is not an active dialogue.
    s.lines = [line for line in s.lines if line.y < 175]
    m = memory()
    assert month_sub_step(s, m) == []
    assert _flow(m)['month_sub']['recruit_paid_gold'] == 182
    assert not _flow(m)['month_sub'].get('aborted')


def test_own_recruit_roster_is_not_a_foreign_purchase():
    """#4633: the recruit candidate list 「どの しょうぐんを かいこに?」 can
    classify as a shop kind; the own screen must not be guarded as foreign."""
    m = memory(False)
    for text, kind in [('どの しょうぐんを かいこに?', 'shop_list')]:
        s = Screen([], None, text, kind=kind)
        assert recruit_input_guard(s, m) is None, (kind, text)


def recruit_dance_screen(*, gold=182, red=True, kind='unknown', text=''):
    screen = Screen([], None, text, kind=kind,
                    header={'year': 1, 'month': 7, 'gold': gold})
    screen.red_curtain_scene = red
    return screen


def test_paid_recruit_dance_fast_forwards_but_unpaid_or_dark_frames_do_not():
    m = memory(False)
    _flow(m)['month_sub']['presses'] = 0
    assert month_sub_step(recruit_dance_screen(), m) == [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)]
    assert _flow(m)['month_sub']['recruit_paid_gold'] == 182

    m = memory(False)
    assert month_sub_step(recruit_dance_screen(red=False), m) == []
    assert _flow(m)['month_sub'].get('recruit_paid_gold') is None

    m = memory(False)
    assert month_sub_step(recruit_dance_screen(gold=232), m) == []
    assert _flow(m)['month_sub'].get('recruit_paid_gold') is None


def test_paid_recruit_never_long_presses_confirmation_roster_or_shop_screens():
    m = memory(False)
    _flow(m)['month_sub']['presses'] = 0
    yes_no = recruit_dance_screen(kind='yes_no', text='うむッ いかんッ')
    assert month_sub_step(yes_no, m) not in (
        [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)],
        [policy.hold_a(policy.PAGE_TURN_HOLD_A_FRAMES)])

    m = memory(False)
    _flow(m)['month_sub']['presses'] = 0
    roster = recruit_dance_screen(kind='text', text='どの しょうぐんを かいこに?')
    assert month_sub_step(roster, m) == [policy.pad('a')]

    m = memory(False)
    _flow(m)['month_sub']['presses'] = 0
    shop = recruit_dance_screen(kind='shop_list')
    assert month_sub_step(shop, m) != [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)]


def test_measured_recruit_fee_survives_dance_header_month_misread():
    """Production ch8/month5: the candidate biography proved the 50G fee,
    but later dance frames must not re-require perfect year/month OCR."""
    m = memory(True)
    sub = _flow(m)['month_sub']
    sub['presses'] = 0
    sub.pop('paid_candidates', None)       # keep only the exact stored receipt
    screen = recruit_dance_screen(gold=182)
    screen.header.update(year=8, month=5)  # not the receipt month key 1-7
    assert month_sub_step(screen, m) == [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)]


def test_unmeasured_recruit_fee_still_needs_the_same_month_header():
    m = memory(False)
    _flow(m)['month_sub']['presses'] = 0
    screen = recruit_dance_screen(gold=182)   # exact 50G delta, wrong month
    screen.header.update(year=8, month=5)
    assert month_sub_step(screen, m) != [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)]
    assert _flow(m)['month_sub'].get('recruit_paid_gold') is None


def test_red_curtain_detector_uses_measured_concert_pixels_not_menu_or_fade():
    concert = parse(read_png(ROOT / 'g713-pink-concert-greeting.png'))
    assert concert.red_curtain_scene is True
    assert parse(native(1936)).red_curtain_scene is False
    assert parse(native(1885)).red_curtain_scene is False


def test_music_lit_recruit_dance_stays_a_red_curtain_fast_forward_frame():
    """Production ch8/month5 dance lighting: curtains (248,96,96), floor
    (248,224,160) with (224,168,104) shadows.  Only the palette changes."""
    source = native(1883)
    data = bytearray(source.rgb)

    def recolor(box, old, new):
        x0, y0, x1, y1 = box
        for y in range(y0, y1):
            for x in range(x0, x1):
                i = (y * source.width + x) * 3
                if tuple(data[i:i + 3]) == old:
                    data[i:i + 3] = bytes(new)

    for box in ((0, 0, 32, 112), (224, 0, 256, 112)):
        for old in ((255, 0, 0), (180, 0, 0), (139, 0, 0)):
            recolor(box, old, (248, 96, 96))
    recolor((32, 80, 224, 150), (189, 133, 65), (248, 224, 160))
    recolor((32, 80, 224, 150), (131, 72, 8), (224, 168, 104))
    lit = Frame(source.width, source.height, bytes(data))
    screen = parse(lit)
    assert screen.red_curtain_scene is True

    m = memory(True)
    _flow(m)['month_sub']['presses'] = 0
    assert month_sub_step(screen, m) == [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)]


def test_paid_recruit_dance_fast_forward_stays_bounded():
    m = memory(False)
    _flow(m)['month_sub']['presses'] = 0
    screen = recruit_dance_screen()
    for _ in range(policy.MONTH_SUB_LIMIT):
        assert month_sub_step(screen, m) == [policy.hold_a(policy.FAST_FORWARD_HOLD_A_FRAMES)]
    assert month_sub_step(screen, m) == [policy.pad('b')]
    assert _flow(m)['month_sub']['aborted'] is True
