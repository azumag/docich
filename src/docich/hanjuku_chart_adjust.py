"""Runtime-adjusted Hanjuku chart (issue #1085, layers L1/L2).

The base chart (``hanjuku_chart``) is permanent and never mutated. When the
policy runs out of charted orders it records ``chart_adjust_request`` and the
bot writes a request file into the runtime directory. An asynchronous worker
(outside the input path) answers with a complete, independent order list plus
optional month purchases. This module is the only boundary that turns that
answer into policy data: every field is validated against measured chart facts
(castle names, card names), so model output never reaches the pad directly.

No model, provider or network calls happen here.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import json
from pathlib import Path

from docich.hanjuku.state.regions import plan as _plan_region
from . import hanjuku_chart as chart
from . import hanjuku_reference as reference

SCHEMA = 1
REQUEST_FILE = 'hanjuku_chart_adjust_request.json'
ADJUSTED_FILE = 'hanjuku_chart_adjusted.json'
HISTORY_LOG = 'hanjuku_chart_history'
INTERIM_PREFIX = 'I:'
MAX_ORDERS = 16
MAX_CARDS_PER_ORDER = 3
MAX_NOTE = 80
CARD_NAMES = frozenset({
    'イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース', 'グリンボー', 'ピッグローラー',
    'カンケリン', 'ノリウツール', 'クースカン', 'ゼンマイン', 'ミックミー', 'デッドガン',
    'ブレイコウ', 'ブンシーン', 'ファイアーボイス', 'ファバード', 'エンジェリン', 'マグネガキン',
    'ハリケーン', 'キャトルミュー'})
# docich#6486 follow-up: CARD_NAMES is the list offered to the chart model,
# but a mechanical plan may carry any real card the kit picker chose from the
# measured stock. #6464 made boss waves carry CARRY_PRIORITY_CARDS (バルムンク,
# ビッグウェイブ, ...), which are outside CARD_NAMES; ``validate`` then refused
# every plan holding a boss wave ('invalid cards') and chapter 9 sent no boss
# sortie from イデ！. Validation accepts every card of the reference ID table.
VALID_CARD_NAMES = CARD_NAMES | frozenset(reference.ALL_CARD_IDS)
# Owner (2026-10-29): 主人公のいる城が手薄になるのはよくない -- the game ends
# when the hero falls. An off-chart order leaves this many other generals
# with the hero; the hero leaving is a separate decision. With a single
# castle of ours the hero may be left alone, or nothing could ever attack.
# Owner (2026-11-17): 城はしゅじんこうでも一人残して出撃できるように -- the
# hero alone now satisfies the guard, so every other general may sortie.
HERO_CASTLE_GUARD = 0


def hero_guard_short(names, general, unavailable=(), *, sole_castle=False) -> bool:
    """True when sending ``general`` from ``names`` thins the hero's castle.

    ``names`` is one castle's general list; ``unavailable`` (marching, location
    unknown) never guards. A general not in the list (a spare picked on the
    real list) still takes one of the others. Owner 2026-11-17: the hero
    alone satisfies the guard (しゅじんこう一人残して出撃可), so this stays
    False while the hero stays; an emptied castle — the hero leaving too —
    is still a separate rule, since an empty castle falls to the next enemy.
    """
    if chart.guard_free():
        return False        # chapter 9's road: rear castles sit behind the front
    present = set(names or ()) - set(unavailable or ())
    if chart.HERO not in present or general == chart.HERO:
        return False
    others = present - {chart.HERO}
    left = len(others - {general}) if general in others else len(others) - 1
    return left < HERO_CASTLE_GUARD


def settings(raw, chain_doc=None) -> dict:
    """``[hanjuku.chart_adjust]``: a non-empty ``agents`` chain is consent to
    billed LLM chart generation; ``interim_jev`` enables the JEV interim choice;
    ``rate_limit_cooldown_s`` pauses generation after a provider rate limit (#2936)."""
    raw = raw if isinstance(raw, dict) else {}
    enabled = raw.get('enabled', False)
    from .llm.toml_reference import resolve_chain_reference
    agents, _broken_agents = resolve_chain_reference(chain_doc, raw.get('agents', ''))
    direct_enabled = raw.get('direct_enabled', False)
    direct_agents, broken_direct = resolve_chain_reference(chain_doc, raw.get('direct_agents', ''))
    timeout = raw.get('timeout_s', 180)
    attempts = raw.get('max_attempts', 2)
    interim = raw.get('interim_jev', False)
    interim_timeout = raw.get('interim_timeout_ms', 1500)
    cooldown = raw.get('rate_limit_cooldown_s', 300)
    if type(enabled) is not bool or type(interim) is not bool or type(direct_enabled) is not bool:
        raise ValueError('hanjuku.chart_adjust enabled/interim_jev/direct_enabled must be boolean')
    if not isinstance(agents, str) or len(agents) > 1024:
        raise ValueError('invalid hanjuku.chart_adjust.agents')
    if not isinstance(direct_agents, str) or len(direct_agents) > 1024:
        raise ValueError('invalid hanjuku.chart_adjust.direct_agents')
    if broken_direct:
        # A bad direct-only reference must not silently reopen the legacy chain.
        agents = ''
    elif direct_enabled:
        if not direct_agents.strip():
            raise ValueError('hanjuku.chart_adjust.direct_agents is required when direct_enabled')
        from .llm.policy import direct_chain
        try:
            direct_chain(direct_agents.strip(), os.environ, max_agents=8)
        except Exception as exc:
            raise ValueError(
                'hanjuku.chart_adjust.direct_agents must be allowlisted *-api models') from exc
        agents = direct_agents.strip()
    if type(timeout) is not int or not 30 <= timeout <= 600:
        raise ValueError('hanjuku.chart_adjust.timeout_s must be 30..600')
    if type(attempts) is not int or not 1 <= attempts <= 3:
        raise ValueError('hanjuku.chart_adjust.max_attempts must be 1..3')
    if type(interim_timeout) is not int or not 50 <= interim_timeout <= 5000:
        raise ValueError('hanjuku.chart_adjust.interim_timeout_ms must be 50..5000')
    if type(cooldown) is not int or not 30 <= cooldown <= 3600:
        raise ValueError('hanjuku.chart_adjust.rate_limit_cooldown_s must be 30..3600')
    return {'enabled': enabled and bool(agents.strip()), 'agents': agents.strip(),
            'direct_enabled': direct_enabled,
            'timeout_s': timeout, 'max_attempts': attempts,
            'rate_limit_cooldown_s': cooldown,
            'interim_jev': interim, 'interim_timeout_ms': interim_timeout}


def game_settings(game, chain_doc=None) -> dict:
    hanjuku = game.raw.get('hanjuku') if isinstance(game.raw.get('hanjuku'), dict) else {}
    return settings(hanjuku.get('chart_adjust'), chain_doc=chain_doc)


PLAN_PREFIX = 'A:'


def execution_step(rid: str, local_step: str) -> str:
    """Per-generation execution id: two charts reusing ``J1`` never share state."""
    return f'{PLAN_PREFIX}{rid[:8]}:{local_step}'


def request_id(mem) -> str:
    """Stable id of one off-chart situation: chapter, captures and order states."""
    # Interim (JEV) orders do not change the situation the LLM was asked
    # about; otherwise every interim sortie would discard a pending answer.
    basis = {'chapter': mem.get('chapter'), 'captured': sorted(mem.get('captured') or []),
             'orders': dict(sorted((k, v) for k, v in (_plan_region(mem).get('orders') or {}).items()
                                   if not str(k).startswith(INTERIM_PREFIX)
                                   and not str(k).startswith('M:')
                                   and ':M' not in str(k)))}
    raw = json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


REQUEST_FIELDS = ('request_id', 'chapter', 'off_chart_reason', 'captured', 'orders', 'blocked',
                  'gold', 'month', 'garrison', 'lost', 'home_lost', 'en_route', 'card_stock')


# Situation fields the bot's own interim sorties cannot change: the request id
# (chapter, captures, non-interim order states) plus observations like stock,
# gold, month and lost castles. Garrison/en_route are excluded on purpose --
# ``request_id`` already treats the bot's own interim movements as not part of
# the situation the LLM was asked about, and they change on every sortie.
DIGEST_FIELDS = ('request_id', 'off_chart_reason', 'captured', 'gold', 'month',
                 'lost', 'home_lost', 'card_stock')


def request_digest(record) -> str:
    """Deterministic revision of one request payload.

    ``request_id`` covers only chapter/captures/order states, so a card_stock
    update keeps it. The digest covers the observed situation fields that no
    bot action changes by itself, letting the worker and the policy tell
    whether an answer answered the current revision (g438: an in-flight plan
    could otherwise be saved from stock the player no longer had).
    """
    source = record if isinstance(record, dict) else {}
    basis = {k: source.get(k) for k in DIGEST_FIELDS}
    raw = json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def _sole_castle(request) -> bool:
    """Never lifts the hero-castle guard (owner 2026-11-06)."""
    return False
    owned = request.get('owned')
    if isinstance(owned, (list, tuple)):
        return len(set(owned)) == 1
    chapter, captured = request.get('chapter'), request.get('captured')
    if type(chapter) is not int or not isinstance(captured, (list, tuple)):
        return False
    home = set() if request.get('home_lost') else {chart.home_castle(chapter)}
    return len(set(captured) | home) == 1


# The actor token a source-probe order carries. It is a placeholder, not a
# person: the real general is chosen from the live list when the sortie opens.
# Owner 2026-11-09 (twice): any name-like token reads as a nonexistent general
# in the broadcast's 出撃計画, so a probe is written as a dash and the older
# しょうぐん/余剰将軍/'' stay accepted on input.
PROBE_GENERAL = '—'
LEGACY_PROBE_GENERALS = frozenset({'しょうぐん', '余剰将軍', ''})


def _probe_actor(general) -> bool:
    return general == PROBE_GENERAL or general in LEGACY_PROBE_GENERALS


def startable(order, request) -> str | None:
    """Why ``order`` cannot start in the requested situation, or None.

    A named actor is eligible only when the source garrison records that
    actor. An unread castle may instead be inspected by an explicit
    source_probe with the non-person placeholder 余剰将軍; its actual
    actor is chosen only from the live general list. Refuse absent, marching,
    elsewhere, and unconfirmed named actors before adopting a plan.

    The hero is never a candidate: the owner keeps him at アルマムーン, and
    deploy already answers every hero-led order with a companion, so a plan
    naming him would stand as a sortie nobody carries out (owner 2026-11-08).
    """
    if not isinstance(request, dict):
        return None
    source, general = order['source'], order['general']
    lost = set(request.get('lost') or ())
    if source in lost:
        return 'source_lost'
    if general == chart.HERO and not (order.get('purpose') == 'move'
                                      and (chart.corridor_march(request.get('chapter'))
                                           # Owner 2026-11-18: the hero moves to
                                           # the chapter-11 hub to recruit there.
                                           or order.get('hero_hub_move') is True
                                           or order.get('boss_sole_consolidation') is True)):
        # Chapter 9 walks the hero toward the front so recruits join there
        # (owner 2026-11-11); he still never attacks.
        return 'hero_not_dispatchable'
    marching = {item.get('general') for item in request.get('en_route') or () if isinstance(item, dict)}
    if general in marching:
        return 'general_marching'
    garrison = request.get('garrison') if isinstance(request.get('garrison'), dict) else {}
    # A source probe is an information-gathering step, not a claimed actor.
    # The real list/guard checks in deploy decide whether anyone can leave.
    if order.get('source_probe') is True:
        return None if _probe_actor(general) else 'invalid_source_probe'
    present = garrison.get(source) or ()
    if general in present:
        # Owner 2026-11-18 04:1x: the hero may leave the home castle alone to
        # recruit at the chapter-11 hub, even though that empties it.
        if order.get('hero_hub_move') is True:
            return None
        # A measured singleton cannot dispatch its last defender (chapter 9
        # excepted, owner 2026-11-09: ``chart.sender_min`` is 1 there). The
        # mechanical boss consolidation carries its own execution-time
        # revalidation; validation never accepts this flag from external plans.
        if (len(set(present) - marching) < chart.sender_min(request.get('chapter'))
                and not (order.get('boss_sole_consolidation') is True
                         and order.get('purpose') == 'move')):
            return 'source_last_defender'
        if not chart.is_boss_castle(order['target']) and hero_guard_short(
                present, general, marching, sole_castle=_sole_castle(request)):
            return 'hero_castle_guard'
        return None
    if any(general in (names or ()) for castle, names in garrison.items() if castle != source):
        return 'general_elsewhere'
    return 'general_unconfirmed_at_source'


def _text(value, field, *, limit=MAX_NOTE, required=True):
    if value is None and not required:
        return ''
    if not isinstance(value, str) or (required and not value) or len(value) > limit:
        raise ValueError(f'invalid {field}')
    return value


def _after(value, castles):
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError('invalid after')
    if value[0] == 'captured' and len(value) == 2 and value[1] in castles:
        return ('captured', value[1])
    if value[0] == 'all_captured' and len(value) == 1:
        return ('all_captured',)
    raise ValueError('invalid after')


def _order(raw, castles, base_steps):
    if not isinstance(raw, dict):
        raise ValueError('invalid order')
    step = raw.get('step')
    # A local name only; the policy executes it as ``execution_step(rid, step)``
    # so it can never share order state with the base chart, interim orders or
    # another generation's plan. Base names are still refused to avoid confusion.
    if not isinstance(step, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,12}', step):
        raise ValueError('invalid step')
    if step in base_steps:
        raise ValueError('adjusted step collides with base chart')
    source, target = raw.get('source'), raw.get('target')
    if source not in castles or target not in castles or source == target:
        raise ValueError('invalid source/target castle')
    cards = raw.get('cards') or ()
    if not isinstance(cards, (list, tuple)):
        raise ValueError('invalid cards')
    # Owner 2026-12-09: 必須な札を要求するのがおかしい -- cards are a preference
    # (carried when in stock, otherwise the sortie goes with other cards), so
    # an unknown name or a copy past the carry slots is left out of the order
    # instead of refusing the whole plan.
    cards = [card for card in cards if card in VALID_CARD_NAMES][:MAX_CARDS_PER_ORDER]
    after = _after(raw.get('after'), castles)
    # g530 (2026-10-01): the answered recapture orders carried
    # after=["captured", <their own target>]; that condition needs the
    # order's own result, so _ready refused every one of them and the
    # sortie stood still while castles fell. A condition on the order's
    # own target is vacuous either way, so the order stays unconditional
    # about it.
    if after is not None and after[0] == 'captured' and after[1] == target:
        after = None
    purpose = raw.get('purpose')
    if purpose not in (None, 'move', 'attack', 'retake'):
        raise ValueError('invalid purpose')
    order = {'step': step, 'general': _text(raw.get('general'), 'general', limit=16),
             'source': source, 'target': target, 'cards': tuple(cards),
             'after': after,
             'note': _text(raw.get('note'), 'note', required=False)}
    if purpose is not None:
        # A move is exempt from the two-general reserve (g1133 2026-11-05: the
        # mechanical plan dropped the purpose, so its staging moves were held
        # by the attack rule and never started for an hour). An untyped order
        # keeps its old shape, so nothing else changes.
        order['purpose'] = purpose
    probe = raw.get('source_probe')
    if probe is not None:
        if probe is not True or not _probe_actor(order['general']):
            raise ValueError('invalid source_probe')
        order['source_probe'] = True
    roster_probe = raw.get('roster_probe')
    if roster_probe is not None:
        # Read-only: open the source list and back out. Only a source probe
        # may carry it (a named sortie cannot be silently turned into a read).
        if roster_probe is not True or order.get('source_probe') is not True:
            raise ValueError('invalid roster_probe')
        order['roster_probe'] = True
    return order


def _purchases(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError('invalid purchases')
    month = raw.get('month')
    if (not isinstance(month, (list, tuple)) or len(month) != 2
            or any(type(v) is not int or v < 1 for v in month) or month[1] > 12):
        raise ValueError('invalid purchase month')
    cards = []
    for item in raw.get('cards') or ():
        if (not isinstance(item, (list, tuple)) or len(item) != 2 or item[0] not in CARD_NAMES or item[0] == 'キャトルミュー'
                or type(item[1]) is not int or not 1 <= item[1] <= 99):
            raise ValueError('invalid purchase card')
        cards.append((item[0], item[1]))
    soldiers = raw.get('soldiers', 0)
    if type(soldiers) is not int or not 0 <= soldiers <= 999:
        raise ValueError('invalid soldiers')
    generals = raw.get('generals', 0)
    if type(generals) is not int or not 0 <= generals <= 9:
        raise ValueError('invalid generals')
    return {'month': tuple(month), 'cards': tuple(cards), 'soldiers': soldiers,
            'generals': generals, 'note': _text(raw.get('note'), 'note', required=False)}


def acceptable_orders(chapter, raw_orders):
    """Split ``raw_orders`` into those ``validate`` accepts and the rest.

    A generator-built plan keeps every order that is valid on its own; one
    bad row (or a repeated step) is left out instead of refusing the whole
    plan (owner 2026-12-09). Returns ``(accepted, dropped)`` where
    ``accepted`` holds the original dicts in order and ``dropped`` lists
    ``{'step', 'reason'}`` for each refused row.
    """
    castles = chart.castles(chapter) if type(chapter) is int else {}
    base_steps = ({o['step'] for o in chart.orders(chapter)}
                  if type(chapter) is int and chapter >= 1 else set())
    accepted, dropped, seen = [], [], set()
    for raw in raw_orders or ():
        step = raw.get('step') if isinstance(raw, dict) else None
        try:
            order = _order(raw, castles, base_steps)
        except ValueError as exc:
            dropped.append({'step': step, 'reason': str(exc)})
            continue
        if order['step'] in seen:
            dropped.append({'step': step, 'reason': 'duplicate step'})
            continue
        seen.add(order['step'])
        accepted.append(raw)
    return accepted, dropped


def validate(doc) -> dict:
    """Return the normalized adjusted chart or raise ``ValueError``."""
    if not isinstance(doc, dict) or doc.get('schema') != SCHEMA:
        raise ValueError('invalid schema')
    chapter = doc.get('chapter')
    if type(chapter) is not int or chapter < 1:
        raise ValueError('invalid chapter')
    castles = chart.castles(chapter)
    if not castles:
        # Without measured castle cells the map policy cannot navigate.
        raise ValueError('chapter has no measured castles')
    rid = doc.get('request_id')
    if not isinstance(rid, str) or len(rid) != 16 or any(c not in '0123456789abcdef' for c in rid):
        raise ValueError('invalid request_id')
    raw_orders = doc.get('orders')
    if not isinstance(raw_orders, list) or not 1 <= len(raw_orders) <= MAX_ORDERS:
        raise ValueError('invalid orders')
    base_steps = {o['step'] for o in chart.orders(chapter)}
    orders = tuple(_order(o, castles, base_steps) for o in raw_orders)
    if len({o['step'] for o in orders}) != len(orders):
        raise ValueError('duplicate step')
    digest = doc.get('request_digest')
    if digest is not None and (not isinstance(digest, str)
                               or not re.fullmatch(r'[0-9a-f]{64}', digest)):
        raise ValueError('invalid request_digest')
    from .hanjuku_roster import roles
    # The orders are the plan; the month's purchases are an optional side
    # part. A malformed purchase plan used to discard a whole otherwise-valid
    # answer (history: adjust_worker generate_failed invalid_output
    # 'invalid purchases' five times), costing another LLM cycle. Keep the
    # orders and drop only the purchases. Recruitment stays strict: its roles
    # drive who is hired, so a malformed spec is not silently ignored.
    dropped_parts = []
    recruitment = roles(doc['recruitment']) if doc.get('recruitment') is not None else None
    try:
        purchases = _purchases(doc.get('purchases'))
    except ValueError:
        purchases = None
        dropped_parts.append('purchases')
    return {'schema': SCHEMA, 'chapter': chapter, 'request_id': rid, 'orders': orders,
            'recruitment': recruitment,
            'request_digest': digest,
            'dropped_parts': dropped_parts,
            'purchases': purchases,
            'generated_at': (doc['generated_at'] if type(doc.get('generated_at')) in (int, float)
                             and math.isfinite(doc['generated_at']) else None),
            'source': _text(doc.get('source'), 'source', limit=40, required=False),
            'reason': _text(doc.get('reason'), 'reason', limit=200, required=False)}


def load(runtime_dir: Path):
    """Read the adjusted chart; a missing or invalid file is simply absent."""
    path = Path(runtime_dir) / ADJUSTED_FILE
    if path.is_symlink():
        return None
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        # An adopted plan written before the castle-label rename still names a
        # castle chapter 1 no longer has; migrate the castle fields (only) so
        # validate() keeps the plan instead of dropping it for a stale label.
        if isinstance(doc, dict):
            chart.migrate_legacy_orders(doc.get('orders'))
        return validate(doc)
    except (OSError, ValueError):
        return None


def save(runtime_dir: Path, doc, request=None) -> dict:
    """Validate, write atomically and append the history (worker side).

    With the ``request`` it answers, orders that cannot start there
    (``startable``) are dropped; a chart left with none is invalid.
    """
    from .game_switch import atomic_write_json
    from .hanjuku_run import append_log
    normalized = validate(doc)
    if normalized.get('dropped_parts'):
        append_log(Path(runtime_dir), HISTORY_LOG, {'event': 'adjusted_parts_dropped',
                                                    'request_id': normalized['request_id'],
                                                    'parts': list(normalized['dropped_parts'])})
    if isinstance(request, dict) and isinstance(request.get('request_digest'), str):
        # Bind the answer to the payload revision it answered; the policy
        # refuses an answer whose digest is not the current request's.
        normalized = {**normalized, 'request_digest': request['request_digest']}
    dropped = [{'step': o['step'], 'general': o['general'], 'source': o['source'], 'why': why}
               for o in normalized['orders'] for why in [startable(o, request)] if why]
    if dropped:
        kept = tuple(o for o in normalized['orders'] if not startable(o, request))
        append_log(Path(runtime_dir), HISTORY_LOG, {'event': 'adjusted_orders_dropped',
                                                    'request_id': normalized['request_id'],
                                                    'dropped': dropped})
        if not kept:
            raise ValueError('no startable order')
        normalized = {**normalized, 'orders': kept}
    runtime_dir = Path(runtime_dir)
    if (runtime_dir / ADJUSTED_FILE).is_symlink():
        raise ValueError('adjusted chart may not be a symlink')
    # Persist only the normalized fields: unknown keys in model output never
    # reach the runtime file or the history.
    stored = json.loads(json.dumps(normalized, ensure_ascii=False))
    atomic_write_json(runtime_dir / ADJUSTED_FILE, stored)
    append_log(runtime_dir, HISTORY_LOG, {'event': 'adjusted_chart_saved', **stored})
    return normalized


def write_request(runtime_dir: Path, record: dict, identity: dict):
    """Publish the latest off-chart request for the asynchronous worker."""
    from .game_switch import atomic_write_json
    from .hanjuku_run import append_log
    runtime_dir = Path(runtime_dir)
    if (runtime_dir / REQUEST_FILE).is_symlink():
        raise ValueError('adjust request may not be a symlink')
    payload = {'schema': SCHEMA, **identity,
               **{k: record.get(k) for k in REQUEST_FIELDS}}
    payload['request_digest'] = request_digest(payload)
    atomic_write_json(runtime_dir / REQUEST_FILE, payload)
    append_log(runtime_dir, HISTORY_LOG, {'event': 'adjust_requested', **payload})
    return payload
