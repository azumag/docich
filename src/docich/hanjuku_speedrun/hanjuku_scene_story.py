"""Verified talking points for the speedrun's scene narrator (owner, 2026-12-24).

Reading both HP values aloud was correct but dull. The producer derives what
makes a fight worth telling (who attacks where, the odds, damage taken, streaks,
rematches, castles left) from observations; the model only chooses and phrases.
Nothing here is inferred by the model, and an unread value gives no point.
"""
from __future__ import annotations

import re

HERO = 'どうし'
STORY = 8
MAX_POINTS, MAX_POINT = 10, 120
MOMENTS = ('開戦時', '終了時')
ODDS = ((2.0, '大きく有利'), (1.2, '有利'), (1 / 1.2, '互角'), (0.5, '不利'), (0.0, '大きく不利'))
#: Routine receipts: true, but not worth interrupting the game for on their own.
ROUTINE = frozenset({'soldier_refill_receipt', 'chikujou', 'egg_priority_replan', 'card_decision'})


def routine(facts):
    return bool(facts) and all(value.get('kind') in ROUTINE for value in facts)


def _int(value, high=999):
    return value if type(value) is int and 0 <= value <= high else None


def odds(opening):
    """Our side's odds from HP, soldiers (only when both are read) and combat."""
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    soldiers = [opening.get('ally_soldiers'), opening.get('enemy_soldiers')]
    known = all(value is not None for value in soldiers)
    force = []
    for side, count in zip(('ally', 'enemy'), soldiers):
        name, hp = opening.get(side), opening.get(side + '_hp')
        row = reference.general_strength('しゅじんこう' if name == HERO else name)
        combat = row[1] if isinstance(row, (tuple, list)) and len(row) > 1 else None
        if not hp or type(combat) is not int or combat < 1:
            return None
        force.append((hp + (10 * count if known else 0)) * combat)
    return next(label for ratio, label in ODDS if force[0] / force[1] >= ratio)


def _called(name):
    return f'主人公の{name}' if name == HERO else name


def advance(old, state, records, now):
    """The (opening, results) memory after this observation."""
    policy = state.get('policy') or {}
    battle = policy.get('battle') or {}
    chapter = policy.get('chapter')
    opening = old.get('opening') if isinstance(old.get('opening'), dict) else None
    results = [row for row in old.get('results') or ()
               if isinstance(row, dict) and row.get('chapter') == chapter]
    finished = None
    for record in records:
        kind = record.get('decision') if isinstance(record, dict) else None
        seen = record.get('observed_metric') if kind else None
        seen = seen if isinstance(seen, dict) else {}
        if kind == 'battle_result' and record.get('outcome') in {'win', 'loss'}:
            same = opening and all(opening.get(k) == record.get(k) for k in ('ally', 'enemy'))
            finished = {**(opening if same else {}), 'ally': record.get('ally'), 'enemy': record.get('enemy'),
                        'won': record['outcome'] == 'win', 'chapter': chapter,
                        'end_ally_hp': _int(seen.get('ally_hp')), 'end_enemy_hp': _int(seen.get('enemy_hp')),
                        'side': record.get('side') or (opening or {}).get('side') if same else record.get('side'),
                        'castle': record.get('castle')}
            results = [*results, {k: finished[k] for k in ('ally', 'enemy', 'won', 'chapter')}][-STORY:]
            opening = None
        elif kind == 'battle_start':
            opening = {'ally': record.get('ally'), 'enemy': record.get('enemy'), 'at': now,
                       'castle': record.get('castle'), 'side': battle.get('side'),
                       **{k: _int(seen.get(k)) for k in ('ally_hp', 'enemy_hp', 'ally_soldiers', 'enemy_soldiers')}}
    if opening and all(battle.get(k) == opening.get(k) for k in ('ally', 'enemy')):
        if battle.get('ally_egg_summoned') is True and isinstance(battle.get('ally_monster'), str):
            opening['monster'] = battle['ally_monster']
        if battle.get('enemy_summon_observed'):
            opening['enemy_summon'] = True
        if battle.get('enemy_egg_drop_confirmed') is True:
            opening['egg_dropped'] = True
    return {'opening': opening, 'results': results}, finished


def _place(row):
    castle = row.get('castle')
    if not isinstance(castle, str) or not castle:
        return None
    return {'attack': f'{castle}への攻城戦', 'defense': f'{castle}を守る戦い'}.get(row.get('side'))


def _castles(state):
    policy = state.get('policy') or {}
    owners = [row.get('owner') for row in (policy.get('castle_ownership') or {}).values()
              if isinstance(row, dict) and row.get('chapter') == policy.get('chapter')]
    return owners.count('own'), owners.count('enemy')


