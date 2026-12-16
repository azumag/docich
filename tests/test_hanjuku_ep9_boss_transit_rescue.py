"""Chapter-9 boss sortie from イデ！ must survive its transit arrival (docich#6483/#6479).

Live g1190-ch9: ブレッツェル launched イソ→ボス (A:3814542a:M381c6a) and walked
into the own transit castle イデ！. ``_continue_transit_sorties`` correctly
re-armed the order from イデ！, but the next tick's
``sortie_target_owned_settled`` read the rewritten ``target=イデ！`` (ours by
design) and marked the step 'failed'. Every re-armed plan rebuilt the same
deterministic step id, the residue killed it again in the same tick, the
monthly rearm budget burnt out, and イデ！(7人) sent zero boss sorties for over
an hour. At the same time the OCR's half-width イデ! split the castle's state
from the canonical イデ！.
"""
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import campaign, orders
from docich.hanjuku.strategy import replan

STEP = 'A:3814542a:M381c6a'
LOCAL = 'M381c6a'
CH9_CASTLES = ['アルマムーン', 'ハヤク', 'タオ', 'サヌト', 'オシロガ', 'ドンドン',
               'オオキク', 'ナッテ', 'シマウ', 'カラ', 'イソ', 'イデ！']
IDE_GARRISON = ['どうし', 'コンポート', 'ブレッツェル', 'ピスタチオ', 'マカデミア', 'バトウラ', 'フェデリーニ']


def memory(**fields):
    """The measured #6483 state: split castle keys plus the killed boss step."""
    mem = {
        'chapter': 9, 'month': '9-3', 'tick': 750000, 'gold': 250,
        '_records': [],
        'captured': list(CH9_CASTLES) + ['イデ!'],
        'boss_step_rearm': {STEP: {'month': '9-3', 'count': 99, 'tick': 749000}},
        'failed_local_step': {LOCAL: 749500},
        'world': {
            'garrison': {'イデ!': [], 'イデ！': list(IDE_GARRISON)},
            'garrison_tick': {'イデ!': 749900, 'イデ！': 749800},
            'sorties': {STEP: {'general': 'ブレッツェル', 'source': 'イソ', 'target': 'イデ！',
                               'transit_to': 'ボス', 'purpose': 'attack',
                               'status': 'arrived', 'tick': 748000}},
            'launched_orders': {STEP: {'general': 'ブレッツェル', 'source': 'イソ',
                                       'target': 'ボス', 'purpose': 'attack'}},
        },
        'plan': {
            'orders': {STEP: 'failed'},
            'source_override': {STEP: 'イデ！'},
        },
    }
    mem.update(fields)
    return mem


def settled(mem, name):
    return [r for r in mem['_records'] if r.get('decision') == name]


def test_width_split_state_merges_into_canonical_castle_keeping_members():
    mem = memory()
    assert campaign.normalize_castle_names(mem) is True
    garrison = _world(mem)['garrison']
    assert 'イデ!' not in garrison
    # The empty half-width list must not overwrite the seven measured members.
    assert garrison['イデ！'] == IDE_GARRISON
    assert 'イデ!' not in mem['captured'] and mem['captured'].count('イデ！') == 1
    tick = _world(mem)['garrison_tick']
    # Keep the tick of the chosen non-empty canonical roster (749800), not the empty イデ! read.
    assert 'イデ!' not in tick and tick['イデ！'] == 749800
    # Idempotent: a second pass changes nothing.
    assert campaign.normalize_castle_names(mem) is False


def test_halfwidth_variant_only_state_is_renamed_not_dropped():
    """#6479: イデ!=['ミモザ'] with an empty canonical list must keep ミモザ."""
    mem = memory()
    world = _world(mem)
    world['garrison'] = {'イデ!': ['ミモザ'], 'イデ！': []}
    campaign.normalize_castle_names(mem)
    assert world['garrison'] == {'イデ！': ['ミモザ']}


