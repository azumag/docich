"""Periodic Hanjuku progress commentary owned by the corner, not the bot.

The corner publishes a bounded situation snapshot roughly every fifteen
minutes and starts one short-lived worker.  The worker asks the existing Soren
radio dispatcher for several long, persona-driven narrative candidates, rejects
any line that uses a name or number not present in the snapshot or merely lists
facts, and speaks the candidate least similar to the recent delivered lines.
Only the existing fenced audio queue is used; this module never posts a chat
comment.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import tomllib
import unicodedata

from .game_switch import atomic_write_json
from . import hanjuku_finale, hanjuku_periodic_story as story_of
from .hanjuku_progress import checked_identity, policy_cleared
from .hanjuku_run import append_log
from .retroarch_boundary import read_record

VERSION = 'hanjuku-periodic-v1'
STATE = 'hanjuku_periodic.json'
REQUEST = 'hanjuku_periodic_request.json'
RESULT = 'hanjuku_periodic_result.json'
LOCK = 'hanjuku_periodic.lock'
ERR_FILE = 'hanjuku_periodic_worker.err'
LOG = 'hanjuku_periodic_commentary'

MAX_TEXT = 320
MIN_TEXT = 150
#: Recent lines stored by an older format may exceed MAX_TEXT.  Accept them
#: until they rotate out instead of discarding the whole scheduling state.
MAX_RECENT_TEXT = 500
MAX_CANDIDATES = 2
RECENT = 24
MAX_EVENTS = 6
REQUEST_TTL_S = 420
PENDING_TIMEOUT_S = 480
DEFER_MAX_S = 180
DEFER_STEP_S = 30
RETRY_LIMIT = 2
NO_MATERIAL_RETRY_S = 60
MIN_WINDOW_S = 600
REFLECTION_FRESH_S = 900
TRANSITION_SCAN_S = 30
DECISION_LOG_READ_LIMIT = 8 * 1024 * 1024

RETRY_STATUSES = frozenset({'duplicate', 'invalid_output', 'generation_failed',
                            'timeout', 'unavailable', 'worker_error',
                            'delivery_failed'})
QUIET_STATUSES = frozenset({'disabled', 'stale', 'fence_lost', 'run_ended'})

INTERESTING = frozenset({
    'battle_result', 'battle_start', 'castle_owned_observed',
    'castle_lost_observed', 'order_launched', 'order_start', 'month_plan',
    'buy', 'soldier_refill_receipt', 'chart_adjust_applied',
    'chart_adjust_request', 'poor_harvest', 'gift', 'battle_egg_dropped',
})
MONTH_RE = re.compile(r'([1-9][0-9]{0,2})-(1[0-2]|[1-9])')
NAME_RE = re.compile(r'[ぁ-ゖァ-ヺ一-龯々ー・]{1,24}')
# Only proper nouns need grounding.  General katakana vocabulary (ボス、ピンチ、
# ペース、ライン etc.) is ordinary Japanese and is allowed freely.  A katakana
# word used as a general or card name still has to come from the snapshot.
UNKNOWN_KATAKANA_NAME = re.compile(r'([ァ-ヺ][ァ-ヺー・]{1,})(?:将軍|札|カード)')

FOCUS_CATEGORIES = ('card', 'sortie', 'defense', 'economy', 'chart', 'battle')
MACRO_AXES = ('castles', 'stagnation', 'gold', 'generals', 'cards')
MACRO_HISTORY_LIMIT = 6
FOCUS_ROLES = {
    'egg_drop_candidate_not_a_kill': '卵を落とす候補として選んだ判断。撃破の実績ではない',
    'egg_capture_lethal': '敵の卵を拾うため一撃で倒せると見た判断。卵の獲得は未確認',
    'nonlethal_egg_risk': '削りで敵の卵発動に近づく危険を避けた判断',
    'single_card_lethal': '計算下限で将軍を倒せる条件と見た判断。使用成功ではない',
    'no_autonomous_egg_trigger': '敵が自発的に卵を使う条件に当たらないと見た判断',
    'inspect_live_inventory_before_selection': '使用前に実際の手持ち札を確認する判断',
}
DEFAULT_PERSONA = (
    'ソ連の放送局の現場解説員。通常の「です・ます」調で、'
    '軍隊・演説調の「〜であります」という言い回しは使わない。'
    '戦いの流れと山場を、初めて見る人にもわかるように語る。'
    '劣勢のときは劣勢だと正直に言い、将軍の奮闘には素直に感心する。'
    '将軍を「同志」、兵站を「五カ年計画」、城を「人民の拠点」と呼ぶ乾いた官僚ジョークは、'
    '戦況に自然にハマるときだけ、文末や合間に軽く1回添える。'
)

PERSONA_MARKERS = re.compile(
    r'同志|人民|ソビエト|ソ連|共産|赤旗|五カ年|計画経済|集団農場|配給|政治局|'
    r'最高会議|コルホーズ|ソフホーズ|ペレストロイカ|グラスノスチ|プロレタリア|'
    r'革命|党委員会|社会主義|スプートニク|バラライカ|冬将軍|クレムリン')

HISTORICAL_TERMS = re.compile(
    r'大粛清|粛清|処刑|飢餓|ホロドモール|虐殺|グラーグ|収容所|強制収容|'
    r'シベリア送り|チェルノブイリ|アフガニスタン|アフガン戦争|冬戦争|独ソ戦|冷戦|'
    r'スターリン|レーニン|フルシチョフ|ブレジネフ|ゴルバチョフ|ベルリンの壁|'
    r'命令227号|227号|退却禁止')

HISTORY_FRAME = re.compile(
    r'史実|歴史|当時|ソ連|ソビエト|20世紀|19[0-9]{2}|冷戦|社会主義|共産主義|'
    r'グラスノスチ|ペレストロイカ')

HISTORY_TABOO = re.compile(
    r'(?:大粛清|粛清|飢餓|ホロドモール|虐殺|収容所|グラーグ)'
    r'(?:は|が)?(?:なかった|捏造|嘘|誇張)|ざま|自業自得|当然の報い|笑え|嘲笑|'
    r'犠牲者を?笑')


PERSONA_HUMOR = {
    'card': '計画経済の配分',
    'sortie': '五カ年計画の輸送',
    'defense': '冬将軍と赤旗',
    'economy': '集団農場の配給',
    'chart': 'ペレストロイカ',
    'battle': '政治局の前線指揮',
}


class PeriodicError(RuntimeError):
    """A fixed, loggable reason.  Never carries prompt or provider text."""

    def __init__(self, reason):
        self.reason = reason if reason in RETRY_STATUSES | QUIET_STATUSES | {
            'enqueued', 'no_material', 'requested'} else 'worker_error'
        super().__init__(self.reason)


# ---------------------------------------------------------------- settings

def settings(raw, chain_doc=None):
    raw = raw if isinstance(raw, dict) else {}
    enabled = raw.get('enabled', False)
    if type(enabled) is not bool:
        raise ValueError('periodic_commentary.enabled must be boolean')
    result = {'enabled': enabled}
    for key, default, low, high in (
            ('interval_s', 1800, 300, 3600),
            ('retry_s', 300, 60, 1800),
            ('generation_timeout_s', 90, 5, 360),
            ('max_attempts', 2, 1, 3)):
        value = raw.get(key, default)
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f'periodic_commentary.{key} is out of range')
        if key == 'max_attempts' and type(value) is not int:
            raise ValueError('periodic_commentary.max_attempts must be an integer')
        result[key] = int(value) if key == 'max_attempts' else float(value)
    from .llm.toml_reference import resolve_chain_reference
    agents, broken_agents = resolve_chain_reference(chain_doc, raw.get('agents', ''))
    if not isinstance(agents, str) or (
            agents and not re.fullmatch(
                r'[A-Za-z0-9._:/-]{1,80}(?:,[A-Za-z0-9._:/-]{1,80}){0,7}', agents)):
        raise ValueError('periodic_commentary.agents is invalid')
    result['agents'] = agents
    if broken_agents:
        # An unresolved preset must not fall through to the legacy default chain.
        result['enabled'] = False
    persona = raw.get('persona', DEFAULT_PERSONA)
    if (not isinstance(persona, str) or len(persona) > 500
            or re.search(r'[\x00-\x1f<>]', persona)):
        raise ValueError('periodic_commentary.persona is invalid')
    result['persona'] = persona
    return result


def config(game, game_config_path=None, chain_config_path=None):
    """Read the per-game opt-in; a live file is preferred when available."""
    from .llm.toml_reference import load_chain_document
    chain_doc = load_chain_document(chain_config_path)
    if game_config_path is not None:
        try:
            with Path(game_config_path).open('rb') as stream:
                doc = tomllib.load(stream)
            raw = (doc.get('hanjuku') or {}).get('periodic_commentary')
            return settings(raw, chain_doc=chain_doc)
        except FileNotFoundError:
            pass
        except Exception:
            return settings({}, chain_doc=chain_doc)  # unreadable game config must not speak
    raw = game.raw.get('hanjuku') if isinstance(game.raw, dict) else {}
    raw = raw.get('periodic_commentary') if isinstance(raw, dict) else {}
    return settings(raw, chain_doc=chain_doc)


def _game_config_path(g):
    games_dir = getattr(g, 'games_dir', None)
    return Path(games_dir) / 'hanjuku-hero.toml' if games_dir is not None else None


# ---------------------------------------------------------------- durable I/O

def _read_json(path, limit=65536):
    try:
        return read_record(Path(path), limit=limit)
    except Exception:
        return {}


def _record(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _state(runtime_dir, identity):
    row = _read_json(Path(runtime_dir) / STATE)
    valid = (type(row.get('schema')) is int and row['schema'] == 1
             and all(row.get(key) == value for key, value in identity.items())
             and _record(row.get('next_at')) and type(row.get('seq')) is int
             and row['seq'] >= 0 and type(row.get('failures')) is int
             and row['failures'] >= 0
             and isinstance(row.get('recent_texts'), list)
             and all(isinstance(text, str) and len(text) <= MAX_RECENT_TEXT
                     for text in row['recent_texts']))
    if not valid:
        row = {}
    state = {'schema': 1, **identity}
    for key, default in (
            ('seq', 0), ('next_at', 0.0), ('last_attempt_at', None),
            ('last_delivered_at', None), ('pending_seq', None),
            ('last_result_seq', 0), ('failures', 0), ('recent_texts', []),
            ('defer_since', None), ('run_started_at', 0.0), ('focus_history', []),
            ('last_macro', {}), ('macro_history', []),
            ('last_chapter_reflection', 0), ('chapter_reflection_next_at', 0.0),
            ('chapter_reflection_target', None),
            ('chapter_transition_scan_at', 0.0),
            ('chapter_reflection_failures', 0),
            ('chapter_reflection_pending_seq', None)):
        value = row.get(key, default)
        state[key] = value
    if not _record(state['next_at']):
        state['next_at'] = 0.0
    if state['last_attempt_at'] is not None and not _record(state['last_attempt_at']):
        state['last_attempt_at'] = None
    if state['last_delivered_at'] is not None and not _record(state['last_delivered_at']):
        state['last_delivered_at'] = None
    if state['pending_seq'] is not None and (type(state['pending_seq']) is not int
                                             or state['pending_seq'] < 1):
        state['pending_seq'] = None
    if state['defer_since'] is not None and not _record(state['defer_since']):
        state['defer_since'] = None
    if not _record(state['run_started_at']):
        state['run_started_at'] = 0.0
    if (type(state['last_chapter_reflection']) is not int
            or not 0 <= state['last_chapter_reflection'] <= 12):
        state['last_chapter_reflection'] = 0
    if not _record(state['chapter_reflection_next_at']):
        state['chapter_reflection_next_at'] = 0.0
    if (state['chapter_reflection_target'] is not None
            and (type(state['chapter_reflection_target']) is not int
                 or not 1 <= state['chapter_reflection_target'] <= 12)):
        state['chapter_reflection_target'] = None
    if not _record(state['chapter_transition_scan_at']):
        state['chapter_transition_scan_at'] = 0.0
    if (type(state['chapter_reflection_failures']) is not int
            or not 0 <= state['chapter_reflection_failures'] <= 9):
        state['chapter_reflection_failures'] = 0
    if (state['chapter_reflection_pending_seq'] is not None
            and (type(state['chapter_reflection_pending_seq']) is not int
                 or state['chapter_reflection_pending_seq'] < 1)):
        state['chapter_reflection_pending_seq'] = None
    state['recent_texts'] = [text for text in state['recent_texts'][-RECENT:]]
    if not isinstance(state.get('focus_history'), list):
        state['focus_history'] = []
    state['focus_history'] = [item for item in state['focus_history'][-12:]
                              if item in FOCUS_CATEGORIES]
    if not isinstance(state.get('last_macro'), dict):
        state['last_macro'] = {}
    else:
        state['last_macro'] = {
            key: value for key, value in state['last_macro'].items()
            if key in {'owned_castles', 'total_castles', 'gold', 'generals',
                       'cards_total', 'cards_kinds'}
            and type(value) is int and value >= 0}
    history = state.get('macro_history')
    if not isinstance(history, list):
        history = []
    clean_history = []
    for item in history[-MACRO_HISTORY_LIMIT:]:
        if not isinstance(item, dict):
            continue
        angles = item.get('angles')
        if isinstance(angles, list):
            angles = [axis for axis in angles[:2] if axis in MACRO_AXES]
        else:
            angles = []
        at = item.get('at')
        if angles and type(at) in (int, float) and math.isfinite(at):
            clean_history.append({'at': at, 'angles': angles})
    state['macro_history'] = clean_history
    return state


def _save_state(runtime_dir, state):
    atomic_write_json(Path(runtime_dir) / STATE, state)


def _log(runtime_dir, payload):
    try:
        append_log(Path(runtime_dir), LOG, {'schema': 1, 'at': time.time(), **payload})
    except Exception:
        pass


# ---------------------------------------------------------------- situation

def _name(value):
    return value if isinstance(value, str) and NAME_RE.fullmatch(value) else None


def _number(value, high=99999):
    return value if type(value) is int and 0 <= value <= high else None


def _month(value):
    match = MONTH_RE.fullmatch(value) if isinstance(value, str) else None
    return (int(match.group(1)), int(match.group(2))) if match else (None, None)


def _clean_names(value, limit=6):
    if not isinstance(value, list):
        return []
    names = [name for item in value if (name := _name(item))]
    return names[:limit]


def _event_fact(record):
    kind = record.get('decision')
    if kind == 'battle_result':
        outcome = record.get('outcome')
        ally, enemy = _name(record.get('ally')), _name(record.get('enemy'))
        if outcome not in {'win', 'loss'} or not ally or not enemy:
            return None
        fact = {'kind': 'battle_result', 'outcome': outcome, 'ally': ally, 'enemy': enemy}
        if (castle := _name(record.get('castle'))):
            fact['castle'] = castle
        if record.get('side') in {'attack', 'defense'}:
            fact['side'] = record['side']
        metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
        for key in ('ally_hp', 'enemy_hp'):
            value = _number(record.get(key))
            if value is None:
                value = _number(metric.get(key))
            if value is not None:
                fact[key] = value
        return fact
    if kind == 'battle_start':
        ally, enemy = _name(record.get('ally')), _name(record.get('enemy'))
        if not ally or not enemy:
            return None
        fact = {'kind': 'battle_start', 'ally': ally, 'enemy': enemy}
        for key in ('ally_hp', 'enemy_hp'):
            if (value := _number(record.get(key))) is not None:
                fact[key] = value
        return fact
    if kind in {'castle_owned_observed', 'castle_lost_observed'}:
        castle = _name(record.get('castle'))
        return {'kind': kind, 'castle': castle} if castle else None
    if kind in {'order_launched', 'order_start'}:
        if kind == 'order_start' and record.get('roster_probe') is True:
            return None  # a list check is not a sortie plan
        general, target = _name(record.get('general')), _name(record.get('target'))
        if not general or not target:
            return None
        fact = {'kind': kind, 'general': general, 'target': target}
        source = _name(record.get('source'))
        if source:
            fact['source'] = source
        cards = _clean_names(record.get('cards'), 4)
        if cards:
            fact['cards'] = cards
        fact['plain'] = f'{general}を{source + "から" if source else ""}{target}へ送る'
        fact['choice'] = '送る'
        fact['why'] = '行き先と持ち札を先に決めてから動かす'
        fact['not_result'] = kind == 'order_start'
        return fact
    if kind == 'month_plan':
        plan = record.get('plan') if isinstance(record.get('plan'), dict) else {}
        year, month = _month(record.get('month'))
        if year is None:
            return None
        fact = {'kind': 'month_plan', 'year': year, 'month': month}
        for key in ('gold', 'soldiers'):
            if (value := _number(record.get(key))) is not None:
                fact[key] = value
        cards = []
        for item in plan.get('cards') or []:
            if isinstance(item, str):
                value = _name(item)
            elif isinstance(item, (list, tuple)) and item:
                value = _name(item[0])
            else:
                value = None
            if value:
                cards.append(value)
        if cards:
            fact['cards'] = cards[:4]
        return fact
    if kind == 'buy':
        card = _name(record.get('card'))
        qty, price = _number(record.get('qty')), _number(record.get('price'))
        if not card or qty is None or qty < 1:
            return None
        fact = {'kind': 'buy', 'card': card, 'qty': qty}
        if price is not None:
            fact['price'] = price
        return fact
    if kind == 'soldier_refill_receipt':
        metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
        qty, after = _number(metric.get('qty')), _number(metric.get('soldiers_after'))
        if record.get('resulting_event') != 'paid' or qty is None or qty < 1 or after is None:
            return None
        return {'kind': 'soldier_refill_receipt', 'qty': qty, 'soldiers_after': after}
    if kind == 'chart_adjust_applied':
        orders = []
        digest = record.get('order_digest')
        if isinstance(digest, list):
            for order in digest:
                if not isinstance(order, dict) or order.get('roster_probe') is True:
                    continue
                general, target = _name(order.get('general')), _name(order.get('target'))
                if general and target:
                    orders.append([general, target])
                if len(orders) == 3:
                    break
        if not orders:
            steps = record.get('steps')
            if isinstance(steps, list) and steps:
                return {'kind': 'chart_adjust_applied', 'steps': len(steps)}
        return {'kind': 'chart_adjust_applied', 'orders': orders} if orders else None
    if kind == 'chart_adjust_request':
        reason = record.get('off_chart_reason')
        reason = reason if reason in {'orders_locked', 'orders_exhausted',
                                      'chart_unavailable'} else None
        return {'kind': 'chart_adjust_request', **({'reason': reason} if reason else {})}
    if kind == 'poor_harvest':
        return {'kind': 'poor_harvest'}
    if kind == 'gift':
        item, price = _name(record.get('item')), _number(record.get('price'))
        if not item:
            return None
        return {'kind': 'gift', 'item': item, **({'price': price} if price is not None else {})}
    if kind == 'battle_egg_dropped':
        enemy, card = _name(record.get('enemy')), _name(record.get('card'))
        return {'kind': 'battle_egg_dropped', 'enemy': enemy, 'card': card} if enemy and card else None
    return None


def _decision_rows(runtime_dir, limit=None):
    """This run's decision records across the existing one-generation rotation.

    The whole (4 MiB, rotated) file is read by default.  A 1 MiB tail held only
    16 minutes of the half-hour recap window (g1754 2026-12-22: 6 of 13 battles
    counted), so ``limit`` is only for callers that need the newest rows.
    """
    for name in ('hanjuku_decisions.previous.jsonl', 'hanjuku_decisions.jsonl'):
        path = Path(runtime_dir) / name
        if not path.exists() or path.is_symlink():
            continue
        try:
            with path.open('rb') as stream:
                size = path.stat().st_size
                stream.seek(max(0, size - (limit or DECISION_LOG_READ_LIMIT)))
                # Most rows are action plans; skip them before parsing.
                lines = [line.decode('utf-8', 'ignore') for line in stream
                         if b'"decision"' in line]
        except OSError:
            continue
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get('event') == 'decision':
                yield item


def _recent_events(runtime_dir, start, end, chapter=None):
    records = []
    for record in _decision_rows(runtime_dir):
        at = record.get('at')
        if (type(at) not in (int, float) or not math.isfinite(at)
                or not start <= at <= end or record.get('decision') not in INTERESTING
                or (chapter is not None and record.get('chapter') != chapter)):
            continue
        fact = _event_fact(record)
        if fact:
            records.append((at, record.get('step') if type(record.get('step')) is int else 0, fact))
    records.sort(key=lambda item: (item[0], item[1]))
    # A battle start already followed by its result is history the result
    # describes; keeping both invites a stale "opening HP" sentence.
    results = {(fact.get('ally'), fact.get('enemy'))
               for _at, _step, fact in records if fact['kind'] == 'battle_result'}
    def priority(fact):
        kind = fact['kind']
        if kind in {'castle_owned_observed', 'castle_lost_observed'}:
            return 0
        if kind == 'battle_result' and (fact.get('side') == 'defense'
                                        or fact.get('outcome') == 'loss'):
            return 1
        if kind == 'month_plan':
            return 2
        if kind == 'battle_result':
            return 3
        if kind in {'buy', 'soldier_refill_receipt'}:
            return 4
        return 5

    kept = []
    counts = {}
    def purchase_cost(fact):
        if fact['kind'] != 'buy':
            return 0
        qty, price = fact.get('qty'), fact.get('price')
        return qty * price if type(qty) is int and type(price) is int else 0

    ranked = sorted(records, key=lambda item: (
        priority(item[2]), -purchase_cost(item[2]), -item[0], -item[1]))
    for at, _step, fact in ranked:
        kind = fact['kind']
        if kind == 'battle_start' and (fact.get('ally'), fact.get('enemy')) in results:
            continue
        cap = {'battle_result': 4, 'battle_start': 1,
               'castle_owned_observed': 2, 'castle_lost_observed': 2,
               'order_launched': 2, 'order_start': 1, 'month_plan': 1,
               'buy': 2, 'soldier_refill_receipt': 1,
               'chart_adjust_applied': 1, 'chart_adjust_request': 1}.get(kind, 1)
        if counts.get(kind, 0) >= cap:
            continue
        counts[kind] = counts.get(kind, 0) + 1
        kept.append((at, fact))
        if len(kept) >= MAX_EVENTS:
            break
    kept.sort(key=lambda item: item[0])
    return [fact for _at, fact in kept]


def _focus_fact(record):
    """One whitelisted strategic decision for the recap's centrepiece."""
    kind = record.get('decision')
    if kind in {'battle_card', 'battle_card_selected'}:
        card = _name(record.get('card'))
        if not card:
            return None
        metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
        gate = metric.get('card_damage_gate') if isinstance(metric.get('card_damage_gate'), dict) else {}
        fact = {'category': 'card', 'feature': '切り札の使用判断', 'card': card,
                'meaning': '戦況を見て、いま切り札を使うか温存するかを決めた判断'}
        for key in ('enemy', 'ally'):
            if (value := _name(record.get(key))):
                fact[key] = value
        if type(gate.get('allowed')) is bool:
            fact['allowed'] = gate['allowed']
        if gate.get('role') in FOCUS_ROLES:
            fact['role'] = gate['role']
            fact['meaning'] = FOCUS_ROLES[gate['role']]
        if gate.get('target_kind') in {'general', 'boss_general', 'egg_monster',
                                        'boss_monster', 'unknown'}:
            fact['target_kind'] = gate['target_kind']
        if type(gate.get('lethal')) is bool:
            fact['lethal'] = gate['lethal']
        fact['plain'] = f'{card}を{fact.get("enemy", "相手")}に使うかどうか'
        if type(gate.get('allowed')) is bool:
            fact['choice'] = '使う候補として選ぶ' if gate['allowed'] else '使用を見送る'
        else:
            fact['choice'] = '使うか見送るか'
        fact['not_result'] = True
        return fact
    if kind in {'order_start', 'order_launched', 'order_retry', 'order_substitute'}:
        if kind == 'order_start' and record.get('roster_probe') is True:
            return None
        general, target = _name(record.get('general')), _name(record.get('target'))
        if not general or not target:
            return None
        feature = {'order_start': '出撃計画', 'order_launched': '出撃',
                   'order_retry': '再攻撃の準備', 'order_substitute': '代役の選定'}[kind]
        fact = {'category': 'sortie', 'feature': feature, 'general': general,
                'target': target,
                'meaning': '誰をどの城へ送り、どの札を持たせるかを決めた判断'}
        source = _name(record.get('source'))
        if source:
            fact['source'] = source
        cards = _clean_names(record.get('cards'), 4)
        if cards:
            fact['cards'] = cards
        fact['plain'] = f'{general}を{source + "から" if source else ""}{target}へ送る'
        fact['choice'] = '送る'
        fact['why'] = '行き先と持ち札を先に決めてから動かす'
        fact['not_result'] = kind == 'order_start'
        return fact
    if kind in {'battle_survival', 'battle_egg_dropped', 'battle_retreat_banned'}:
        feature = {'battle_survival': '戦闘中の立て直し',
                   'battle_egg_dropped': '敵の卵落とし',
                   'battle_retreat_banned': '撤退禁止の判断'}[kind]
        fact = {'category': 'battle', 'feature': feature,
                'meaning': '戦闘中に、攻めるか耐えるか、卵や札をどう使うかを決めた判断'}
        for key in ('ally', 'enemy', 'card'):
            if (value := _name(record.get(key))):
                fact[key] = value
        hp = _number((record.get('observed_metric') or {}).get('ally_hp')
                     if isinstance(record.get('observed_metric'), dict) else None)
        if hp is not None:
            fact['ally_hp'] = hp
        fact['plain'] = f'{fact.get("ally", "こちら")}が{fact.get("enemy", "相手")}と戦う'
        fact['choice'] = {'battle_survival': '立て直す',
                          'battle_egg_dropped': '卵を落とす',
                          'battle_retreat_banned': '退かずに戦う'}[kind]
        fact['why'] = '攻めるか耐えるか、卵や札をどう使うかを決める'
        fact['not_result'] = False
        return fact
    if kind == 'castle_owned_observed':
        castle = _name(record.get('castle'))
        if not castle:
            return None
        return {'category': 'sortie', 'feature': '城の占領', 'castle': castle,
                'meaning': '前線の城を確保し、次の拠点へ戦局を進めた転換点',
                'plain': f'{castle}を確保する',
                'choice': '人民の拠点を増やす',
                'why': '前線を進め、次の出撃拠点を作る',
                'not_result': False}
    if kind == 'battle_result':
        from . import hanjuku_chart as chart, hanjuku_reference as reference

        outcome = record.get('outcome')
        ally, enemy = _name(record.get('ally')), _name(record.get('enemy'))
        castle = _name(record.get('castle'))
        side = record.get('side')
        boss = (enemy in chart.BOSSES.values() or reference.is_boss_target(enemy)
                or castle == 'ボス')
        defense = side == 'defense'
        if outcome not in {'win', 'loss'} or not ally or not enemy or not (boss or defense):
            return None
        fact = {'category': 'defense' if defense else 'battle',
                'feature': '城の防衛' if defense else 'ボス戦',
                'ally': ally, 'enemy': enemy,
                'meaning': '拠点防衛やボス戦で、戦局が動いた転換点',
                'plain': f'{ally}が{enemy}と戦う',
                'choice': '拠点と戦線を守り抜く' if defense else 'ボス戦を切り抜ける',
                'why': '大きな戦闘の結果が次の攻勢と防衛を決める',
                'not_result': True}
        if castle:
            fact['castle'] = castle
        metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
        for key in ('ally_hp', 'enemy_hp'):
            value = _number(record.get(key))
            if value is None:
                value = _number(metric.get(key))
            if value is not None:
                fact[key] = value
        return fact
    if kind in {'defense_observed', 'castle_lost_observed'}:
        castle = _name(record.get('castle'))
        if not castle:
            return None
        metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
        fact = {'category': 'defense', 'feature': '城の防衛', 'castle': castle,
                'meaning': '守備戦で城を維持できるか、失った後にどう立て直すかを見た判断'}
        enemy = _name(metric.get('enemy'))
        if enemy:
            fact['enemy'] = enemy
        if metric.get('cause') in {'defense_loss', 'sortie_loss'}:
            fact['cause'] = metric['cause']
        garrison = _clean_names(metric.get('garrison'), 6)
        if garrison:
            fact['garrison'] = len(garrison)
        fact['plain'] = f'{castle}を{fact.get("enemy", "敵")}から守る'
        fact['choice'] = '守る'
        fact['why'] = '城を空にせず、失っても次の立て直しを考える'
        fact['not_result'] = kind == 'defense_observed'
        return fact
    if kind in {'month_plan', 'buy', 'soldier_refill_receipt', 'soldier_refill_outcome',
                'poor_harvest', 'gift'}:
        feature = {'month_plan': '月次の購入・補充', 'buy': '切り札の購入',
                   'soldier_refill_receipt': '兵士補充', 'soldier_refill_outcome': '補充の結果',
                   'poor_harvest': '凶作への対応', 'gift': 'おねだりへの対応'}[kind]
        fact = {'category': 'economy', 'feature': feature,
                'meaning': '限られた資金・兵士・札を、何に優先して使うかを決めた判断'}
        if kind == 'month_plan':
            year, month = _month(record.get('month'))
            if year is not None:
                fact.update(year=year, month=month)
            for key in ('gold', 'soldiers'):
                if (value := _number(record.get(key))) is not None:
                    fact[key] = value
            plan = record.get('plan') if isinstance(record.get('plan'), dict) else {}
            cards = []
            for item in plan.get('cards') or []:
                value = _name(item[0]) if isinstance(item, (list, tuple)) and item else (
                    _name(item) if isinstance(item, str) else None)
                if value:
                    cards.append(value)
            if cards:
                fact['cards'] = cards[:4]
        elif kind == 'buy':
            card = _name(record.get('card'))
            if not card:
                return None
            fact['card'] = card
            for key in ('qty', 'price'):
                if (value := _number(record.get(key))) is not None:
                    fact[key] = value
        elif kind == 'soldier_refill_receipt':
            metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
            for key in ('qty', 'soldiers_after'):
                if (value := _number(metric.get(key))) is not None:
                    fact[key] = value
        elif kind == 'gift':
            if (item := _name(record.get('item'))):
                fact['item'] = item
            if (price := _number(record.get('price'))) is not None:
                fact['price'] = price
        fact['plain'] = feature
        fact['choice'] = {'month_plan': '資金と兵の配分を決める',
                          'buy': '切り札を買う',
                          'soldier_refill_receipt': '兵士を補充する',
                          'soldier_refill_outcome': '補充の結果を確認する',
                          'poor_harvest': '凶作に合わせて予定を変える',
                          'gift': 'おねだりに対応する'}[kind]
        fact['why'] = '限られた資金・兵士・札を何に優先するか'
        fact['not_result'] = kind in {'month_plan', 'buy', 'soldier_refill_receipt'}
        return fact
    if kind in {'chart_adjust_applied', 'chart_adjust_request', 'chart_interim_order'}:
        feature = {'chart_adjust_applied': 'チャート調整',
                   'chart_adjust_request': 'チャート調整の依頼',
                   'chart_interim_order': 'JEVの暫定判断'}[kind]
        fact = {'category': 'chart', 'feature': feature,
                'meaning': '固定チャートが使えない時に、次の一手をどう組み直すかを決めた判断'}
        if kind == 'chart_adjust_applied':
            digest = record.get('order_digest')
            orders = []
            if isinstance(digest, list):
                for order in digest:
                    if isinstance(order, dict) and order.get('roster_probe') is not True:
                        general, target = _name(order.get('general')), _name(order.get('target'))
                        if general and target:
                            orders.append([general, target])
            if orders:
                fact['orders'] = orders[:3]
        elif kind == 'chart_adjust_request':
            reason = record.get('off_chart_reason')
            if reason in {'orders_locked', 'orders_exhausted', 'chart_unavailable'}:
                fact['reason'] = reason
        else:
            for key in ('general', 'target'):
                if (value := _name(record.get(key))):
                    fact[key] = value
            if record.get('purpose') in {'retake', 'move', 'attack'}:
                fact['purpose'] = record['purpose']
        fact['plain'] = 'チャートを組み直す'
        fact['choice'] = '次の一手を組み直す'
        fact['why'] = '固定チャートが使えない時に、止まらず次の手を描く'
        fact['not_result'] = True
        return fact
    if kind == 'hero_priority_selected':
        general = _name(record.get('general'))
        if not general:
            return None
        return {'category': 'sortie', 'feature': '主人公の安全優先',
                'general': general,
                'meaning': '主人公を危険に晒さず、代わりの将軍を先発させる判断',
                'plain': f'主人公の代わりに{general}を先発させる',
                'choice': '代わりの将軍を先発させる',
                'why': '主人公の危険を避ける',
                'not_result': True}
    return None


