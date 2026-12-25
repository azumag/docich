"""Fine-grained tactics for the recap (owner 2026-12-25: かなり細かい粒度で).

One text per general, enemy general, monster, castle road, first defender, kit
pair, bought card, status and battle situation. The texts of the first groups
are derived from the reference tables, so every number and name in them is a
table value; ``shown`` gives the keys one decision record proves. Keys are
ASCII ("group:id") because the scene file they wait in is bounded.
"""
from __future__ import annotations

from docich.hanjuku_speedrun import hanjuku_reference as ref
from docich.hanjuku_speedrun.hanjuku.strategy import rta_charts

GENERALS = {name: n for n, name in enumerate(ref.GENERAL_STATS)}
MONSTERS = {name: n for n, name in enumerate(ref.EGG_MONSTER_STATS)}
CARDS = {name: row['id'] for name, row in ref.CARDS.items()}


def _egg_name(kind):
    return ref.EGG_TYPE_RULES.get(kind, {}).get('display', kind + 'エッグ')


def _general(name):
    """Why this general is sent the way he is."""
    hp, combat, _bonus, egg, _thought = ref.GENERAL_STATS[name]
    head = f'{name}は最大HP{hp}、戦闘の値が{combat}の将軍。'
    if egg == '－' and hp * combat >= 600:
        return head + '卵は無いが地力があるので、強い切り札を持たせて、将軍のまま勝ちきる役を任せる'
    if egg == '－' and hp <= 35:
        return head + '卵が無く打たれ弱いので、切り札を最初から惜しまず使い、次の将軍へつなぐ'
    if egg == '－':
        return head + '卵が無いぶん、切り札3枚の組み合わせで勝負が決まる'
    if hp <= 40:
        return head + f'打たれ弱いが{_egg_name(egg)}を持っている。危なくなる前に召喚して、将軍への攻撃を防ぐ'
    if hp * combat >= 700:
        return head + f'{_egg_name(egg)}も持つ主力なので、守りの堅い城や、続けて戦う城へ送りたい'
    if combat >= 11:
        return head + 'HPのわりに攻めが強いので、最初の切り札で流れをつかみ、押し合いでそのまま勝ちにいく'
    return head + f'まず切り札で戦い、苦しくなったら{_egg_name(egg)}で立て直す'


def _enemy(name):
    """What is minded against this enemy: his egg first, then his strength."""
    from docich.hanjuku_speedrun.hanjuku_egg_reference import enemy_egg_triggers
    hp, combat, _bonus, egg, _thought = ref.GENERAL_STATS[name]
    egg_ai = enemy_egg_triggers(name)
    if egg_ai.has_egg is False:
        return (f'敵の{name}は卵を持たないが、戦闘の値が{combat}と高い。召喚の心配が無いので、強い切り札を思いきり重ねる'
                if combat >= 11 else
                f'敵の{name}は最大HP{hp}で、卵を持たない。召喚の心配が無いので、押し込みすぎを気にせず連打で攻められる')
    if egg_ai.opening_card_sum is False:
        return f'敵の{name}は卵を持っていても、こちらの札や位置をきっかけには使ってこない。落ち着いて削っていく'
    if egg_ai.clash_position and egg_ai.wall_mod4:
        return f'敵の{name}は、ぶつかった時にも壁ぎわでも卵を使う。最大HPは{hp}なので、卵を落とすか一気に削るかを最初に決める'
    if egg_ai.clash_position:
        return f'敵の{name}は、体がぶつかった時に卵を使いやすい。ぶつかる前に切り札を当てて、召喚の機会を減らす'
    return f'敵の{name}は、壁ぎわまで押し込まれると卵を使いやすい。最後のひと押しを切り札で決めると、召喚を避けやすい'


def _best(skills):
    return max(skills, key=lambda row: max(row[1], row[2]) * row[3])