def points(facts, state, story, finished):
    """(talking points, HP readings, our odds) for one request."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    policy = state.get('policy') or {}
    boss = chart.BOSSES.get(policy.get('chapter'))
    form = policy.get('final_boss_form')
    if policy.get('chapter') == 12 and isinstance(form, dict):
        boss = form.get('form') or boss             # クーモン is only its first form
    kinds = {value['kind'] for value in facts}
    out, hp, label = [], {}, None
    row = None
    if 'battle_result' in kinds and finished:
        row = finished
    elif 'battle_start' in kinds:
        row = story['opening']
    if row:
        ally, enemy = row['ally'], row['enemy']
        label = odds(row)
        hp = {name: {'開戦時': row.get(side + '_hp'), '終了時': row.get('end_' + side + '_hp')}
              for side, name in (('ally', ally), ('enemy', enemy))}
        out.append(f'味方は{_called(ally)}、相手は{enemy}' + ('（この章のボス）' if enemy == boss else ''))
        if place := _place(row):
            out.append(place)
        if label:
            out.append('開戦時の戦力: ' + ('両者互角' if label == '互角' else f'{ally}が{label}'))
        past = story['results'][:-1] if row is finished else story['results']
        met = sum(old['enemy'] == enemy for old in past)
        if met:
            out.append(f'{enemy}との対戦はこの章で{met + 1}度目')
        streak = 0
        for old in reversed([old for old in story['results'] if old['ally'] == ally]):
            if not old['won']:
                break
            streak += 1
        if streak >= 2:
            out.append(f'{ally}はこの章で{streak}連勝')
        if row is finished:
            start, end = row.get('ally_hp'), row.get('end_ally_hp')
            if row['won'] and start and end:
                out.append(f'{ally}は開戦時のHPを減らさずに終えた' if end == start else
                           f'{ally}のHPは{start}から{end}に減った'
                           if end < start else f'{ally}の終了時のHPは{end}')
            if not row['won'] and row.get('end_enemy_hp'):
                out.append(f"相手の{enemy}はHP{row['end_enemy_hp']}を残した")
            if row['won'] and label in {'不利', '大きく不利'}:
                out.append('戦力の不利をひっくり返した')
            if not row['won'] and label in {'有利', '大きく有利'}:
                out.append('戦力では有利だったのに敗れた')
        else:
            out.append(f"開戦時のHPは{ally}が{row['ally_hp']}、{enemy}が{row['enemy_hp']}")
        if row.get('monster'):
            out.append(f"{ally}は卵から{row['monster']}を呼び出した")
        if row.get('egg_dropped'):
            out.append(f'{enemy}は卵を落とした')
        if row.get('enemy_summon'):
            out.append(f'{enemy}の側も召喚獣を出した')
    for value in facts:
        if value.get('cards_used'):
            out.append('使った切り札: ' + '、'.join(value['cards_used']))
    if kinds & {'castle_owned_observed', 'castle_lost_observed'}:
        ownership = policy.get('castle_ownership') or {}
        settled = all((ownership.get(value['castle']) or {}).get('owner')
                      == ('own' if value['kind'] == 'castle_owned_observed' else 'enemy')
                      for value in facts if 'castle' in value)
        own, enemy_count = _castles(state)
        if settled and own and enemy_count:
            out.append(f'残りの内訳は、味方の城が{own}城、敵の城が{enemy_count}城')
        if boss:
            out.append(f'この章の最終目標はボスの{boss}')
    out = [text for text in out if len(text) <= MAX_POINT][:MAX_POINTS]
    return out, hp, label


def valid(request):
    """The worker's check of the optional story fields."""
    out, hp = request.get('points', []), request.get('hp', {})
    return (isinstance(out, list) and len(out) <= MAX_POINTS
            and all(isinstance(text, str) and 0 < len(text) <= MAX_POINT
                    and not re.search(r'[\x00-\x1f<>`{}]', text) for text in out)
            and isinstance(hp, dict) and len(hp) <= 2
            and all(isinstance(row, dict) and set(row) <= set(MOMENTS)
                    and all(value is None or _int(value) is not None for value in row.values())
                    for row in hp.values())
            and request.get('odds') in {None, *(label for _ratio, label in ODDS)})


def numbers_match(text, request):
    """Every number is a named general's own HP, or a counted item of a point."""
    readings = request.get('hp') or {}
    material = '\n'.join(request.get('points') or ())
    for match in re.finditer(r'[0-9]+', text):
        before = re.split(r'[。！？!?]', text[:match.start()])[-1]
        after = text[match.end():]
        counted = re.match(r'連勝|度目|城', after)
        if not counted and re.search(r'(?:HP|体力)[^。、,]{0,12}$', before):
            # "HP30のガルバンゾー" names its owner after the number.
            owner = next((name for name in readings if after.startswith('の' + name)), None)
            if owner:
                if int(match.group()) not in readings[owner].values():
                    return False
                continue
            named = sorted((before.rfind(name), name) for name in readings if name in before)
            if not readings:
                return False
            # Without a name in the sentence the subject is our own general.
            row = readings[named[-1][1] if named else next(iter(readings))]
            moments = re.findall('|'.join(MOMENTS), before)
            allowed = [row.get(moments[-1])] if moments else list(row.values())
            if int(match.group()) not in allowed:
                return False
        else:
            unit = re.match(r'[^\s、。]', after)
            if not unit or not re.search(r'(?<![0-9])' + match.group() + re.escape(unit.group()), material):
                return False
    return True


