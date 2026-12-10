"""owner 2026-11-26: 出撃確定の binding が無くても計画札から未使用を検出する。"""
from docich.hanjuku.flows import battle as battle_flow


def test_the_plan_cards_are_used_when_no_confirmed_kit_exists():
    mem = {'plan': {'chart_plan': {'orders': [{
        'step': 'A:1:M1', 'purpose': 'attack', 'source': 'S', 'target': 'タタール',
        'general': 'クランベリー', 'cards': ['ミックミー']}]}}}
    cur = {'step': 'A:1:M1', 'ally': 'クランベリー', 'enemy': 'エシャロット'}
    assert battle_flow._leftover_cards(mem, cur) == ['ミックミー']


def test_a_used_plan_card_is_not_left():
    mem = {'plan': {'chart_plan': {'orders': [{
        'step': 'A:1:M1', 'purpose': 'attack', 'source': 'S', 'target': 'タタール',
        'general': 'クランベリー', 'cards': ['ミックミー']}]}}}
    cur = {'step': 'A:1:M1', 'ally': 'クランベリー', 'enemy': 'エシャロット',
           'cards_used': ['ミックミー']}
    assert battle_flow._leftover_cards(mem, cur) == []


def test_an_empty_measured_card_list_means_no_card_is_left():
    mem = {'plan': {'chart_plan': {'orders': [{
        'step': 'A:1:M1', 'purpose': 'attack', 'source': 'S', 'target': 'タタール',
        'general': 'マンゴスチン', 'cards': ['クースカン']}]}}}
    cur = {'step': 'A:1:M1', 'ally': 'マンゴスチン', 'enemy': 'エッジ',
           'cards_empty_observed': True}
    assert battle_flow._leftover_cards(mem, cur) == []


def test_a_spent_launched_kit_does_not_fall_back_to_the_next_plan():
    """docich#6637: 使い切った出撃キットを、次回計画の札へ置き換えない。

    23-4 のカペリーニはノリウツール/ビッグウェイブ/フットバースを携行して
    全て使い切った。次戦では確定残り0で正しくメニューを閉じたが、終了時の
    監査証拠だけが mutable な計画再評価へ落ち、未携行のファバード/ゼンマインを
    「残った札」として誤起票した。launched snapshot は出撃時の実キットであり、
    現在の在庫から組み直す予定キットではない。
    """
    step = 'A:b38abb1c:Meff089'
    actual = ['ノリウツール', 'ビッグウェイブ', 'フットバース']
    mem = {
        'chapter': 11,
        'world': {
            'launched_orders': {step: {
                'step': step, 'general': 'カペリーニ', 'source': 'タタール',
                'target': 'クラボニア', 'cards': list(actual)}},
            'sorties': {step: {'general': 'カペリーニ', 'source': 'タタール',
                               'target': 'クラボニア', 'status': 'en_route'}},
        },
        'plan': {'chart_plan': {'orders': [{
            'step': step, 'purpose': 'retake', 'source': 'タタール',
            'target': 'クラボニア', 'general': 'カペリーニ',
            'cards': ['ファバード', 'ゼンマイン']}]}},
        'kit_spent': {step: list(actual)},
    }
    cur = {'step': step, 'ally': 'カペリーニ', 'enemy': 'アニス',
           'cards_used': [], 'cards_selected': []}
    assert battle_flow._leftover_cards(mem, cur) == []


def test_the_launched_kit_leftover_subtracts_spent_copies_across_battles():
    step = 'A:1:M2'
    mem = {
        'chapter': 1,
        'world': {'launched_orders': {step: {
            'step': step, 'general': 'クランベリー', 'source': 'S',
            'target': 'タタール', 'cards': ['ノリウツール', 'ミックミー']}},
                  'sorties': {step: {'general': 'クランベリー'}}},
        'kit_spent': {step: ['ノリウツール']},
    }
    cur = {'step': step, 'ally': 'クランベリー', 'enemy': 'エシャロット',
           'cards_used': [], 'cards_selected': []}
    assert battle_flow._leftover_cards(mem, cur) == ['ミックミー']


def test_the_current_battles_ledgered_selection_is_not_spent_twice():
    step = 'A:1:M3'
    mem = {
        'chapter': 1,
        'world': {'launched_orders': {step: {
            'step': step, 'general': 'クランベリー', 'source': 'S',
            'target': 'タタール', 'cards': ['ノリウツール', 'ノリウツール']}},
                  'sorties': {step: {'general': 'クランベリー'}}},
        # この1件は cur 側の選択と同じ消費イベント。出撃時2枚のうち
        # もう1枚が残るので、台帳と戦闘履歴の両方で2回消費にしてはいけない。
        'kit_spent': {step: ['ノリウツール']},
    }
    cur = {'step': step, 'ally': 'クランベリー', 'enemy': 'エシャロット',
           'cards_selected': ['ノリウツール'], 'cards_unclassified': ['ノリウツール']}
    assert battle_flow._leftover_cards(mem, cur) == ['ノリウツール']


def test_a_measured_empty_launch_kit_does_not_fall_back_to_the_plan():
    step = 'A:1:M4'
    mem = {
        'chapter': 1,
        'world': {'launched_orders': {step: {
            'step': step, 'general': 'クランベリー', 'source': 'S',
            'target': 'タタール', 'cards': []}},
                  'sorties': {step: {'general': 'クランベリー'}}},
        'plan': {'chart_plan': {'orders': [{
            'step': step, 'purpose': 'attack', 'source': 'S', 'target': 'タタール',
            'general': 'クランベリー', 'cards': ['ミックミー']}]}},
    }
    cur = {'step': step, 'ally': 'クランベリー', 'enemy': 'エシャロット'}
    assert battle_flow._leftover_cards(mem, cur) == []