def _monster(name, ours):
    """The one property of a monster that decides how it is played."""
    hp, attack, defence, _hit, speed = ref.EGG_MONSTER_STATS[name]
    skills = [row for row in (ref.MONSTER_ATTACK_DATA.get(name) or {}).values()]
    names = [row[0] for row in skills]
    who = f'味方の{name}' if ours else f'敵の{name}'
    for group, mine, theirs in (
            (ref.MONSTER_INSTANT_DEATH_SKILLS, 'は、将軍を一度で負かす力がある。相手が将軍のうちに決めたい',
             'は、将軍を一度で負かす力がある。将軍のまま向き合わず、早めにこちらも召喚したい'),
            (ref.MONSTER_SELF_DESTRUCT_SKILLS, 'は、自分も倒れるかわりに勝負を終わらせる技。傷ついた時の決め手になる',
             'は自爆の技。残りのHPが多いうちほど危ないので、先に大きく削っておく'),
            (ref.MONSTER_HALVE_SKILLS, 'は、相手のHPを半分にする技。HPの多い相手に最初に当てるほど得をする',
             'は、こちらのHPを半分にする技。長引くほど削られるので、短い手数で決めにいく'),
            (ref.MONSTER_DRAIN_SKILLS, 'は、削りながら自分を回復できる技。少し傷ついてから使うと無駄がない',
             'は、こちらを削りながら回復する技。小さい攻撃では追いつかないので、大きな一撃を重ねる'),
            (ref.MONSTER_HEAL_SKILLS, 'は回復の技。HPが減っていない時は使わず、攻撃に手番を回す',
             'は回復の技。少しずつ削るより、まとまったダメージを続けて入れたい'),
            (ref.MONSTER_STATUS_ONLY_SKILLS, 'は、相手の動きを止める技。止まっている間に、もう一つの技で削る',
             'は、こちらの動きを止める技。決まると手が出せなくなるので、早めの決着をねらう')):
        skill = next((skill for skill in names if skill in group), None)
        if skill:
            return f'{who}が使う「{skill}」{mine if ours else theirs}'
    strong = _best(skills) if skills else None
    if strong and max(strong[1], strong[2]) == 0:
        return f'{who}の技には、まともなダメージが無い。' + ('召喚しても守りにしかならないので、戻して切り札に頼る' if ours
                                              else '卵も切り札も温存して、普通の攻撃で相手をする')
    if strong and strong[3] >= 3:
        return f'{who}の「{strong[0]}」は、{strong[3]}回続けて当たる技。' + (
            '合計のダメージで見て、手数の多いこちらを選ぶ' if ours else '守りの弱い召喚獣では受けきれないので、先に削る')
    if strong and strong[4]:
        return f'{who}の「{strong[0]}」は、相手全体に当たる技。' + (
            '兵士を連れた将軍なら、まとめて削れる' if ours else '兵士に守られていても、将軍まで傷を受ける')
    if speed >= 12:
        return f'{who}は速さが{speed}と高い。' + ('先に動けるので、押しきれる相手なら攻撃を続ける' if ours
                                        else '先に動かれるつもりで、HPに余裕を持って向き合う')
    if defence >= 9:
        return f'{who}は守りの値が{defence}と高い。' + ('粘って相手を削り、将軍を守る壁になる' if ours
                                          else '小さい攻撃は通りにくいので、固定で大きく効く切り札を使う')
    if hp >= 400:
        return f'{who}はもとのHPが{hp}と多い。' + ('長い削り合いに向くので、あせらず強いほうの技を続ける' if ours
                                        else '一度では終わらない相手なので、切り札と召喚獣を順番に使って削る')
    if ours:
        return f'{who}はもとのHPが{hp}、攻撃が{attack}の召喚獣。' + (f'主力の技は「{strong[0]}」。倒れたら切り札に切り替える'
                                                     if strong else '倒れたら切り札に切り替える')
    return f'{who}はもとのHPが{hp}、攻撃が{attack}の召喚獣。' + (f'「{strong[0]}」を受けきれるうちに、先に削りきる'
                                                 if strong else '受けきれるうちに、先に削りきる')


def _roads():
    """{(chapter, castle): text}: which taken castle opens the way to this one."""
    out = {}
    for chapter, rules in rta_charts.RULES.items():
        for rule in rules:
            taken = rule['when'].get('captured')
            if not taken or not rule['when'].get('not_captured') or len(taken) != 1:
                continue
            for wish in rule.get('send', ()):
                target = wish['target']
                if wish.get('purpose') != 'move' and target not in ('ボス', *taken):
                    out.setdefault((chapter, target), f'{target}は、{taken[0]}を味方にした次に攻める城。取ったばかりの城を足場にすると、行軍が短くて済む')
    return out


