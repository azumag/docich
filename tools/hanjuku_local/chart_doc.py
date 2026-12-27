#!/usr/bin/env python3
"""Draw the speedrun chart (``rta_charts``) as Markdown with Mermaid diagrams.

    python3 tools/hanjuku_local/chart_doc.py --out <hanjuku-sfc-speedrun>/charts/bot

Only the text between the two markers of ``<chapter>.md`` is rewritten, so the
measurements written around it by hand stay. ``--check`` writes nothing and
fails when a file no longer matches the rules the bot runs.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))

from docich.hanjuku_speedrun import hanjuku_chart as chart  # noqa: E402
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart, rta_charts as data  # noqa: E402

START, END = '<!-- bot-chart:start (自動生成。手で直さない) -->', '<!-- bot-chart:end -->'
BOSS = 'ボス城'
NEAREST = '一番近い自城'
WHEN = {
    'captured': lambda v: f"{'・'.join(v)}が{'すべて' if len(v) > 1 else ''}自城",
    'not_captured': lambda v: f"{'・'.join(v)}が{'どれも' if len(v) > 1 else ''}まだ自城でない",
    'lost': lambda v: f"{'・'.join(v)}を奪われた",
    'any_lost': lambda v: '奪われた城がある' if v else '奪われた城がない',
    'all_normal': lambda v: '脇の城がすべて自城' if v else '脇の城が残っている',
    'boss_open': lambda v: 'ボス城に入れる' if v else 'ボス城にまだ入れない',
    'stock': lambda v: f"{'・'.join(v)}がそろっている",
    'stock_short': lambda v: f"{'・'.join(v)}のどれかが足りない",
    'shopped': lambda v: 'この話で月一を終えた' if v else 'この話でまだ月一を迎えていない',
    'marching_max': lambda v: f'行軍中が{v}隊以下',
    'generals_min': lambda v: f'将軍が{v}人以上', 'generals_max': lambda v: f'将軍が{v}人以下',
    'castles_left_max': lambda v: f'まだ取っていない城が{v}つ以下',
    'gold_min': lambda v: f'所持金が{v}G以上', 'gold_max': lambda v: f'所持金が{v}G以下',
    'guarded': lambda v: f"{'・'.join(v)}に脇の将軍がいる",
}
SET = {
    'hold_checks': lambda v: '行軍中は確認のメニューを開かない' if v else '行軍中も確認する',
    'hold_moves': lambda v: '行軍中は城の間の移動を始めない' if v else '行軍中も城の間を移動する',
    'boss_marches': lambda v: f'ボス城へは同時に{v}隊まで' if v else 'ボス城へはまだ出さない',
    'boss_only': lambda v: '脇の城は放置する' if v else '脇の城も攻める',
    'stay': lambda v: f"{'・'.join(v)}は城に残る",
    'bare': lambda v: '規則に無い脇の出撃には札を持たせない' if v else '脇の出撃にも札を持たせる',
    'month': lambda v: '月一の買い物は下の表のとおり',
    'month_scan': lambda v: '月一の後に全将軍を読み直す' if v else '月一の後に全将軍を読み直さない',
    'house_scan': lambda v: '卵の修理先を探す' if v else '卵の修理先を探さない',
    'chart_only': lambda v: '規則に無い出撃はせず、城の間の移動だけする' if v else '規則に無い出撃も機械計画に任せる',
    'gate_moves': lambda v: 'ボスへ出す城へ集める以外の移動はしない' if v else 'ほかの城への移動もする',
    'home_keep': lambda v: f'主人公のそばに{v}人残す' if v else '主人公のそばに残す人数は決めない',
    'wave_hero_guards': lambda v: f'ボスへ一斉に出すとき、主人公のそばに{v}人残す' if v else 'ボスへ一斉に出すとき、主人公のそばに誰も残さない',
    'focus': lambda v: f"{'→'.join(v)}の順に1城ずつ、全員で攻める",
    'hero_home': lambda v: '主人公を拠点の城へすぐには移さない' if v else '主人公を拠点の城へ移す',
    'hero_follows': lambda n: f'拠点に将軍が{n}人そろったら主人公も移る',
    'armies': lambda v: f'1つの城へ同時に{v}隊まで送る',
    'boss_gates': lambda v: f"ボスへは{'・'.join(v)}からだけ出す（ほかの城からは着きにくい）",
    'full_army': lambda v: f'将軍が{v}人未満なら月一で募集する',
}
SHORT = {'idle': '放置', 'mash': '連打'}
STYLE = {'idle': '何も押さない（放置で白兵）', 'mash': 'Aを途切れずに連打'}


def castle(name):
    return f'{BOSS}（{name}）' if chart.is_boss_castle(name) else name


def cards(value, joiner='、'):
    if value == 'drop_egg':
        return '必ず卵が落ちる札を1枚'
    return joiner.join('か'.join(c) if isinstance(c, tuple) else c for c in value) or 'なし'


def who(name):
    return '一番強い将軍' if name == '*' else name


def conditions(when):
    return [WHEN[key](value) for key, value in when.items()] or ['いつでも']


def _playing_order(chapter, edges):
    """Rules list the most urgent sortie first; a reader starts at home."""
    reached, ordered, left = {chart.home_castle(chapter)}, [], list(edges)
    while left:
        ready = [w for w in left if w['source'] in reached and not chart.is_boss_castle(w['target'])]
        batch = ready or left
        ordered += batch
        left = [w for w in left if w not in batch]
        reached |= {w['target'] for w in batch}
    return ordered


def route_diagram(chapter):
    """Castles as nodes, the rules' planned sorties as numbered arrows."""
    fights = {row['enemy']: row for row in data.FIGHTS.get(chapter, ())}
    defenders, ids, lines, edges = data.DEFENDERS.get(chapter, {}), {}, [], []
    drawn = set()
    last = {}
    rules = data.RULES[chapter]
    ordered_rules = [r for r in rules if not any(
        chart.is_boss_castle(w['target']) for w in r.get('send', ()))] + [
        r for r in rules if any(chart.is_boss_castle(w['target']) for w in r.get('send', ()))]
    for rule in ordered_rules:
        if 'retake' in rule['id'] or rule['id'].endswith('-rest'):
            continue
        for wish in rule.get('send', ()):
            if wish.get('guard') or wish.get('relay'):
                continue            # the garrison moves are listed in the table
            source = wish['source']
            if source == '*' and wish['general'] == '*':
                # The castle whose capture opens this rule is the way in.
                if chart.is_boss_castle(wish['target']):
                    if any(chart.is_boss_castle(w['target']) and w['source'] != '*' for w in rule['send']):
                        continue
                    source = NEAREST
                elif rule['when'].get('captured'):
                    source = rule['when']['captured'][-1]
                else:
                    continue
            elif source == '*':
                source = last.get(wish['general'], chart.home_castle(chapter))
            key = (wish['general'], source, wish['target'])
            last[wish['general']] = wish['target']
            if key in drawn:
                continue
            drawn.add(key)
            edges.append({**wish, 'source': source, '_last': rule['id'] == '2-domino',
                          '_boss': chart.is_boss_castle(wish['target'])})
    edges = _playing_order(chapter, edges)
    edges = ([w for w in edges if not w.get('_last') and not w.get('_boss')] +
             [w for w in edges if w.get('_last') and not w.get('_boss')] +
             [w for w in edges if w.get('_boss')])
    for wish in edges:
        for name in (wish['source'], wish['target']):
            ids.setdefault(name, f'C{len(ids)}')
    for name, node in ids.items():
        label = castle(name)
        if name == chart.home_castle(chapter):
            label += '<br/>（本城）'
        elif name in defenders:
            row = fights.get(defenders[name]) or fights.get('*')
            label += f'<br/>守備: {defenders[name]}'
            if row:
                label += f"<br/>{SHORT[row['style']]}"
        shape = ('{{"', '"}}') if chart.is_boss_castle(name) else ('["', '"]')
        lines.append(f'    {node}{shape[0]}{label}{shape[1]}')
    for number, wish in enumerate(edges, 1):
        text = f"{number}. {who(wish['general'])}<br/>札: {cards(wish['cards'])}"
        lines.append(f"    {ids[wish['source']]} -->|\"{text}\"| {ids[wish['target']]}")
    return ['```mermaid', 'flowchart TD', *lines, '```'] if edges else []


