"""月イチ行商人イベントの再入抑止と yes/no カーソル復帰。"""
import pytest

from docich.hanjuku import orchestrator as O
from docich.hanjuku.flows import prompts as P
from docich.hanjuku.flows import shop as S
from docich.hanjuku.os_layer.readers import _is_event_merchant_prompt
from docich.hanjuku.strategy import bargains as B
from docich.hanjuku_screen import find_hand, parse
from test_hanjuku_chart_bot import Canvas


def merchant_prompt(gold=0, *, hand_y=177, draw_hand=True, text='なにか かてくれるちゅか?'):
    c = Canvas()
    if gold is not None:
        c.text(48, 15, f'1ねん 5のつき {gold}G')
    c.text(24, 151, text)
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    if draw_hand:
        c.hand(162, hand_y)
    return parse(c.frame())


def shop_listing(gold=0, rows=()):
    c = Canvas()
    c.text(48, 15, f'1ねん 5のつき {gold}G')
    for i, (name, price) in enumerate(rows):
        c.text(120, 175 + i * 16, name)
        c.text(216, 175 + i * 16, f'{price}G')
    c.hand(98, 169)
    screen = parse(c.frame())
    screen.kind = 'shop_list'
    return screen


def test_event_merchant_prompt_detection_allows_measured_ocr_variants():
    assert _is_event_merchant_prompt('なにか かてくれるちゅ〜か?')
    assert _is_event_merchant_prompt('なにか かってくれるちゅ～か?')
    assert _is_event_merchant_prompt('なにかかてくれるちゅか')
    assert not _is_event_merchant_prompt('ふかくは きかねえよ。なにか かってかねーかい?')


@pytest.mark.parametrize('stale_shop', [None, {'key': '1-4', 'items': [], 'merchant_done': False}])
def test_event_merchant_initializes_current_month_plan_exits_once_then_declines(stale_shop):
    mem = {'_records': [], 'chapter': 1}
    if stale_shop is not None:
        mem['shop'] = stale_shop

    prompt = merchant_prompt(gold=0)
    assert P.yes_no_step(prompt, mem) == [P.pad('a')]
    assert mem['event_merchant_visit'] == '1-5'
    assert mem['_records'][-1]['strategy_variant'] == 'accept_event_merchant'

    actions = S.shop_step(shop_listing(gold=0), mem)
    assert actions == [S.pad('b')]
    assert mem['shop']['key'] == '1-5'
    assert 'event_merchant' not in mem['shop']  # 退出後は通常商人へ解放する
    exit_records = [r for r in mem['_records'] if r['decision'] == 'shop_list_exit']
    assert exit_records[-1]['observed_metric']['reason'] == 'nothing_planned'
    assert mem['event_merchant_done'] == '1-5'

    actions = P.yes_no_step(merchant_prompt(gold=0), mem)
    assert actions[-1] == P.pad('a')
    rec = mem['_records'][-1]
    assert rec['strategy_variant'] == 'decline_event_merchant_done'
    assert rec['choice'] == 'いかんッ!'


def test_event_merchant_listing_uses_the_fresh_month_plan_for_a_purchase():
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'event-merchant-test',
                'generation': 1, 'lease_id': 'lease'}
    mem = {'_records': [], 'chapter': 1, 'month': '1-5', '_run_identity': dict(identity),
           'card_stock': {name: 0 for name in B.BARGAIN_TARGETS},
           'soldiers_seen': 100, 'soldiers_seen_key': '1-5',
           'soldiers_seen_scope': [dict(identity), 1, '1-5']}
    assert P.yes_no_step(merchant_prompt(gold=300), mem) == [P.pad('a')]

    actions = S.shop_step(shop_listing(gold=300, rows=(('ノリウツール', 18),)), mem)
    assert actions == [S.pad('a', 6)]
    assert mem['shop']['key'] == '1-5'
    assert mem['shop']['event_merchant'] is True
    assert mem['shop']['want'][0] == 'ノリウツール'
    assert 1 <= mem['shop']['want'][1] <= 3
    assert mem['shop']['want'][2] == 18
    assert 'event_merchant_done' not in mem   # 購入選択中に退出済みへしない


def test_event_merchant_exit_confirmation_marks_the_month_done():
    c = Canvas()
    c.text(48, 15, '1ねん 5のつき 0G')
    c.text(24, 151, 'みせじまいしまんな?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    screen = parse(c.frame())
    assert screen.kind == 'shop_exit_confirm'
    mem = {'_records': [], 'event_merchant_visit': '1-5',
           'shop': {'key': '1-5', 'event_merchant': True}}
    assert S.shop_step(screen, mem) == [S.pad('a')]
    assert mem['event_merchant_done'] == '1-5'
    assert mem['shop'].get('merchant_done') is not True
    assert 'event_merchant' not in mem['shop']


def test_ordinary_merchant_exit_confirmation_still_marks_the_month_done():
    c = Canvas()
    c.text(48, 15, '1ねん 5のつき 0G')
    c.text(24, 151, 'みせじまいしまんな?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    screen = parse(c.frame())
    mem = {'_records': [], 'shop': {'key': '1-5'}}
    assert S.shop_step(screen, mem) == [S.pad('a')]
    assert mem['shop']['merchant_done'] is True


def test_event_merchant_exit_releases_the_listing_plan_for_the_ordinary_merchant():
    c = Canvas()
    c.text(48, 15, '1ねん 5のつき 0G')
    c.text(24, 151, 'みせじまいしまんな?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    screen = parse(c.frame())
    mem = {'_records': [], 'event_merchant_visit': '1-5',
           'shop': {'key': '1-5', 'event_merchant': True,
                    'bargain_planned': True, 'bargain_listing_planned': True,
                    'listed': {'ノリウツール': 18}, 'bargain_skip_reason': 'no_target',
                    'listing_scan_complete': True,
                    'listing_scan': {'complete': True, 'seen': {'ノリウツール': 18}}}}
    assert S.shop_step(screen, mem) == [S.pad('a')]
    shop = mem['shop']
    assert shop.get('merchant_done') is not True
    for key in ('event_merchant', 'bargain_planned', 'bargain_listing_planned',
                'listed', 'bargain_skip_reason', 'listing_scan', 'listing_scan_complete'):
        assert key not in shop


def test_yes_no_parse_recovers_the_choice_hand_from_an_orange_event_sprite():
    c = Canvas()
    c.text(24, 151, 'なにか かてくれるちゅか?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    # 中央の商人スプライト相当: 手と同じ橙色系・同サイズだが選択肢に揃わない。
    for y in range(80, 93):
        for x in range(80, 98):
            c.put(x, y, (255, 174, 82))
    frame = c.frame()
    assert find_hand(frame) is None

    screen = parse(frame)
    assert screen.kind == 'yes_no'
    assert screen.hand == (162, 177, 179, 189)
    assert screen.selected == 'うむッ!'


def test_yes_no_unread_does_not_survive_an_intervening_screen():
    c = Canvas()
    c.text(24, 151, 'たまごを つかいますか?')
    c.text(184, 183, 'うむッ!')
    c.text(184, 199, 'いかんッ!')
    _, state = O.decide(c.frame(), {'policy': {'chapter': 1}})
    assert state['policy'].get('yes_no_unread')

    _, state = O.decide(Canvas().frame(), state)
    assert 'yes_no_unread' not in state['policy']
