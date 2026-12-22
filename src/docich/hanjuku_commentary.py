"""Situation-grounded Japanese commentary for Hanjuku decision records.

Deterministic: each line is composed only from fields the policy recorded
from the screen (names, castles, HP, gold, cards, chart step and reason).
When a record carries no verified situation the line is ``None`` and the
candidate is logged as 状況判定保留; nothing is invented to fill silence.
No model or network is used. Delivery is owned by ``hanjuku_narration``.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

COMMENTARY_VERSION = "hanjuku-commentary-v6-clear-reflection"

_STEP_LABEL = {
    '1-A1': '主人公の初手', '1-V1': 'ヴィーナスの初手', '1-C1': 'ココットの初手',
    '1-A2': '主人公の二手目', '1-V2': 'ヴィーナスの二手目', '1-C2': 'ココットの二手目',
    '1-A3': '主人公の合流', '1-B1': 'ボス戦',
}


def _cards(cards):
    return '、'.join(cards) if cards else '切り札なし'


# These records are emitted while choosing actions, before input delivery.
# They must remain intentions, never receipts of a completed game operation.
PLANNED = frozenset({
    'name_confirm', 'order_start', 'order_retry', 'order_source_changed',
    'order_substitute', 'battle_survival', 'battle_card', 'month_plan', 'buy',
    'soldier_refill', 'prompt', 'gift', 'egg_battle', 'independent_menu',
    'chart_adjust_request', 'chart_interim_order', 'chart_interim_hold',
    'boss_last_general_order',
})


def evidence_kind(record):
    return 'plan' if record.get('decision') in PLANNED else 'observation'


def compose(rec: dict) -> tuple[str, str | None]:
    """Return (semantic key, text or None). None means 状況判定保留."""
    kind = rec.get('decision')
    step = rec.get('chart_step')
    label = _STEP_LABEL.get(step, 'チャート外')
    if kind == 'name_confirm':
        return 'name', '主人公の名前を「どうし」と入力して、冒険を始めます。'
    if kind == 'order_start':
        if rec.get('roster_probe') is True:
            # Read-only check of a castle recorded with one general: this is
            # not a sortie, so it must not be announced as an attack plan.
            return (f'order_probe:{step}',
                    f"{rec['source']}城の将軍一覧を読んで、増援が着いているか確認します。")
        from .hanjuku_chart import HERO
        if rec.get('general') == HERO:
            # Owner 2026-11-08: 主人公はアルマムーンから動かない。Deploy answers a
            # hero-led order with a companion picked from the live list, and a
            # boss order may change its source too, so announcing the hero (or
            # his castle) as this sortie's actor is a plan nobody executes.
            return (f'order_hero:{step}',
                    f"主人公は動かさず、{rec['target']}城へは代わりの将軍を向かわせる計画です。"
                    f"持たせる切り札は{_cards(rec.get('cards'))}です。")
        return (f'order:{step}',
                f"出撃準備の予定です。{rec['general']}将軍を{rec['source']}から{rec['target']}城へ向かわせる計画です。"
                f"持たせる切り札は{_cards(rec.get('cards'))}です。")
    if kind == 'order_launched':
        return f'launch:{step}', f"{rec['general']}将軍、{rec['target']}城へ出撃しました。"
    if kind == 'order_launched_unconfirmed':
        return f'launch_unconfirmed:{step}', f"{rec['general']}将軍の出撃先選択が中断されました。出撃の成否と行き先を確認します。"
    if kind == 'order_retry':
        if rec.get('strategy_variant') == 'retry_chart_boss_kit':
            return f'retry:{step}', 'ボス戦に敗れたので、待機将軍とチャートの切り札を確認して再攻撃を準備します。'
        return (f'retry:{step}',
                'チャートどおりの白兵では負けたので、今度は開幕にイッテツーンを2枚使う作戦で同じ城へ攻め直します。')
    if kind == 'order_source_changed':
        return f'source:{step}', '出撃予定の城に将軍が見当たらないので、本城から出し直します。'
    if kind == 'hero_priority_selected':
        return f'hero_priority:{step}', f"主人公の危険を避けるため、実一覧で確認した{rec['general']}将軍を先発にします。"
    if kind == 'order_substitute':
        return f'substitute:{step}', f"予定の将軍がいないので、{rec.get('observed_metric', ['別の将軍'])[0]}将軍を代わりに向かわせます。"
    if kind == 'attack_observed':
        return (f"attack:{rec.get('castle')}:{rec.get('general')}",
                f"{rec['general']}将軍が{rec['castle']}城に乗り込みました。")
    if kind == 'defense_observed':
        return f"defense:{rec.get('castle')}", f"{rec['castle']}城が攻め込まれています。迎え撃ちます。"
    if kind == 'battle_start':
        ally_hp, enemy_hp = rec.get('ally_hp'), rec.get('enemy_hp')
        key = f"battle:{rec.get('enemy')}:{rec.get('ally')}"
        if any(type(hp) is not int or hp < 0 for hp in (ally_hp, enemy_hp)):
            return key, None  # candidate writer records 状況判定保留
        plan = rec.get('planned_cards') or []
        if plan:
            tail = ('体力は互角です。' if ally_hp == enemy_hp else '')
            prefix = ('再攻撃の作戦として' if rec.get('strategy_variant') == 'retry_with_opening_cards'
                      else 'チャートの予定どおり')
            tail += f"{prefix}{'、'.join(plan)}を使う予定です。"
        elif ally_hp < enemy_hp:
            tail = '体力では負けているので、苦しい白兵戦になりそうです。'
        elif ally_hp > enemy_hp:
            tail = '体力で上回っています。状況を見て使える手を選びます。'
        else:
            tail = '体力は互角です。状況を見て使える手を選びます。'
        return (key,
                f"{rec['ally']}対{rec['enemy']}、戦闘開始時の体力は{ally_hp}対{enemy_hp}。{tail}")
    if kind == 'battle_survival':
        hp = (rec.get('observed_metric') or {}).get('ally_hp')
        return f'survival:{step}', f'体力が{hp}まで減ったので、切り札とたまごを確認して使える手を選びます。'
    if kind == 'battle_card':
        reason = rec.get('reason') or ''
        if '開幕' in reason:
            why = f"開幕に{rec['card']}を使う予定です。"
        elif 'ぶつかり' in reason:
            why = f"一度ぶつかって敵の体力が{rec['enemy_hp']}になったので、{rec['card']}を使う予定です。"
        else:
            why = f"敵の{rec['enemy']}の体力が{rec['enemy_hp']}まで下がったので、{rec['card']}を使う予定です。"
        return f"card:{rec.get('card')}:{rec.get('enemy')}", why
    if kind == 'battle_egg_dropped':
        return (f"egg_dropped:{rec.get('enemy')}:{rec.get('card')}",
                f"{rec['enemy']}が{rec['card']}で卵を落としたので、"
                f"以後の召喚は使えません。ぶつかり合いで前へ押します。")
    if kind == 'battle_result':
        outcome = rec.get('outcome')
        ally, enemy = rec.get('ally'), rec.get('enemy')
        if outcome == 'win':
            # HP battle outcome is not a receipt for final castle ownership.
            return f'result:{ally}:{enemy}:win', f'{ally}将軍が{enemy}に勝ちました。'
        if outcome == 'loss':
            return f'result:{ally}:{enemy}:loss', f'{ally}将軍は{enemy}に敗れました。'
        return 'result:held', None
    if kind == 'month_plan':
        plan = rec.get('plan') or {}
        cards = '、'.join(f'{n}{q}個' for n, q in plan.get('cards', []))
        soldiers = plan.get('soldiers')
        text = f"{rec['month'].replace('-', '年')}月、所持金は{rec['gold']}ゴールドです。"
        deviation = rec.get('deviation_reason') or ''
        shortfall = re.search(r'チャート想定(\d+)G', deviation)
        if deviation == 'chart_month_uncovered':
            text += '今月はチャートの購入予定がないので、'
        elif shortfall:
            text += f"チャート想定の{shortfall.group(1)}ゴールドに届かないので、優先順で買える分を買います。"
        elif deviation:
            text += 'チャートの予定と条件が異なるため、買える範囲で進めます。'
        text += f'購入予定は{cards}です。' if cards else '切り札の購入はありません。'
        if type(soldiers) is int and soldiers > 0:
            # A plan made before this month's count is read (Issue #2366).
            text += f'兵士を{soldiers}人補充する予定です。'
        return f"plan:{rec['month']}", text
    if kind == 'buy':
        return f"buy:{rec.get('card')}:{rec.get('qty')}", f"{rec['card']}を{rec['qty']}個購入する予定です。決定操作を進めます。"
    if kind == 'soldier_refill':
        return 'soldiers', f"兵士を{rec['qty']}人補充します。"
    if kind == 'soldier_refill_outcome':
        # Closes an announced refill that was never paid; never a purchase.
        metric = rec.get('observed_metric') or {}
        ending = {'cancelled': '確認の途中で別の画面に移ったため、今月は中止しました。',
                  'unverified': '人数や支払いを画面で確認できなかったため、補充できたとは扱いません。',
                  'attempt_limit': '補充の画面が決められた回数のうちに開かなかったため、今月は打ち切りました。',
                  }.get(rec.get('resulting_event'))
        planned = metric.get('planned')
        if ending is None or type(planned) is not int or planned <= 0:
            return 'soldiers_outcome', None
        return 'soldiers_outcome', f'予定していた兵士の補充は、{ending}'
    if kind == 'poor_harvest':
        return 'harvest', '凶作です。チャートならリセットする場面ですが、このまま進めます。'
    if kind == 'prompt' and rec.get('strategy_variant') == 'accept_duel':
        return 'duel', '一騎打ちを受ける操作を選びます。成立後は青ゲージを使う予定です。'
    if kind == 'egg_battle':
        metric = rec.get('observed_metric') or {}
        egg_need = metric.get('egg_need')
        if isinstance(egg_need, dict) and egg_need.get('rule') == 'melee_only_summon':
            monster = egg_need.get('enemy_monster') or 'ゾンビ'
            return 'egg', f'敵の召喚獣は{monster}なので、たまごを使わず白兵で対処します。'
        if rec.get('strategy_variant') == 'egg_battle_use_egg':
            return 'egg', '敵が卵で召喚獣を呼び出しました。こちらもたまごで応戦します。'
        return 'egg', '敵が卵で召喚獣を呼び出しました。コマンドはこうげきで応戦します。'
    if kind == 'independent_menu':
        action = (rec.get('strategy_variant') or '').removeprefix('independent_')
        if action == 'use_egg':
            return 'independent_menu', 'チャートに指示がないので、状況判断でたまごを使います。'
        if rec.get('source_pattern') == '③' or rec.get('observed_metric', {}).get('source_pattern') == '③':
            return 'independent_menu', 'チャートに指示がないので、原典の戦術③どおり白兵を続けます。'
        return 'independent_menu', 'チャートに指示がないので、状況判断で白兵を続けます。'
    if kind == 'gift':
        return 'gift', f"おねだりです。チャートならリセットですが、一番安い{rec['item']}を{rec['price']}ゴールドで買って済ませます。"
    if kind == 'prompt' and rec.get('strategy_variant') == 'decline_extra_gift':
        return 'gift_extra', '追加のおねだりは、月一の買い物に備えて断ります。'
    if kind == 'prompt' and (rec.get('strategy_variant') or '').startswith('summer_bonus_'):
        variant = rec['strategy_variant']
        metric = rec.get('observed_metric') or {}
        if variant == 'summer_bonus_no_cursor':
            return 'summer_bonus', '夏バテのイベントです。選択位置が読めないため、上へ動かして再確認します。'
        option = '兵士半減のバカンス' if variant == 'summer_bonus_vacation' else 'お金半減のボーナス'
        if metric.get('selection') == 'random':
            return 'summer_bonus', f'夏バテのイベントです。{option}を選びます。'
        return ('summer_bonus',
                f'夏バテのイベントです。兵士{metric.get("soldiers")}人と所持金{metric.get("gold")}Gを比べて、'
                f'損失の小さい{option}を選びます。')
    if kind == 'situation_held':
        return 'held', None
    if kind == 'chart_adjust_request':
        reason = rec.get('off_chart_reason') or ''
        why = {'orders_locked': '次の指示が未達で出撃待ち',
               'orders_exhausted': '出撃可能な指示が尽きた',
               'chart_unavailable': '基準チャートが使えない'}.get(reason, '出撃可能な指示がない')
        return 'chart_adjust_request', f'{why}ので、AIに新しい攻略チャートを作らせています。'
    if kind == 'chart_adjust_applied':
        digest = rec.get('order_digest') or []
        heads = [f"{d['source']}の一覧確認" if d.get('roster_probe')
                 else f"{d['general']}→{d['target']}" for d in digest
                 if isinstance(d, dict) and d.get('general') and d.get('target')]
        if not heads:
            steps = rec.get('local_steps') or rec.get('steps') or []
            return 'chart_adjust_applied', f'AIの調整チャートを採用。指示は{len(steps)}手です。'
        if len(heads) > 3:
            return 'chart_adjust_applied', f"AIの調整チャートを採用。{'、'.join(heads[:3])}など{len(heads)}手。"
        return 'chart_adjust_applied', f"AIの調整チャートを採用。{'、'.join(heads)}。"
    if kind == 'chart_interim_order':
        conf = rec.get('confidence')
        conf_s = f'確信度{conf:.2f}。' if type(conf) in (int, float) else ''
        stem, polite, plain = {
            'retake': (f"奪われた{rec['target']}を白兵で奪い", '返します', '返す'),
            'move': (f"{rec.get('source')}から空の{rec['target']}へ", '移ります', '移る'),
        }.get(rec.get('purpose'), (f"{rec['target']}を白兵で", '攻めます', '攻める'))
        if rec.get('strategy_variant') in ('chart_interim_fallback', 'chart_interim_mechanical'):
            return (f"jev_interim:{rec.get('target')}",
                    f"調整チャートを待つ間、{rec['general']}が{stem}{polite}。")
        return (f"jev_interim:{rec.get('target')}",
                f"JEVは調整チャートを待つ間、{rec['general']}が{stem}{plain}と判断しました。{conf_s}")
    if kind == 'castle_owned_observed':
        return f"owned:{rec.get('castle')}", f"{rec.get('castle')}が自軍の城になっているのを確認しました。"
    if kind == 'castle_lost_observed':
        return f"lost:{rec.get('castle')}", f"{rec.get('castle')}が敵の城になっているのを確認しました。"
    if kind == 'chart_interim_hold':
        # Only when there is literally nothing left to retake, attack or staff.
        return 'jev_interim_hold', '動かせる将軍と攻め先が無いため、調整チャートを待っています。'
    if kind == 'boss_last_general_order':
        return (f'boss_last_general:{step}',
                f"全城を実測しても予備の将軍が残らないため、ボス追跡のために"
                f"{rec.get('source')}の最後の1将軍{rec['general']}を出します。")
    if kind == 'battle_okunote_risk_accepted':
        metric = rec.get('observed_metric') or {}
        hp = metric.get('ally_hp')
        safe = metric.get('safe_candidates')
        hp_s = f'味方HP{hp}' if type(hp) is int else '味方HPは読めず'
        safe_s = f'安全候補{len(safe)}体' if isinstance(safe, list) and safe else '安全候補あり'
        return 'battle_okunote_risk_accepted', f'{hp_s}、{safe_s}を観測したため、おくのてを開きます。'
    return f'other:{kind}', None


# Decisions worth speaking. Menu steps and waits are logged, not narrated.
SPOKEN = frozenset({
    'name_confirm', 'order_start', 'order_retry', 'order_source_changed', 'attack_observed',
    'order_launched_unconfirmed', 'defense_observed', 'battle_start', 'battle_survival', 'battle_card',
    'battle_egg_dropped', 'battle_result', 'month_plan', 'poor_harvest',
    'prompt', 'situation_held', 'gift', 'egg_battle', 'order_substitute', 'independent_menu',
    'chart_adjust_request', 'chart_adjust_applied', 'chart_interim_order', 'chart_interim_hold',
    'boss_last_general_order',
    'castle_lost_observed', 'castle_owned_observed', 'soldier_refill_outcome',
    'battle_rescue_rearmed', 'battle_okunote_risk_accepted'})


# ---------------------------------------------------------------- game over
_MAX_DECISIONS = 200000


def _decisions(runtime_dir):
    # append_log rotates the active file into .previous before opening a new
    # active file. Read in that same order so a terminal story does not put
    # the latest run segment before its earlier events.
    for name in ('hanjuku_decisions.previous.jsonl', 'hanjuku_decisions.jsonl'):
        path = Path(runtime_dir) / name
        if not path.exists() or path.is_symlink():
            continue
        with path.open(encoding='utf-8', errors='ignore') as stream:
            for index, line in enumerate(stream):
                if index >= _MAX_DECISIONS:
                    break
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and item.get('event') == 'decision':
                    yield item


def _story_label(value):
    """A short, single-line label copied from a decision record."""
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())
    if not value or len(value) > 48 or any(ord(char) < 32 for char in value):
        return None
    return value


def _battle_result_sentence(rec):
    result = {'win': '勝利', 'loss': '敗北'}.get(rec.get('outcome'))
    enemy = _story_label(rec.get('enemy'))
    castle = _story_label(rec.get('castle'))
    if result is None:
        return None
    opponent = f'{enemy}との' if enemy else ''
    place = f'{castle}城で' if castle else ''
    # A battle win is not evidence that a castle changed hands. Ownership is
    # described separately from this battle-only record.
    return f'{place}{opponent}戦闘は{result}と記録されています。'


def _ownership_events(rec):
    kind = rec.get('decision')
    events = rec.get('resulting_event')
    if isinstance(events, str):
        events = [events]
    if not isinstance(events, list):
        events = []
    if kind == 'castle_owned_observed' and not events:
        events = [f"captured:{rec.get('castle', '')}"]
    elif kind == 'castle_lost_observed' and not events:
        events = [f"lost:{rec.get('castle', '')}"]
    for event in events:
        if not isinstance(event, str):
            continue
        event_type, sep, castle = event.partition(':')
        label = _story_label(castle)
        if not sep or not label or event_type not in {'captured', 'lost'}:
            continue
        if kind == 'castle_lost_observed' or event_type == 'lost':
            yield ('lost', label)
        else:
            yield ('captured', label)


def _battle_story_sentence(rec):
    outcome = rec.get('outcome')
    if outcome not in {'win', 'loss'}:
        return None
    enemy = _story_label(rec.get('enemy'))
    castle = _story_label(rec.get('castle'))
    place = f'{castle}城では' if castle else ''
    opponent = f'{enemy}との戦闘に' if enemy else '戦闘に'
    result = '勝っています' if outcome == 'win' else '敗れています'
    return f'{place}{opponent}{result}。'


_RECAP_TERMINAL_WINDOW_SEC = 300
_RECAP_TERMINAL_TAIL_COUNT = 12
_RECAP_POLICY_MAX_BYTES = 1024 * 1024


def _recap_policy(runtime_dir):
    """The final screen-read policy for terminal evidence; ``{}`` when unsafe."""
    path = Path(runtime_dir) / 'hanjuku_bot.json'
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > _RECAP_POLICY_MAX_BYTES:
            return {}
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    policy = data.get('policy') if isinstance(data, dict) else None
    return policy if isinstance(policy, dict) else {}


def _recap_hero_names(policy):
    names = {'どうし'}
    try:
        from .hanjuku_chart import HERO
        names.add(HERO)
    except Exception:
        pass
    name = policy.get('name')
    if isinstance(name, dict) and name.get('done') is True:
        label = _story_label(name.get('typed') or name.get('target'))
        if label and len(label) <= 8:
            names.add(label)
    for key in ('hero', 'hero_name'):
        label = _story_label(policy.get(key))
        if label and len(label) <= 8:
            names.add(label)
    return names


def _valid_recap_chapter(value):
    return value if type(value) is int and 1 <= value <= 99 else None


def _final_chapter_entries(records):
    chapters = [_valid_recap_chapter(rec.get('chapter')) for rec in records]
    final = max((chapter for chapter in chapters if chapter is not None), default=None)
    if final is None:
        return list(enumerate(records)), None
    start = next(index for index, chapter in enumerate(chapters) if chapter == final)
    entries = []
    for index, rec in enumerate(records):
        if index < start:
            continue
        chapter = _valid_recap_chapter(rec.get('chapter'))
        if chapter is not None and chapter != final:
            continue
        entries.append((index, rec))
    return entries, final


def _recap_event_at(rec):
    at = rec.get('at')
    return at if type(at) in (int, float) and not isinstance(at, bool) and math.isfinite(at) else None


def _terminal_window_entries(entries):
    timed = []
    for position, (index, rec) in enumerate(entries):
        at = _recap_event_at(rec)
        if at is not None:
            timed.append((position, at))
    if timed:
        end = max(at for _position, at in timed)
        recent_positions = [position for position, at in timed
                            if 0 <= end - at <= _RECAP_TERMINAL_WINDOW_SEC]
        if not recent_positions:
            return []
        # Untimed rows after the first recent timed row are ordered evidence
        # from the same terminal window, so keep them rather than dropping
        # chapterless records merely because older fixtures did not persist `at`.
        return entries[min(recent_positions):]
    return entries[-_RECAP_TERMINAL_TAIL_COUNT:]


def _battle_names(rec):
    return _story_label(rec.get('ally')), _story_label(rec.get('enemy'))


def _battle_involves_hero(rec, hero_names):
    ally, enemy = _battle_names(rec)
    return ally in hero_names or enemy in hero_names


def _same_recap_battle(left, right):
    return _battle_names(left) == _battle_names(right) and all(_battle_names(left))


def _hero_terminal_sentences(entries, all_entries, hero_names):
    for index, rec in reversed(entries):
        if (rec.get('decision') == 'battle_result' and rec.get('outcome') == 'loss'
                and _battle_involves_hero(rec, hero_names)):
            ally, enemy = _battle_names(rec)
            actor = f'{ally}将軍' if ally else '主人公'
            opponent = f'{enemy}との' if enemy else ''
            return (
                f'終了直前には、{actor}が{opponent}戦闘に敗れたと記録されています。'
                'この主人公戦の敗北が今回の直接の敗因です。'
                '次回は主人公戦の開始時体力と切り札・たまごの選択を見直します。'
            )
    for index, rec in reversed(entries):
        if rec.get('decision') != 'battle_start' or not _battle_involves_hero(rec, hero_names):
            continue
        resolved = any(
            later_index > index and later.get('decision') == 'battle_result'
            and _same_recap_battle(rec, later)
            for later_index, later in all_entries
        )
        if resolved:
            continue
        ally, enemy = _battle_names(rec)
        actor = f'{ally}将軍' if ally else '主人公'
        opponent = f'と{enemy}' if enemy else ''
        return (
            f'終了直前には、{actor}{opponent}の戦闘開始が記録され、'
            '結果が残らないまま終了しました。敗北と断定はできませんが、'
            'この戦闘が直接の敗因候補です。'
            '次回は主人公を危険な戦闘へ残さない撤退判断を優先します。'
        )
    for index, rec in reversed(entries):
        if rec.get('decision') != 'defense_observed':
            continue
        resolved = any(
            later_index > index and later.get('decision') == 'battle_result'
            for later_index, later in all_entries
        )
        if resolved:
            continue
        castle = _story_label(rec.get('castle'))
        place = f'{castle}城' if castle else '自軍の城'
        return (
            f'終了直前には{place}が攻め込まれたことが記録され、'
            '結果が残らないまま終了しました。陥落や敗北と断定はできませんが、'
            'この防戦が直接の敗因候補です。'
            '次回は終了直前の守備配置と敵の接近を早めに確認します。'
        )
    return None


def _bot_terminal_sentence(policy, hero_names):
    battle = policy.get('battle')
    if isinstance(battle, dict):
        ally, enemy = _battle_names(battle)
        if ally or enemy:
            hero_note = '主人公を含む' if ally in hero_names or enemy in hero_names else ''
            pair = f'味方「{ally}」' if ally else '味方'
            if enemy:
                pair += f'と敵「{enemy}」'
            return (
                f'終了直前の画面状態には{hero_note}{pair}の戦闘情報が残っています。'
                '勝敗は未確認なので敗北と断定はできませんが、この戦闘が直接の敗因候補です。'
                '次回は終了直前の戦闘結果を記録へ残し、危険な接敵を避けます。'
            )
    panel = policy.get('monster_panel')
    if isinstance(panel, dict):
        ally, enemy = _battle_names(panel)
        if ally or enemy:
            pair = f'味方「{ally}」' if ally else '味方'
            if enemy:
                pair += f'と敵「{enemy}」'
            return (
                f'終了直前の画面状態には{pair}の召喚獣戦情報が残っています。'
                '勝敗は未確認なので敗北と断定はできませんが、この戦闘が直接の敗因候補です。'
                '次回は終了直前の戦闘結果を記録へ残し、危険な接敵を避けます。'
            )
    return None


def _terminal_cause_sentence(entries, all_entries, ownership, latest_state, policy):
    hero_names = _recap_hero_names(policy)
    sentence = _hero_terminal_sentences(entries, all_entries, hero_names)
    if sentence:
        return sentence
    sentence = _bot_terminal_sentence(policy, hero_names)
    if sentence:
        return sentence
    for index, event_kind, castle in reversed([
            (index, event_kind, castle)
            for index, event_kind, castle in ownership
            if any(entry_index == index for entry_index, _rec in entries)
    ]):
        if event_kind == 'lost' and latest_state.get(castle) == (index, event_kind, castle):
            return (
                f'終了直前に{castle}城を喪失したことが確認されており、奪回の記録はありません。'
                'この失陥が今回の直接の敗因候補です。'
                '次回は失陥直前の守備配置と敵の接近を優先確認します。'
            )
    for _index, rec in reversed(entries):
        if rec.get('decision') == 'battle_result' and rec.get('outcome') == 'loss':
            ally, enemy = _battle_names(rec)
            actor = f'{ally}将軍' if ally else '味方将軍'
            opponent = f'{enemy}との' if enemy else ''
            return (
                f'終了直前には、{actor}が{opponent}戦闘に敗れたと記録されています。'
                'この敗戦が今回の直接の敗因候補です。'
                '次回はその戦闘の開始時体力と切り札・たまごの選択を見直します。'
            )
    return None


def recap_body(runtime_dir, run_state) -> str:
    """Turn this run's evidence into a short post-game story.

    The recap deliberately separates plans, confirmed actions, battle results,
    and ownership observations.  It explains the most important contrast in
    the run, labels unsupported causality as unknown, and finishes with a
    concrete next-run focus instead of replaying the event log.
    """
    try:
        terminal_reason = (run_state or {}).get('terminal_reason')
    except AttributeError:
        terminal_reason = None

    if terminal_reason == 'game_clear':
        # Owner 2026-12-15: a clear is celebrated, never framed as a loss
        # with a "next time" plan.  This body is the end-of-corner chat line.
        return clear_chat_body(runtime_dir, run_state)

    records = list(_decisions(runtime_dir))
    if not records:
        outcome = {
            'game_over': '今回はゲームオーバーとなりました。',
            'game_clear': '今回はクリアエンディングまで到達しました。',
            'screen_stalled': '今回は画面停止で終了しました。',
            'input_stalled': '今回は入力停滞で終了しました。',
            'manual_saved_stop': '今回はセーブして終了しました。',
            'manual_forced_stop': '今回は強制終了となりました。',
        }.get(terminal_reason, '今回の挑戦は終了しました。')
        return (
            f'{outcome}ただし、確認できる出来事の記録が残っていないため、'
            '何が流れを変えたかは判断できません。'
            '次回は終了直前の戦闘結果と城の保有変化を残し、'
            '敗因を具体的に振り返れるようにします。'
        )

    chapters = [
        rec['chapter'] for rec in records
        if type(rec.get('chapter')) is int and 1 <= rec['chapter'] <= 99
    ]
    months = []
    for rec in records:
        key = rec.get('month') if rec.get('decision') == 'month_seen' else None
        if isinstance(key, str) and re.fullmatch(r'[1-9][0-9]?-(?:[1-9]|1[0-2])', key):
            year, month = key.split('-', 1)
            months.append((int(year), int(month)))

    progress = []
    if chapters:
        progress.append(f'第{max(chapters)}章')
    if months:
        year, month = max(months)
        progress.append(f'{year}年{month}月')

    lead = {
        'game_over': '今回はゲームオーバーとなり、',
        'screen_stalled': '今回は画面停止で終了し、',
        'input_stalled': '今回は入力停滞で終了し、',
        'manual_saved_stop': '今回はセーブして終了し、',
        'manual_forced_stop': '今回は強制終了となり、',
    }.get(terminal_reason, '今回の挑戦は、')
    if progress:
        story = [f"{lead}記録上は{'・'.join(progress)}まで進みました。"]
    elif terminal_reason in {'game_over', 'game_clear', 'screen_stalled', 'input_stalled', 'manual_saved_stop', 'manual_forced_stop'}:
        story = [f'{lead.rstrip("、")}ました。確認できた戦況から振り返ります。']
    else:
        story = ['今回の挑戦を、確認できた戦況から振り返ります。']

    scoped_entries, _final_chapter = _final_chapter_entries(records)

    plans = []
    launches = []
    battles = []
    ownership = []
    for index, rec in scoped_entries:
        kind = rec.get('decision')
        if kind == 'order_start':
            general = _story_label(rec.get('general'))
            target = _story_label(rec.get('target'))
            if general and target:
                plans.append((index, general, target))
        elif kind == 'order_launched':
            general = _story_label(rec.get('general'))
            target = _story_label(rec.get('target'))
            if general and target:
                launches.append((index, general, target))
        elif kind == 'battle_result' and rec.get('outcome') in {'win', 'loss'}:
            battles.append((index, rec))
        if kind in {'castle_owned_observed', 'castle_lost_observed', 'world_map_owners'}:
            for event_kind, castle in _ownership_events(rec):
                ownership.append((index, event_kind, castle))

    # Explain the intended attack and what was actually confirmed. Prefer a
    # launch to the planned target, so a substitute general becomes a useful
    # part of the story rather than an unrelated first/last-event sample.
    plan = next(
        (
            candidate for candidate in reversed(plans)
            if any(
                launch[0] >= candidate[0] and launch[2] == candidate[2]
                for launch in launches
            )
        ),
        plans[-1] if plans else None,
    )
    launch = None
    if plan is not None:
        launch = next(
            (item for item in launches if item[0] >= plan[0] and item[2] == plan[2]),
            None,
        )
    if plan is None and launches:
        launch = launches[0]

    if plan and launch and plan[2] == launch[2]:
        if plan[1] == launch[1]:
            story.append(
                f'作戦では{plan[2]}城への進出を狙い、'
                f'{launch[1]}将軍の出撃までは実行できました。'
            )
        else:
            story.append(
                f'作戦では{plan[1]}将軍を{plan[2]}城へ向かわせる予定でしたが、'
                f'実際には{launch[1]}将軍が同じ{launch[2]}城へ出撃しました。'
            )
    elif launch:
        story.append(
            f'{launch[1]}将軍が{launch[2]}城へ出撃したところまでは確認できました。'
        )
    elif plan:
        story.append(
            f'作戦では{plan[1]}将軍を{plan[2]}城へ向かわせる予定でしたが、'
            'この記録からは出撃完了までは確認できません。'
        )

    latest_state = {}
    for event in ownership:
        latest_state[event[2]] = event
    unresolved_losses = [
        event for event in ownership
        if event[1] == 'lost' and latest_state.get(event[2]) == event
    ]
    recovered_losses = [
        event for event in ownership
        if event[1] == 'lost'
        and latest_state.get(event[2], event)[0] > event[0]
        and latest_state.get(event[2], event)[1] == 'captured'
    ]
    latest_win_entry = next(
        (item for item in reversed(battles) if item[1].get('outcome') == 'win'),
        None,
    )
    latest_win = latest_win_entry[1] if latest_win_entry else None
    latest_battle_loss = next(
        (rec for _i, rec in reversed(battles) if rec.get('outcome') == 'loss'),
        None,
    )
    terminal_entries = _terminal_window_entries(scoped_entries)

    if terminal_reason == 'game_over':
        cause = _terminal_cause_sentence(
            terminal_entries, scoped_entries, ownership, latest_state,
            _recap_policy(runtime_dir),
        )
        if cause:
            story.append(cause)
        else:
            story.append(
                '終了直前の直接の敗因はこの記録からは特定できません。'
                '過去の失陥や古い敗戦を敗因と断定しないため、'
                '次回は終了直前の戦闘結果と城の保有変化を重点的に残します。'
            )
    elif unresolved_losses:
        latest_loss = unresolved_losses[-1]
        lost_castle = latest_loss[2]
        win_sentence = _battle_story_sentence(latest_win) if latest_win else None
        if win_sentence and latest_win_entry and latest_win_entry[0] > latest_loss[0]:
            story.append(
                f'{lost_castle}城の失陥が確認された一方、その後、{win_sentence}'
                '最後に確認できた保有情報で、この拠点の失陥が今回の反省点です。'
            )
        elif win_sentence:
            story.append(
                f'{win_sentence}その一方で{lost_castle}城の失陥も確認されており、'
                '局地戦の勝利と拠点の失陥が両方記録されていることが、'
                '今回の振り返りの焦点です。'
            )
        else:
            story.append(
                f'最後に確認できた保有情報では{lost_castle}城の失陥が記録されており、'
                'その前後の状況を振り返る必要があります。'
            )
        if launches:
            story.append(
                f'ただし、{lost_castle}城の失陥が出撃判断の直接の結果だったかまでは'
                '記録から断定できません。次回は出撃の前後で守備配置と兵力を確認し、'
                '攻撃後も城を維持できる条件を優先します。'
            )
        else:
            story.append(
                '失陥の直接原因までは記録から断定できません。'
                '次回は失陥直前の守備配置・兵力・敵の接近状況を確認し、'
                '失陥までの経緯を絞り込みます。'
            )
    elif recovered_losses:
        lost_castle = recovered_losses[-1][2]
        story.append(
            f'途中で{lost_castle}城を失いましたが、その後の観測では奪回できています。'
            '保有を回復した点は成果ですが、失陥に至る経緯は次回の確認材料です。'
        )
        story.append(
            '次回はその失陥直前の守備配置と出撃判断を見直し、'
            '奪回を前提にしない安定した進軍を狙います。'
        )
    elif latest_battle_loss is not None:
        loss_sentence = _battle_story_sentence(latest_battle_loss)
        if loss_sentence:
            story.append(
                f'{loss_sentence}今回確認できる明確なつまずきはこの戦闘です。'
            )
        story.append(
            '次回はその戦闘の開始時体力と、使える切り札・たまごの選択を見直し、'
            '同じ条件で無理に押し切らない判断を優先します。'
        )
    else:
        if latest_win is not None:
            win_sentence = _battle_story_sentence(latest_win)
            if win_sentence:
                story.append(f'{win_sentence}戦闘で前進できた場面は確認できています。')
        if terminal_reason == 'game_over':
            story.append(
                'ただし、ゲームオーバーへ至った直接の原因はこの記録だけでは特定できません。'
                '次回は終了直前の戦闘結果と城の保有変化を突き合わせ、'
                '戦闘・守備・操作のどこで流れが切れたかを確認します。'
            )
        else:
            story.append(
                '大きな失陥や敗戦はこの記録からは確認できません。'
                '次回は終了直前の盤面変化を重点的に残し、作戦と実行結果を確認します。'
            )

    return ''.join(story)


#: owner 2026-12-15: クリアして「めでたし」になったら、達成感たっぷりに
#: かなり長めの感想を述べる。終了時の音声キュー（TERMINAL_MAX_TEXT と
#: AUDIO_TEXT_LIMIT が 1000 字）を超えると永久に読み上げられないので、
#: 文単位で余裕をもって収める。
CLEAR_REFLECTION_LIMIT = 960
_CLEAR_POLICY_MAX_BYTES = 8 * 1024 * 1024


def _clear_policy(runtime_dir):
    """The bot's screen-read memory for this runtime, or ``{}``."""
    path = Path(runtime_dir) / 'hanjuku_bot.json'
    try:
        if (path.is_symlink() or not path.is_file()
                or path.stat().st_size > _CLEAR_POLICY_MAX_BYTES):
            return {}
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    policy = data.get('policy') if isinstance(data, dict) else None
    return policy if isinstance(policy, dict) else {}