def rule_table(chapter):
    """Every rule that holds is applied, so a table reads better than a tree."""
    out = ['| 規則 | 状況（すべて満たすとき） | 出撃（上から優先） | 動き方 |', '|---|---|---|---|']
    for rule in data.RULES[chapter]:
        sends = [f"{'手の空いた将軍' if w.get('guard') else who(w['general'])}: "
                 f"{NEAREST if w['source'] == '*' else castle(w['source'])}→{castle(w['target'])}"
                 f"{'（守備に移る）' if w.get('guard') else '（ボスへの中継）' if w.get('relay') else ''}" for w in rule.get('send', ())]
        does = [SET[key](value) for key, value in rule.get('set', {}).items()]
        out.append(f"| `{rule['id']}` | {'<br>'.join(conditions(rule['when']))} "
                   f"| {'<br>'.join(sends) or '—'} | {'<br>'.join(does) or '—'} |")
    return out


def fight_table(chapter):
    rows = data.FIGHTS.get(chapter, ())
    if not rows:
        return ['この話だけの戦い方はありません。どの話でも同じ [共通の戦い方](common.md) で戦います。']
    out = ['| 敵 | 使う札（順番どおり） | 白兵 | ねらい |', '|---|---|---|---|']
    for row in rows:
        enemy = 'そのほか（表に無い敵）' if row['enemy'] == '*' else row['enemy']
        out.append(f"| {enemy} | {cards(row['cards'], ' → ')} | {STYLE[row['style']]} | {row['note']} |")
    return out


