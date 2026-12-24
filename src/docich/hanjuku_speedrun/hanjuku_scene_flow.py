"""The flow of the run, told now and then (owner, 2026-12-24).

One line per battle said little and never stopped. Ordinary battles are only
counted here; what is spoken is a situation recap every ``digest_s`` seconds,
or a turning point (boss fight, castle won or lost, upset), and each recap may
explain one of the bot's tactics that was really used since the last one.

The producer writes every point from observations and from the fixed tactic
texts below; the model only chooses and phrases.
"""
from __future__ import annotations

import json
import re
import unicodedata

from docich.hanjuku_speedrun import hanjuku_scene_story as story

KIND = 'flow'
SCOPE = 'flow'
TOPICS = ('digest', 'moment')
MIN_TEXT, MAX_TEXT = 50, 220
RETRY_S = 90             # after a request that was never spoken
TACTIC_REST_S = 7200     # the same tactic is not explained again before this
# Always true, so it was ready every time: spoken at 18:11, 18:59, 19:41, 20:25
# and 21:05 on g1841 (owner, 2026-12-24: too often). Once a run is enough.
TOLD_ONCE = frozenset({'hero_home'})
TRIES = 6
SENT = 4

#: Tactics the bot really uses: the decision that shows one, and what to say.
#: Each text is a fact of the implementation or of the game measured in play.
TACTICS = {
    'king_chip': '四季王に与えた傷は次の挑戦まで残る。そこで弱い将軍から順に送って削り、強い将軍は仕留め役に残している',
    'boss_wave': 'ボスへは将軍を1人ずつ待たずに続けて送り出し、行軍の待ち時間を重ねてタイムを縮めている',
    'guards': 'ボスを攻める間も、どの城にも守りの将軍を残す。空いた城を取られると、取り返す手間でタイムを失うため',
    'boss_cards': '将軍に強い切り札がボスにも強いとは限らない。ボスへ行く将軍には、ボスへのダメージが大きい札から順に持たせている',
    'angel': 'エンジェリンは卵の残り回数を戻す札。使えなくなった卵を復活させ、召喚獣をもう一度出せるのでボス戦の切り札になる',
    'egg_drop': '卵を落とさせる力のある切り札を早めに使い、敵が召喚獣を出す前に卵を失わせている',
    'egg_save': '卵には使える回数がある。白兵戦だけで勝てる相手には使わず、強い相手のために取っておく',
    'two_speed': '部隊の到着を待つ間は、LとRの同時押しで時間の流れを速めている',
    'map_jump': '出撃先は地図の上を歩いて探さず、全体マップから直接選ぶ。カーソルを動かす時間を削るため',
    'menu_clock': 'メニューを開くと行軍の時間が止まる。部隊が動いている間は、よけいなメニューを開かない',
    'recruit': '将軍を多めに雇うのは、強い将軍を引き当てる見込みを上げるため。増えすぎると操作に時間がかかるので上限も決めている',
    'camp': '戦い終えて野営している部隊は城へ呼び戻し、もう一度出撃できるようにしている',
    'defense': '城を守る戦いでは切り札を使えない。将軍の力と卵だけが頼りなので、誰を残すかが大事になる',
    'hero_home': '主人公が負けるとゲームオーバーになる。ほかの将軍で足りるときは、主人公を城に残しておく',
}
TRIGGERS = {
    'battle_angel_egg_restored': 'angel', 'battle_egg_conserve': 'egg_save',
    'y_jump_confirm': 'map_jump', 'recruit_batch_continue': 'recruit',
    'site_camp_visit_done': 'camp', 'camp_recall_input_sent': 'camp',
}


def _count(value, high=999):
    return value if type(value) is int and 0 <= value <= high else None


def _name(value):
    from docich.hanjuku_speedrun.hanjuku_scene import name
    return name(value)


def _place(value):
    return value if isinstance(value, str) and re.fullmatch(r'[ぁ-ゖァ-ヺ一-龯々ー・()！!]{1,24}', value) else None


def _boss(name, chapter):
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    from docich.hanjuku_speedrun.hanjuku_map_sources import SEASON_KINGS
    return name in SEASON_KINGS if chapter == 4 else name is not None and name == chart.BOSSES.get(chapter)


def _window():
    """What happened since the last recap was asked for."""
    return {'tactics': [], 'sent': [], 'counts': {}, 'castles': [], 'tried': [],
            'streak': None, 'upset': None, 'moment': None}


def _fresh(chapter, now, told=None):
    return {'chapter': chapter, 'told': told or {}, 'tries': [], 'streaks': {}, 'fell': [],
            'open': None, 'asked': None, 'spoken_at': now, **_window()}