def claims_match(text, facts, request):
    """Direction checks for the wordings the livelier style invites."""
    results = [value for value in facts if value['kind'] == 'battle_result']
    names = sorted(request.get('hp') or (), key=len, reverse=True)
    for name in names:
        # "YをXが破る": the object of these verbs is always the loser.
        if re.search(re.escape(name) + r'を[^。、！？!?]{0,12}(?:破[らりるっ]|下[しす]|退け|圧倒|くだ[しす])', text) \
                and not any(value['loser'] == name for value in results):
            return False
        for match in re.finditer(re.escape(name) + r'(?:が|は|も)[^。、！？!?]{0,8}(大きく)?(有利|優勢|不利|劣勢)', text):
            label = request.get('odds') or '互角'
            ours = facts[0].get('ally') == name
            good = match.group(2) in {'有利', '優勢'}
            if label == '互角' or (('不利' not in label) == ours) != good:
                return False
    return True


#: The report style the owner rejected; the next model of the chain is asked.
_REPORT = re.compile(r'観測|記録され|確認され|戦闘(?:開始|終了)時|開戦時|終了時|補充し'
                     r'|(?:だ|である|(?<!で)(?<!ま)した|れた|った|いた|えた|けた)(?:[。！!]|$)')


def lively(text):
    return not _REPORT.search(text) and not re.search(r'HP[^。]*HP[^。]*HP', text)


def prompt(request, recent):
    import json
    opening = any(value['kind'] == 'battle_start' for value in request['facts'])
    return '\n'.join([
        'あなたはSFC「半熟英雄」スピードラン配信の実況アナウンサーです。画面を見ている視聴者へ、声で伝わる一言を話してください。',
        '## 話し方',
        '- です・ます調の自然な話し言葉で、1文か2文、35〜100文字。',
        '- 素材から一番の見どころを1つか2つ選び、「なぜ見どころなのか」が分かるように話す。全部は並べない。',
        '- 両者のHPを読み上げるだけの文にしない。HPの数字は、戦力差や痛手を伝えるときだけ使う。',
        '- 「開戦時」「戦闘終了時」「観測」「記録」「確認された」などの報告書の言葉と、「〜だった。」「〜した。」の文末は使わない。',
        '- 挨拶、前置き、大げさな煽り、「見どころです」「注目です」のような解説の決まり文句は不要。',
        '- 「見立て」「顔合わせ」「立ち上がり」は使わない。直近の実況と違う言い出し・組み立てにする。',
        '## 守ること',
        '- 素材にないことは言わない。作戦の意図、勝因、感情、死亡、全滅を作らない。敗北は死亡を意味しません。',
        '- 勝つ・敗れるは観測事実にbattle_resultがあるときだけ。winnerが勝者、loserが敗者。「○○が□□に勝ちました」のように、同じ文の中で勝者か敗者を主語にする。',
        ('- 戦いは始まったばかり。「勝」「敗」「負」の字を使わず、どんな相手とどんな差で戦うのかを伝える。' if opening else
         '- 「倒した」「撃破」「打ち負かす」は使わず、「勝ちました」「敗れました」「制しました」と言う。'),
        '- 城を「占領」「奪還」「失う」と言えるのはcastle_owned_observedかcastle_lost_observedがあるときだけ。攻城戦の勝利は城の占領ではありません。',
        '- 「いま」「現在」「これから」「必ず」「一撃」は使わない。',
        '- 数字は素材と同じ算用数字と単位で書く。HPの数字は必ず「HP40の○○」か「○○のHPは40」の形で、誰のHPか分かるように書く。',
        '- 名前は素材どおり。素材にない固有名詞やカタカナ語は使わない。',
        '## 調子の例（○○などは架空。言い回しをそのまま写さない）',
        '- ○○がHP20まで削られながらも、□□に勝ちました！ 不利と見られた一戦をひっくり返しています。',
        '- △△へ攻め込んだ○○の前に、□□が立ちはだかります。戦力では大きく劣り、かなり苦しい相手です。',
        '- ○○が傷ひとつ負わずに勝ちました。この章で3連勝、頼れる存在です。',
        'JSONオブジェクトだけを返す: {"text":"実況","fact_ids":["f1"]}（fact_idsは使った観測事実のid。1つ以上）',
        '## 素材（すべて確認済み）', *(f'- {text}' for text in request['points']),
        '## 観測事実', json.dumps(request['facts'], ensure_ascii=False),
        '## 直近の実況（言い出しと言い回しを変える）', json.dumps(list(recent)[-3:], ensure_ascii=False),
    ])