def _clear_hero(policy):
    name = policy.get('name')
    if not isinstance(name, dict) or name.get('done') is not True:
        return None
    label = _story_label(name.get('typed') or name.get('target'))
    return label if label and len(label) <= 8 else None


def _clear_count(policy, key, upper):
    value = policy.get(key)
    if isinstance(value, dict):
        value = value.get('count')
    return value if type(value) is int and 0 <= value <= upper else None


def _clear_cards_total(policy):
    """Total card stock, only when every card kind was actually read."""
    stock = policy.get('card_stock')
    if not isinstance(stock, dict):
        return None
    try:
        from .hanjuku_reference import ALL_CARD_IDS
    except Exception:
        return None
    if not ALL_CARD_IDS or any(type(stock.get(name)) is not int or not 0 <= stock[name] <= 99
                               for name in ALL_CARD_IDS):
        return None
    return sum(stock[name] for name in ALL_CARD_IDS)


def _clear_facts(runtime_dir):
    """Facts for the clear ending, each read from this run's own records.

    The decision log and the bot's screen-read memory are the only sources;
    a fact that cannot be read is ``None`` (or empty) rather than guessed.
    """
    policy = _clear_policy(runtime_dir)
    chapters = []
    months = []
    wins = losses = 0
    win_counts = {}
    last_battle = None
    captured = []
    for rec in _decisions(runtime_dir):
        kind = rec.get('decision')
        chapter = rec.get('chapter')
        if type(chapter) is int and 1 <= chapter <= 99:
            chapters.append(chapter)
        if kind == 'month_seen':
            key = rec.get('month')
            if isinstance(key, str) and re.fullmatch(r'[1-9][0-9]?-(?:[1-9]|1[0-2])', key):
                year, month = key.split('-', 1)
                months.append((int(year), int(month)))
        elif kind == 'battle_result' and rec.get('outcome') in {'win', 'loss'}:
            last_battle = rec
            if rec['outcome'] == 'win':
                wins += 1
                ally = _story_label(rec.get('ally'))
                if ally:
                    win_counts[ally] = win_counts.get(ally, 0) + 1
            else:
                losses += 1
        if kind in {'castle_owned_observed', 'castle_lost_observed', 'world_map_owners'}:
            for event_kind, castle in _ownership_events(rec):
                # 'ボス' is the boss's map label, not a castle name (#7026).
                if event_kind == 'captured' and castle != 'ボス' and castle not in captured:
                    captured.append(castle)

    chapter = policy.get('chapter')
    if not (type(chapter) is int and 1 <= chapter <= 99):
        chapter = max(chapters) if chapters else None
    gold = policy.get('gold')
    return {
        'chapter': chapter,
        'hero': _clear_hero(policy),
        'month': max(months) if months else None,
        'wins': wins,
        'losses': losses,
        'win_counts': win_counts,
        'last_battle': last_battle,
        'captured': captured,
        'generals': _clear_count(policy, 'country_general_count', 99),
        'gold': gold if type(gold) is int and 0 <= gold <= 99999 else None,
        'cards': _clear_cards_total(policy),
    }


