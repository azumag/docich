"""The flow of the run, told now and then (owner, 2026-12-24).

One line per battle said little and never stopped. Ordinary battles are only
counted here; what is spoken is a situation recap every ``digest_s`` seconds,
or a turning point (boss fight, castle won or lost, upset), and each recap may
explain one of the bot's tactics that was really used in this chapter.

The producer writes every point from observations and from the fixed tactic
texts below; the model only chooses and phrases.
"""
from __future__ import annotations

import json
import re
import unicodedata

from docich.hanjuku_speedrun import hanjuku_scene_details as details, hanjuku_scene_story as story, hanjuku_scene_tactics as more

KIND = 'flow'
SCOPE = 'flow'
TOPICS = ('digest', 'moment')
MIN_TEXT, MAX_TEXT = 50, 220
RETRY_S = 90             # after a request that was never spoken
# Fourteen tactics came round every two hours (whole-map jump and L+R twelve
# times each on g1841) and "逆転勝ち" stood in 123 of 243 recaps. Owner,
# 2026-12-25: each tactic once a run, and more of them.
TACTIC_GAP_S = 1200      # between two explanations
UPSET_REST_S = 1800      # between two told upsets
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
    'one_shot': '卵を持つ敵でも、切り札の一撃で倒せるなら最初に使う。召喚獣を出す暇を与えないため',
    'push_line': '敵の将軍は、決まった位置まで押し込まれると卵を使うことがある。その手前では連打を控えて、押し込みすぎない',
    'okunote': '守りの戦いで卵も切り札も使えないときは、奥の手で逆転を狙う。自分が傷つく技もあるので最後の手段にしている',
    'all_castles': 'ボスは、まわりの城をすべて味方にすると姿を現す。だから奪われた城は早めに取り返す',
    'gather': '離れた城で余っている将軍は、隣の城づたいに、ボスへ出撃できる城まで集めている',
    'boss_chip': 'このボスに与えた傷は、次の挑戦まで残る。将軍が敗れても、続けて挑めば少しずつ削っていける',
    'halve': 'クースカンは、敵の将軍と兵士のHPを半分にする切り札。HPの多い相手ほど一度に大きく削れる',
    'big_card': 'ファバードは大きなダメージを与えるかわりに、使った側のHPも半分になる。強い相手をすばやく倒したいときに使う',
    'card_vs_monster': '敵が召喚獣を出しているときは、将軍で殴り合うより先に切り札を使う。切り札は召喚獣にもまとまったダメージを与えられる',
    'monster_skill': '召喚獣の技は、相手のHPが本当に減ったかを確かめながら選ぶ。効かない技が続いたら、別の技に替える',
    'finish': '相手があと一撃で倒れるときは、卵も切り札も使わず、そのまま白兵戦で仕留める',
    'early_menu': '不利な戦いでは、始まった直後に戦闘メニューを開く。押し負ける前に、卵か切り札を選ぶため',
    'mash': '白兵戦の押し合いはAボタンの連打。押し負けて壁まで下げられないように踏ん張る',
    'long_a': '召喚獣や切り札の演出は、Aボタンの長押しで早送りしてタイムを縮める',
    'select_jump': 'SELECTを押すと、カーソルが主人公の城へ一気に戻る。地図の上を歩いて戻る時間を省ける',
    'chart': '攻める城の順番は、章ごとの地形に合わせて決めてある。城を1つ取ると、そこから次の城へ道がつながる',
    'three_cards': '将軍が持てる切り札は3枚まで。出撃の前に空いている枠を強い切り札で埋めておく',
    'census': '切り札の残り枚数は、買った分と使った分を足し引きして覚えておく。毎回一覧を開かずに済むので、操作の時間が減る',
    'roster': '出撃の前に城の将軍一覧を読み、誰がどこにいるかを確かめる。いない将軍に命令して空振りするのを防ぐ',
    'egg_refill': '卵の回復は月のはじめにまとめて頼む。使い切っていない卵も満タンに戻して、次の戦いに備える',
    'hire_first': '将軍が足りない月は、兵士を増やすより先に、将軍の募集にお金を回す。出撃できる部隊の数が増えるため',
    'bargain': '強い切り札が安く売られている月は、必要なお金を残したうえで多めに買いためておく',
    'skip_shop': '買う予定のない月は店での買い物を省き、すぐに進軍へ戻る',
    'trade': '将軍どうしの交換を持ちかけられても、卵持ち（ブラウニー以外）や強い将軍を指名されたら断る。戦力を落とさないため',
    'beggar': 'おねだりは、値段の高いものは断り、安いものは受ける。お金を将軍と切り札に残しておくため',
    'duel': '終盤の章では、申し込まれた果たし合いをすべて断る。余計な戦いで将軍を減らさないため',
    'starters': '次の章へ連れていける先発は3人まで。一覧を最後まで見て、強い将軍から選ぶ',
}
TACTICS = {**TACTICS, **more.TACTICS, **details.TACTICS}
WAITING = 60              # tactics waiting for their turn; the scene file is bounded
EARLIER = 240             # told in the laps before, so told again only after the rest
TRIGGERS = {
    'battle_angel_egg_restored': 'angel', 'battle_egg_conserve': 'egg_save',
    'y_jump_confirm': 'map_jump', 'recruit_batch_continue': 'recruit',
    'site_camp_visit_done': 'camp', 'camp_recall_input_sent': 'camp', 'general_jump_open': 'camp',
    'battle_okunote_select': 'okunote', 'battle_summon_card_open': 'card_vs_monster',
    'monster_skill_no_damage': 'monster_skill', 'battle_one_hit_menu_close': 'finish',
    'battle_opening_b_preempt': 'early_menu', 'battle_power': 'mash', 'battle_card_fast_forward': 'long_a',
    'summon_dialogue_fast_forward': 'long_a', 'select_centered': 'select_jump', 'rta_chart': 'chart',
    'strong_card_kit': 'three_cards', 'card_census': 'census', 'roster_probe_complete': 'roster',
    'egg_recover_confirm': 'egg_refill', 'recruit_priority_plan': 'hire_first', 'buy': 'bargain',
    'month_merchant_skipped': 'skip_shop', 'trade_offer_seen': 'trade', 'bijin_on_stage': 'beggar',
    'duel_guard_forced_move': 'duel', 'duel_guard_forced_answer': 'duel', 'starter_confirm': 'starters',
}
CARD_TACTICS = {'クースカン': 'halve', 'ファバード': 'big_card'}
CHIP_CHAPTERS = frozenset({9, 10})      # the boss's HP was read going down across armies (g1841)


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
    if chapter == 12:
        from docich.hanjuku_speedrun.hanjuku_reference import FINAL_BOSS_FORMS
        return name in FINAL_BOSS_FORMS
    return name in SEASON_KINGS if chapter == 4 else name is not None and name == chart.BOSSES.get(chapter)