def _defenders():
    """{(chapter, castle): text}: who waits there and what is carried for him."""
    from docich.hanjuku_speedrun.hanjuku_egg_reference import enemy_egg_triggers
    out = {}
    for chapter, castles in rta_charts.FIRST_DEFENDERS.items():
        for castle, names in castles.items():
            eggs = [name for name in names if enemy_egg_triggers(name).has_egg]
            who = 'と'.join(names)
            if eggs and len(names) > 1:
                what = f'卵を持つ{"と".join(eggs)}には卵を落とす札を当て、残りの相手に強い札を残しておく'
            elif eggs:
                what = '卵持ちなので、卵を落とす札か、一度で勝負を決める札を持たせる'
            elif len(names) > 1:
                what = '続けて戦うことになるので、最初の戦いで切り札を使いきらない'
            else:
                what = '卵を持たない相手なので、ダメージの大きい札だけで組み合わせられる'
            out[chapter, castle] = f'第{chapter}話の{castle}は、最初に{who}が守っている。{what}'
    return out


def _fights():
    out = {}
    for rows in rta_charts.FIGHTS.values():
        for row in rows:
            if row['enemy'] in GENERALS:
                out[row['enemy']] = f"{row['enemy']}との戦い方は決めてある。" + row['note'].replace('倒し、', '崩し、')
    return out


def _why_buy(card):
    row = ref.CARDS[card]
    if row['boss_damage'] >= 80:
        why = f"ボスに{row['boss_damage']}のダメージが見込めるため。ボスへ続けて挑む人数分を先にそろえておく"
    elif row['egg_drop'] >= 8:
        why = '敵の卵を落とす力が強いため。卵持ちの城が続くと、すぐに足りなくなる'
    elif row['monster_damage'] >= 90:
        why = f"召喚獣に{row['monster_damage']}のダメージが見込めるため。敵に召喚された後の備えになる"
    elif row['general_damage'] >= 30:
        why = f"将軍に{row['general_damage']}のダメージが見込めるため。城を攻める部隊に広く配れる"
    elif row['effect']:
        why = 'ダメージより追加の効果をねらうため。強い札と組み合わせると働きが大きくなる'
    else:
        why = '部隊の空いた枠を安く埋めるため。手ぶらで出撃する将軍を減らせる'
    return f'{card}を買い足すのは、{why}'


