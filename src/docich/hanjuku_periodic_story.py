"""The plot of the current Hanjuku chapter, for the periodic recap.

The recap used to receive a handful of isolated battle results and one
"focus", so it praised a single defended castle while the campaign was losing
ground (g1754 2026-12-22 14:15: three castle losses, headline "拠点を守り切った").
This module folds the decision log into what a viewer actually followed: who
held which castle, how it fell, who took it back, and what the chapter is for.

Everything here is observed evidence.  A missing observation stays absent; the
intent of a single fight is never recorded, so none is invented.
"""
from __future__ import annotations

FINAL_CHAPTER = 12
#: A road defeat this close to the loss of the castle the general was holding
#: is the fight that lost it (the panel does not always name the castle).
FALL_LINK_S = 240
CLOSE_CALL_HP = 10
MAX_THREADS = 2
MAX_THREAD_BEATS = 7
MAX_BATTLES = 40


def boss_names(chapter):
    """Every form of the chapter's boss; the chart lists only the first."""
    from . import hanjuku_chart as chart, hanjuku_reference as reference

    names = {chart.BOSSES.get(chapter)} - {None}
    if chapter == 6:
        names.add('ハードロボ')
    if chapter == FINAL_CHAPTER:
        names |= reference.FINAL_BOSS_FORMS
    return names


def _at(row):
    return row['at']


def beats(rows, chapter, names, *, owned=()):
    """Chronological, de-duplicated castle and boss events of one chapter.

    ``names`` validates a proper noun (returns it or ``None``).  ``owned`` is
    the current ownership, used only to settle the most recent assault.
    """
    from . import hanjuku_chart as chart

    bosses = boss_names(chapter)
    rows = sorted((row for row in rows if row.get('chapter') in (None, chapter)), key=_at)
    found = []
    for row in rows:
        kind, castle = row.get('decision'), names(row.get('castle'))
        ally, enemy = names(row.get('ally')), names(row.get('enemy'))
        metric = row.get('observed_metric') if isinstance(row.get('observed_metric'), dict) else {}
        if kind == 'battle_result' and row.get('outcome') in {'win', 'loss'} and ally and enemy:
            hp = {key: value for key in ('ally_hp', 'enemy_hp')
                  if type(value := row.get(key, metric.get(key))) is int}
            beat = {'at': row['at'], 'ally': ally, 'enemy': enemy, **hp}
            win = row['outcome'] == 'win'
            if enemy in bosses or (castle and chart.is_boss_castle(castle)):
                found.append({**beat, 'kind': 'boss_win' if win else 'boss_loss', 'castle': castle})
            elif castle and row.get('side') == 'attack':
                found.append({**beat, 'kind': 'assault_win' if win else 'assault_loss',
                              'castle': castle})
            elif castle:
                found.append({**beat, 'kind': 'held' if win else 'held_loss', 'castle': castle})
            else:
                found.append({**beat, 'kind': 'road_win' if win else 'road_loss', 'castle': None})
        elif kind == 'castle_lost_observed' and castle:
            beat = {'at': row['at'], 'kind': 'fell', 'castle': castle,
                    'enemy': names(metric.get('enemy')),
                    'proven': metric.get('cause') == 'defense_loss'}
            if names(metric.get('ally')):
                beat['ally'] = names(metric['ally'])
            found.append(beat)
        elif kind == 'castle_owned_observed' and castle:
            found.append({'at': row['at'], 'kind': 'owned', 'castle': castle})
        elif kind == 'boss_battle_seeded':
            general = names(metric.get('general')) or ally
            if general:
                found.append({'at': row['at'], 'kind': 'boss_entered', 'castle': None,
                              'ally': general})
    found = _link_falls(found, holder_log=_holders(found))
    found = _drop_misread_falls(found, set(owned))
    return _settle_captures(found, set(owned))


def _holders(found):
    """castle -> [(at, general)] for every defence or successful assault."""
    log = {}
    for beat in found:
        if beat.get('castle') and beat['kind'] in {'held', 'held_loss', 'assault_win'}:
            log.setdefault(beat['castle'], []).append((beat['at'], beat['ally']))
    return log