def _window():
    """What happened since the last recap was asked for."""
    return {'tactics': [], 'sent': [], 'counts': {}, 'castles': [], 'tried': [],
            'streak': None, 'upset': None, 'moment': None}


def _fresh(chapter, now, told=None):
    return {'chapter': chapter, 'told': told or {}, 'tries': [], 'streaks': {}, 'fell': [],
            'open': None, 'asked': None, 'spoken_at': now, **_window()}


def _more_tactics(memory, record, seen, chapter, policy):
    """Tactics told by a detail of the record, not by its name alone."""
    from docich.hanjuku_speedrun.hanjuku.strategy.rta_chart import BOSS_APPEARS
    kind, why = record.get('decision'), str(record.get('reason') or '')
    for key in (*more.shown(record, chapter, policy), *details.shown(record, chapter, policy)):
        _tactic(memory, key)
    if kind == 'battle_card_selected' and record.get('card') in CARD_TACTICS:
        _tactic(memory, CARD_TACTICS[record['card']])
    elif kind == 'battle_card' and '一撃で倒し' in why:
        _tactic(memory, 'one_shot')
    elif kind == 'battle_melee' and isinstance(seen.get('egg_push'), dict) and seen['egg_push'].get('risk'):
        _tactic(memory, 'push_line')
    elif kind == 'order_start' and '-relay:' in why:
        _tactic(memory, 'gather')
    elif (kind == 'castle_lost_observed' and chapter in BOSS_APPEARS
          and policy.get('rta_boss_open') != chapter):
        _tactic(memory, 'all_castles')
    elif kind == 'boss_battle_seeded' and chapter in CHIP_CHAPTERS:
        _tactic(memory, 'boss_chip')


def _group(key):
    """Kinds of explanation, so that two generals' or two cards' texts do not follow each other."""
    if key.startswith(('now:', 'pair:', 'buy:')):
        return key.split(':')[0]
    if ':' in key:
        return {'gen': 'general', 'foe': 'general', 'our': 'monster', 'mon': 'monster', 'status': 'monster',
                'road': 'castle', 'hold': 'castle'}.get(key.split(':')[0], 'fight')
    head = key.split('_')[0]
    if head in ('card', 'chapter', 'egg', 'skill', 'monster', 'boss', 'fort', 'recruit'):
        return {'skill': 'monster', 'chapter': 'castle'}.get(head, head)
    return 'play'


