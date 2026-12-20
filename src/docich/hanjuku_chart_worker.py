"""Asynchronous LLM worker for adjusted Hanjuku charts (#1085 L1).

Whichever long-lived process observes the runtime (agent or corner monitor)
calls ``consider`` after each observation. Under a non-blocking file lock it
claims the latest ``hanjuku_chart_adjust_request.json`` and starts at most one
daemon thread (which keeps the lock until the answer is saved, so agent and
corner observers never generate the same request twice in parallel) that asks the configured AI chain for a complete order list.
The answer is accepted only through ``hanjuku_chart_adjust.save`` (strict
validation against measured chart facts). The bot keeps running a JEV interim
sortie (no hold) until a valid answer lands; nothing here sends input.

``hanjuku_chart_worker.json`` (STATE) is the claim record: ``request_id`` /
``request_digest`` / ``attempts`` of the revision being answered, plus the
outcome of the last generation (``last_status`` / ``last_detail`` / ``last_at``).
A provider rate limit (#2936) is not a wrong answer: it gives the attempt back,
counts a ``rate_limited`` strike and sets ``cooldown_until``, during which no
revision is generated. ``detail`` carries only fixed classifications: the
validator's own messages for ``invalid_output``, the dispatcher kind for
``generate_failed``.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import re
import threading
import time

from . import hanjuku_chart as chart
from . import hanjuku_chart_adjust as adjust
from . import hanjuku_reference as reference
from .hanjuku_egg_reference import general_max_hp
from .game_switch import atomic_write_json
from .hanjuku_run import append_log
from .retroarch_boundary import read_record

STATE = 'hanjuku_chart_worker.json'
LOCK = 'hanjuku_chart_worker.lock'
LABEL = 'RADIO:hanjuku-chart-adjust'
RATE_LIMIT_KIND = 'rate_limit'        # dispatcher failure kind (llm/dispatch.py), never provider text
RATE_LIMIT_RETRY_LIMIT = 3            # rate-limited generations tolerated per request revision
_DETAIL = re.compile(r'[A-Za-z0-9 _/:.-]{1,80}')
DECISION_TAIL_BYTES = 131072
RESULT_DECISIONS = frozenset({'order_launched', 'order_failed', 'order_retry', 'battle_start',
                              'battle_result', 'chart_adjust_applied', 'chart_interim_order'})
_busy = threading.Event()


def _recent_results(runtime_dir: Path, limit=24) -> list[dict]:
    path = runtime_dir / 'hanjuku_decisions.jsonl'
    if not path.exists() or path.is_symlink():
        return []
    with path.open('rb') as stream:
        stream.seek(max(0, path.stat().st_size - DECISION_TAIL_BYTES))
        lines = stream.read().decode('utf-8', 'ignore').splitlines()
    out = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get('decision') in RESULT_DECISIONS:
            entry = {k: item.get(k) for k in ('decision', 'chart_step', 'general', 'ally', 'castle',
                                              'target', 'enemy', 'outcome', 'side',
                                              'enemy_hp', 'ally_hp')
                     if item.get(k) is not None}
            # The 卵落 rule needs max HP, which a wounded opening reading is
            # not: add the fixed char.csv HP for names it knows.
            for side in ('ally', 'enemy'):
                name = entry.get(side)
                if side == 'ally' and name == chart.HERO:
                    name = 'しゅじんこう'
                max_hp = general_max_hp(name)
                if max_hp is not None:
                    entry[f'{side}_max_hp'] = max_hp
            if entry:
                out.append(entry)
    return out[-limit:]


def build_prompt(request: dict, results: list[dict]) -> str:
    chapter = request.get('chapter') or 1
    base = [{k: (list(v) if isinstance(v, tuple) else v) for k, v in o.items()}
            for o in chart.all_orders(chapter)]
    measured = sorted(chart.castles(chapter))
    allowed_castles = measured or sorted(chart.CASTLE_NAMES.get(chapter, ()))
    example = {'orders': [{'step': 'J1', 'general': 'ココット', 'source': 'アルマムーン',
                           'target': 'スペンソニア', 'cards': ['ダイチスイム'], 'after': None,
                           'note': '理由を短く'}],
               'reason': '全体方針を短く'}
    return '\n'.join([
        'あなたはSFC「半熟英雄」を決定的botに遊ばせるためのチャート作成者です。',
        'botは基準チャートの指示を使い切り、出撃できる指示がありません。',
        '現在の状況から、基準チャートとは独立した「完全な指示列」をJSONで作ってください。',
        '',
        '## 制約',
        f'- 城名は次のいずれか: {json.dumps(allowed_castles, ensure_ascii=False)}',
        f'- 切り札名は次のいずれか: {json.dumps(sorted(adjust.CARD_NAMES), ensure_ascii=False)}',
        f'- 指示は1〜{adjust.MAX_ORDERS}件。step は英数字・_・- の12文字以内の一意な名前（例 J1, J2）。'
        '基準チャートのstep名は禁止。',
        f'- cards は1指示あたり最大{adjust.MAX_CARDS_PER_ORDER}枚。在庫は保証されないので必要な時だけ。',
        '- 携行する cards は「現在の状況」の card_stock で在庫が1以上と実測された札だけにすること。'
        'card_stock に無い札・在庫0の札は cards に含めない'
        '（card_stock が空または無い場合は携行在庫が不明なので cards は空にする）。'
        '章に存在しない切り札を計画すると、出撃時に選べず保留と破棄になる。',
        '- キャトルミューは火星人イベント限定で店では買えない。実在庫があれば1枚を優先活用する。'
        '通常将軍を一撃で倒し、EMへ224ダメージと石化、ボスへ90ダメージ。ID28なので2枚携行は避ける。',
        '- 基本戦術: 携行する切り札のID合計が48以上だと敵将軍がエッグを使う。cards のID合計は47以下にすること'
        '（ID: ' + '、'.join(f'{n}={i}' for n, i in sorted(reference.ALL_CARD_IDS.items(), key=lambda kv: kv[1])
                             if n in adjust.CARD_NAMES) + '）。'
        '推奨の組: ' + ' / '.join('+'.join(s) for s in reference.RECOMMENDED_CARD_SETS
                                 if all(c in adjust.CARD_NAMES for c in s)) + '。'
        '48以上になる分はbotが実行時に外す。',
        '- 基本戦術: 敵将軍が卵持ちのとき、切り札の卵落値 > (敵・味方将軍の最大HP合計 mod 16) なら'
        '敵は卵を落とし、以後召喚を使えなくなる。卵落値: '
        + '、'.join(f'{n}={v}' for n, v in sorted(reference.EGG_DROP_VALUES.items(),
                                                  key=lambda kv: (-kv[1], kv[0]))) + '。'
        '将軍を倒し切れない相手や召喚が脅威の場面では、会戦する将軍の最大HP合計から余りを計算し、'
        '卵落値が上回る札を携行するとよい。開戦時HPは負傷していることがあるため使わず、'
        '「直近の実績」の battle_start にある ally_max_hp / enemy_max_hp（固定最大HPの判明分）で計算すること。',
        '- 基本戦術: 城レベルが高いほど防衛側のエッグモンスターの防御・速さと防衛将軍の突撃速度が上がる'
        '（ボス城は補正なし）。定員は城Lv−1で、防衛側は将軍が倒されるたびに城レベルが1下がる。',
        '- after は出撃の前に満たすべき状態で、null / ["captured", 城名] / ["all_captured"] のいずれか。'
        '["captured", X] は「すでにXを奪取済み」の時だけ出撃する条件なので、'
        'target が X の指示（攻略・奪回）に付けると条件は指示自身の結果待ちになり永遠に出撃できない。'
        'いま奪う城の指示には必ず after: null を使うこと。',
        '- source は将軍を出す自軍の城。target は攻める城。general は将軍名。',
        '- general は「駐留（garrison）」でその source にいると記録された将軍にすること。未記録・不明の将軍名を仮定して出撃計画を作らない。'
        '別の城にいると記録された将軍・進軍中（en_route）の将軍・失った城（lost）からの出撃は実行できず破棄される。'
        '駐留が記録されていない城は将軍不明として扱う。',
        '- 主人公（どうし）は出撃させない。general に どうし を選ばず、'
        '主人公の城から出す場合も他の駐留将軍を general にすること。'
        '代役の名前を推測せず、その城に記録された将軍がいなければその指示自体を出さない。',
        '- 出力はJSONオブジェクト1つだけ。説明文やコードフェンスは不要。',
        '',
        '## 基準チャート（参考。書き換え不可）',
        json.dumps({'orders': base}, ensure_ascii=False),
        '',
        '## 現在の状況',
        json.dumps({k: request.get(k) for k in adjust.REQUEST_FIELDS if k != 'request_id'},
                   ensure_ascii=False),
        '',
        '## 直近の実績',
        json.dumps(results, ensure_ascii=False),
        '',
        '## 出力例（形式のみ）',
        json.dumps(example, ensure_ascii=False),
    ])


def parse_output(text: str, request: dict, agent: str) -> dict:
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end <= start:
        raise ValueError('no json object')
    doc = json.loads(text[start:end + 1])
    if not isinstance(doc, dict):
        raise ValueError('not an object')
    # Identity fields come from the request, never from the model.
    doc.update(schema=adjust.SCHEMA, chapter=request['chapter'], request_id=request['request_id'],
               source=f'llm:{agent}'[:40], generated_at=time.time())
    if isinstance(doc.get('reason'), str):
        doc['reason'] = doc['reason'][:200]
    for order in doc.get('orders') or ():
        if isinstance(order, dict) and isinstance(order.get('note'), str):
            order['note'] = order['note'][:adjust.MAX_NOTE]
    return doc


def valid_chart_candidate_text(text: str, request: dict) -> bool:
    """Whether one candidate is a complete chart valid for this request."""
    try:
        doc = parse_output(text, request, 'candidate')
        normalized = adjust.validate(doc)
    except (TypeError, ValueError, KeyError, json.JSONDecodeError):
        return False
    return any(not adjust.startable(order, request) for order in normalized['orders'])


def _default_generate(g, cfg, prompt: str, validator=None) -> tuple[str, str]:
    from .ai_generate import run_prompt
    # A non-empty agents chain in the game config is the billed-run consent.
    env = {**os.environ, 'DOCICH_ALLOW_REAL_AI': '1'}
    result = run_prompt(g, label=LABEL, agents=cfg['agents'], prompt_text=prompt,
                        timeout=cfg['timeout_s'], timeout_sec=float(cfg['timeout_s'] + 30), env=env,
                        validator=validator)
    if result.returncode != 0 or not result.output.strip():
        raise RuntimeError(f"rc-{result.returncode}:{result.failure_kind or 'empty'}")
    return result.output, result.last_agent


def _now() -> float:
    return time.time()


def _invalid_detail(exc: ValueError) -> str:
    """Fixed classification of a rejected answer: the validator's own message
    (``hanjuku_chart_adjust`` raises constant strings), ``json_decode`` for a
    malformed JSON body (its message carries positions, not words), otherwise
    ``value_error``. Model text never reaches the history."""
    if isinstance(exc, json.JSONDecodeError):
        return 'json_decode'
    message = str(exc)
    return message if _DETAIL.fullmatch(message) else 'value_error'


def _rate_limited(status: str, detail) -> bool:
    return (status == 'generate_failed' and isinstance(detail, str)
            and detail.rsplit(':', 1)[-1] == RATE_LIMIT_KIND)


def _settle_state(runtime_dir: Path, request: dict, status: str, detail, cooldown_s):
    """Record the outcome on the claim ``consider`` wrote (same lock, same revision)."""
    state = read_record(runtime_dir / STATE) or {}
    if (state.get('request_id') != request.get('request_id')
            or state.get('request_digest') != request.get('request_digest')):
        return
    now = _now()
    state.update(last_status=status, last_detail=detail, last_at=now)
    if cooldown_s is not None:
        # g1075 07:09 JST (#2936): after one rate-limited call the next two
        # observations re-claimed the request and failed in 5 ms each, spending
        # the revision's attempts on a provider that had just said no.
        state['attempts'] = max(0, int(state.get('attempts') or 0) - 1)
        state['rate_limited'] = int(state.get('rate_limited') or 0) + 1
        state['cooldown_until'] = now + cooldown_s
    atomic_write_json(runtime_dir / STATE, state)


def _run(g, runtime_dir: Path, request: dict, cfg, generate, lock_fd=None):
    """Generate once. ``lock_fd`` (the claimed worker lock) is released only
    after the answer is saved and logged, so no other observer process can
    start a second generation for this runtime meanwhile."""
    status, detail = 'saved', None
    detail_orders = None
    started = time.monotonic()
    try:
        prompt = build_prompt(request, _recent_results(runtime_dir))
        if generate is _default_generate:
            output, agent = generate(
                g, cfg, prompt,
                validator=lambda text: valid_chart_candidate_text(text, request))
        else:
            output, agent = generate(g, cfg, prompt)
        current = read_record(runtime_dir / adjust.REQUEST_FILE) or {}
        if (current.get('request_id') != request['request_id']
                or current.get('request_digest') != request.get('request_digest')):
            # The payload revision changed while generating: the answer may
            # plan from stock/garrison facts that are no longer current.
            status = 'superseded'
        else:
            doc = parse_output(output, request, agent or 'unknown')
            try:
                adjust.save(runtime_dir, doc, request)
            except ValueError:
                # Keep the rejected order steps for diagnosis: the fixed
                # `invalid_output` detail never carries the offending names.
                detail_orders = [{'step': o.get('step'), 'source': o.get('source'),
                                  'target': o.get('target')}
                                 for o in (doc.get('orders') or [])[:8]
                                 if isinstance(o, dict)] or None
                raise
    except ValueError as exc:
        status, detail = 'invalid_output', _invalid_detail(exc)
    except RuntimeError as exc:
        # Failure kinds are dispatcher classifications, never provider text.
        status, detail = 'generate_failed', str(exc)[:80]
    except Exception as exc:
        status, detail = 'worker_error', type(exc).__name__
    finally:
        _busy.clear()
    cooldown_s = cfg.get('rate_limit_cooldown_s', 300) if _rate_limited(status, detail) else None
    try:
        _settle_state(runtime_dir, request, status, detail, cooldown_s)
    except Exception:
        pass
    try:
        append_log(runtime_dir, adjust.HISTORY_LOG, {
            'event': 'adjust_worker', 'at': time.time(), 'status': status, 'detail': detail,
            'request_id': request.get('request_id'),
            'elapsed_s': round(time.monotonic() - started, 3),
            **({'rejected_orders': detail_orders} if detail_orders else {}),
            **({'cooldown_s': cooldown_s} if cooldown_s is not None else {}),
            **{k: request.get(k) for k in ('game', 'runtime_id', 'generation', 'lease_id')}})
    except Exception:
        pass
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


def consider(g, game, runtime_dir: Path, *, terminal=False, generate=None, background=True):
    """Claim the latest request and start at most one generation. Never blocks input."""
    runtime_dir = Path(runtime_dir)
    request = read_record(runtime_dir / adjust.REQUEST_FILE)
    if terminal or not request or not isinstance(request.get('request_id'), str):
        return None
    # The parent TOML is read only for an actual adjustment request, not on
    # every gameplay observation.
    from .llm.toml_reference import load_chain_document
    cfg = adjust.game_settings(
        game, chain_doc=load_chain_document(getattr(g, 'config_path', None)))
    if not cfg['enabled']:
        return None
    # A payload published before the castle-label rename still names the old
    # home castle; the prompt and its validation use the current chart labels.
    chart.migrate_legacy_labels(request)
    lock_path = runtime_dir / LOCK
    if lock_path.is_symlink():
        return None
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    owned = True                 # this frame owns fd until handed to a generation
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None
        if _busy.is_set():
            return None
        adjusted = adjust.load(runtime_dir)
        if (adjusted and adjusted['request_id'] == request['request_id']
                and adjusted.get('request_digest') == request.get('request_digest')):
            return None
        state = read_record(runtime_dir / STATE) or {}
        cooldown_until = state.get('cooldown_until')
        if type(cooldown_until) in (int, float) and _now() < cooldown_until:
            # The provider said rate_limit: a new payload revision does not
            # make it answer sooner, so every revision waits for the cooldown.
            return None
        same_revision = (state.get('request_id') == request['request_id']
                         and state.get('request_digest') == request.get('request_digest'))
        attempts = int(state.get('attempts') or 0) if same_revision else 0
        rate_limited = int(state.get('rate_limited') or 0) if same_revision else 0
        if attempts >= cfg['max_attempts'] or rate_limited >= RATE_LIMIT_RETRY_LIMIT:
            return None
        atomic_write_json(runtime_dir / STATE, {'request_id': request['request_id'],
                                                'request_digest': request.get('request_digest'),
                                                'attempts': attempts + 1, 'rate_limited': rate_limited,
                                                'at': time.time()})
        _busy.set()
        generate = generate or _default_generate
        owned = False
        if not background:
            _run(g, runtime_dir, request, cfg, generate, fd)
            return request['request_id']
        try:
            # The thread inherits the locked fd and releases it when done.
            threading.Thread(target=_run, args=(g, runtime_dir, request, cfg, generate, fd),
                             daemon=True, name='hanjuku-chart-adjust').start()
        except Exception:
            owned = True
            _busy.clear()
            return None
        return request['request_id']
    finally:
        if owned:
            os.close(fd)
