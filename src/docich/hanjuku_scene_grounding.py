"""Bind spoken quantities and battle outcomes to their observed subjects.

Free wording is allowed, but a number borrowed from another general or metric
is not evidence. Ambiguous quantitative clauses are silent rather than guessed.
"""
from __future__ import annotations

import re
import unicodedata


def _mentions(text, names, *, subject=False):
    found = []
    for name in names:
        # "エピィ将軍が勝ちました" is the same subject as "エピィが…".
        suffix = r'(?:将軍)?(?:が|は|も)' if subject else ''
        found += [(m.start(), m.end(), name) for m in re.finditer(re.escape(name) + suffix, text)]
    return sorted(found)


def _outcomes_match(text, facts):
    results = [fact for fact in facts if fact['kind'] == 'battle_result']
    names = {fact[key] for fact in results for key in ('ally', 'enemy')}
    # These formulations can mean death, planned damage or a result. Do not
    # promote them to an observed win merely because an HP value is known.
    if re.search(r'倒し(?:た|ました)|撃破(?:した|しました)|打ち負か', text):
        return False
    verbs = re.compile(r'勝|制し|撃退(?:した|しました)|退け(?:て|た|ました)|負け|敗[れ北戦]')
    for match in verbs.finditer(text):
        if not results:
            return False
        before = re.split(r'[。！？]', text[:match.start()])[-1]
        subjects = _mentions(before, names, subject=True)
        # Xの攻撃 is an object/modifier, not the subject of a following loss.
        # Only the direct nominal predicate Xの勝利/敗北 binds X via の.
        direct = [name for name in names
                  if before.endswith(name + 'の') or before.endswith(name + '将軍の')]
        if direct:
            subject = max(direct, key=len)
            end = len(before) - (3 if before.endswith(subject + '将軍の') else 1)
            subjects = [(end - len(subject), len(before), subject)]
        win = not re.match(r'負け|敗', match.group())
        if not subjects:
            # Elliptical Japanese: "ミュスカデには敗れ" names only the opponent.
            opponents = [name for name in names
                         if re.search(re.escape(name) + 'に', before)]
            inferred = [fact for fact in results
                        if fact.get('outcome') == ('win' if win else 'loss')
                        and fact.get('enemy') in opponents]
            if len(inferred) != 1:
                return False
            subjects = [(0, 0, inferred[0]['ally'])]
        subject = subjects[-1][2]
        candidates = [fact for fact in results
                      if subject == fact['ally' if (fact['outcome'] == 'win') == win else 'enemy']]
        if not candidates:
            return False
        opponents = [(m.start(), name) for name in names
                     for m in re.finditer(re.escape(name) + 'に', before[subjects[-1][1]:])]
        if opponents and all(max(opponents)[1] != fact['enemy' if subject == fact['ally'] else 'ally']
                             for fact in candidates):
            return False
        after = re.split(r'[、,。！？]', text[match.start():])[0]
        # Accept a positive result formulation, not arbitrary conjugations of
        # 勝. A win fact cannot license "勝てません" or "勝たなかった".
        if (not re.match(r'勝(?:ち|って|った|利|てた|し|して|ち返し|ち越し)|連勝|制し|'
                         r'撃退(?:した|しました)|退け(?:て|た|ました)|負け|敗[れ北戦]', after)
                or re.search(r'ない|なかった|ません|ず|ぬ|なさそう', after)):
            return False
    return True


def _number_matches(text, match, facts):
    value = int(match.group())
    before = re.split(r'[、,。！？]', text[:match.start()])[-1]
    sentence = re.split(r'[。！？]', text[:match.start()])[-1]
    moments = re.findall(r'戦闘開始時|戦闘終了時|開戦時|終了時', sentence)
    moment = moments[-1] if moments else None
    after = text[match.end():]
    all_names = {fact[key] for fact in facts for key in ('ally', 'enemy', 'castle', 'card') if key in fact}
    names = _mentions(before, all_names)
    owner = names[-1][2] if names else None
    tail = before[names[-1][1]:] if names else before

    for fact in facts:
        kind = fact['kind']
        if kind in {'battle_start', 'battle_result'}:
            allowed_moments = {'開戦時', '戦闘開始時'} if kind == 'battle_start' else {'終了時', '戦闘終了時'}
            if (owner in {fact['ally'], fact['enemy']} and moment in allowed_moments
                    and re.search(r'HP|体力', before)
                    and re.fullmatch(r'[のはが：:=\s]*(?:(?:開戦時|戦闘開始時|終了時|戦闘終了時)[のはが\s]*)?'
                                     r'(?:HP|体力)[のはが：:=\s]*', tail)):
                key = 'ally_hp' if owner == fact['ally'] else 'enemy_hp'
                if fact.get(key) == value:
                    return True
        elif kind == 'soldier_refill_receipt':
            if (re.fullmatch(r'(?:(?:自軍|味方|こちら)の)?(?:補充後の)?'
                             r'(?:総兵士数|兵士総数|総数|合計|兵士数)[はが：:=\s]*', before)
                    and fact['soldiers_after'] == value):
                return True
            if (re.fullmatch(r'(?:(?:自軍|味方|こちら)の)?兵士[をはが\s]*', before)
                    and re.match(r'人(?:を)?(?:補充|購入)', after)
                    and fact['qty'] == value):
                return True
        elif kind == 'egg_priority_replan':
            if (re.fullmatch(r'(?:(?:自軍|味方|こちら)の)?兵士(?:数)?[はが：:=\s]*', before)
                    and fact['soldiers'] == value):
                return True
        elif kind == 'chikujou':
            if (owner == fact['castle'] and re.search(r'(?:築城費|費用|支払額)[はが：:=\s]*$', tail)
                    and fact['cost'] == value):
                return True
        elif kind == 'card_decision':
            if owner != fact['card']:
                continue
            labels = {
                'raw_damage_min': r'吸収前の(?:ダメージ|損害)(?:下限)?',
                'enemy_soldier_hp_upper': r'敵兵士の(?:HP|吸収)(?:上限)?',
                'damage_lower_bound': r'(?:ダメージ|損害)下限',
                'remaining_hp_upper': r'残りHP上限',
            }
            labelled = [(m.end() - m.start(), key) for key, pattern in labels.items()
                        for m in re.finditer(pattern + r'(?:は|が|の|計算上|見積もりで|：|:|=|\s)*$', tail)]
            if labelled and fact.get(max(labelled)[1]) == value:
                return True
    return False