def test_transit_arrived_boss_attack_is_not_settled_as_owned_target():
    mem = memory()
    _plan_region(mem)['orders'] = {STEP: 'pending'}
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert not settled(mem, 'sortie_target_owned_settled')


def test_arrived_record_without_transit_never_kills_a_rearmed_step():
    mem = memory()
    sortie = _world(mem)['sorties'][STEP]
    sortie.pop('transit_to')  # plain terminal residue of an old attempt
    _plan_region(mem)['orders'] = {STEP: 'pending'}
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert not settled(mem, 'sortie_target_owned_settled')


def test_en_route_attack_into_owned_castle_still_settles():
    """The original g1163 rule is preserved for a march still on the road."""
    mem = memory()
    sortie = _world(mem)['sorties'][STEP]
    sortie.update(status='en_route', target='イソ', purpose='attack')
    sortie.pop('transit_to')
    _plan_region(mem)['orders'] = {STEP: 'launched'}
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['orders'][STEP] == 'failed'
    assert settled(mem, 'sortie_target_owned_settled')


def test_failed_boss_step_with_transit_residue_is_rescued():
    mem = memory()
    rescued = orders._rescue_transit_boss_arrivals(mem)
    assert rescued == [STEP]
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert STEP not in _world(mem)['sorties']
    assert STEP not in (_world(mem).get('launched_orders') or {})
    assert STEP not in (_plan_region(mem).get('source_override') or {})
    # Monthly rearm budget is preserved (one-time hotload migration does not reset it).
    assert mem['boss_step_rearm'][STEP]['count'] == 99
    assert mem['transit_residue_rescued_v1822'] is True
    assert LOCAL not in mem['failed_local_step']
    assert settled(mem, 'boss_transit_residue_rescued')
    # One-time migration: a subsequent transit failure in the same run is not auto-rescued.
    _world(mem)['sorties'][STEP] = {'general': 'ブレッツェル', 'source': 'イソ', 'target': 'イデ！',
                                    'transit_to': 'ボス', 'purpose': 'attack',
                                    'status': 'arrived', 'tick': 750100}
    _plan_region(mem)['orders'][STEP] = 'failed'
    assert orders._rescue_transit_boss_arrivals(mem) == []
    assert _plan_region(mem)['orders'][STEP] == 'failed'