def _focus_outcome(fact, at, records):
    """Attach a later receipt/result so the recap has a landing point."""
    category = fact.get('category')
    if category == 'sortie' and not (
            fact.get('general') or fact.get('target') or fact.get('orders')):
        return None  # a completed castle capture is not evidence for a later unrelated battle
    launched = None
    for other_at, record in records:
        if other_at < at:
            continue
        kind = record.get('decision')
        if category in {'sortie', 'chart'} and kind == 'order_launched':
            general, target = _name(record.get('general')), _name(record.get('target'))
            wanted = fact.get('general') or (fact.get('orders') or [[None, None]])[0][0]
            if general and target and (not wanted or general == wanted or target == fact.get('target')):
                launched = {'kind': 'order_launched', 'general': general, 'target': target}
        if category in {'sortie', 'card', 'battle', 'defense'} and kind == 'battle_result':
            ally, enemy = _name(record.get('ally')), _name(record.get('enemy'))
            outcome = record.get('outcome')
            if outcome not in {'win', 'loss'} or not ally or not enemy:
                continue
            wanted_ally, wanted_enemy = fact.get('ally'), fact.get('enemy')
            if category == 'sortie':
                wanted_ally = fact.get('general')
            if category == 'card' and not wanted_ally:
                continue  # an unattributed card is not evidence for this result
            if category == 'defense':
                castle = _name(record.get('castle'))
                if fact.get('castle') and castle != fact.get('castle'):
                    continue
                if record.get('side') != 'defense':
                    continue
            if wanted_ally and ally != wanted_ally:
                continue
            if wanted_enemy and enemy != wanted_enemy:
                continue
            result = {'kind': 'battle_result', 'outcome': outcome,
                      'ally': ally, 'enemy': enemy}
            if (castle := _name(record.get('castle'))):
                result['castle'] = castle
            if record.get('side') in {'attack', 'defense'}:
                result['side'] = record['side']
            for key in ('ally_hp', 'enemy_hp'):
                if (value := _number(record.get(key))) is not None:
                    result[key] = value
                elif (value := _number((record.get('observed_metric') or {}).get(key)
                                       if isinstance(record.get('observed_metric'), dict) else None)) is not None:
                    result[key] = value
            return result
    return launched