PAIRS = {
    ('クースカン', 'ミックミー'): 'クースカンで相手のHPを半分にしてから、ミックミーの大きなダメージを当てる。HPの多い将軍に効く組み合わせ',
    ('クースカン', 'ファバード'): 'ファバードで大きく削り、残った相手や次の将軍にはクースカンを使う。1人で続けて戦うための組み合わせ',
    ('ブラッキー', 'クースカン'): 'ブラッキーとクースカンはどちらも番号が小さい。残りの1枠に強い札を入れても、敵の卵を誘いにくい',
    ('グリンボー', 'ファバード'): 'グリンボーで卵を落としてから、ファバードで仕上げる。召喚を防いでから大技を出す順番が大事',
    ('イッテツーン', 'ファバード'): 'イッテツーンは番号が0番。ファバードと一緒に持っても合計が増えず、敵の卵を誘わずに済む',
    ('フットバース', 'ファバード'): 'フットバースで先に兵士と卵を崩し、ファバードで将軍をねらう。敵の召喚を防ぐための順番',
    ('マグネガキン', 'ファバード'): 'マグネガキンで相手の攻撃力を下げてから、ファバードを使う。自分のHPが減っても耐えやすくなる',
    ('エンジェリン', 'ファバード'): 'ファバードで減った自分のHPは、エンジェリンで満タンに戻せる。弱点を打ち消し合う組み合わせ',
    ('エンジェリン', 'マグネガキン'): 'マグネガキンで攻撃をやわらげ、傷ついたらエンジェリンで回復する。長い戦いに耐えるための組み合わせ',
    ('エンジェリン', 'ハリケーン'): '召喚獣で戦い、倒れたらハリケーンで削り、エンジェリンで卵を戻す。ボスに休みなく攻撃を続ける組み合わせ',
    ('エンジェリン', 'イッテツーン'): 'エンジェリン2枚と番号0番のイッテツーンなら、合計は47以下に収まる。回復を重ねて粘る組み合わせになる',
    ('グリンボー', 'ブラッキー'): 'グリンボーとブラッキーは、小さなダメージを重ねる組み合わせ。強い札をボス用に残したいときに使う',
    ('グリンボー', 'クースカン'): 'クースカンで半分に減らし、グリンボーで残りを削る。安い札だけでも、弱った相手なら勝負を決められる',
    ('ゼンマイン', 'ファバード'): 'ゼンマインとファバードは、将軍にも召喚獣にも効く。相手が先に卵を使っても、札が無駄にならない',
    ('ゼンマイン', 'マグネガキン'): 'ゼンマインとマグネガキンは、どの相手にも安定して効く。相手が分からない城へ行くときに向いている',
    ('クースカン', 'ゼンマイン'): 'クースカンで兵士ごと弱らせて、ゼンマインで将軍をねらう。兵士を連れたボスにも使える順番',
    ('ミックミー', 'ファバード'): 'ミックミーとファバードを重ねると、番号の合計が48以上になる。だから卵を持たない相手の城にだけ持っていく',
    ('ハリケーン', 'ビッグウェイブ'): 'ハリケーンもビッグウェイブも、ボスに100のダメージが見込める。卵の無い将軍でも、ボスに傷を残せる組み合わせ',
    ('ハリケーン', 'ハリケーン'): '同じハリケーンを何枚も持つのはボス戦のため。何度でも同じだけ削れるので、残りHPの計算が立てやすい',
    ('ファバード', 'ファバード'): 'ファバードを何枚も持つと、使うたびに自分のHPが半分になる。それでもボスに傷を残すことを優先する組み合わせ',
    ('ミックミー', 'ミックミー'): 'ミックミーを2枚重ねると、丈夫な将軍でも召喚の前に追い込める。敵の卵に頼らせないための組み合わせ',
    ('イッテツーン', 'イッテツーン'): 'イッテツーンを2枚持つのは、城に将軍が続けて出てくるため。2人目の卵も落とせるように備えている',
    ('クースカン', 'クースカン'): 'クースカンを重ねるのは、HPの多い兵士を連れた相手のため。半分を続けるほど、白兵戦で届く相手になる',
    ('グリンボー', 'グリンボー'): 'グリンボーを2枚持つのは、番号が小さく安いから。1枚で卵を落とし、もう1枚は次の将軍に回せる',
}
STATUS = {
    '眠り': '相手を眠らせる技は、効き目が短い。眠っている間に、すぐ次の攻撃を重ねる',
    '恐怖': '相手を怖がらせる技が決まると、その間は反撃が来ない。守りの弱い召喚獣でも攻めに回れる',
    '気絶': '気絶は、眠りよりも長く相手を止められる。HPが負けている時に、流れを変えるために使う',
    '不動': '相手を動けなくする技は、ダメージが無いかわりに時間をかせげる。先に決めたほうが有利になる',
    '石化': '石化は、動きを止める効果の中でいちばん長い。決まれば、かなりの間こちらだけが攻撃できる',
    '号泣': '相手を泣かせる技も、動きを止める手段の一つ。止まっている間は、こちらの攻撃が外れない',
    '高揚': '相手をうっとりさせる技は、効き目が短い。決まったら迷わず、威力の高い技へ切り替える',
    '爆笑': '相手を笑わせて動きを止める技もある。見た目はおかしいが、反撃を止める立派な守りになる',
    '粘着': '相手をねばつかせる技は、効き目が長め。何度も攻撃できるので、ダメージの低い召喚獣でも逆転をねらえる',
    '燃焼': '相手を燃やす技は、長めに動きを止められる。受けたダメージの分だけ早く解けるので、大技を先に当てる',
    '凍結': '相手を凍らせる技は、かなり長く動きを止められる。その間に、できるだけ手数を重ねる',
    '目回': '相手の目を回す技は、当たらなければ何も起きない。続けて外れるようなら、ダメージの技に戻す',
    '照れ': '相手を照れさせる技は、そこそこ長く動きを止める。将軍よりも、召喚獣が相手のほうが決まりやすい',
}
SITUATIONS = {
    'near_even': 'HPも戦闘力も近い相手との戦いは、最初の切り札で差をつける。五分のまま押し合うと、運に左右されやすい',
    'soldiers_full': '相手が兵士を6人そろえている。切り札のダメージは兵士が先に受けるので、まず兵士を減らすことを考える',
    'soldiers_none': '兵士のいない将軍には、切り札のダメージがそのまま届く。続けて戦っている相手には、強い札がよく通る',
    'our_soldiers': '味方の兵士がそろっているうちは、将軍への攻撃を兵士が受けてくれる。序盤の押し合いで優位を作る',
    'worn_start': '傷ついた将軍が続けて戦うときは、長引かせず、残った切り札を先に使って短く終わらせる',
    'big_enemy': '相手のHPがこちらの2倍以上ある。正面から殴り合わず、半分にする札や召喚獣で差を詰める',
    'tiny_enemy': '相手のHPが残りわずかなら、切り札は使わない。普通の攻撃だけで終わらせて、次の戦いに札を残す',
    'high_enemy': '最大HPが80を超えるような将軍には、小さい札をいくつ当てても届きにくい。一枚で大きく削れる札を先に使う',
    'close_win': 'ぎりぎりのHPで勝った将軍は、続く敵にそのまま挑むと負けやすい。後から来る部隊に、城攻めの仕上げを任せる',
    'clean_win': '無傷で勝てば、将軍を休ませずに次の城へ送れる。切り札を1枚多く使っても、結果として早くなる',
    'loss_chip': '負けた戦いにも意味がある。弱った相手へ次の部隊を続けて当てれば、少ない札で勝てる',
    'cards_kept': '切り札を残して勝てた。残った札は、その将軍が次の戦いでまた使える',
    'defense_hold': '城の守りに成功すると、攻めてきた将軍の分だけ敵の戦力が減る。攻められるのも、悪いことばかりではない',
    'defense_worn': '守りの戦いで傷ついた将軍は、続けて攻められると危ない。だから城には、できれば2人以上を置いておく',
    'field_fight': '道の途中の戦いでも切り札は減る。城に着くころに手札が細くなるので、後ろから続けて部隊を送っておく',
    'winter': '冬の戦いが得意な将軍もいる。季節で強さが変わるので、名前だけでなく時期も頭に入れておく',
    'spring': '春に力を出しやすい将軍がいる。同じ将軍でも、季節によって頼りになる度合いが変わる',
    'summer': '夏が得意な将軍もいる。月が進むと季節が変わり、得意な将軍も入れ替わっていく',
    'autumn': '秋に強い将軍は少なめ。だから季節に頼らず、切り札と人数で押していく',
    'egg_last': '卵の残りが1回になった将軍は、使うとあとが無い。月はじめの回復まで、できるだけ切り札で戦わせる',
    'egg_full': '卵の残りが十分な将軍は、危なくなったら早めに召喚できる。強い相手のいる城へ優先して送る',
    'egg_none': '卵が使えなくなった将軍には、切り札を多めに持たせる。召喚できない分を、手札で埋め合わせる',
    'crowd': '一つの城に将軍がたまっている。待たせておくと戦力にならないので、前線に近い城へ順に動かしていく',
    'thin': '城に残る将軍が少ない。前へ出しすぎると空き城になるので、守りの人数を先に決めてから送り出す',
    'half_map': '城の半分以上を押さえると、出撃できる場所が増える。敵の城を別々の方向から同時に攻められる',
    'last_castle': '残る敵の城は一つ。ここに戦力を集めるが、ほかの城を空けて取り返されないように気をつける',
    'first_castles': '章のはじめは味方の城が少ない。守る場所も少ないので、動ける将軍を思いきって前へ出す',
    'rich': 'お金に余裕があるうちは、将軍の数と切り札の両方をそろえる。使わずに残しても、タイムは縮まらない',
    'poor': 'お金が少ない月は、卵の回復や将軍の募集を先にする。切り札は、いま必要な分だけにしぼる',
    'level': '半熟レベルが上がると、卵から強い召喚獣が出やすくなる。城を増やすことが、戦いの強さにもつながっている',
    'army_low': '兵士が少ないと、将軍が一人で攻撃を受けることになる。次の出撃の前に、月はじめの補充で人数を戻す',
    'army_ok': '兵士は一つの部隊に6人まで。国全体の人数が足りていれば、買い足しは最小限で済む',
    'cards_three': '3枠すべてに切り札を入れて出撃する。行き先まで何度も戦うことがあるので、空きを作らない',
    'cards_same': '同じ札を何枚も持つのは、ねらいを一つにしぼるため。効き方が読めるので、使う順番に迷わない',
    'id_low': '切り札の番号の合計を小さく抑えて出撃する。強さだけで選ぶと、戦いの最初に敵が卵を使いやすくなるため',
    'attack_eggless': '相手が卵を持たないなら、番号の合計を気にしなくていい。強い札を2枚以上重ねて、短く終わらせる',
    'chain_two': '同じ城へ続けて部隊を送るのは、守りの将軍を休ませないため。先の部隊が削った相手に、次の部隊が挑む',
    'split': '部隊を別々の城へ同時に送る。片方が負けてももう片方が進むので、全体の足が止まらない',
    'weak_boss': 'ボスには、力の弱い将軍から先に行かせる。強い将軍は、相手が弱ったところに最後に当てる',
}