def _link_falls(found, *, holder_log):
    """Attach the defeat that lost a castle, and fold the pair into one beat."""
    result, used = [], set()
    for beat in found:
        if beat['kind'] != 'fell':
            continue
        holders = [name for at, name in holder_log.get(beat['castle'], ()) if at <= beat['at'] + 5]
        best = None
        for index, other in enumerate(found):
            if index in used or other['kind'] not in {'held_loss', 'road_loss'}:
                continue
            if not -5 <= beat['at'] - other['at'] <= FALL_LINK_S:
                continue
            if other['kind'] == 'held_loss':
                match = other['castle'] == beat['castle']
            else:
                match = bool(holders) and holders[-1] == other['ally']
            # The defence that named this castle beats a nearby road defeat.
            if match and not (best is not None and found[best]['kind'] == 'held_loss'
                              and other['kind'] == 'road_loss'):
                best = index
        if best is not None:
            used.add(best)
            beat.update({key: found[best][key] for key in ('ally', 'enemy', 'ally_hp', 'enemy_hp')
                         if key in found[best]})
    for index, beat in enumerate(found):
        if index not in used:
            result.append(beat)
    return result


def _drop_misread_falls(found, owned):
    """A castle reported lost and then ours again without an assault never fell."""
    drop = set()
    for index, beat in enumerate(found):
        if beat['kind'] != 'fell' or beat.get('ally') or beat.get('proven'):
            continue
        for later in range(index + 1, len(found)):
            other = found[later]
            if other.get('castle') != beat['castle']:
                continue
            if other['kind'] == 'owned':
                drop.update({index, later})
            break
        else:
            if beat['castle'] in owned:
                drop.add(index)
    return [beat for index, beat in enumerate(found) if index not in drop]


def _settle_captures(found, owned):
    """Turn the decisive assault into ``taken``; earlier gate wins stay assaults."""
    result = []
    fallen = set()
    for index, beat in enumerate(found):
        castle = beat.get('castle')
        if beat['kind'] == 'fell':
            fallen.add(castle)
        if beat['kind'] == 'assault_win':
            later = next((other for other in found[index + 1:]
                          if other.get('castle') == castle), None)
            taken = (later['kind'] in {'held', 'held_loss', 'fell', 'owned'}
                     if later else castle in owned)
            if taken:
                beat = {**beat, 'kind': 'retaken' if castle in fallen else 'taken'}
        elif beat['kind'] == 'owned':
            # Only what moved the castle: a defence in between changes nothing.
            previous = next((other for other in reversed(result)
                             if other.get('castle') == castle
                             and other['kind'] in {'taken', 'retaken', 'fell'}), None)
            if previous and previous['kind'] in {'taken', 'retaken'}:
                continue        # the same ownership, read again
            beat = {**beat, 'kind': 'retaken' if castle in fallen else 'taken'}
        result.append(beat)
    return result


def _streaks(found):
    """Consecutive defences by one general of one castle become one beat."""
    result = []
    last = {}
    for beat in found:
        castle = beat.get('castle')
        previous = last.get(castle) if castle else None
        if (beat['kind'] == 'held' and previous is not None
                and previous['kind'] == 'held' and previous['ally'] == beat['ally']):
            previous['times'] += 1
            previous['enemy'] = beat['enemy']
            previous.pop('ally_hp', None)
            if type(beat.get('ally_hp')) is int:
                previous['ally_hp'] = beat['ally_hp']
            previous['at'] = beat['at']
            continue
        beat = dict(beat)
        if beat['kind'] == 'held':
            beat['times'] = 1
        result.append(beat)
        if castle:
            last[castle] = beat
    return result