def _focus_candidates(runtime_dir, start, end, chapter=None):
    found = []
    records = []
    for record in _decision_rows(runtime_dir):
        at = record.get('at')
        if (type(at) not in (int, float) or not math.isfinite(at)
                or not start <= at <= end
                or (chapter is not None and record.get('chapter') != chapter)):
            continue
        records.append((at, record))
        fact = _focus_fact(record)
        if fact:
            found.append((at, fact))
    found.sort(key=lambda item: item[0])
    for at, fact in found:
        outcome = _focus_outcome(fact, at, records)
        if outcome:
            fact['outcome'] = outcome
            fact['not_result'] = False
    return found


def _choose_focus(found, history):
    if not found:
        return None
    last = {category: -1 for category in FOCUS_CATEGORIES}
    for index, category in enumerate(history[-12:]):
        if category in last:
            last[category] = index
    def turning_point(fact):
        return (fact.get('feature') in {'城の占領', '城の防衛'}
                and fact.get('not_result') is False) or (
                fact.get('category') in {'battle', 'defense'}
                and fact.get('outcome') and fact.get('not_result') is False)

    _at, fact = min(found, key=lambda item: (
        0 if turning_point(item[1]) else 1,
        0 if item[1].get('outcome') and not item[1].get('not_result') else 1,
        last.get(item[1]['category'], -1),
        -item[0]))
    return fact


def _policy_and_progress(runtime_dir, run):
    """Read the bounded policy/progress evidence for this exact run."""
    try:
        bot = read_record(Path(runtime_dir) / 'hanjuku_bot.json', limit=256 * 1024)
        if any(bot.get(key) is not None and bot.get(key) != value
               for key, value in checked_identity(run).items()):
            bot = {}
    except Exception:
        bot = {}
    policy = bot.get('policy') if isinstance(bot.get('policy'), dict) else {}
    try:
        progress = read_record(Path(runtime_dir) / 'hanjuku_progress.json', limit=8192)
        if any(progress.get(key) not in (None, value) for key, value in checked_identity(run).items()):
            progress = {}
    except Exception:
        progress = {}
    return policy, progress


def _chapter_transition(runtime_dir, run):
    """Latest measured chapter transition in this run, as a cleared count."""
    identity = checked_identity(run)
    latest = None
    for record in _decision_rows(runtime_dir, limit=1024 * 1024):
        if record.get('decision') != 'chapter_seen':
            continue
        if any(key in record and record.get(key) != value
               for key, value in identity.items()):
            continue
        metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
        chapter = metric.get('chapter') if type(metric.get('chapter')) is int else record.get('chapter')
        at = record.get('at')
        if (type(chapter) is not int or not 2 <= chapter <= 12
                or record.get('previous_stage') != chapter - 1
                or type(at) not in (int, float) or not math.isfinite(at)):
            continue
        if latest is None or at > latest['at']:
            latest = {'cleared': chapter - 1, 'at': at}
    return latest


def _progress(policy, progress):
    chapter = policy.get('chapter')
    chapter = chapter if type(chapter) is int and 1 <= chapter <= 12 else None
    year, month = _month(policy.get('month'))
    cleared = progress.get('cleared') if type(progress.get('cleared')) is int else policy_cleared(policy)
    value = {key: item for key, item in (
        ('cleared', cleared), ('chapter', chapter), ('year', year),
        ('month', month), ('edition', policy.get('chart_edition')
                           if policy.get('chart_edition') in {'speedrun', 'steady', 'ab'} else None))
        if item is not None}
    return value or None


def _current(policy):
    chapter = policy.get('chapter')
    chapter = chapter if type(chapter) is int and 1 <= chapter <= 12 else None
    month_key = policy.get('month')
    current = {}
    battle = policy.get('battle')
    if isinstance(battle, dict):
        ally, enemy = _name(battle.get('ally')), _name(battle.get('enemy'))
        if ally and enemy:
            value = {'ally': ally, 'enemy': enemy,
                     **{key: battle[key] for key in ('ally_hp', 'enemy_hp')
                        if _number(battle.get(key)) is not None}}
            castle = _name(battle.get('castle'))
            if castle:
                value['castle'] = castle
            current['battle'] = value
    order = None
    flow = policy.get('flow') if isinstance(policy.get('flow'), dict) else {}
    attempt = flow.get('sortie_attempt')
    if isinstance(attempt, dict) and not attempt.get('interrupted'):
        step = attempt.get('step')
        probes = flow.get('launch_probe') if isinstance(flow.get('launch_probe'), dict) else {}
        probe = probes.get(step) if isinstance(step, str) else None
        if isinstance(probe, dict):
            general, target = _name(probe.get('general')), _name(probe.get('target'))
            if general and target:
                order = {'general': general, 'target': target}
                source = _name(probe.get('source'))
                if source:
                    order['source'] = source
    if order is None:
        goals = policy.get('goals') if isinstance(policy.get('goals'), list) else []
        for goal in goals:
            if not isinstance(goal, dict):
                continue
            target = _name(goal.get('target'))
            kind = goal.get('kind')
            if target and kind in {'retake', 'attack', 'move'}:
                order = {'goal': kind, 'target': target}
                break
    if order is not None:
        current['order'] = order
    economy = {}
    gold = policy.get('gold')
    if _number(gold) is not None:
        economy['gold'] = gold
    shop = policy.get('shop') if isinstance(policy.get('shop'), dict) else {}
    soldiers = shop.get('soldiers')
    if _number(soldiers) is not None:
        economy['soldiers'] = soldiers
    else:
        observed = policy.get('country_soldier_count')
        if (isinstance(observed, dict) and _number(observed.get('count')) is not None
                and observed.get('scope') == [chapter, month_key]):
            economy['soldiers'] = observed['count']
    generals = policy.get('country_general_count')
    if (isinstance(generals, dict) and _number(generals.get('count')) is not None
            and generals.get('scope') == [chapter, month_key]):
        economy['generals'] = generals['count']
    ownership = policy.get('castle_ownership')
    held = [castle for castle, row in ownership.items()
            if isinstance(castle, str) and _name(castle)
            and isinstance(row, dict) and row.get('owner') == 'own'] if isinstance(
                ownership, dict) else []
    captured = held[:6] if held else _clean_names(policy.get('captured'))
    if captured:
        economy['captured'] = captured
    if economy:
        current['economy'] = economy
    stats = policy.get('stats') if isinstance(policy.get('stats'), dict) else {}
    tally = policy.get('tally') if isinstance(policy.get('tally'), dict) else {}
    totals = {}
    for key in ('wins', 'losses'):
        if _number(stats.get(key)) is not None:
            totals[key] = stats[key]
    if _number(tally.get('battles_started')) is not None:
        totals['battles'] = tally['battles_started']
    if totals:
        current['totals'] = totals
    return current


def _macro_trend(delta):
    if type(delta) is not int or delta == 0:
        return 'flat'
    return 'up' if delta > 0 else 'down'