def _tables():
    out = {}
    for name, number in GENERALS.items():
        if name != 'しゅじんこう':
            out[f'gen:{number}'] = _general(name)
            out[f'foe:{number}'] = _enemy(name)
    for name, number in MONSTERS.items():
        out[f'our:{number}'] = _monster(name, True)
        out[f'mon:{number}'] = _monster(name, False)
    out.update({f'road:{chapter}:{list(rta_charts.FIRST_DEFENDERS[chapter]).index(castle)}': text
                for (chapter, castle), text in _roads().items() if castle in rta_charts.FIRST_DEFENDERS[chapter]})
    out.update({f'hold:{chapter}:{list(rta_charts.FIRST_DEFENDERS[chapter]).index(castle)}': text
                for (chapter, castle), text in _defenders().items()})
    out.update({f'fight:{GENERALS[name]}': text for name, text in _fights().items()})
    out.update({f'buy:{number}': _why_buy(card) for card, number in CARDS.items()})
    out.update({f'pair:{CARDS[a]}-{CARDS[b]}': text for (a, b), text in PAIRS.items()})
    out.update({f'status:{n}': text for n, text in enumerate(STATUS.values())})
    out.update({f'now:{key}': text for key, text in SITUATIONS.items()})
    return out


TACTICS = _tables()
STATUS_KEYS = {name: f'status:{n}' for n, name in enumerate(STATUS)}