def _line(beat):
    """One plain Japanese sentence the narrator can retell."""
    ally, enemy, castle = beat.get('ally'), beat.get('enemy'), beat.get('castle')
    kind = beat['kind']
    if kind == 'held':
        text = (f'{ally}が{castle}を{beat["times"]}回続けて守った（最後の相手は{enemy}）'
                if beat['times'] > 1 else f'{ally}が{enemy}から{castle}を守った')
        if type(beat.get('ally_hp')) is int and 0 < beat['ally_hp'] <= CLOSE_CALL_HP:
            text += f'。終了時の体力はわずか{beat["ally_hp"]}'
        return text
    if kind == 'held_loss':
        return f'{castle}の守りで{ally}が{enemy}に敗れた'
    if kind == 'fell':
        return (f'{ally}が{enemy}に敗れ、{castle}が陥落' if ally and enemy
                else f'{castle}が陥落' + (f'（攻めてきたのは{enemy}）' if enemy else ''))
    if kind in {'taken', 'retaken'}:
        verb = '奪還' if kind == 'retaken' else '占領'
        return f'{ally}が{enemy}に勝って{castle}を{verb}' if ally and enemy else f'{castle}を{verb}'
    if kind == 'assault_win':
        return f'{castle}攻めで{ally}が{enemy}に勝った（城はまだ取れていない）'
    if kind == 'assault_loss':
        return f'{castle}攻めで{ally}が{enemy}に敗れた'
    if kind == 'road_win':
        return f'道中で{ally}が{enemy}に勝った'
    if kind == 'road_loss':
        return f'道中で{ally}が{enemy}に敗れた'
    if kind == 'boss_entered':
        return f'{ally}がボスの城へ突入した（勝敗の記録なし。結果には触れない）'
    text = f'ボス戦で{ally}が{enemy}に' + ('勝った' if kind == 'boss_win' else '敗れた')
    if kind == 'boss_loss' and type(beat.get('enemy_hp')) is int and beat['enemy_hp'] > 0:
        text += f'。ボスの残り体力は{beat["enemy_hp"]}'
    return text


def _score(beat, falls):
    """How much a viewer would care, for the headline."""
    kind = beat['kind']
    base = {'boss_win': 100, 'boss_loss': 90, 'boss_entered': 75, 'fell': 70, 'retaken': 68,
            'taken': 66, 'assault_loss': 45, 'held': 30, 'held_loss': 40}.get(kind, 10)
    if kind in {'fell', 'retaken'}:
        base += min(15, 5 * max(0, falls.get(beat.get('castle'), 0) - 1))
        base += 3 if beat.get('ally') else 0     # a fall with a face tells better
    if kind == 'held':
        base += min(25, 6 * (beat['times'] - 1))
        if type(beat.get('ally_hp')) is int and 0 < beat['ally_hp'] <= CLOSE_CALL_HP:
            base += 25
    return base


def plan_lines(policy, chapter, names):
    """What the campaign is doing, in the words of the actual ruleset."""
    from . import hanjuku_chart as chart

    boss = chart.BOSSES.get(chapter)
    lines = [f'第{chapter}話' + ('（最終話）' if chapter == FINAL_CHAPTER else '')
             + (f'の最終目標は、ボスの{boss}が待つ城を落とすこと' if boss else '')]
    book = policy.get('boss_staging')
    if not isinstance(book, dict) and isinstance(policy.get('plan'), dict):
        book = policy['plan'].get('boss_staging')
    spec = chart.boss_staging(chapter)
    castle = names(spec.get('castle')) if isinstance(spec, dict) else None
    if castle and isinstance(book, dict) and book.get('chapter') == chapter:
        if book.get('phase') == 'gathering':
            lines.append(f'いまは主人公と主力を{castle}に集めている段階で、ボスへの出撃はその後')
        elif book.get('phase') == 'ready':
            lines.append(f'主人公は{castle}に入り、主力もそこへ集めながら、ボスの城へ将軍を順に送る作戦')
            lines.append(f'主力を{castle}に集めているぶん、ほかの城は少人数で守っている')
    return lines