def goal_table(chapter):
    goals = rta_chart.card_goals({'chapter': chapter, 'card_stock': {}})
    if not goals:
        return ['月一の買い物はまだ決めていません（従来の計画のまま）。']
    boss, best, order = rta_chart.boss_need({'chapter': chapter}), {}, []
    for card, count in goals:
        if card not in best:
            order.append(card)
        best[card] = max(count, best.get(card, 0))
    return ['商人が売っている札のうち、足りないものだけを下の順で、この枚数になるまで買います。',
            'クースカンとミックミーの最初の6枚とボス用を先にそろえます。ボス用の枚数は城攻めに持ち出しません。', '',
            '| 順 | 札 | この枚数まで | うちボス用に残す |', '|---|---|---|---|',
            *(f"| {n} | {card} | {'上限なし' if best[card] >= 99 else best[card]} | {boss.get(card) or '—'} |" for n, card in enumerate(order, 1))]


def month_table(chapter):
    plan = next((r['set']['month'] for r in data.RULES[chapter] if 'month' in r.get('set', {})), None)
    if plan is None:
        return goal_table(chapter)
    out = ['| 順 | 買うもの | この数になるまで |', '|---|---|---|']
    rows = [*plan['cards'], ('兵士（残った金で）', plan['soldiers'])]
    return out + [f'| {n} | {name} | {count} |' for n, (name, count) in enumerate(rows, 1)]


def undrawn(chapter):
    """Castles no rule attacks: the reader must know the chart is silent there."""
    aimed = {w['target'] for r in data.RULES[chapter] for w in r.get('send', ())}
    return [c for c in chart.castles(chapter) if c not in aimed and c != chart.home_castle(chapter)]


def render(chapter):
    silent = undrawn(chapter)
    return '\n'.join([
        START, '', '## 進軍の順番', '',
        *(['城の「放置」「連打」は白兵のやり方です（下の「戦い方」）。'] if data.FIGHTS.get(chapter) else []),
        '番号はおおよその順番です。出せない出撃は飛ばして次を見るので、状況によって前後します。', '', *route_diagram(chapter),
        *(['', f"規則が無く、機械計画に任せている城: {'、'.join(castle(c) for c in silent)}"] if silent else []),
        '', '## 状況ごとの規則', '', '出撃を決めるたびに、下の規則を上から全部見て、合うものをすべて使います。',
        '動き方が食い違うときは上の規則が勝ちます。どの規則も決めないことは、従来の機械計画に任せます。', '',
        *rule_table(chapter),
        '', '## 戦い方', '', *fight_table(chapter),
        '', '## 月一の買い物', '', *month_table(chapter), '', END])


def merge(old, chapter):
    block = render(chapter)
    if START in old and END in old:
        return old[:old.index(START)] + block + old[old.index(END) + len(END):]
    head = old.rstrip() or f'# 第{chapter}話（ボット用チャート）'
    return f'{head}\n\n{block}\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    stale = []
    for chapter in sorted(data.RULES):
        path = args.out / f'{chapter}.md'
        old = path.read_text(encoding='utf-8') if path.exists() else ''
        new = merge(old, chapter)
        if new == old:
            continue
        stale.append(path.name)
        if not args.check:
            args.out.mkdir(parents=True, exist_ok=True)
            path.write_text(new, encoding='utf-8')
    print('stale:' if args.check else 'written:', ', '.join(stale) or 'none')
    return 1 if args.check and stale else 0


if __name__ == '__main__':
    raise SystemExit(main())