def _tactic(memory, key):
    """The newest use last; what was told this lap never comes back."""
    if key not in memory['told']:
        memory['tactics'] = [*(old for old in memory['tactics'] if old != key), key][-WAITING:]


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
        earlier = memory.get('earlier') or []
        if chapter == 1:
            told_now = [key for key in memory['told'] if key in TACTICS]
            earlier = [*(key for key in earlier if key not in told_now), *told_now][-EARLIER:]
        memory = {**_fresh(chapter, now, None if chapter == 1 else memory['told']), 'spoken_at': spoken,
                  'asked': asked, 'earlier': earlier}
    for record in records:
        if not isinstance(record, dict):
            continue
        kind = record.get('decision')
        seen = record.get('observed_metric')
        seen = seen if isinstance(seen, dict) else {}
        if kind in TRIGGERS:
            _tactic(memory, TRIGGERS[kind])
        _more_tactics(memory, record, seen, chapter, policy)
        if kind == 'battle_start':
            ally, enemy = _name(record.get('ally')), _name(record.get('enemy'))
            memory['open'] = {'ally': ally, 'enemy': enemy, 'ally_hp': _count(seen.get('ally_hp')),
                              'enemy_hp': _count(seen.get('enemy_hp'))} if ally and enemy else None
        elif kind == 'battle_result':
            _result(memory, record, seen, chapter, now)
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


def _result(memory, record, seen, chapter, now):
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
            and story.odds(opening) in {'不利', '大きく不利'} \
            and now - memory['told'].get('upset', now - UPSET_REST_S) >= UPSET_REST_S:
        memory['upset'] = [ally, enemy]
        if story.odds(opening) == '大きく不利':
            memory['moment'] = memory['moment'] or 'upset'


def ask(memory, seq, now, tactics):
    """Set the told window aside: what happens meanwhile belongs to the next one."""
    window = {key: memory[key] for key in _window()}
    # A tactic seen while another was told waits for its turn until the chapter ends.
    waiting = [key for key in memory['tactics'] if key not in tactics]
    return {**memory, **_window(), 'tactics': waiting, 'asked': {'seq': seq, 'at': now, 'tactics': tactics, 'window': window}}


def settle(memory, worker, now):
    """Drop the asked window once it reached the audio queue, else take it back."""
    asked = memory['asked']
    if not asked:
        return memory
    if (isinstance(worker, dict) and worker.get('last_request_seq') == asked['seq']
            and worker.get('status') == 'deliver_enqueued'):
        told = {**memory['told'], **{key: asked['at'] for key in asked['tactics']}}
        if asked['window']['upset']:
            told['upset'] = asked['at']
            memory = {**memory, 'upset': None, 'moment': None if memory['moment'] == 'upset' else memory['moment']}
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


def _final_boss(policy):
    """Where the last boss stands: its forms fall one by one and none comes back.

    g1841 2026-12-25 23:45: ボイルド was down to its last HP and the narrator
    still said the goal was to beat クーモン, the first of the forms.
    """
    from docich.hanjuku_speedrun.hanjuku.strategy.final_boss import FORM_ORDER
    seen = policy.get('final_boss_form')
    form = seen.get('form') if isinstance(seen, dict) else None
    if form not in FORM_ORDER:
        return []
    beaten = [name for name, at in FORM_ORDER.items() if at < FORM_ORDER[form]]
    text = f'第12話の目標は、姿を変える最終ボスを倒すこと。いまの相手は{form}'
    if beaten:
        text += f"で、{'、'.join(beaten)}はもう倒した"
    hp = _count(seen.get('hp'), 9999)
    return [text] + ([f'最後に見えた{form}のHPは{hp}'] if hp else [])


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
    out = (chapter == 12 and _final_boss(policy)
           or [f'第{chapter}話の目標は、ボスの{chart.BOSSES[chapter]}を倒すこと'])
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
    ready = [key for key in memory['tactics'] if key in TACTICS and key not in memory['told']]
    # Never told before, then the group told least this lap, then the newest use.
    groups = [_group(key) for key in memory['told']]
    earlier = memory.get('earlier') or ()
    ready.reverse()
    ready.sort(key=lambda key: (key == 'hero_home', key in earlier, groups.count(_group(key))))
    last = max((at for key, at in memory['told'].items() if key in TACTICS), default=None)
    tactics = ready[:1] if last is None or now - last >= TACTIC_GAP_S else []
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
        '- 「作戦の解説」が素材に無いときは、作戦や操作の理由を説明しない。起きたことだけを話す。',
        '## 守ること',
        '- 素材にない出来事、勝敗、理由、感情を作らない。部隊の到着や次の結果を予想で言い切らない。',
        '- 「死亡」「全滅」「必ず」「確実に」は使わない。',
        '- 「倒した」と言えるのは、素材で「倒した」となっている相手だけ。',
        '- 数字は素材と同じ算用数字と単位で書く。HPは誰のものか分かるように書く。',
        '- 名前は素材どおり。素材にない固有名詞やカタカナの名前は使わない。',
        'JSONオブジェクトだけを返す: {"text":"実況"}',
        '## 素材（すべて確認済み）', *(f'- {text}' for text in request['points']),
        '## 直近の実況', json.dumps(list(recent)[-6:], ensure_ascii=False),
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