def test_next_order_rescues_and_does_not_rekill_the_step():
    mem = memory()
    # No executable plan order is needed for the maintenance regression itself:
    # after the rescue the step must survive the whole next_order maintenance
    # pass instead of dying again to sortie_target_owned_settled.
    orders.next_order(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert not settled(mem, 'sortie_target_owned_settled')
    assert settled(mem, 'boss_transit_residue_rescued')


def test_rearm_failed_boss_step_purges_transit_residue():
    mem = memory()
    mem['boss_step_rearm'] = {STEP: {'month': '9-3', 'count': 0, 'tick': 0}}
    order = {'step': LOCAL, 'source': 'イデ！', 'target': 'ボス', 'purpose': 'attack',
             'general': 'コンポート', 'cards': []}
    replan._rearm_failed_boss_steps(mem, [order], '3814542a')
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert STEP not in _world(mem)['sorties']
    assert STEP not in (_world(mem).get('launched_orders') or {})
    assert STEP not in (_plan_region(mem).get('source_override') or {})
    # A re-armed step is not instantly re-killed by the maintenance pass.
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert not settled(mem, 'sortie_target_owned_settled')


def test_transit_continue_rearms_from_transit_castle_without_instant_death():
    """The full loop: イソ→ボス walks into イデ！, continues, and is not killed."""
    mem = memory()
    world = _world(mem)
    world['sorties'] = {STEP: {'general': 'ブレッツェル', 'source': 'イソ', 'target': 'ボス',
                               'purpose': 'attack', 'status': 'en_route', 'tick': 748000}}
    world['launched_orders'] = {STEP: {'general': 'ブレッツェル', 'source': 'イソ',
                                       'target': 'ボス', 'purpose': 'attack'}}
    _plan_region(mem)['orders'] = {STEP: 'launched'}
    _plan_region(mem)['source_override'] = {}

    changed = orders._continue_transit_sorties(mem, 'イデ！', list(IDE_GARRISON))
    assert changed == [STEP]
    sortie = world['sorties'][STEP]
    assert sortie['status'] == 'arrived'
    assert sortie['target'] == 'イデ！' and sortie['transit_to'] == 'ボス'
    assert _plan_region(mem)['source_override'][STEP] == 'イデ！'
    assert _plan_region(mem)['orders'][STEP] == 'pending'

    # The very next maintenance pass must not settle the continuation.
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert not settled(mem, 'sortie_target_owned_settled')


def test_next_order_returns_the_boss_attack_from_ide():
    """End to end: with the rescue done and Y-view boss cell measured, イデ！→ボス starts."""
    from docich import hanjuku_chart as chart
    chart.set_boss_cell(9, (674, 285))
    try:
        mem = memory()
        orders.next_order(mem)   # rescue + width merge run inside the maintenance pass
        assert _plan_region(mem)['orders'][STEP] == 'pending'
        assert 'イデ!' not in _world(mem)['garrison']

        boss_order = {'step': STEP, 'local_step': LOCAL, 'source': 'イデ！', 'target': 'ボス',
                      'purpose': 'attack', 'general': 'ブレッツェル', 'cards': [], 'after': None}
        _plan_region(mem)['chart_plan'] = {'request_id': '3814542a', 'source': 'mechanical',
                                           'orders': [boss_order], 'recruitment': None}
        picked = orders.next_order(mem)
        assert picked is not None
        assert picked['step'] == STEP
        assert orders._source(picked, mem) == 'イデ！'
        assert orders.order_start_blocker(picked, mem) is None
        assert _plan_region(mem)['orders'][STEP] == 'pending'
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_full_ch9_snapshot_exceeding_max_orders_adopts_boss_waves_from_ide():
    """#6483/#6479 full snapshot: 6 boss waves + 15 rear moves (21 > MAX_ORDERS=16).

    Previously ``_mechanical_chart`` passed all 21 candidates into ``validate``,
    raised ``ValueError('invalid orders')``, and restored the pre-boss move-only
    plan on every ``boss_no_start_replan`` so zero boss orders ever remained in
    ``chart_plan``.
    """
    from docich import hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust
    from docich.hanjuku.state.regions import flow as _flow
    chart.set_boss_cell(9, (674, 285))
    try:
        mem = memory()
        _world(mem)['garrison'] = {
            'アルマムーン': [], 'イソ': [], 'イデ!': [],
            'イデ！': ['ミモザ', 'ピスタチオ', 'ジェラート', 'チキータ', 'コンポート', 'ブレッツェル', 'どうし'],
            'オオキク': ['リーキ'],
            'オシロガ': ['ラビオリ', 'ビシソワーズ', 'アポロン'],
            'カラ': ['エピィ'],
            'サヌト': ['ヘルメス', 'マンゴスチン'],
            'シマウ': ['バラクーダ'],
            'タオ': ['マカデミア', 'ギー', 'バトウラ', 'シャルドネ', 'マフィン'],
            'ドンドン': ['ベーグル', 'デュオニソス', 'キャラウェイ', 'ブラマンジェ'],
            'ナッテ': [],
        }
        # Pre-existing move-only mechanical plan (built before boss_cell was measured).
        rid = chart_adjust.request_id({'chapter': 9, 'captured': CH9_CASTLES})
        move_step = chart_adjust.execution_step(rid, 'M0bb40c')
        _plan_region(mem)['chart_plan'] = {
            'request_id': rid,
            'source': 'mechanical',
            'orders': [{
                'step': move_step, 'local_step': 'M0bb40c',
                'general': 'ヘルメス', 'source': 'タオ', 'target': 'サヌト',
                'cards': [], 'after': None, 'purpose': 'move', 'note': '',
            }],
            'recruitment': None,
        }
        _plan_region(mem)['orders'][move_step] = 'pending'
        mem['chart_adjust'] = {'request_id': rid}
        _flow(mem).pop('boss_no_start_replan', None)

        replan._off_chart(mem)
        adopted = _plan_region(mem).get('chart_plan')
        assert adopted is not None
        plan_orders = adopted.get('orders') or []
        assert 1 <= len(plan_orders) <= chart_adjust.MAX_ORDERS
        boss_orders = [o for o in plan_orders if o.get('target') == 'ボス']
        assert len(boss_orders) == 6
        assert all(o.get('source') == 'イデ！' for o in boss_orders)

        # guard-free 補正でカラの単騎も前線へ進むため、先頭は増援移動でもよい。
        # 重要なのは boss wave が採用され、開始可能なこと。
        picked = orders.next_order(mem)
        assert picked is not None
        assert orders.order_start_blocker(picked, mem) is None
        first_boss = next(o for o in plan_orders if o.get('target') == 'ボス')
        assert first_boss['source'] == 'イデ！'
        assert first_boss['purpose'] == 'attack'
        assert orders.order_start_blocker(first_boss, mem) is None
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_transit_continuation_to_nonboss_owned_castle_still_settles():
    """If an onward non-boss target becomes owned while paused at a transit castle, settle it."""
    mem = memory()
    _world(mem)['sorties'] = {
        STEP: {'general': 'ブレッツェル', 'source': 'タオ', 'target': 'サヌト',
               'transit_to': 'イソ', 'purpose': 'attack',
               'status': 'arrived', 'tick': 748000},
    }
    _plan_region(mem)['orders'] = {STEP: 'pending'}
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['orders'][STEP] == 'failed'
    recs = settled(mem, 'sortie_target_owned_settled')
    assert recs and recs[0]['observed_metric']['target'] == 'イソ'


def test_status_dicts_and_ingestion_fold_halfwidth_ide():
    from docich.hanjuku.flows import house, post_month_status
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory()
    mem['general_statuses'] = {'statuses': {'ミモザ': {'castle': 'イデ!', 'location': 'castle'}}}
    mem['house_eggs'] = {'ミモザ': {'castle': 'イデ!', 'location': 'castle'}}
    _flow(mem)['post_month_status'] = {'statuses': {'ミモザ': {'castle': 'イデ!'}}}
    _world(mem)['garrison'] = {'サヌト': ['ヘルメス'], 'イデ!': ['ヘルメス', 'ミモザ'], 'イデ！': ['どうし']}
    _world(mem)['garrison_tick'] = {}

    assert campaign.normalize_castle_names(mem) is True
    assert mem['general_statuses']['statuses']['ミモザ']['castle'] == 'イデ！'
    assert mem['house_eggs']['ミモザ']['castle'] == 'イデ！'
    assert _flow(mem)['post_month_status']['statuses']['ミモザ']['castle'] == 'イデ！'
    # ヘルメス is already confirmed at サヌト so must not be duplicated into イデ！.
    assert _world(mem)['garrison']['イデ！'] == ['どうし', 'ミモザ']

    house._record_castle_location(mem, 'チキータ', 'イデ!')
    assert 'イデ!' not in _world(mem)['garrison']
    assert 'チキータ' in _world(mem)['garrison']['イデ！']

    assert post_month_status._assign(mem, 'コンポート', 'イデ!', evidence='test') is True
    assert 'イデ!' not in _world(mem)['garrison']
    assert 'コンポート' in _world(mem)['garrison']['イデ！']


def test_rearm_failed_boss_step_preserves_inflight_launched_snapshot():
    """Opus A: an unconfirmed/en_route march keeps its carried-kit and battle context on rearm."""
    mem = memory()
    mem['boss_step_rearm'] = {STEP: {'month': '9-3', 'count': 0, 'tick': 0}}
    _world(mem)['sorties'][STEP] = {
        'general': 'ブレッツェル', 'source': 'イデ！', 'target': 'ボス',
        'purpose': 'attack', 'status': 'launched_unconfirmed', 'tick': 749950,
    }
    _world(mem)['launched_orders'][STEP] = {
        'general': 'ブレッツェル', 'source': 'イデ！', 'target': 'ボス',
        'purpose': 'attack', 'cards': ['ファバード'],
    }
    mem['rare_card_kit'] = {STEP: ['ファバード']}
    mem['strong_card_kit'] = {STEP: ['マグネガキン']}
    mem['dropper_card_kit'] = {STEP: ['クースカン']}
    _plan_region(mem)['card_override'] = {STEP: ['ファバード']}
    _plan_region(mem)['order_context'] = {STEP: {'observed_metric': {'cards': ['マグネガキン']}}}
    _plan_region(mem)['sortie_general'] = {STEP: 'ブレッツェル'}
    _plan_region(mem)['general_override'] = {STEP: 'ブレッツェル'}
    order = {'step': LOCAL, 'source': 'イデ！', 'target': 'ボス', 'purpose': 'attack',
             'general': 'コンポート', 'cards': []}
    replan._rearm_failed_boss_steps(mem, [order], '3814542a')
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert STEP in _world(mem)['sorties']
    assert _world(mem)['launched_orders'][STEP]['cards'] == ['ファバード']
    assert mem['rare_card_kit'][STEP] == ['ファバード']
    assert mem['strong_card_kit'][STEP] == ['マグネガキン']
    assert mem['dropper_card_kit'][STEP] == ['クースカン']
    assert _plan_region(mem)['card_override'][STEP] == ['ファバード']
    assert _plan_region(mem)['order_context'][STEP]['observed_metric']['cards'] == ['マグネガキン']
    assert _plan_region(mem)['sortie_general'][STEP] == 'ブレッツェル'
    assert _plan_region(mem)['source_override'][STEP] == 'イデ！'
    assert STEP not in (_plan_region(mem).get('general_override') or {})


def test_rescue_skips_move_and_nonboss_and_pending():
    """Opus B: migration only touches failed attack/retake steps with onward boss target."""
    for mut in (
        lambda m: _world(m)['sorties'][STEP].update(purpose='move'),
        lambda m: (_world(m)['launched_orders'].clear(),
                   _world(m)['sorties'][STEP].update(transit_to='イソ')),
        lambda m: _plan_region(m)['orders'].update({STEP: 'pending'}),
    ):
        mem = memory()
        mut(mem)
        assert orders._rescue_transit_boss_arrivals(mem) == []


def test_release_stale_steps_drops_transit_arrived_but_keeps_boss_arrived():
    """Opus C: boss/site arrived records without transit_to remain for _battle_context."""
    boss_step = 'A:3814542a:Mboss01'
    mem = memory()
    _plan_region(mem)['orders'] = {STEP: 'launched', boss_step: 'launched'}
    _world(mem)['sorties'] = {
        STEP: {'general': 'ブレッツェル', 'source': 'イソ', 'target': 'イデ！',
               'transit_to': 'ボス', 'purpose': 'attack', 'status': 'arrived', 'tick': 748000},
        boss_step: {'general': 'コンポート', 'source': 'イデ！', 'target': 'ボス',
                    'purpose': 'attack', 'status': 'arrived', 'tick': 748000},
    }
    replan._release_stale_steps(mem, [STEP, boss_step])
    assert STEP not in _world(mem)['sorties']
    assert boss_step in _world(mem)['sorties']
    assert _plan_region(mem)['orders'][STEP] == 'pending'
    assert _plan_region(mem)['orders'][boss_step] == 'pending'


def test_won_launched_attack_with_arrived_status_still_settles():
    """Opus D (v764 / #4067): a won attack (status='arrived', order='launched') closes to 'failed'."""
    mem = memory()
    _world(mem)['sorties'] = {
        STEP: {'general': 'サフラン', 'source': 'カラ', 'target': 'イソ',
               'purpose': 'attack', 'status': 'arrived', 'tick': 749000},
    }
    _plan_region(mem)['orders'] = {STEP: 'launched'}
    orders._relaunch_overdue_march(mem)
    assert _plan_region(mem)['orders'][STEP] == 'failed'
    assert settled(mem, 'sortie_target_owned_settled')


def test_newer_nonempty_roster_beats_older_without_ghosts_and_reconciles_captured_lost():
    mem = memory()
    _world(mem)['garrison'] = {'イデ!': ['ピスタチオ'], 'イデ！': ['ミモザ', 'どうし']}
    _world(mem)['garrison_tick'] = {'イデ!': 740000, 'イデ！': 749800}
    mem['lost'] = ['イデ!']
    mem['castle_ownership'] = {'イデ!': {'chapter': 9, 'tick': 749800, 'owner': 'own'}}
    assert campaign.normalize_castle_names(mem) is True
    # Older departed general ピスタチオ is not resurrected into the newer canonical roster.
    assert _world(mem)['garrison']['イデ！'] == ['ミモザ', 'どうし']
    assert _world(mem)['garrison_tick']['イデ！'] == 749800
    assert 'イデ！' in mem['captured'] and 'イデ！' not in mem['lost']


def test_validate_accepts_boss_carry_cards_outside_the_model_card_list():
    """Live g1546 9話17-8: boss waves carried バルムンク/ビッグウェイブ (#6464).

    Both are outside ``CARD_NAMES``; ``validate`` raised 'invalid cards' for every
    plan holding a boss wave, so ``chart_plan`` stayed empty and イデ！ sent none.
    """
    from docich import hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust
    from docich import hanjuku_reference as reference
    assert set(reference.CARRY_PRIORITY_CARDS) <= chart_adjust.VALID_CARD_NAMES
    chart.set_boss_cell(9, (658, 701))
    try:
        doc = {'schema': chart_adjust.SCHEMA, 'chapter': 9, 'request_id': 'a' * 16,
               'source': 'mechanical', 'purchases': None, 'recruitment': None,
               'orders': [{'step': 'M381c6a', 'general': 'キッシュ', 'source': 'イデ！',
                           'target': 'ボス', 'cards': ['バルムンク', 'バルムンク', 'フットバース'],
                           'after': None, 'purpose': 'attack', 'note': ''},
                          {'step': 'M1b2c3d', 'general': 'コンポート', 'source': 'イデ！',
                           'target': 'ボス', 'cards': ['ビッグウェイブ', 'フットバース'],
                           'after': None, 'purpose': 'attack', 'note': ''}]}
        validated = chart_adjust.validate(doc)
        assert [list(o['cards']) for o in validated['orders']] == [
            ['バルムンク', 'バルムンク', 'フットバース'], ['ビッグウェイブ', 'フットバース']]
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


def test_validate_leaves_out_unknown_or_extra_cards_instead_of_refusing_the_plan():
    """Owner 2026-12-09: a card is a preference, never a reason to drop a plan."""
    from docich import hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust
    chart.set_boss_cell(9, (658, 701))
    try:
        doc = {'schema': chart_adjust.SCHEMA, 'chapter': 9, 'request_id': 'a' * 16,
               'source': 'mechanical', 'purchases': None, 'recruitment': None,
               'orders': [{'step': 'M381c6a', 'general': 'キッシュ', 'source': 'イデ！',
                           'target': 'ボス',
                           'cards': ['ないふだ', 'バルムンク', 'フットバース', 'ミックミー', 'クースカン'],
                           'after': None, 'purpose': 'attack', 'note': ''}]}
        validated = chart_adjust.validate(doc)
        assert list(validated['orders'][0]['cards']) == ['バルムンク', 'フットバース', 'ミックミー']
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)