def build(rows, policy, chapter, start, end, names, *, owned=(), enemy=()):
    """The bounded story, or ``None`` when the chapter is unknown."""
    if type(chapter) is not int:
        return None
    from . import hanjuku_chart as chart

    owned = [name for name in owned if names(name)]
    enemy = [name for name in enemy if names(name)]
    found = beats(rows, chapter, names, owned=owned)
    window = [beat for beat in found if start <= beat['at'] <= end]
    merged = _streaks(found)
    recent = [beat for beat in merged if start <= beat['at'] <= end]
    falls = {}
    for beat in found:
        if beat['kind'] == 'fell':
            falls[beat['castle']] = falls.get(beat['castle'], 0) + 1

    value = {'plan': plan_lines(policy, chapter, names)}
    boss = chart.BOSSES.get(chapter)
    if boss:
        value['boss'] = boss
    if owned:
        value['our_castles'] = owned
    if enemy:
        value['enemy_castles'] = enemy

    activity = {}
    for beat in recent:
        if beat.get('castle') and beat['kind'] not in {'boss_win', 'boss_loss'}:
            weight = 3 if beat['kind'] in {'fell', 'retaken', 'taken'} else 1
            activity[beat['castle']] = activity.get(beat['castle'], 0) + weight
    threads = []
    for castle in sorted(activity, key=lambda name: (-activity[name], name))[:MAX_THREADS]:
        lines = [_line(beat) for beat in merged if beat.get('castle') == castle][-MAX_THREAD_BEATS:]
        thread = {'castle': castle, 'flow': lines}
        if falls.get(castle):
            thread['fall_count'] = falls[castle]
        if castle in owned or castle in enemy:
            thread['now'] = '味方の城' if castle in owned else '敵の城'
        threads.append(thread)
    if threads:
        value['threads'] = threads
    others = [_line(beat) for beat in recent
              if beat.get('castle') not in {thread['castle'] for thread in threads}
              or beat['kind'].startswith('boss_')]
    if others:
        value['others'] = others[-6:]
    turned = {}
    for beat in recent:
        if beat['kind'] in {'fell', 'taken', 'retaken'}:
            turned[beat['castle']] = beat['at']

    def score(beat):
        # A fall already won back, or a capture already lost again, is not
        # where the castle stands now; the later turn is the news.
        undone = (beat['kind'] in {'fell', 'taken', 'retaken'}
                  and turned[beat['castle']] > beat['at'])
        return _score(beat, falls) - (15 if undone else 0)

    ranked = sorted(recent, key=lambda beat: (score(beat), beat['at']))
    if ranked and score(ranked[-1]) >= 40:
        value['headline'] = _line(ranked[-1])
        value['_top'] = ranked[-1]

    value['_counts'] = {
        'captures': [beat['castle'] for beat in window if beat['kind'] in {'taken', 'retaken'}],
        'falls': [beat['castle'] for beat in window if beat['kind'] == 'fell']}
    shown = {thread['castle'] for thread in threads}
    value['_facts'] = _facts([beat for beat in found
                              if beat['at'] >= start or beat.get('castle') in shown])
    return value


def _facts(found):
    """Grounding facts: every result and ownership change the story retells."""
    facts = []
    for beat in found[-MAX_BATTLES:]:
        kind, castle = beat['kind'], beat.get('castle')
        if beat.get('ally') and beat.get('enemy') and kind != 'boss_entered':
            outcome = ('loss' if kind in {'fell', 'held_loss', 'assault_loss', 'road_loss',
                                          'boss_loss'} else 'win')
            fact = {'kind': 'battle_result', 'outcome': outcome,
                    'ally': beat['ally'], 'enemy': beat['enemy']}
            fact.update({key: beat[key] for key in ('ally_hp', 'enemy_hp') if key in beat})
            if castle:
                fact['castle'] = castle
            facts.append(fact)
        elif beat.get('ally'):
            facts.append({'kind': 'boss_entered', 'general': beat['ally']})
        if kind in {'taken', 'retaken'}:
            facts.append({'kind': 'castle_owned_observed', 'castle': castle})
        elif kind == 'fell':
            facts.append({'kind': 'castle_lost_observed', 'castle': castle})
    return facts


def focus(story):
    """The headline as the recap's centrepiece, without a canned motive."""
    beat = story.get('_top') if isinstance(story, dict) else None
    if not isinstance(beat, dict):
        return None
    kind = beat['kind']
    category = ('battle' if kind.startswith('boss_') else
                'defense' if kind in {'fell', 'held', 'held_loss'} else 'sortie')
    feature = {'fell': '城の陥落', 'retaken': '城の奪還', 'taken': '城の占領',
               'held': '城の防衛', 'held_loss': '城の防衛', 'boss_entered': 'ボス城への突入',
               'boss_win': 'ボス戦', 'boss_loss': 'ボス戦'}.get(kind, '城攻め')
    value = {'category': category, 'feature': feature, 'plain': _line(beat), 'not_result': False}
    for key in ('ally', 'enemy', 'castle'):
        if beat.get(key):
            value[key] = beat[key]
    return value


def public(story):
    """The part shown to the model; private keys only feed validation."""
    return {key: value for key, value in story.items() if not key.startswith('_')}
