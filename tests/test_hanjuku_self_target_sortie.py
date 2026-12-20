"""Self-target sorties are impossible game input and must never be emitted."""

from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import orders, routes

STEP = 'A:test:self-target'


def test_follow_general_does_not_redirect_the_source_to_the_target():
    source, target, general = 'アルマムーン', 'マランマ', 'ココット'
    order = {'step': STEP, 'general': general, 'source': source,
             'target': target, 'purpose': 'move', 'cards': []}
    mem = {'chapter': 11, '_records': [], 'captured': [source, target],
           'plan': {'orders': {STEP: 'pending'}, 'source_override': {}}}
    garrison = {source: [], target: [general]}

    orders._follow_general(mem, order, garrison, {source, target})

    assert (_plan_region(mem).get('source_override') or {}).get(STEP) != target


def test_follow_general_clears_a_stale_self_target_override():
    source, target, general = 'アルマムーン', 'マランマ', 'ココット'
    order = {'step': STEP, 'general': general, 'source': source,
             'target': target, 'purpose': 'move', 'cards': []}
    mem = {'chapter': 11, '_records': [], 'captured': [source, target],
           'plan': {'orders': {STEP: 'pending'},
                    'source_override': {STEP.rsplit(':', 1)[-1]: target}}}
    garrison = {source: [], target: [general]}

    orders._follow_general(mem, order, garrison, {source, target})

    assert STEP not in (_plan_region(mem).get('source_override') or {})


def test_order_allowed_rejects_a_non_probe_self_target():
    mem = {'chapter': 11, 'captured': ['タプロベイン']}
    order = {'purpose': 'move', 'target': 'タプロベイン'}

    assert routes.order_allowed(mem, order, 'タプロベイン') is False


def test_unrouted_gate_settles_a_self_target_move_without_repending_it():
    from docich.hanjuku.flows import deploy
    target = 'タプロベイン'
    order = {'step': STEP, 'general': 'ココット', 'source': target,
             'target': target, 'purpose': 'move', 'cards': []}
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'captured': [target],
           'plan': {'active': STEP, 'orders': {STEP: 'pending'}}}

    actions = deploy._hold_unrouted_sortie(mem, order)

    assert actions == [deploy.pad('b'), deploy.pad('b')]
    assert _plan_region(mem)['orders'][STEP] == 'failed'
    assert _plan_region(mem)['active'] is None
    assert mem['_records'][-1]['decision'] == 'sortie_self_target_settled'


def test_unrouted_gate_closes_a_self_target_move_as_done_when_the_general_is_there():
    from docich.hanjuku.flows import deploy
    target = 'タプロベイン'
    order = {'step': STEP, 'general': 'ココット', 'source': target,
             'target': target, 'purpose': 'move', 'cards': []}
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'captured': [target],
           'plan': {'active': STEP, 'orders': {STEP: 'pending'}},
           'world': {'garrison': {target: ['ココット']}}}

    actions = deploy._hold_unrouted_sortie(mem, order)

    assert actions == [deploy.pad('b'), deploy.pad('b')]
    assert _plan_region(mem)['orders'][STEP] == 'done'
    assert mem['_records'][-1]['decision'] == 'sortie_self_target_settled'