def _int(value):
    return value if type(value) is int else None


def _start(record, seen, side, policy_chapter):
    from docich.hanjuku_speedrun.hanjuku_egg_reference import enemy_egg_triggers
    ally, enemy = record.get('ally'), record.get('enemy')
    ours, theirs = _int(seen.get('ally_hp')), _int(seen.get('enemy_hp'))
    # On our own castle every egg holder thinks alike, so his own habit is not told.
    habit = side != 'defense' or enemy_egg_triggers(enemy).has_egg is False
    out = [f"foe:{GENERALS.get(enemy)}" if habit else None,
           f"fight:{GENERALS.get(enemy)}" if policy_chapter in rta_charts.FIGHTS else None]
    if side == 'attack' and enemy_egg_triggers(enemy).has_egg is False:
        out.append('now:attack_eggless')
    if side == 'attack' and not record.get('castle'):
        out.append('now:field_fight')
    if ours and theirs:
        full = (ref.GENERAL_STATS.get(ally) or (0,))[0]
        out += ['now:near_even' if abs(ours - theirs) * 5 <= ours else None,
                'now:big_enemy' if theirs >= 2 * ours else None,
                'now:tiny_enemy' if theirs <= 9 else None,
                'now:high_enemy' if theirs > 80 else None,
                'now:worn_start' if full and ours * 2 <= full else None]
    out += ['now:soldiers_full' if seen.get('enemy_soldiers') == 6 else None,
            'now:soldiers_none' if seen.get('enemy_soldiers') == 0 else None,
            'now:our_soldiers' if seen.get('ally_soldiers') == 6 else None]
    return out


def _end(record, seen, side):
    ours, full = _int(seen.get('ally_hp')), (ref.GENERAL_STATS.get(record.get('ally')) or (0,))[0]
    if record.get('outcome') == 'loss':
        return ['now:loss_chip'] if side == 'attack' else []
    if record.get('outcome') != 'win' or not ours or not full:
        return []
    return ['now:clean_win' if ours >= full else 'now:close_win' if ours <= 12 else None,
            'now:cards_kept' if seen.get('cards_left_unused') else None,
            ('now:defense_worn' if ours * 2 <= full else 'now:defense_hold') if side == 'defense' else None]