#: Words that point away from the castle named before.
OTHER_CASTLE = r'ほか|他|別|残[るり]|もう[一1ひ]|さらに|敵の'


def _castle_results_match(text, facts, *, allow_unnamed=False):
    castles = {fact['castle'] for fact in facts if 'castle' in fact}
    if allow_unnamed:
        # A castle without an event of its own is still a named castle: without
        # it "ファンゴルは奪還" would borrow the previous one's evidence.
        from . import hanjuku_chart as chart
        castles |= {name for chapter in range(1, 13) for name in chart.castles(chapter)}
    for match in re.finditer(r'占領|奪取|奪還|制圧|奪われ|失っ|失い|陥落|落城', text):
        kind = ('castle_lost_observed' if re.match(r'奪われ|失|陥落|落城', match.group())
                else 'castle_owned_observed')
        before = re.split(r'[、,。！？]', text[:match.start()])[-1]
        after = text[match.end():match.end() + 16]
        if re.match(r'(?:た|て|い)?城[もはが]?[0０]', after):
            continue  # "失った城も0" is a count, not an observed loss
        if re.search(r'ありません|ない|なし|おらず', after[:16]):
            continue  # "占領も喪失もありません" is a zero claim
        if re.match(r'(?:ても|たら|なら|場合|としても)', after):
            continue  # "たとえ失っても" is hypothetical, not an observation
        names = _mentions(before, castles)
        if not names:
            # A long narrative may say "城を失って" without repeating the name.
            # Accept it only when the snapshot has exactly one fact of that kind.
            matching = [fact for fact in facts if fact['kind'] == kind]
            # "アファニアが陥落しました。この城は奪還にも成功した" refers back.
            # "一度失ったブラックランドを" names the castle right after the verb.
            following = re.match(r'(?:し|さ|れ)*た', after) if allow_unnamed else None
            if following and any(text[match.end() + following.end():].startswith(fact['castle'])
                                 for fact in matching if fact.get('castle')):
                continue
            earlier = _mentions(text[:match.start()], castles) if allow_unnamed else []
            between = text[earlier[-1][1]:match.start()] if earlier else ''
            refers_back = (not re.search(OTHER_CASTLE, between)
                           and (not re.search(r'[。！？]', between)
                                or re.search(r'(?:この|その|同じ)城|同城', between)))
            if earlier and refers_back and any(
                    fact.get('castle') == earlier[-1][2] for fact in matching):
                continue
            if (allow_unnamed and len(matching) == 1 and re.search(r'城|拠点', before)
                    and not re.search(OTHER_CASTLE, before)):
                continue
            return False
        if not any(fact['kind'] == kind and fact.get('castle') == names[-1][2] for fact in facts):
            return False
        after = re.split(r'[、,。！？]', text[match.start():])[0]
        if re.search(r'ない|なかった|ません|ず|ぬ', after):
            return False
    return True


def outcomes_match(text, facts):
    """Public battle-result claim check shared with periodic commentary."""
    return _outcomes_match(text, facts)


def castle_results_match(text, facts, *, allow_unnamed=False):
    """Public castle-ownership claim check shared with periodic commentary."""
    return _castle_results_match(text, facts, allow_unnamed=allow_unnamed)


def claims_match(text, facts):
    text = unicodedata.normalize('NFKC', text)
    if (re.search(r'[-−+＋][0-9]|[0-9]\.[0-9]', text)
            or not _outcomes_match(text, facts) or not _castle_results_match(text, facts)):
        return False
    kinds = {fact['kind'] for fact in facts}
    if (re.search(r'回復(?:しました|した|完了|済み)|回復させ', text)
            or 'soldier_refill_receipt' not in kinds
            and re.search(r'補充(?:した|しました|済み|完了)|購入(?:した|しました)', text)
            or 'chikujou' not in kinds
            and re.search(r'(?:築城|増築)(?:した|しました|済み|完了)', text)):
        return False
    return all(_number_matches(text, match, facts) for match in re.finditer(r'[0-9]+', text))