def _tactic(memory, key):
    if key not in memory['tactics']:
        memory['tactics'].append(key)


def advance(old, state, records, now):
    """The bounded memory after this observation."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    policy = state.get('policy') or {}
    chapter = policy.get('chapter')
    memory = json.loads(json.dumps(old)) if isinstance(old, dict) and 'spoken_at' in old else None
    if memory is None:
        memory = _fresh(chapter, now)
    elif memory['chapter'] != chapter and type(chapter) is int:
        spoken, asked = memory['spoken_at'], memory['asked']
        asked = asked and {**asked, 'window': _window()}      # nothing of the old chapter comes back
        memory = {**_fresh(chapter, now, memory['told']), 'spoken_at': spoken, 'asked': asked}
    for record in records:
        if not isinstance(record, dict):
            continue
        kind = record.get('decision')
        seen = record.get('observed_metric')
        seen = seen if isinstance(seen, dict) else {}
        if kind in TRIGGERS:
            _tactic(memory, TRIGGERS[kind])
        if kind == 'battle_start':
            ally, enemy = _name(record.get('ally')), _name(record.get('enemy'))
            memory['open'] = {'ally': ally, 'enemy': enemy, 'ally_hp': _count(seen.get('ally_hp')),
                              'enemy_hp': _count(seen.get('enemy_hp'))} if ally and enemy else None
        elif kind == 'battle_result':
            _result(memory, record, seen, chapter)
        elif kind == 'order_launched':
            general, target = _name(record.get('general')), _place(record.get('target'))
            if general and target:
                memory['sent'] = [*memory['sent'], [general, target]][-SENT:]
                for key in ('two_speed', 'menu_clock'):
                    _tactic(memory, key)
                if chart.is_boss_castle(target):
                    _tactic(memory, 'guards')
                    _tactic(memory, 'boss_cards')
                    if chapter != 4 and sum(chart.is_boss_castle(to) for _who, to in memory['sent']) > 1:
                        _tactic(memory, 'boss_wave')
        elif kind in {'castle_owned_observed', 'castle_lost_observed'} and _place(record.get('castle')):
            row = [record['castle'], kind == 'castle_owned_observed']
            if row not in memory['castles']:
                memory['castles'] = [*(r for r in memory['castles'] if r[0] != row[0]), row][-6:]
                memory['moment'] = memory['moment'] or 'castle'
    if (policy.get('battle') or {}).get('enemy_egg_drop_confirmed') is True:
        _tactic(memory, 'egg_drop')
    if type(chapter) is int and chapter >= 3:
        _tactic(memory, 'hero_home')
    return memory


def _result(memory, record, seen, chapter):
    ally, enemy, outcome = _name(record.get('ally')), _name(record.get('enemy')), record.get('outcome')
    opening, memory['open'] = memory['open'], None
    if not ally or not enemy:
        return
    opening = opening if opening and (opening['ally'], opening['enemy']) == (ally, enemy) else {}
    if _boss(enemy, chapter):
        left = 0 if outcome == 'win' else _count(seen.get('enemy_hp'))
        if left is not None:
            # Damage stays, and the last blow is often not read: the HP this
            # fight opened with is what the challenge before it left behind.
            before = opening.get('enemy_hp')
            for row in reversed(memory['tries']):
                if row[1] == enemy:
                    if before and before < row[3]:
                        row[3] = before
                    break
            if enemy not in memory['tried']:
                memory['tried'] = [*memory['tried'], enemy][-4:]
            memory['tries'] = [*memory['tries'], [ally, enemy, before, left]][-TRIES:]
            memory['moment'] = 'boss_down' if outcome == 'win' else memory['moment'] or 'boss'
            if outcome == 'win' and enemy not in memory['fell']:
                memory['fell'].append(enemy)
            if chapter == 4 and sum(row[1] == enemy for row in memory['tries']) > 1:
                _tactic(memory, 'king_chip')
        return
    if outcome not in {'win', 'loss'}:
        return
    won, side = outcome == 'win', record.get('side')
    memory['streaks'][ally] = memory['streaks'].get(ally, 0) + 1 if won else 0
    memory['streaks'] = dict(sorted(memory['streaks'].items(), key=lambda kv: -kv[1])[:12])
    if memory['streaks'].get(ally, 0) in {5, 10, 15, 20, 30}:
        memory['streak'] = [ally, memory['streaks'][ally]]
    row = memory['counts'].setdefault(side if side in {'attack', 'defense'} else 'other', [0, 0])
    row[0] += 1
    row[1] += won
    if side == 'defense':
        _tactic(memory, 'defense')
    if won and all(opening.get(k) for k in ('ally_hp', 'enemy_hp')) \
            and story.odds(opening) in {'不利', '大きく不利'}:
        memory['upset'] = [ally, enemy]
        if story.odds(opening) == '大きく不利':
            memory['moment'] = memory['moment'] or 'upset'


def ask(memory, seq, now, tactics):
    """Set the told window aside: what happens meanwhile belongs to the next one."""
    window = {key: memory[key] for key in _window()}
    return {**memory, **_window(), 'asked': {'seq': seq, 'at': now, 'tactics': tactics, 'window': window}}


def settle(memory, worker, now):
    """Drop the asked window once it reached the audio queue, else take it back."""
    asked = memory['asked']
    if not asked:
        return memory
    if (isinstance(worker, dict) and worker.get('last_request_seq') == asked['seq']
            and worker.get('status') == 'deliver_enqueued'):
        told = {**memory['told'], **{key: asked['at'] for key in asked['tactics']}}
        return {**memory, 'spoken_at': asked['at'], 'told': told, 'asked': None}
    if now - asked['at'] < RETRY_S:
        return memory
    old = asked['window']
    counts = {side: [sum(pair) for pair in zip(old['counts'].get(side, [0, 0]), memory['counts'].get(side, [0, 0]))]
              for side in {**old['counts'], **memory['counts']}}
    newer = {row[0] for row in memory['castles']}
    return {**memory, 'asked': None, 'counts': counts,
            'tactics': list(dict.fromkeys(old['tactics'] + memory['tactics'])),
            'tried': list(dict.fromkeys(old['tried'] + memory['tried']))[-4:],
            'sent': (old['sent'] + memory['sent'])[-SENT:],
            'castles': ([row for row in old['castles'] if row[0] not in newer] + memory['castles'])[-6:],
            **{key: memory[key] or old[key] for key in ('streak', 'upset', 'moment')}}


def due(memory, cfg, now):
    """'moment', 'digest' or None: whether something should be said now."""
    if memory['asked']:
        return None
    quiet = now - memory['spoken_at']
    if memory['moment'] == 'boss_down' or memory['moment'] and quiet >= cfg['moment_gap_s']:
        return 'moment'
    return 'digest' if quiet >= cfg['digest_s'] else None


def _goal(state):
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    policy = state.get('policy') or {}
    chapter = policy.get('chapter')
    if type(chapter) is not int or chapter not in chart.BOSSES:
        return []
    if chapter == 4:
        from docich.hanjuku_speedrun.hanjuku.strategy.orders import _site_king_down
        left = [re.sub(r'.*\((.+)\).*', r'\1', site) for site in chart.boss_sites(4)
                if not _site_king_down(policy, site)]
        out = ['第4話の目標は、マップの四隅にいる四季王を全員倒すこと']
        if 0 < len(left) < 4:
            out.append(f"残る四季王は{len(left)}人で、{'と'.join(left)}にいる")
        return out
    out = [f'第{chapter}話の目標は、ボスの{chart.BOSSES[chapter]}を倒すこと']
    own, enemy = story._castles(state)
    if own and enemy:
        out.append(f'城は味方が{own}城、敵が{enemy}城')
    elif own:
        out.append('まわりの城はすべて味方のもの')
    return out


def points(memory, state, now):
    """(talking points, explained tactics); no news and no tactic gives none."""
    news = []
    kings = '四季王の' if memory['chapter'] == 4 else 'ボスの'
    for ally, enemy, before, left in [row for row in memory['tries'] if row[1] in memory['tried']][-4:]:
        enemy = kings + enemy
        if left == 0:
            news.append(f'{ally}が{enemy}を倒した')
        elif before and left < before:
            news.append(f'{ally}が{enemy}に挑み、相手のHPを{before}から{left}まで削った')
        else:
            news.append(f'{ally}が{enemy}に挑み、最後に見えた相手のHPは{left}')
    for castle, own in memory['castles']:
        news.append(f'{castle}を手に入れた' if own else f'{castle}を敵に奪われた')
    for side, label in (('attack', '攻める戦い'), ('defense', '城を守る戦い'), ('other', 'そのほかの戦い')):
        if row := memory['counts'].get(side):
            news.append(f'前の実況のあと、{label}は{row[0]}戦して{row[1]}勝')
    if memory['upset']:
        news.append('{}が、戦力で上回る{}に逆転勝ちした'.format(*memory['upset']))
    if memory['sent']:
        news.append('続けて送り出した部隊: ' + '、'.join(f'{who}を{to}へ' for who, to in memory['sent'][-3:]))
    if memory['streak']:
        news.append('{}はこの章で{}連勝'.format(*memory['streak']))
    ready = [key for key in memory['tactics'] if key in TACTICS
             and (key not in memory['told'] or key not in TOLD_ONCE
                  and now - memory['told'][key] >= TACTIC_REST_S)]
    ready.sort(key=lambda key: (memory['told'].get(key, 0), list(TACTICS).index(key)))
    tactics = ready[:1]
    if not news and not tactics:
        return [], []
    out = [*_goal(state), *news[:6], *('作戦の解説: ' + TACTICS[key] for key in tactics)]
    return [text for text in out if len(text) <= story.MAX_POINT][:story.MAX_POINTS], tactics


def is_request(request):
    return isinstance(request, dict) and request.get('scope') == SCOPE


def fact_valid(value):
    return (isinstance(value, dict) and set(value) == {'id', 'kind', 'topic'} and value['id'] == 'f1'
            and value['kind'] == KIND and value['topic'] in TOPICS)


def prompt(request, recent):
    moment = request['facts'][0]['topic'] == 'moment'
    return '\n'.join([
        'あなたはSFC「半熟英雄」を自動で攻略するスピードラン配信の解説者です。攻略の流れを、初めて見る人にも分かるように声で話してください。',
        '## 話し方',
        '- です・ます調の自然な話し言葉で、2〜4文、合わせて80〜200文字。',
        ('- いちばん新しい大きな出来事から話し、そこまでの流れとつなげる。' if moment else
         '- 出来事を並べるのではなく、「いまの目標に向けて何が進んだか」という一つの流れにまとめる。'),
        '- 素材を全部使う必要はない。面白いところを選ぶ。戦いの勝敗数は軽く触れるだけでよい。',
        '- 「作戦の解説」があれば、なぜそうするのかが伝わるように、出来事と結びつけて自分の言葉で説明する。',
        '- 話の目標から始めない。目標は、進み具合を伝えるのに要るときだけ短く触れる。',
        '- 「前の実況のあと」は素材の期間の説明なので、声に出さない。',
        '- 挨拶、前置き、煽り、「見どころ」「注目」「観測」「記録」は使わない。',
        '- 直近の実況と違う言い出し・組み立てにし、同じ説明を繰り返さない。',
        '## 守ること',
        '- 素材にない出来事、勝敗、理由、感情を作らない。部隊の到着や次の結果を予想で言い切らない。',
        '- 「死亡」「全滅」「必ず」「確実に」は使わない。',
        '- 「倒した」と言えるのは、素材で「倒した」となっている相手だけ。',
        '- 数字は素材と同じ算用数字と単位で書く。HPは誰のものか分かるように書く。',
        '- 名前は素材どおり。素材にない固有名詞やカタカナの名前は使わない。',
        'JSONオブジェクトだけを返す: {"text":"実況"}',
        '## 素材（すべて確認済み）', *(f'- {text}' for text in request['points']),
        '## 直近の実況', json.dumps(list(recent)[-3:], ensure_ascii=False),
    ])


_WORDS = {'スピードラン', 'タイム', 'ボス', 'マップ', 'メニュー', 'カーソル', 'ダメージ', 'チャンス', 'ピンチ', 'ペース',
          'リード', 'ゲームオーバー', 'モンスター', 'エッグ', 'ゴール', 'ポイント', 'ロス', 'コツ', 'バランス', 'リスク',
          'スムーズ', 'タイミング', 'ダウン', 'バトル'}


def text_valid(text, request, low=MIN_TEXT, high=MAX_TEXT):
    """Free wording, but no number, name or outcome the points do not hold."""
    text = unicodedata.normalize('NFKC', text)
    material = unicodedata.normalize('NFKC', '\n'.join(request['points']))
    if not low <= len(text) <= high or re.search(r'[\x00-\x1f<>`{}]|https?://', text):
        return False
    if (re.search(r'死亡|戦死|亡くな|全滅|必ず|確実に', text) or story._REPORT.search(text)
            or re.search(r'倒し(?:た|ました|切|き)|撃破', text) and '倒した' not in material
            or re.search(r'奪われ|失い|失っ', text) and not re.search(r'奪われ|失', material)
            or re.search(r'占領|奪取|奪還|制圧|手に入れ', text) and '手に入れた' not in material):
        return False
    for match in re.finditer(r'[0-9]+', text):
        unit = re.match(r'連勝|勝|戦|城|人', text[match.end():])
        if not re.search(r'(?<![0-9])' + match.group() + (unit.group() if unit else '(?![0-9])'), material):
            return False
    for name in {row for row in re.findall(r'([ァ-ヺー・]+)(?:が|を)', material)}:
        fell = f'{name}を倒した' in material
        if re.search(re.escape(name) + r'を[^。、]{0,8}倒し(?:た|ました)', text) and not fell:
            return False
    return all(word in _WORDS or word in material for word in re.findall(r'[ァ-ヺ][ァ-ヺー・]+', text))