def _macro_castle_trend(captures, losses, window):
    if captures > losses:
        return 'gained'
    if losses > captures:
        return 'lost'
    if captures and losses:
        return 'traded'
    active = (window.get('battles') or 0) + (window.get('orders') or 0)
    if captures == losses == 0 and (active > 0 or (window.get('minutes') or 0) >= 10):
        return 'stalled'
    return 'flat'


def _hero_castle_observed(policy, cells, owned):
    """The hero's evidenced castle, never a guessed fallback."""
    from .hanjuku.os_layer.world import NAME
    from .hanjuku.strategy.corridor import HERO_POST_TTL

    world = policy.get('world') if isinstance(policy.get('world'), dict) else {}
    garrison = world.get('garrison') if isinstance(world.get('garrison'), dict) else {}
    if not garrison and isinstance(policy.get('garrison'), dict):
        garrison = policy['garrison']
    ticks = world.get('garrison_tick') if isinstance(world.get('garrison_tick'), dict) else {}
    if not ticks and isinstance(policy.get('garrison_tick'), dict):
        ticks = policy['garrison_tick']  # garrison_tick is a declared legacy flat key
    unknown = set(world.get('general_location_unknown') or ())
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    now = policy.get('tick') if type(policy.get('tick')) is int else 0
    evidence = []
    for castle, names in garrison.items():
        if (isinstance(castle, str) and castle in cells and isinstance(names, list)
                and castle in owned and NAME in names):
            tick = ticks[castle] if type(ticks.get(castle)) is int else now
            evidence.append((tick, 1, castle))

    hero_sorties = [sortie for sortie in sorties.values()
                    if isinstance(sortie, dict) and sortie.get('general') == NAME
                    and type(sortie.get('tick')) is int]
    hero_en_route = any(sortie.get('status') in {'en_route', 'launched_unconfirmed'}
                        for sortie in hero_sorties)
    post = policy.get('hero_post')
    if (not hero_en_route and NAME not in unknown and isinstance(post, dict)
            and _name(post.get('castle')) and post['castle'] in owned
            and type(post.get('tick')) is int
            and 0 <= now - post['tick'] <= HERO_POST_TTL):
        castle = post['castle']
        names = garrison.get(castle)
        superseded_by_list = (isinstance(names, list) and NAME not in names
                              and type(ticks.get(castle)) is int
                              and ticks[castle] >= post['tick'])
        superseded_by_departure = any(sortie['tick'] > post['tick'] for sortie in hero_sorties)
        if not superseded_by_list and not superseded_by_departure:
            evidence.append((post['tick'], 0, castle))
    return max(evidence)[2] if evidence else None


def _macro(policy, window, state):
    """Observed macro-strategic facts and their deltas from the last delivery.

    Unknown or partial ledgers stay absent.  In particular ``card_stock`` is a
    field-inventory ledger whose missing kinds are unknown, so a total is
    exposed only after a complete census has written every catalogue kind.
    """
    from . import hanjuku_chart as chart, hanjuku_reference as reference
    from .hanjuku.strategy.bargains import CARD_PURCHASE_PRIORITY

    macro = {}
    chapter = policy.get('chapter')
    chapter = chapter if type(chapter) is int and 1 <= chapter <= 12 else None
    month_key = policy.get('month')
    if chapter is not None:
        macro['chapter'] = chapter
    if isinstance(month_key, str) and MONTH_RE.fullmatch(month_key):
        macro['month'] = month_key
    cells = chart.castles(chapter) if chapter is not None else []
    if chapter is not None:
        if cells:
            macro['total_castles'] = len(cells)
        owned = set(_clean_names(policy.get('captured'), 64))
        ownership = policy.get('castle_ownership')
        if isinstance(ownership, dict):
            owned.update(castle for castle, row in ownership.items()
                         if isinstance(castle, str) and isinstance(row, dict)
                         and row.get('owner') == 'own')
        home = chart.home_castle(chapter)
        if isinstance(home, str) and home and not policy.get('home_lost'):
            owned.add(home)
        if isinstance(ownership, dict):
            # ``captured`` can lag behind an observed flip to the enemy.
            owned -= {castle for castle, row in ownership.items()
                      if isinstance(row, dict) and row.get('owner') == 'enemy'}
        owned = {castle for castle in owned if not cells or castle in cells}
        if owned or policy.get('home_lost') or isinstance(policy.get('captured'), list) or ownership:
            macro['owned_castles'] = len(owned)
        if (type(macro.get('total_castles')) is int
                and type(macro.get('owned_castles')) is int
                and macro['total_castles'] >= macro['owned_castles']):
            macro['remaining_enemy_castles'] = macro['total_castles'] - macro['owned_castles']
        hero_castle = _hero_castle_observed(policy, cells, owned)
        if hero_castle:
            macro['hero_castle'] = hero_castle
        spec = chart.boss_staging(chapter)
        book = policy.get('boss_staging')
        if not isinstance(book, dict) and isinstance(policy.get('plan'), dict):
            book = policy['plan'].get('boss_staging')
        if (spec is not None and isinstance(book, dict)
                and book.get('chapter') == chapter
                and book.get('phase') in {'gathering', 'ready'}):
            macro['boss_staging'] = book['phase']
            if _name(spec.get('castle')):
                macro['boss_staging_castle'] = spec['castle']
    captures = window.get('captures') if type(window.get('captures')) is int else 0
    losses = window.get('castle_losses') if type(window.get('castle_losses')) is int else 0
    macro.update(captures=captures, castle_losses=losses,
                 castle_window_delta=captures - losses,
                 castle_trend=_macro_castle_trend(captures, losses, window))
    for key in ('captured_castles', 'lost_castles'):
        names = _clean_names(window.get(key), 4)
        if names:
            macro[key] = names
    if _name(window.get('hotspot_castle')) and type(window.get('hotspot_battles')) is int:
        macro['hotspot_castle'] = window['hotspot_castle']
        macro['hotspot_battles'] = window['hotspot_battles']
    if _name(window.get('top_general')) and type(window.get('top_general_wins')) is int:
        macro['top_general'] = window['top_general']
        macro['top_general_wins'] = window['top_general_wins']

    gold = policy.get('gold')
    if type(gold) is int and gold >= 0:
        macro['gold'] = gold
    generals = policy.get('country_general_count')
    if (isinstance(generals, dict) and type(generals.get('count')) is int
            and generals['count'] >= 0 and generals.get('scope') == [chapter, month_key]):
        macro['generals'] = generals['count']

    stock = policy.get('card_stock')
    if isinstance(stock, dict):
        measured = {name: count for name, count in stock.items()
                    if name in reference.ALL_CARD_IDS
                    and type(count) is int and 0 <= count <= 99}
        if measured:
            major = [name for name in CARD_PURCHASE_PRIORITY if measured.get(name, 0) > 0][:4]
            if major:
                macro['major_cards'] = major
                macro['major_card_counts'] = {name: measured[name] for name in major}
            if all(name in measured for name in reference.ALL_CARD_IDS):
                macro['cards_total'] = sum(measured.values())
                macro['cards_kinds'] = sum(1 for count in measured.values() if count > 0)

    last = state.get('last_macro') if isinstance(state.get('last_macro'), dict) else {}
    for key, delta_key, trend_key in (
            ('owned_castles', 'owned_castles_delta', 'owned_castles_trend'),
            ('gold', 'gold_delta', 'gold_trend'),
            ('generals', 'generals_delta', 'generals_trend'),
            ('cards_total', 'cards_delta', 'cards_trend')):
        if type(macro.get(key)) is int and type(last.get(key)) is int:
            delta = macro[key] - last[key]
            macro[delta_key] = delta
            macro[trend_key] = _macro_trend(delta)
    return macro


def _macro_snapshot(macro):
    return {key: macro[key] for key in
            ('owned_castles', 'total_castles', 'gold', 'generals', 'cards_total', 'cards_kinds')
            if type(macro.get(key)) is int and macro[key] >= 0}