def _kit(cards):
    held = [card for card in cards if card in CARDS]
    out = [f'pair:{CARDS[a]}-{CARDS[b]}' for a, b in PAIRS
           if (held.count(a) > 1 if a == b else a in held and b in held)]
    total = sum(CARDS[card] for card in held)
    out += ['now:cards_three' if len(held) == 3 else None,
            'now:cards_same' if len(held) == 3 and len(set(held)) == 1 else None,
            'now:id_low' if len(held) == 3 and total < ref.ENEMY_EGG_CARD_ID_SUM else None]
    return out


def _castle(record, chapter):
    castles = list(rta_charts.FIRST_DEFENDERS.get(chapter, ()))
    target = record.get('target')
    if target not in castles:
        return []
    return [f'{group}:{chapter}:{castles.index(target)}' for group in ('road', 'hold')]


def shown(record, chapter, policy):
    """The keys of ``TACTICS`` this decision record is evidence of."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    kind, seen = record.get('decision'), record.get('observed_metric')
    cards, seen = seen if isinstance(seen, list) else [], seen if isinstance(seen, dict) else {}
    side = record.get('side') or (policy.get('battle') or {}).get('side')
    keys = []
    if kind == 'battle_start':
        keys = _start(record, seen, side, chapter)
    elif kind == 'battle_result':
        keys = _end(record, seen, side)
    elif kind == 'sortie_confirm':
        keys = _kit(cards)
    elif kind == 'order_launched':
        target = record.get('target')
        keys = [f"gen:{GENERALS.get(record.get('general'))}", *_castle(record, chapter)]
        if target in (policy.get('captured') or ()):
            keys = keys[:1]         # a move between our castles
        elif chart.is_boss_castle(target):
            keys.append('now:weak_boss')
    elif kind == 'battle_enemy_transform_observed':
        keys = [f"mon:{MONSTERS.get(record.get('enemy'))}"]
    elif kind == 'monster_menu_choice':
        fight = policy.get('battle') or {}
        monster = str(seen.get('experience_key') or '').split('|')
        ours = fight.get('ally_monster') or (monster[5] if len(monster) > 6 else None)
        keys = [f'our:{MONSTERS.get(ours)}']
        choice, menu = {'skill1': 0, 'skill2': 1}.get(seen.get('action')), seen.get('menu') or []
        if choice is not None and choice < len(menu):
            keys.append(STATUS_KEYS.get(ref.MONSTER_STATUS_ONLY_SKILLS.get(menu[choice])))
    elif kind == 'buy':
        keys = [f"buy:{CARDS.get(record.get('card'))}"]
    elif kind == 'egg_uses_seen':
        uses = record.get('observed_metric')
        keys = [{0: 'now:egg_none', 1: 'now:egg_last', 4: 'now:egg_full', 5: 'now:egg_full'}.get(uses)]
    elif kind == 'garrison_seen':
        keys = ['now:crowd' if len(cards) >= 6 else 'now:thin' if len(cards) == 1 else None]
    elif kind == 'world_map_owners':
        own = sum(owner == 'own' for owner in seen.values())
        enemy = sum(owner == 'enemy' for owner in seen.values())
        keys = ['now:last_castle' if enemy == 1 else 'now:first_castles' if own and own <= 2 and enemy >= 3
                else 'now:half_map' if own > enemy else None]
    elif kind == 'month_seen':
        month, gold = str(record.get('month') or '').split('-')[-1], _int(record.get('gold'))
        season = ref.hanjuku_season(int(month)) if month.isdigit() else None
        keys = [{'春': 'now:spring', '夏': 'now:summer', '秋': 'now:autumn', '冬': 'now:winter'}.get(str(season)[:1]),
                None if gold is None else 'now:rich' if gold >= 1000 else 'now:poor' if gold < 200 else None]
    elif kind == 'house_hanjuku_level_observed':
        keys = ['now:level']
    elif kind == 'soldiers_seen':
        count = _int(seen.get('soldiers'))
        keys = [None if count is None else 'now:army_low' if count < 30 else 'now:army_ok']
    return [key for key in keys if key in TACTICS]