def _ending_text_read(run_state) -> bool:
    """False only when the clear was proven by the boss win, not by the text."""
    evidence = run_state.get('clear_ending_evidence') if isinstance(run_state, dict) else None
    return not (isinstance(evidence, dict) and evidence.get('source') == 'final_boss_win')


def clear_chat_body(runtime_dir, run_state=None) -> str:
    """The clear ending's short chat line (the voice gets the long reflection)."""
    facts = _clear_facts(runtime_dir)
    reach = f'第{facts["chapter"]}話まで' if facts['chapter'] else '最後まで'
    seen = '「めでたし　めでたし」のクリアエンディングに到達' if _ending_text_read(run_state) else 'ゲームクリアを達成'
    text = f'半熟英雄、{reach}勝ち抜き、{seen}しました！'
    if facts['hero'] and facts['month']:
        year, month = facts['month']
        text += f'主人公「{facts["hero"]}」の遠征は、ゲームの暦で{year}年{month}月まで続きました。'
    return text + '最後まで応援してくださった皆さん、本当にありがとうございました！'


def clear_reflection_body(runtime_dir, run_state=None) -> str:
    """A long, celebratory reflection for the clear ending.

    Every name and number comes from ``_clear_facts``.  Optional sentences are
    dropped (lowest value first) to stay within ``CLEAR_REFLECTION_LIMIT``.
    """
    facts = _clear_facts(runtime_dir)
    chapter, hero = facts['chapter'], facts['hero']
    months = [facts['month']] if facts['month'] else []
    wins, losses = facts['wins'], facts['losses']
    win_counts, last_battle = facts['win_counts'], facts['last_battle']
    captured = facts['captured']
    generals, gold, cards = facts['generals'], facts['gold'], facts['cards']

    # (sentence, drop priority): 0 is never dropped; a higher number is
    # dropped first when the reflection would exceed the audio limit.
    parts = [('やりました！ついに、ついに画面に「めでたし　めでたし」の文字が現れました！'
              if _ending_text_read(run_state) else
              'やりました！ついに、ついに最後のボスを打ち倒しました！', 0)]
    if chapter:
        parts.append((f'半熟英雄、第{chapter}話まですべての戦いを勝ち抜き、'
                      '見事クリアエンディングに到達です！', 0))
    else:
        parts.append(('半熟英雄、最後の戦いまで勝ち抜き、見事クリアエンディングに到達です！', 0))
    parts.append(('司令部一同、そして最後まで見届けてくださった視聴者の皆さん、'
                  '本当に、本当におめでとうございます！', 0))
    if _ending_text_read(run_state):
        parts.append(('エンディングの一文字一文字を、司令部は万感の思いで見つめておりました。', 6))
    if hero and months:
        year, month = max(months)
        parts.append((f'主人公「{hero}」の遠征は、ゲームの暦で{year}年{month}月にまで及びました。', 3))
    elif hero:
        parts.append((f'主人公「{hero}」の遠征は、長い長い道のりでした。', 3))
    elif months:
        year, month = max(months)
        parts.append((f'この遠征は、ゲームの暦で{year}年{month}月にまで及びました。', 3))
    parts.append(('振り返れば、決して平坦な道ではありませんでした。'
                  '城を奪われては取り返し、倒れた将軍の穴を新しい仲間で埋め、'
                  '卵から呼び出す怪物と切り札をやりくりしながら、'
                  '一歩ずつ前線を押し上げてきました。', 0))
    parts.append(('切り札一枚、卵ひとつの使いどころに、司令部は何度も頭を抱えたものです。', 5))
    parts.append(('思うように進めない日もありましたが、司令部は最後まで歩みを止めず、'
                  'とうとう最後の城までたどり着いたのです。', 5))
    if wins + losses:
        streak = '負けなしの快進撃です。' if not losses else '苦しい戦いも勝ちで塗り替えてきました。'
        parts.append((f'最終盤の記録に残る戦闘だけでも{wins}勝{losses}敗。{streak}', 2))
    leaders = sorted(win_counts.items(), key=lambda item: -item[1])[:3]
    if leaders:
        first, first_wins = leaders[0]
        others = '、'.join(f'{name}将軍' for name, _ in leaders[1:])
        tail = f'をはじめ、{others}' if others else ''
        parts.append((f'なかでも{first}将軍の{first_wins}勝{tail}の奮戦は見事でした。', 2))
    if last_battle is not None and last_battle.get('outcome') == 'win':
        ally = _story_label(last_battle.get('ally'))
        enemy = _story_label(last_battle.get('enemy'))
        if ally and enemy:
            parts.append((f'記録に残る最後の戦いでは、{ally}将軍が{enemy}を打ち破っています。'
                          'その先に待っていたのが、このエンディングでした。', 4))
    if captured:
        parts.append((f'この間にも{len(captured)}つの城を新たに手中に収めました。', 7))
    army = []
    if generals:
        army.append(f'将軍{generals}人が健在')
    if gold is not None:
        army.append(f'資金は{gold}')
    if cards:
        army.append(f'切り札は合計{cards}枚')
    if army:
        parts.append((f'エンディングを迎えた今、わが軍は{"、".join(army)}。'
                      '五カ年計画も顔負けの、見事な達成です。', 4))
    parts.append((('長い遠征の果てに見る「めでたし」の四文字は、' if _ending_text_read(run_state)
                   else '長い遠征の果てにつかんだこの勝利は、')
                  + 'どんな勲章よりも誇らしく輝いて見えます。', 1))
    parts.append(('同志諸君、これは一人の英雄だけの勝利ではありません。'
                  '前線で戦い続けた将軍たち、卵から飛び出した怪物たち、'
                  'そして画面の向こうから見守ってくださった皆さん、'
                  '全員でつかみ取った勝利です。', 0))
    parts.append(('応援のコメントをくださった皆さん、本当にありがとうございました。'
                  '皆さんの声こそが、司令部にとって何よりの補給線でした。', 1))
    parts.append(('さあ、今日ばかりは祝杯をあげましょう！', 3))
    parts.append(('半熟英雄、これにて完全制覇。めでたし、めでたし！'
                  '以上、司令部より、勝利のご報告でした！', 0))

    while sum(len(text) for text, _ in parts) > CLEAR_REFLECTION_LIMIT:
        priority = max(level for _, level in parts)
        if priority == 0:
            break
        index = max(i for i, (_, level) in enumerate(parts) if level == priority)
        del parts[index]
    text = ''.join(part for part, _ in parts)
    if len(text) > CLEAR_REFLECTION_LIMIT:
        cut = max(text.rfind(mark, 0, CLEAR_REFLECTION_LIMIT) for mark in '。！')
        text = text[:cut + 1] if cut > 0 else text[:CLEAR_REFLECTION_LIMIT]
    return text


def summarize_clear_reflection(runtime_dir, run_state=None) -> tuple[str, str]:
    """The clear ending's spoken reflection (owner 2026-12-15)."""
    return ('game_clear_reflection', clear_reflection_body(runtime_dir, run_state))


def summarize_recap(runtime_dir, run_state) -> tuple[str, str]:
    """A grounded game-over recap shared by voice and chat.

    The body comes only from this run's own decision log and run state; no
    unsupported cause or event is invented.
    """
    return ('game_over_recap',
            f'{recap_body(runtime_dir, run_state)}タイトル画面への復帰を確認し、今回の挑戦はここまでです。')