def _macro_angle_scores(macro):
    scores = []
    trend = macro.get('castle_trend')
    if trend == 'gained':
        scores.append((95 + min(10, abs(macro.get('castle_window_delta') or 0)), 'castles'))
    elif trend == 'lost':
        scores.append((100 + min(10, abs(macro.get('castle_window_delta') or 0)), 'castles'))
    elif trend == 'traded':
        scores.append((78, 'castles'))
    elif trend == 'stalled':
        scores.append((68, 'stagnation'))
    elif type(macro.get('owned_castles')) is int:
        scores.append((24, 'castles'))
    delta = macro.get('gold_delta')
    if type(delta) is int and delta:
        scores.append((58 + min(24, abs(delta) // 20), 'gold'))
    elif type(macro.get('gold')) is int:
        scores.append((16, 'gold'))
    delta = macro.get('generals_delta')
    if type(delta) is int and delta:
        scores.append((92 + min(8, abs(delta) * 4), 'generals'))
    elif type(macro.get('generals')) is int:
        scores.append((14, 'generals'))
    delta = macro.get('cards_delta')
    if type(delta) is int and delta:
        scores.append((66 + min(20, abs(delta) // 4), 'cards'))
    elif macro.get('cards_total') == 0:
        scores.append((56, 'cards'))
    elif type(macro.get('cards_total')) is int and macro['cards_total'] <= 8:
        scores.append((42, 'cards'))
    elif type(macro.get('cards_total')) is int:
        scores.append((18, 'cards'))
    return scores


def _macro_angles(macro, history):
    """Choose one or two worth-telling axes, rotating away from the last delivery.

    Repetition is a penalty, not an absolute ban: a fresh large castle loss can
    still outrank a minor gold move, while ordinary status axes rotate.
    """
    scored = _macro_angle_scores(macro)
    if not scored:
        return []
    recent = {}
    if isinstance(history, list):
        for age, item in enumerate(reversed(history[-2:])):
            if not isinstance(item, dict) or not isinstance(item.get('angles'), list):
                continue
            penalty = 45 if age == 0 else 20
            for axis in item['angles']:
                if axis in MACRO_AXES:
                    recent[axis] = max(recent.get(axis, 0), penalty)
    adjusted = [(score - recent.get(axis, 0), axis) for score, axis in scored]
    adjusted.sort(key=lambda item: (-item[0], item[1]))
    first = adjusted[0]
    angles = [first[1]]
    second = next((item for item in adjusted[1:] if item[1] != first[1] and item[0] >= 35), None)
    if second is not None:
        angles.append(second[1])
    return angles


def _castle_owners(policy, chapter):
    """(ours, theirs) among this chapter's castles, boss castle excluded."""
    from . import hanjuku_chart as chart

    ownership = policy.get('castle_ownership')
    ownership = ownership if isinstance(ownership, dict) else {}
    rows = {castle: row.get('owner') for castle, row in ownership.items()
            if _name(castle) and isinstance(row, dict)
            and row.get('chapter') in (None, chapter)}
    cells = chart.castles(chapter)
    for castle in _clean_names(policy.get('captured'), 64):
        if castle in cells:
            rows.setdefault(castle, 'own')
    home = chart.home_castle(chapter)
    if _name(home) and not policy.get('home_lost'):
        rows.setdefault(home, 'own')
    return ([castle for castle in rows if rows[castle] == 'own'],
            [castle for castle in rows if rows[castle] == 'enemy'
             and not chart.is_boss_castle(castle)])


def _story(runtime_dir, policy, start, end):
    chapter = policy.get('chapter')
    if type(chapter) is not int or not 1 <= chapter <= 12:
        return None
    owned, enemy = _castle_owners(policy, chapter)
    rows = [row for row in _decision_rows(runtime_dir)
            if type(row.get('at')) in (int, float) and math.isfinite(row['at'])
            and row['at'] <= end]
    return story_of.build(rows, policy, chapter, start, end, _name, owned=owned, enemy=enemy)


def situation(runtime_dir, run, state, now, *, reflection_chapter=None):
    """A bounded, whitelisted snapshot; no paths, identities or free-form reasons."""
    policy, progress = _policy_and_progress(runtime_dir, run)
    if reflection_chapter is not None:
        rows = []
        for record in _decision_rows(runtime_dir):
            at = record.get('at')
            if (type(at) in (int, float) and math.isfinite(at) and at <= now
                    and record.get('chapter') == reflection_chapter):
                rows.append(record)
        if not rows:
            return None
        window_start = min(record['at'] for record in rows)
    else:
        last = state.get('last_delivered_at')
        if not isinstance(last, (int, float)) or not math.isfinite(last) or last > now:
            last = max(state.get('run_started_at') or 0, now - 900.0)
        window_start = max(last, now - 2 * 900.0)
    events = _recent_events(runtime_dir, window_start, now, chapter=reflection_chapter)
    focus = _choose_focus(_focus_candidates(runtime_dir, window_start, now,
                                            chapter=reflection_chapter),
                          state.get('focus_history') or [])
    progress_value = _progress(policy, progress)
    # A chapter retrospective is evidence about the finished chapter.  Current
    # battle/order/economy state belongs to the next chapter and would invite
    # anachronistic claims, so it is deliberately absent there.
    current = {} if reflection_chapter is not None else _current(policy)
    # The story decides what the recap is about.  A chapter retrospective keeps
    # its own evidence: current ownership already belongs to the next chapter.
    story = (_story(runtime_dir, policy, window_start, now)
             if reflection_chapter is None else None)
    focus = story_of.focus(story) or focus
    if focus is None:
        order = current.get('order') if isinstance(current.get('order'), dict) else None
        if order and _name(order.get('target')):
            focus = {'category': 'sortie', 'feature': '次の狙い',
                     'target': order['target'],
                     'plain': f'{order["target"]}へ向かう',
                     'choice': '次の一手を決める',
                     'why': 'いまの目標と、そこへ向かう道筋',
                     'meaning': 'いまの目標と、そこへ向かう次の一手'}
            general = _name(order.get('general'))
            if general:
                focus['general'] = general
    if focus:
        category = focus.get('category')
        if category in PERSONA_HUMOR and not story:    # a fixed prop became the refrain
            focus.setdefault('humor', PERSONA_HUMOR[category])
    current.pop('totals', None)
    window = {'minutes': max(1, round((now - window_start) / 60))}
    # Aggregate over all decisions in the window, not only the capped event
    # sample, so a busy fight is still counted accurately.
    wins = losses = captures = castle_losses = orders = 0
    captured_names, lost_names = [], []
    battle_castles, battle_castle_last = {}, {}
    general_wins, general_win_last = {}, {}

    def remember(names, name):
        if name and name not in names and len(names) < 4:
            names.append(name)

    for index, record in enumerate(_decision_rows(runtime_dir)):
        at = record.get('at')
        if (type(at) not in (int, float) or not math.isfinite(at)
                or not window_start <= at <= now
                or (reflection_chapter is not None and record.get('chapter') != reflection_chapter)):
            continue
        kind = record.get('decision')
        metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
        if kind == 'battle_result' and record.get('outcome') in {'win', 'loss'}:
            if record['outcome'] == 'win':
                wins += 1
                ally = _name(record.get('ally'))
                if ally:
                    general_wins[ally] = general_wins.get(ally, 0) + 1
                    general_win_last[ally] = index
            else:
                losses += 1
            castle = _name(record.get('castle')) or _name(metric.get('castle'))
            if castle:
                battle_castles[castle] = battle_castles.get(castle, 0) + 1
                battle_castle_last[castle] = index
        elif kind == 'castle_owned_observed':
            captures += 1
            remember(captured_names, _name(record.get('castle')))
        elif kind == 'castle_lost_observed':
            castle_losses += 1
            remember(lost_names, _name(record.get('castle')))
        elif kind == 'order_launched':
            orders += 1
    if story:
        taken, fallen = story['_counts']['captures'], story['_counts']['falls']
        captures, castle_losses = len(taken), len(fallen)
        captured_names, lost_names = list(dict.fromkeys(taken))[:4], list(dict.fromkeys(fallen))[:4]
    window.update(battles=wins + losses, wins=wins, losses=losses,
                  captures=captures, castle_losses=castle_losses, orders=orders)
    if captured_names:
        window['captured_castles'] = captured_names
    if lost_names:
        window['lost_castles'] = lost_names
    if battle_castles:
        castle, count = max(battle_castles.items(),
                            key=lambda item: (item[1], battle_castle_last[item[0]]))
        window.update(hotspot_castle=castle, hotspot_battles=count)
    if general_wins:
        general, count = max(general_wins.items(),
                             key=lambda item: (item[1], general_win_last[item[0]]))
        window.update(top_general=general, top_general_wins=count)
    if not events and not current and not progress_value and not focus:
        return None
    macro = {} if reflection_chapter is not None else _macro(policy, window, state)
    result = {'window': window, 'events': events, 'current': current}
    if macro:
        result['macro'] = macro
        angles = _macro_angles(macro, state.get('macro_history'))
        if angles:
            result['macro_angles'] = angles
    if focus:
        result['focus'] = focus
    if story:
        result['story'] = story_of.public(story)
        result['story_facts'] = story['_facts']
    if progress_value:
        result['progress'] = progress_value
    if reflection_chapter is not None:
        result['reflection'] = {'kind': 'chapter_clear', 'chapter': reflection_chapter}
    return result


def flatten(situation_value):
    """Flatten the nested snapshot into whitelisted facts for validation."""
    facts = []
    if isinstance(situation_value.get('progress'), dict):
        facts.append({'kind': 'progress', **situation_value['progress']})
    if isinstance(situation_value.get('reflection'), dict):
        chapter = situation_value['reflection'].get('chapter')
        if type(chapter) is int:
            facts.append({'kind': 'chapter_reflection', 'chapter': chapter})
    if isinstance(situation_value.get('window'), dict):
        facts.append({'kind': 'window', **situation_value['window']})
    for event in situation_value.get('events') or []:
        if isinstance(event, dict) and isinstance(event.get('kind'), str):
            facts.append(event)
    if isinstance(situation_value.get('focus'), dict):
        facts.append({'kind': 'focus', **situation_value['focus']})
        outcome = situation_value['focus'].get('outcome')
        if isinstance(outcome, dict) and isinstance(outcome.get('kind'), str):
            facts.append(outcome)
    current = situation_value.get('current') if isinstance(situation_value.get('current'), dict) else {}
    for key in ('battle', 'order', 'economy', 'totals'):
        if isinstance(current.get(key), dict):
            facts.append({'kind': f'current_{key}', **current[key]})
    if isinstance(situation_value.get('macro'), dict):
        facts.append({'kind': 'macro', **situation_value['macro']})
    story = situation_value.get('story')
    if isinstance(story, dict):
        fact = {'kind': 'story', 'castles': [*(story.get('our_castles') or []),
                                             *(story.get('enemy_castles') or [])]}
        if _name(story.get('boss')):
            fact['boss'] = story['boss']
        facts.append(fact)
        for thread in story.get('threads') or []:
            if isinstance(thread, dict) and type(thread.get('fall_count')) is int:
                facts.append({'kind': 'story_thread', 'fall_count': thread['fall_count']})
        # Numbers in the retold lines (streak lengths, a survivor's HP).
        lines = [line for thread in story.get('threads') or [] if isinstance(thread, dict)
                 for line in thread.get('flow') or []] + list(story.get('others') or [])
        for line in lines:
            if isinstance(line, str):
                facts.extend({'kind': 'story_number', 'value': int(number)}
                             for number in re.findall(r'[0-9]+', line))
        facts.extend(fact for fact in situation_value.get('story_facts') or []
                     if isinstance(fact, dict) and isinstance(fact.get('kind'), str))
    return facts


# ---------------------------------------------------------------- prompt

def build_prompt(situation_value, recent=(), avoid=(), persona=None):
    avoid = [text for text in [*recent, *avoid] if isinstance(text, str)][-8:]
    persona = persona or DEFAULT_PERSONA
    reflection = situation_value.get('reflection') if isinstance(situation_value, dict) else None
    reflection_chapter = reflection.get('chapter') if isinstance(reflection, dict) else None
    return '\n'.join([
        'あなたはSFC「半熟英雄」の長期戦を観戦する、ソ連の放送局の現場解説員です。',
        'ペルソナ: ' + persona,
        '',
        *([
            '## 今回の枠（章クリア振り返り。後述の定期報告の構成指示より優先）',
            f'これは第{reflection_chapter}章クリア直後の振り返りです。状況の events と window は'
            f'第{reflection_chapter}章の観測済み記録です。章全体を回顧し、重要な転換点・勝敗・城の出入り・'
            '兵站判断を振り返ってください。最後は次の予定の報告ではなく、この章を終えた感想で'
            '締めてください。「この30分」など定期報告の枠として書かないでください。',
            '',
        ] if type(reflection_chapter) is int else []),
        '## 役割',
        '配信を途中から見た人にも「いま何を目指していて、何が起き、どこが山場だったか」が'
        '伝わり、続きを見たくなる実況を語ってください。',
        '記録の読み上げではなく、出来事のつながりを物語として語るのが仕事です。',
        '',
        '## 構成（3〜4文・180〜280文字）',
        '1文目（つかみ）: story.headline（無ければ focus）の出来事を、人物と城の名前を出して'
        'そのまま描く。「停滞」「守りを固める局面」のような総評から入らない。',
        '2文目（流れ）: story.threads の flow は古い順に並んだ同じ城の経過です。'
        'そこから「だれが守り、どう破られ、だれが取り返したか」のつながりを1本だけ選んで語る。'
        '回数や残り体力のような、場面が浮かぶ数字を1〜2個だけ使う。',
        '3文目（意味）: それが story.plan の最終目標にとって追い風か向かい風かを言う。'
        '城を失い続けているなら、苦しい戦いだとはっきり言う。',
        '結び: いま語った出来事そのものへの、現場解説員としての率直な感想か乾いた一言。'
        '「次は〜」という予告で締めるのは、current.order がボス攻めか奪還のときだけにする。'
        'ソ連ふうの冗談は無くてもよい。入れるなら、いま起きた出来事に掛かるものを1つだけ。',
        '',
        '## 文体・表現',
        '- 全文「です・ます」調で統一する。同じ文末を連続させない。',
        '- 「〜であります」「〜でありました」「〜でありましょう」のような軍隊・演説調の言い回しは使わない。'
        '話し言葉に近い「〜です」「〜ます」「〜でしょう」で書く。',
        '- 名前は合わせて最大5つ。全部の戦闘や城を順に並べない。',
        '- 細かい数値（HP・ダメージ・残金など）を並べない。必要に応じて1〜2個に絞る。'
        'HPに触れる場合だけ「開戦時」「終了時」を明記する。',
        '- 「まだ分からない」「確認できていません」などの留保や、「切り分けられません」'
        '「答え合わせ」などの分析口調は書かない。',
        '- 「〜が焦点です」「〜といったところです」「〜がうかがえます」「布石」「温存」'
        '「攻勢を急がず」のような、どの場面にも使える決まり文句は書かない。',
        '- 一般的なカタカナ語（ボス、ピンチ、ペース、ラインなど）は自然な日本語として'
        '使ってよい。絵文字・Markdown・URLは使わない。',
        '- 「指示を配ってから」のような、手順を説明する抽象的な前置きは書かない。',
        # owner 2026-11-29: 「札のきり時は現場に預けています」のような、判断を
        # 現場や担当に預ける言い方は事実に反する（判断は司令部自身がしている）。
        '- 「札のきり時は現場に預けています」のように、判断を「現場」「担当」へ預ける言い方は'
        '書かない。',
        '- 装飾語や大げさな比喩を重ねない。同じ語を繰り返さない。',
        '- 前回までと同じ言い回し・同じ前置き・同じ締め方を繰り返さない（毎回ちがう書き出しにする）。',
        '- 所持金・将軍の人数・切り札・占領城の数は、話の流れに関わるときだけ触れる。'
        '最後に付け足さない。',
        # owner 2026-11-29: 「この30分」「この15分」のような期間を数える言い方は要らない。
        '- 「この30分」「この15分」「直近30分」のように、区切った期間を名指しする言い方は書かない。',
        '- 指揮する側は「司令部」と呼ぶ（「半熟ボット」とは呼ばない）。',
        '',
        '## 事実の扱い（厳守）',
        '- 下の「状況」に書かれていない固有名詞・数値・勝敗・城の占領・出来事を作らない。',
        '- 司令部の狙いは story.plan に書いてあることだけを使う。一つひとつの戦いについて'
        '「〜のために守りを選んだ」のような意図を作らない。',
        '- 勝敗と城の出入りは story と events だけを根拠にする。勝利は城の占領ではない。'
        '敗北を将軍の死亡・全滅と断定しない。',
        '- 城の現在の持ち主は story.our_castles / story.enemy_castles / threads の now に従う。'
        'すでに失った城を「守っている」と言わない。',
        '- 城を失ったことは「〜が陥落しました」「〜を失いました」と城の名前を直前に置いて書く。'
        '取り返したことは「〜を奪還しました」と書く。',
        '- 「倒した」「撃破」「全滅」「一撃」「必ず」「確実に」「絶対」「クリア」は使わない。'
        '勝ちは「〜に勝ちました」「〜を退けました」、負けは「〜に敗れました」と書く。',
        '- current.order は今後の予定であり、実行結果と混同しない。',
        '- macro に無い在庫数・増減・城数を推測で書かない。',
        '',
        '## OK例（語り口の参考。例の固有名詞・数値・話の筋は使わない）',
        '例1（城の奪い合い）:',
        'いなば城が、また敵の手に落ちました。サブレが4回続けて持ちこたえた城でしたが、'
        '5人目に現れたキャロットに敗れ、すぐに奪い返しに向かったプリンも、終了時の体力はわずか6です。'
        '司令部は主力をボス攻めに集めているので、残りの城は一人で守る場面が増え、そのツケがここに出ています。'
        'これだけ持ち主が変わる城も珍しいですね、同志、表札は紙で十分かもしれません。',
        '例2（ボスへの挑戦）:',
        'ついにタルトが、ボスの待つ城へ踏み込みました。'
        'ここまでの道のりは楽ではなく、途中の砦を2度失い、そのたびにマロンが取り返して、ようやく道をつないでいます。'
        '最終目標はこのボスただ一人ですから、ほかの城の守りが薄くなっても、司令部は挑戦を続ける構えです。'
        '後ろの城が持ちこたえている間に決着がつくのか、五カ年計画より先の読めない勝負になってきました。',
        '',
        '## 出力',
        'JSONオブジェクトだけを返してください: {"texts":["候補1","候補2"]}',
        '2候補は、書き出し・選ぶ話の筋・締め方を変える。片方は story.headline から、'
        'もう片方は threads か others の別の場面から入る。'
        '同じ言い回しの反復や、「直近の実況」と同じ書き出し・同じ文型・同じ締め方は避ける。',
        '## 状況', json.dumps({key: value for key, value in situation_value.items()
                             if key != 'story_facts'}, ensure_ascii=False, sort_keys=True),
        '## 今回の中心（この出来事を最初の2文までに名前を出して語る）',
        json.dumps(situation_value.get('focus') or {}, ensure_ascii=False),
        '## 今回触れてよい数字の切り口（全項目ではなくこの1〜2点まで）',
        json.dumps(situation_value.get('macro_angles') or [], ensure_ascii=False),
        '## 直近の実況（この言い回しは使わない）',
        json.dumps(avoid, ensure_ascii=False),
    ])


BOILERPLATE = re.compile(
    r'評価したい|課題は|見どころ|楽しみです|応援しましょう|期待しています|'
    r'重要です|ポイントです|ではないでしょうか')


HEDGING = re.compile(
    r'切り分け|結びつけ|宿題|答え合わせ|次の観測|確認できて|分かりません|'
    r'分からない|未確認|断言でき|判明していません')


# owner 2026-11-29: 「札のきり時は現場に預けています」のような、判断を現場や
# 担当に預ける言い方は事実に反する（判断は司令部自身）。生成文から弾く。
DELEGATION = re.compile(
    r'現場に預け|現場に任せ|現場判断|現場の判断|担当に預け|担当に任せ|お任せします|丸投げ')

PURPLE = re.compile(
    r'よろしく|看板どおり|積み荷|車窓|行く末|心づもり|というもの|風情|趣|'
    r'に他ならない|てやりましょう|てあげましょう|静かに|穏やか|深い余韻|'
    r'長く残|ゆっくり|落ち着き|帳面|土台|足元|心を定め|区切りをつけ|時を待つ|長い戦い')

# owner 2026-12-22: the recap repeated one mould (「守りを選んだ・温存・次は〜が
# 焦点です」) whatever happened.  One such phrase is ordinary; two are the mould.
STOCK_PHRASES = re.compile(
    r'焦点です|といったところです|布石|うかがえ|温存|立て直しを選|'
    r'(?:攻勢|進軍|攻め)を(?:急が|急ぐ|控え|抑え|見送)|戦線を保|守り抜く判断|予定どおりに進')

MILITARY_POLITE = re.compile(r'でありま(?:す|した|しょう|せん)')


def style_ok(text):
    """Reject report formulas, excuses, and overwrought phrasing."""
    sentences = [part for part in re.split(r'(?<=[。！？])', text) if part.strip()]
    if any(len(part) > 120 for part in sentences):
        return False
    return (len(BOILERPLATE.findall(text)) <= 1
            and not HEDGING.search(text)
            and not DELEGATION.search(text)
            and not MILITARY_POLITE.search(text)
            and len(STOCK_PHRASES.findall(text)) <= 1
            and len(PURPLE.findall(text)) <= 2)


def narrative_ok(text):
    """Require a few sentences and no bullet-style list.

    Whether the text explains the strategy is prompted, not scored here: a
    keyword test rejected natural lines such as "守りを選びました".
    """
    if len(re.findall(r'[。！？]', text)) < 3:
        return False
    if re.search(r'(?:^|[\n。])\s*(?:[・\-–—*]|[0-9０-９]+[.)、])', text):
        return False
    return True


def parse_candidates(output):
    if not isinstance(output, str) or len(output.encode()) > 16384:
        raise PeriodicError('invalid_output')
    try:
        value = json.loads(output)
    except (ValueError, TypeError):
        raise PeriodicError('invalid_output') from None
    if (not isinstance(value, dict) or set(value) != {'texts'}
            or not isinstance(value['texts'], list)
            or not 1 <= len(value['texts']) <= MAX_CANDIDATES):
        raise PeriodicError('invalid_output')
    texts = []
    for text in value['texts']:
        if not isinstance(text, str):
            continue
        text = text.strip()
        if (not MIN_TEXT <= len(text) <= MAX_TEXT
                or re.search(r'[\x00-\x1f<>`{}]|https?://', text)
                or not re.search(r'[ぁ-ゖァ-ヺ一-龯]', text)
                or not narrative_ok(text)
                or text in texts):
            continue
        texts.append(text)
    if not texts:
        raise PeriodicError('invalid_output')
    return texts


# ---------------------------------------------------------------- grounding

def _fact_names(facts):
    names = set()
    for fact in facts:
        for key in ('ally', 'enemy', 'castle', 'card', 'general', 'target',
                    'source', 'item', 'hotspot_castle', 'top_general',
                    'hero_castle', 'boss_staging_castle', 'boss'):
            if _name(fact.get(key)):
                names.add(fact[key])
        for key in ('captured', 'lost', 'cards', 'major_cards',
                    'captured_castles', 'lost_castles', 'castles'):
            if isinstance(fact.get(key), list):
                names.update(_clean_names(fact[key], 64))
        if isinstance(fact.get('major_card_counts'), dict):
            names.update(_clean_names(list(fact['major_card_counts']), 16))
        if isinstance(fact.get('orders'), list):
            for order in fact['orders']:
                if isinstance(order, (list, tuple)):
                    names.update(item for item in (_name(value) for value in order) if item)
                elif isinstance(order, dict):
                    names.update(item for item in (_name(order.get(key))
                                                   for key in ('general', 'target')) if item)
    return names


def _all_castles():
    from . import hanjuku_chart as chart

    return {name for chapter in range(1, 13) for name in chart.castles(chapter)}


def _last_name(text, names):
    found = [(text.rfind(name), name) for name in names if name in text]
    return max(found)[1] if found else None


def _numbers_in_snapshot(text, facts):
    contextual_macro_numbers = {'chapter', 'remaining_enemy_castles', 'hotspot_battles', 'top_general_wins'}
    allowed = {value for fact in facts for key, value in fact.items()
               if key not in contextual_macro_numbers and type(value) is int}
    for key in ('captured', 'cards', 'orders', 'lost', 'major_cards',
                'captured_castles', 'lost_castles'):
        for fact in facts:
            value = fact.get(key)
            if isinstance(value, list):
                allowed.add(len(value))
    for fact in facts:
        counts = fact.get('major_card_counts')
        if isinstance(counts, dict):
            allowed.update(value for value in counts.values() if type(value) is int)
    return all(int(match.group()) in allowed for match in re.finditer(r'[0-9]+', text))


def _numbers_match(text, facts):
    for match in re.finditer(r'[0-9]+', text):
        value = int(match.group())
        before = text[max(0, match.start() - 48):match.start()]
        after = text[match.end():match.end() + 8]
        if re.match(r'[-−+＋.]', text[match.end():match.end() + 1]) or \
                re.search(r'[-−+＋.]$', before):
            return False
        if not _number_in_context(value, before, after, facts):
            return False
    return True


def _number_in_context(value, before, after, facts):
    macros = [fact for fact in facts if fact.get('kind') == 'macro']
    if after.startswith('章'):
        if re.match(r'章(?:を)?(?:クリア|突破|制覇|越え|まで)', after):
            return any(fact.get('cleared') == value for fact in facts
                       if fact.get('kind') == 'progress')
        return any((fact.get('chapter') == value or fact.get('cleared') == value)
                   for fact in facts if fact.get('kind') == 'progress')
    if 1900 <= value <= 2099 and (after.startswith('年') or before.endswith('年')):
        return True
    if after.startswith('号') and re.search(r'命令\s*$', before):
        return True
    if after.startswith('月'):
        return any(fact.get('month') == value for fact in facts
                   if fact.get('kind') in {'progress', 'month_plan'})
    if after.startswith('年') or before.endswith('年'):
        return any(fact.get('year') == value for fact in facts
                   if fact.get('kind') in {'progress', 'month_plan'})
    if after.startswith('分'):
        return any(abs(fact.get('minutes') - value) <= 5 for fact in facts
                   if fact.get('kind') == 'window')
    if after.startswith('戦') or (after.startswith('つ') and '戦' in after[:6]):
        for fact in macros:
            if fact.get('hotspot_castle') and fact['hotspot_castle'] in before:
                return fact.get('hotspot_battles') == value
        return any(fact.get('battles') == value for fact in facts
                   if fact.get('kind') == 'window') or any(
            abs(fact.get('battles') - value) <= 2 for fact in facts
            if fact.get('kind') == 'current_totals') or any(
            fact.get('hotspot_battles') == value for fact in macros)
    if after.startswith('勝'):
        for fact in macros:
            if fact.get('top_general') and fact['top_general'] in before:
                return fact.get('top_general_wins') == value
        return any(fact.get('wins') == value for fact in facts
                   if fact.get('kind') == 'window') or any(
            abs(fact.get('wins') - value) <= 2 for fact in facts
            if fact.get('kind') == 'current_totals') or any(
            fact.get('top_general_wins') == value for fact in macros)
    if after.startswith('敗') or (after.startswith('つ') and '敗' in after[:6]):
        return any(fact.get('losses') == value for fact in facts
                   if fact.get('kind') == 'window') or any(
            abs(fact.get('losses') - value) <= 2 for fact in facts
            if fact.get('kind') == 'current_totals')
    if re.match(r'(ゴールド|G|円)', after) or re.search(
            r'(?:金|所持金|軍資金|資金)(?:は|が|も|を)?$', before):
        movement = bool(re.search(r'増|減|伸び|減り|戻り', after[:14] + before[-8:]))
        if movement and any(type(fact.get('gold_delta')) is int
                            and abs(fact['gold_delta']) == value for fact in macros):
            return True
        return any(fact.get('gold') == value for fact in facts
                   if fact.get('kind') in {'current_economy', 'month_plan', 'macro'}) or \
            any(fact.get('price') == value for fact in facts if fact.get('kind') == 'gift') or \
            any(fact.get('price') == value for fact in facts if fact.get('kind') == 'buy')
    if after.startswith('人'):
        if '兵士' in before or re.search(r'兵(?:士)?(?:が|は|も|を)?(?:いま|現在)?$', before):
            return any(fact.get('soldiers') == value for fact in facts
                       if fact.get('kind') in {'current_economy', 'month_plan'}) or \
                any(fact.get('soldiers_after') == value or fact.get('qty') == value
                    for fact in facts if fact.get('kind') == 'soldier_refill_receipt') or \
                (after.startswith('まで') and '補充' in before and any(
                    fact.get('soldiers_after') == value for fact in facts
                    if fact.get('kind') == 'soldier_refill_receipt'))
        if '将軍' in before or '将軍' in after[:8]:
            if re.match(r'人(?:増|減|増え|減り)', after) and any(
                    type(fact.get('generals_delta')) is int
                    and abs(fact['generals_delta']) == value for fact in macros):
                return True
            return any(fact.get('generals') == value for fact in facts
                       if fact.get('kind') in {'current_economy', 'macro'})
        if '補充' in before or '購入' in before:
            return any(fact.get('qty') == value for fact in facts
                       if fact.get('kind') == 'soldier_refill_receipt')
        return False
    if after.startswith(('個', '枚')):
        card_context = bool(re.search(r'切り札|きりふだ|札|在庫', before[-16:]) or any(
            name in before[-24:] for fact in macros
            for name in (fact.get('major_cards') if isinstance(fact.get('major_cards'), list) else [])))
        if card_context:
            if re.match(r'(?:個|枚)(?:増|減|増え|減り)', after) and any(
                    type(fact.get('cards_delta')) is int
                    and abs(fact['cards_delta']) == value for fact in macros):
                return True
            if any(fact.get('cards_total') == value for fact in macros):
                return True
            if any(isinstance(fact.get('major_card_counts'), dict)
                   and value in fact['major_card_counts'].values() for fact in macros):
                return True
        if any(fact.get('qty') == value for fact in facts if fact.get('kind') == 'buy'):
            return True
        return any(isinstance(fact.get('cards'), list) and len(fact['cards']) == value
                   for fact in facts if fact.get('kind') in {'order_start', 'order_launched',
                                                             'focus'})
    if after.startswith('種') and re.search(r'切り札|きりふだ|札|在庫', before[-16:]):
        return any(fact.get('cards_kinds') == value for fact in macros)
    if after.startswith(('回', '件')) and '出撃' in before:
        return any(fact.get('orders') == value for fact in facts if fact.get('kind') == 'window')
    if after.startswith('件') and re.search(r'拠点|城|確保', before):
        return any(fact.get('captures') == value or fact.get('castle_losses') == value
                   for fact in facts if fact.get('kind') == 'window')
    if after.startswith('城'):
        macro_hit = False
        if re.search(r'(?:残り?|あと|敵城|未占領)(?:は|が|も)?$', before):
            macro_hit = any(fact.get('remaining_enemy_castles') == value for fact in macros)
        if not macro_hit and (re.search(r'全$', before) or re.search(r'全[0-9]+$', before)):
            macro_hit = any(fact.get('total_castles') == value for fact in macros)
        if not macro_hit and after.startswith('城中'):
            macro_hit = any(fact.get('total_castles') == value for fact in macros)
        if not macro_hit and (re.search(
                r'(?:占領|保持|確保|手中|支配)(?:して)?(?:いる|する|中)?$', before) or '占領' in before[-12:]
                or before.endswith('中') or re.search(r'(?:占領|保持|確保|手中|支配)', after[:10])):
            macro_hit = any(fact.get('owned_castles') == value for fact in macros)
        if not macro_hit and re.search(r'(?:増|減|増え|減り)', after[:8]) and any(
                type(fact.get('owned_castles_delta')) is int
                and abs(fact['owned_castles_delta']) == value for fact in macros):
            macro_hit = True
        if macro_hit:
            return True
        if re.search(r'取|獲得|占領|失|落', before):
            return any(fact.get('captures') == value or fact.get('castle_losses') == value
                       for fact in facts if fact.get('kind') == 'window')
    if re.search(r'兵(?:士)?(?:が|は|も|を)?(?:いま|現在)?$', before):
        return any(fact.get('soldiers') == value for fact in facts
                   if fact.get('kind') in {'current_economy', 'month_plan'})
    if value == 0 and re.search(r'(?:城の出入り|奪った城|失った城|城)(?:は|も|が)?(?:まだ)?$', before):
        return any((fact.get('captures') == 0 or fact.get('castle_losses') == 0)
                   for fact in facts if fact.get('kind') == 'window')
    if '補充' in before and after.startswith(('まで', 'に戻', 'になり', 'に届', 'となり')):
        return any(fact.get('soldiers_after') == value for fact in facts
                   if fact.get('kind') == 'soldier_refill_receipt')
    if re.search(r'兵(?:士)?を$', before) and after.startswith(('補充', '購入')):
        return any(fact.get('qty') == value for fact in facts
                   if fact.get('kind') == 'soldier_refill_receipt')
    if value == 0 and ('終了時' in before or '開戦時' in before) and '敗れ' in before:
        return any(fact.get('outcome') == 'loss' and fact.get('ally_hp') == 0
                   for fact in facts if fact.get('kind') == 'battle_result')
    pair = re.match(r'対([0-9]+)', after)
    if pair:
        other = int(pair.group(1))
        if any((fact.get('ally_hp'), fact.get('enemy_hp')) in {(value, other), (other, value)}
               for fact in facts if fact.get('kind') in {'battle_start', 'battle_result', 'current_battle'}):
            return True
    previous = re.search(r'([0-9]+)対$', before)
    if previous:
        other = int(previous.group(1))
        if any((fact.get('ally_hp'), fact.get('enemy_hp')) in {(value, other), (other, value)}
               for fact in facts if fact.get('kind') in {'battle_start', 'battle_result', 'current_battle'}):
            return True
    if after.startswith('を残') and any(name in before for name in _fact_names(facts)):
        present = [name for name in _fact_names(facts) if name in before]
        for fact in facts:
            if fact.get('kind') not in {'battle_start', 'battle_result', 'current_battle'}:
                continue
            if fact.get('ally') in present and fact.get('ally_hp') == value:
                return True
            if fact.get('enemy') in present and fact.get('enemy_hp') == value:
                return True
    if 'HP' in before or '体力' in before:
        present = [name for name in _fact_names(facts) if name in before]
        if not present:
            return False
        for fact in facts:
            if fact.get('kind') not in {'battle_start', 'battle_result', 'current_battle'}:
                continue
            if len(present) == 1 and present[0] != fact.get('ally') and present[0] != fact.get('enemy'):
                continue
            if fact.get('ally') in present and fact.get('ally_hp') == value:
                return True
            if fact.get('enemy') in present and fact.get('enemy_hp') == value:
                return True
    return False


def persona_ok(text):
    """Keep the dry Soviet riffs light: the joke is optional, never a barrage."""
    markers = PERSONA_MARKERS.findall(text)
    return len(markers) <= 3 and len(set(markers)) <= 2


def history_ok(text):
    """Allow historical facts, but not game-attributed claims, denial or mockery."""
    if HISTORY_TABOO.search(text):
        return False
    if HISTORICAL_TERMS.search(text) and not HISTORY_FRAME.search(text):
        return False
    return True


def reflection_ok(text, facts):
    """Chapter retrospectives must be retrospectives, not periodic previews."""
    reflection = next((fact for fact in facts
                       if fact.get('kind') == 'chapter_reflection'), None)
    if not isinstance(reflection, dict):
        return True
    chapter = reflection.get('chapter')
    normalized = re.sub(r'\s+', '', text).translate(str.maketrans('０１２３４５６７８９', '0123456789'))
    normalized = re.sub(r'([0-9]+)話', r'\1章', normalized)
    if type(chapter) is int:
        if f'{chapter}章' not in normalized:
            return False
        if any(int(value) != chapter for value in re.findall(r'([0-9]+)章', normalized)):
            return False
    if re.search(r'(?:この)?30分|三十分|定期報告', normalized):
        return False
    return not re.search(r'次の章では|次章では|次は|これから|今後|予定', normalized)


def focus_clear(text, focus, facts, max_names=4):
    """The first two sentences must name the focus; keep background names small."""
    if any(fact.get('kind') == 'story' for fact in facts):
        max_names = max(max_names, 6)     # a retold chain needs its people and castles
    if not isinstance(focus, dict):
        return True
    concrete = [focus[key] for key in ('general', 'target', 'card', 'castle', 'enemy', 'ally')
                if _name(focus.get(key))]
    if concrete:
        first = ''.join(re.split(r'(?<=[。！？])', text)[:2])
        if not any(name in first for name in concrete):
            return False
    mentioned = {name for name in _fact_names(facts) if name in text}
    return len(mentioned) <= max_names


def _future_claim(text):
    return bool(re.search(r'次は|これから|狙(?:う|い)|目指(?:す|し)|予定', text))


def _macro_claims_match(text, facts):
    """Direction-check qualitative macro movement claims.

    Number validation deliberately accepts the magnitude of a delta; this pass
    keeps its sign honest and rejects a stagnation claim the snapshot does not
    support.  Non-macro battle/castle event claims are left to their own checks.
    """
    macro = next((fact for fact in facts if fact.get('kind') == 'macro'), None)
    if not isinstance(macro, dict):
        return True

    def delta_ok(delta_key, sentence, positive_keys):
        delta = macro.get(delta_key)
        if type(delta) is not int:
            return False
        increase = bool(re.search(r'増え|増や|伸び|拡大|回復', sentence))
        decrease = bool(re.search(r'減っ|減り|減ら|失速|枯渇', sentence))
        if increase and delta <= 0:
            return False
        if decrease and delta >= 0:
            return False
        if re.search(r'横ばい|変わらない|維持', sentence) and any(
                type(macro.get(key)) is int and macro.get(key) != 0 for key in positive_keys):
            return False
        return True

    # Each index is checked on its own words: "城の数は減り、資金は増えました"
    # must not lend one index the other's direction.
    subjects = {
        'castles': r'(?:占領城|城の数|城)(?:は|が)',
        'gold': r'所持金|軍資金|資金',
        'generals': r'将軍(?:は|が)|将軍数',
        'cards': r'切り札|きりふだ|在庫'}
    any_subject = re.compile('|'.join(subjects.values()))

    def claims(sentence, key):
        for match in re.finditer(subjects[key], sentence):
            before = sentence[:match.start()]
            # Not our castle count: a castle still to be retaken, or the others.
            if key == 'castles' and re.search(
                    r'(?:ほかの|他の|残りの|後ろの|敵の|べき|失った|落とされた)$', before):
                continue
            other = next((item for item in any_subject.finditer(sentence, match.end())
                          if not re.fullmatch(subjects[key], item.group())), None)
            # "増えた資金" describes the index; "減ったのに資金は" does not.
            attributive = re.search(r'(?:増え|減っ|伸び)た$', before)
            yield ((attributive.group() if attributive else '')
                   + sentence[match.start():other.start() if other else len(sentence)])

    moved = r'増え|増や|減っ|減り|減ら|伸び|横ばい|変わらない'
    for sentence in re.split(r'(?<=[。！？])', text):
        for claim in claims(sentence, 'castles'):
            delta = macro.get('owned_castles_delta')
            delta = delta if type(delta) is int else 0
            if re.search(r'停滞|足踏み|動きがない|変わらない', claim):
                if macro.get('castle_trend') != 'stalled':
                    return False
            elif re.search(r'増え|増や|拡大|広が', claim):
                if macro.get('castle_trend') != 'gained' and delta <= 0:
                    return False
            elif re.search(r'減っ|減り|後退', claim):
                if macro.get('castle_trend') != 'lost' and delta >= 0:
                    return False
        for key, delta_key in (('gold', 'gold_delta'), ('generals', 'generals_delta'),
                               ('cards', 'cards_delta')):
            for claim in claims(sentence, key):
                if re.search(moved, claim) and not delta_ok(delta_key, claim, (delta_key,)):
                    return False
    return True


def _castle_grounding_facts(facts):
    """Expose macro castle-name aggregates as ownership evidence."""
    expanded = list(facts)
    seen = {(fact.get('kind'), fact.get('castle')) for fact in expanded}
    for fact in facts:
        if fact.get('kind') != 'macro':
            continue
        for key, kind in (('captured_castles', 'castle_owned_observed'),
                          ('lost_castles', 'castle_lost_observed')):
            value = fact.get(key)
            if not isinstance(value, list):
                continue
            for castle in value[:4]:
                if _name(castle) and (kind, castle) not in seen:
                    expanded.append({'kind': kind, 'castle': castle})
                    seen.add((kind, castle))
    return expanded


def valid_text(text, facts):
    """Ground a candidate line in the snapshot's names, numbers and results."""
    from .hanjuku_scene_grounding import castle_results_match, outcomes_match

    normalized = unicodedata.normalize('NFKC', text).replace('\u3000', ' ')
    # The game itself counts 話; the checks below are written for 章.
    normalized = re.sub(r'([0-9]+)話', r'\1章', normalized)
    if MILITARY_POLITE.search(normalized):
        return False
    if re.search(r'(?:この|直近の?)[0-9]+分', normalized):
        return False
    names = _fact_names(facts)
    for match in UNKNOWN_KATAKANA_NAME.finditer(normalized):
        if match.group(1) not in names:
            return False
    for match in re.finditer(r'([ぁ-ゖァ-ヺ一-龯々ー・]{2,12})城', normalized):
        token = match.group(1)
        if any(token.endswith(name) for name in names):
            continue
        if token in {'自軍', '敵軍', '本城', 'ボス', 'この', 'その', 'あの',
                     '例の', '大きな', '小さな', '目の前', '占領'}:
            continue
        if token.endswith(('は', 'が', 'を', 'に', 'へ', 'で', 'と', 'も', 'の',
                           'や', 'から', 'まで', 'より')):
            continue
        # An inflected verb before 城 is a relative clause ("奪い返した城",
        # "敗れて城を"), unless it is a real castle missing from the snapshot.
        if token.endswith(('た', 'て', 'る', 'つ', 'だ', 'べき')) and not any(
                token.endswith(name) for name in _all_castles()):
            continue
        if token.endswith(('失った', '奪った', '取った', '落とした', '守った',
                           '攻めた', '目指す', '戻った', '手にした', '保持する',
                           '同じ', '別の', 'この', 'その', 'あの',
                           '残る敵の')):
            continue
        if re.search(r'ありません|ない|なし|[0０]', normalized[match.end():match.end() + 16]):
            continue
        return False
    if re.search(r'死亡|戦死|亡くな|全滅|一撃|瞬殺|必ず|確実に|絶対|ゲームオーバー|'
                 r'エンディング|倒し(?:た|ました)|撃破(?:した|しました)?|'
                 r'ゲーム(?:を)?クリア', normalized):
        return False
    for match in re.finditer(r'クリア', normalized):
        if not re.search(r'[0-9]+章', normalized[max(0, match.start() - 16):match.end() + 8]):
            return False
    for match in re.finditer(r'([0-9]+)章(?:を)?(?:クリア|突破|制覇|越え|まで)', normalized):
        if not any(fact.get('cleared') == int(match.group(1)) for fact in facts
                   if fact.get('kind') == 'progress'):
            return False
    if not _numbers_match(normalized, facts) and not _numbers_in_snapshot(normalized, facts):
        return False
    battle_results = [fact for fact in facts if fact.get('kind') == 'battle_result']
    # Aggregate window counts ("3勝1敗") are already number-checked against the
    # window fact; they are not a claim about a named battle.
    outcome_text = re.sub(r'[0-9]+勝(?:[0-9]+敗)?|[0-9]+敗|[0-9]+つの敗(?:北)?', '', normalized)
    # Nominal/summary uses are not result claims: "勝ち方", "勝つ形", "連勝で",
    # "勝ち切れない" and similar. They are handled by the surrounding evaluation.
    outcome_text = re.sub(
        r'勝(?:ち方|ち筋|ちパターン|つ形|負|率|利数|利へ|因|敗|ち切れ)|'
        r'連勝(?:で|の|は|が|を)|勝って負けて|勝ったり負けたり|勝ち負け|勝ちを重ね|'
        r'勝ち越し|勝利|勝ち星|勝った次の一戦|勝った次|勝ちを次', '', outcome_text)
    if re.search(r'勝|負け|敗[れ北戦]', outcome_text):
        if not outcomes_match(outcome_text, battle_results):
            # Long-form recaps often use elliptical/summary phrasing.  Keep the
            # claim bounded by requiring the aggregate win/loss count to match
            # the snapshot and at least one classified battle result.
            aggregate = re.search(r'([0-9]+)勝([0-9]+)敗', normalized)
            window = next((fact for fact in facts if fact.get('kind') == 'window'), {})
            if not (battle_results and aggregate
                    and int(aggregate.group(1)) == window.get('wins')
                    and int(aggregate.group(2)) == window.get('losses')):
                return False
    castle_text = normalized
    if any(fact.get('kind') == 'macro' and type(fact.get('owned_castles')) is int
           for fact in facts):
        # A grounded count is the present ownership state, not a claim that a
        # castle_changed_hands event just fired.  Number validation above still
        # binds both numbers before this event-claim check sees the wording.
        castle_text = re.sub(
            r'(?:全[0-9]+城中)?[0-9]+城(?:を|は|が)?(?:占領|保持|確保|支配)'
            r'(?:して|し)?(?:いる|います|する|しています)?', '', castle_text)
        castle_text = castle_text.replace('占領城', '城')
    if _future_claim(normalized):
        castle_text = re.sub(
            r'(?:占領|奪取|奪還|制圧)(?:を)?(?:狙(?:う|い|います)|目指(?:す|し|します)|'
            r'する予定|の予定|です|だ)', '', castle_text)
        castle_text = re.sub(
            r'(?:占領|奪取|奪還|制圧)(?:を)?(?:へ|に)(?:向け|向か|進|動|挑)', '', castle_text)
        castle_text = re.sub(
            r'(?:占領|奪取|奪還|制圧)(?:を)?(?:です|だ)?(?=[。、]|$)', '', castle_text)
        castle_text = re.sub(
            r'(?:占領|奪取|奪還|制圧)(?:を)?へ(?!成功|失敗|至|到達)', '', castle_text)
        castle_text = re.sub(
            r'(?:占領|奪取|奪還|制圧)の(?:行方|機会|準備|番|出番)', '', castle_text)
    if not castle_results_match(castle_text, _castle_grounding_facts(facts), allow_unnamed=True):
        return False
    if re.search(r'出撃(?:した|しました|完了)', normalized) and not any(
            fact.get('kind') == 'order_launched' for fact in facts):
        return False
    if re.search(r'(?:購入(?:した|しました|済み)|買(?:った|いました))', normalized) and not any(
            fact.get('kind') == 'buy' for fact in facts):
        return False
    if re.search(r'補充(?:した|しました|済み|完了)', normalized) and not any(
            fact.get('kind') == 'soldier_refill_receipt' for fact in facts):
        return False
    if not _macro_claims_match(normalized, facts):
        return False
    if re.search(r'城を(?:取|手に入|落と)', normalized):
        before = normalized[:normalized.find('城を')]
        castle = _last_name(before, {fact.get('castle') for fact in facts
                                     if fact.get('kind') in {'castle_owned_observed',
                                                             'castle_lost_observed'}})
        if not castle or not any(fact.get('castle') == castle and
                                 fact.get('kind') in {'castle_owned_observed',
                                                      'castle_lost_observed'}
                                 for fact in facts):
            return False
    return True


# ---------------------------------------------------------------- novelty

def normalize(text):
    value = unicodedata.normalize('NFKC', text)
    return re.sub(r'[\s、。，．,.!?！？「」『』（）()【】・…:;：；「」]', '', value)


def _shingles(value, size=4):
    return {value[index:index + size] for index in range(max(0, len(value) - size + 1))}


def _lcs(left, right):
    if not left or not right:
        return 0
    previous = [0] * (len(right) + 1)
    best = 0
    for char in left:
        current = [0]
        for index, other in enumerate(right, 1):
            value = previous[index - 1] + 1 if char == other else 0
            current.append(value)
            if value > best:
                best = value
        previous = current
    return best


def similarity(left, right):
    """Normalized 0..1 measure; >= 1.0 means the new line repeats an old one.

    Long recaps naturally share the date, chapter and battle names.  The
    opening and substring thresholds are therefore relaxed for texts longer
    than a short scene line, while near-identical long text still fails on
    shingle overlap.
    """
    left, right = normalize(left), normalize(right)
    if len(left) < 8 or len(right) < 8:
        return 1.0
    shortest = min(len(left), len(right))
    if shortest < 150 and left[:8] == right[:8]:
        return 1.0
    left_shingles, right_shingles = _shingles(left), _shingles(right)
    union = left_shingles | right_shingles
    jaccard = len(left_shingles & right_shingles) / len(union) if union else 0.0
    containment = (len(left_shingles & right_shingles)
                   / min(len(left_shingles), len(right_shingles)))
    lcs_limit = max(12.0, shortest * 0.12)
    return max(jaccard / 0.35, containment / 0.65, _lcs(left, right) / lcs_limit)


def choose_novel(candidates, recent):
    """The least-similar valid candidate, or None when every one repeats."""
    best = None
    for text in candidates:
        score = max((similarity(text, old) for old in recent), default=0.0)
        if score < 1.0 and (best is None or score < best[0]):
            best = (score, text)
    return best[1] if best else None


# ---------------------------------------------------------------- scheduling

@contextmanager
def _lock(runtime_dir):
    path = Path(runtime_dir) / LOCK
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            yield None
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield None
            return
        yield fd
    finally:
        os.close(fd)


def _spawn(repo_root, runtime_dir, fd, config_path):
    env = dict(os.environ)
    env['PYTHONPATH'] = str(Path(repo_root) / 'src')
    env['DOCICH_CONFIG'] = str(config_path)
    err_fd = os.open(Path(runtime_dir) / ERR_FILE,
                     os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        subprocess.Popen(
            [sys.executable, '-m', 'docich.hanjuku_periodic_worker',
             '--config', str(config_path), '--runtime', str(runtime_dir),
             '--lock-fd', str(fd)],
            cwd=str(repo_root), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=err_fd, start_new_session=True,
            close_fds=True, pass_fds=(fd,),
        )
    finally:
        os.close(err_fd)


def _result(runtime_dir, identity, now):
    value = _read_json(Path(runtime_dir) / RESULT, limit=32768)
    if (type(value.get('schema')) is not int or value['schema'] != 1
            or any(value.get(key) != item for key, item in identity.items())
            or type(value.get('seq')) is not int or value['seq'] < 1
            or type(value.get('at')) not in (int, float) or not math.isfinite(value['at'])
            or value.get('status') not in RETRY_STATUSES | QUIET_STATUSES | {'enqueued'}
            or value['at'] > now + 5):
        return None
    return value


def _apply(runtime_dir, state, result, cfg, now):
    status = result['status']
    reflection_chapter = result.get('reflection_chapter')
    is_reflection = type(reflection_chapter) is int and 1 <= reflection_chapter <= 12
    changed = True
    if status == 'enqueued' and not (isinstance(result.get('text'), str)
                                     and MIN_TEXT <= len(result['text'].strip()) <= MAX_TEXT):
        status = 'invalid_output'
    if status == 'enqueued':
        recent = [text for text in state['recent_texts'] if text != result['text']]
        state['recent_texts'] = (recent + [result['text'].strip()])[-RECENT:]
        if result.get('focus') in FOCUS_CATEGORIES:
            state['focus_history'] = [*state.get('focus_history', []),
                                      result['focus']][-12:]
        if isinstance(result.get('macro'), dict):
            snapshot = _macro_snapshot(result['macro'])
            if snapshot:
                state['last_macro'] = snapshot
        if isinstance(result.get('macro_angles'), list):
            angles = [axis for axis in result['macro_angles'][:2] if axis in MACRO_AXES]
            if angles:
                state['macro_history'] = [*state.get('macro_history', []),
                                          {'at': result['at'], 'angles': angles}][-MACRO_HISTORY_LIMIT:]
        state['last_delivered_at'] = result['at']
        state['next_at'] = max(result['at'] + cfg['interval_s'], now + 60.0)
        state['failures'] = 0
        if is_reflection:
            state['chapter_reflection_failures'] = 0
    elif status in RETRY_STATUSES:
        if is_reflection:
            state['chapter_reflection_failures'] = min(
                9, state['chapter_reflection_failures'] + 1)
        else:
            state['failures'] = min(9, state['failures'] + 1)
        failures = state['chapter_reflection_failures'] if is_reflection else state['failures']
        state['next_at'] = now + (cfg['interval_s'] if failures > RETRY_LIMIT
                                  else cfg['retry_s'])
    else:
        state['failures'] = 0
        state['next_at'] = now + cfg['interval_s']
    if is_reflection:
        delay = cfg['interval_s'] if status in QUIET_STATUSES else cfg['retry_s']
        state['chapter_reflection_next_at'] = now + delay
        if status == 'enqueued' or state['chapter_reflection_failures'] > RETRY_LIMIT:
            state['last_chapter_reflection'] = max(
                state.get('last_chapter_reflection') or 0, reflection_chapter)
            if state.get('chapter_reflection_target') == reflection_chapter:
                state['chapter_reflection_target'] = None
    state['last_result_seq'] = result['seq']
    if is_reflection and state.get('chapter_reflection_pending_seq') == result['seq']:
        state['chapter_reflection_pending_seq'] = None
    state['pending_seq'] = None
    state['defer_since'] = None
    _log(runtime_dir, {'event': 'applied', 'status': status, 'seq': result['seq'],
                       'failures': state['failures']})
    return changed


def finale(runtime_dir, run, now):
    """The run's finale stage (hanjuku_finale), or None during ordinary play."""
    policy, _progress = _policy_and_progress(runtime_dir, run)
    return hanjuku_finale.stage(runtime_dir, run, policy.get('chapter'), now)


def tick(g, game, runtime_dir, run, identity, *, now=None):
    """Corner-owned scheduler: publish at most one request and start one worker."""
    try:
        ident = checked_identity(identity)
    except ValueError:
        return None
    runtime_dir = Path(runtime_dir)
    if runtime_dir.name != ident['runtime_id']:
        return None
    if any(run.get(key) != value for key, value in ident.items()):
        return None
    if run.get('playing') is not True or run.get('terminal_reason') or run.get('terminal_candidate'):
        return None
    now = time.time() if now is None else now
    state = _state(runtime_dir, ident)
    changed = False
    try:
        cfg = config(game)
    except Exception:
        return None
    if not state['run_started_at']:
        # The first observation initializes the schedule from the live game
        # config, so enabling the section does not require a corner restart
        # before the first 15-minute wait.
        cfg = config(game, _game_config_path(g), getattr(g, 'config_path', None))
        state['run_started_at'] = now
        state['next_at'] = now + cfg['interval_s']
        changed = True
    result = _result(runtime_dir, ident, now)
    if result is not None and result['seq'] > state['last_result_seq']:
        changed = _apply(runtime_dir, state, result, cfg, now) or changed
    if state['pending_seq'] is not None:
        if state['last_attempt_at'] is None:
            state['pending_seq'] = None
            changed = True
        elif now - state['last_attempt_at'] > PENDING_TIMEOUT_S:
            with _lock(runtime_dir) as fd:
                if fd is None:
                    if changed:
                        _save_state(runtime_dir, state)
                    return None
            reflection_pending = (state['chapter_reflection_pending_seq'] is not None
                                  and state['chapter_reflection_pending_seq'] == state['pending_seq'])
            state['pending_seq'] = None
            if reflection_pending:
                state['chapter_reflection_pending_seq'] = None
                state['chapter_reflection_failures'] = min(
                    9, state['chapter_reflection_failures'] + 1)
                state['chapter_reflection_next_at'] = now + cfg['retry_s']
                if (state['chapter_reflection_failures'] > RETRY_LIMIT
                        and type(state.get('chapter_reflection_target')) is int):
                    state['last_chapter_reflection'] = max(
                        state.get('last_chapter_reflection') or 0,
                        state['chapter_reflection_target'])
                    state['chapter_reflection_target'] = None
            else:
                state['failures'] = min(9, state['failures'] + 1)
            state['next_at'] = now + cfg['retry_s']
            _log(runtime_dir, {'event': 'worker_lost', 'seq': state['seq']})
            changed = True
    transition = None
    if (state['chapter_reflection_target'] is None
            and now - state['chapter_transition_scan_at'] >= TRANSITION_SCAN_S):
        state['chapter_transition_scan_at'] = now
        changed = True
        transition = _chapter_transition(runtime_dir, run)
    if transition is not None:
        if now - transition['at'] <= REFLECTION_FRESH_S:
            if transition['cleared'] > state['last_chapter_reflection']:
                state['chapter_reflection_target'] = transition['cleared']
                changed = True
        elif transition['cleared'] > state['last_chapter_reflection']:
            # A transition already old when this feature first sees it is a
            # baseline, not a fresh clear worth interrupting the schedule for.
            state['last_chapter_reflection'] = transition['cleared']
            changed = True
    reflection_chapter = None
    if (type(state['chapter_reflection_target']) is int
            and now >= state['chapter_reflection_next_at']):
        reflection_chapter = state['chapter_reflection_target']
    if reflection_chapter is not None and state['pending_seq'] is not None:
        if changed:
            _save_state(runtime_dir, state)
        return None
    if now < state['next_at'] and reflection_chapter is None:
        if changed:
            _save_state(runtime_dir, state)
        return None
    live = config(game, _game_config_path(g), getattr(g, 'config_path', None))
    if not live['enabled']:
        state['next_at'] = now + live['interval_s']
        _save_state(runtime_dir, state)
        return None
    cfg = live
    last = state.get('last_delivered_at')
    if (reflection_chapter is None
            and isinstance(last, (int, float)) and math.isfinite(last)
            and 0 <= now - last < MIN_WINDOW_S):
        state['next_at'] = max(now + 30.0, last + MIN_WINDOW_S)
        _save_state(runtime_dir, state)
        _log(runtime_dir, {'event': 'deferred', 'reason': 'window'})
        return None
    held = finale(runtime_dir, run, now)
    if held is not None:
        # The boss is down or the ending is running: a report built from the
        # month's battles would still call it the boss phase. The clear has its
        # own reflection; if play resumes, the report follows shortly.
        state['next_at'] = now + DEFER_STEP_S
        _save_state(runtime_dir, state)
        _log(runtime_dir, {'event': 'deferred', 'reason': held['stage']})
        return None
    if run.get('phase') == 'battle':
        if state['defer_since'] is None:
            state['defer_since'] = now
        if now - state['defer_since'] < DEFER_MAX_S:
            state['next_at'] = now + DEFER_STEP_S
            _save_state(runtime_dir, state)
            _log(runtime_dir, {'event': 'deferred', 'reason': 'battle'})
            return None
    else:
        state['defer_since'] = None
    value = situation(runtime_dir, run, state, now,
                      reflection_chapter=reflection_chapter)
    if value is None:
        state['next_at'] = now + NO_MATERIAL_RETRY_S
        if reflection_chapter is not None:
            # Historical decision rows cannot appear later; without them a
            # chapter-specific retrospective would be ungrounded, so stay quiet.
            state['last_chapter_reflection'] = reflection_chapter
            state['chapter_reflection_target'] = None
        _save_state(runtime_dir, state)
        _log(runtime_dir, {'event': 'skipped', 'reason': 'no_material'})
        return None
    with _lock(runtime_dir) as fd:
        if fd is None:
            if changed:
                _save_state(runtime_dir, state)
            return None
        seq = state['seq'] + 1
        request = {'schema': 1, 'version': VERSION, **ident, 'seq': seq,
                   'at': now, 'expires_at': now + REQUEST_TTL_S,
                   'recent_texts': state['recent_texts'],
                   'situation': value}
        try:
            atomic_write_json(runtime_dir / REQUEST, request)
        except Exception:
            state['next_at'] = now + cfg['retry_s']
            _save_state(runtime_dir, state)
            _log(runtime_dir, {'event': 'skipped', 'reason': 'request_write_failed'})
            return None
        state.update(seq=seq, last_attempt_at=now, pending_seq=seq,
                     next_at=now + cfg['interval_s'], defer_since=None)
        if reflection_chapter is not None:
            state['chapter_reflection_next_at'] = now + cfg['retry_s']
            state['chapter_reflection_pending_seq'] = seq
        else:
            state['chapter_reflection_pending_seq'] = None
        _save_state(runtime_dir, state)
        try:
            config_path = getattr(g, 'config_path', None) or (
                Path(g.repo_root) / 'config/docich.toml')
            _spawn(g.repo_root, runtime_dir, fd, config_path)
        except Exception:
            state['pending_seq'] = None
            state['chapter_reflection_pending_seq'] = None
            if reflection_chapter is not None:
                state['chapter_reflection_failures'] = min(
                    9, state['chapter_reflection_failures'] + 1)
                if state['chapter_reflection_failures'] > RETRY_LIMIT:
                    state['last_chapter_reflection'] = reflection_chapter
                    state['chapter_reflection_target'] = None
            else:
                state['failures'] = min(9, state['failures'] + 1)
            state['next_at'] = now + cfg['retry_s']
            _save_state(runtime_dir, state)
            _log(runtime_dir, {'event': 'skipped', 'reason': 'spawn_failed'})
            return None
        _log(runtime_dir, {'event': 'requested', 'seq': seq,
                           'events': len(value['events'])})
        return request
