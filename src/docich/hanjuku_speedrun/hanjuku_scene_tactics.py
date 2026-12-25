"""More tactics for the recap (owner 2026-12-25: 網羅的に): the text and what shows it was used.

``shown(record, chapter, policy)`` gives the keys one decision record proves. The facts
are the card, monster and skill tables of ``hanjuku_reference`` and the comments
of the speedrun rules; nothing here changes the play.
"""
import re

CARDS = {
    'イッテツーン': 'イッテツーンは値段がとても安いのに、敵の卵を落とす力が強い。卵持ちとの戦いの最初に使って、召喚を封じる',
    'ダイチスイム': 'ダイチスイムは安く手に入る切り札。威力は控えめなので、強い札が足りないときの穴埋めに使う',
    'ブラッキー': 'ブラッキーは将軍にも召喚獣にもまずまず効く札。ほかの札と組み合わせて、あと少し足りないダメージを補う',
    'フットバース': 'フットバースは、召喚獣やボスの防御力を半分にする札。ダメージは小さいが、続く味方の攻撃がよく通るようになる',
    'ダンスライン': 'ダンスラインは、将軍を狙う安い札。召喚獣にはほとんど効かないので、敵が卵を使う前に出す',
    'グリンボー': 'グリンボーは安いのに、将軍へのダメージが大きい札。値段のわりによく働くので、普通の城攻めに向いている',
    'カルゲンジー': 'カルゲンジーは、召喚獣やボスの攻撃力を半分にする札。受けるダメージを減らして、長く戦えるようにする',
    'ピッグローラー': 'ピッグローラーは、将軍よりも兵士や召喚獣に効く札。兵士を削ってから、残った将軍を押し込む',
    'ラピニアール': 'ラピニアールは、ダメージを与えながら召喚獣やボスの攻撃力も半分にする。攻めと守りを兼ねた札',
    'カンケリン': 'カンケリンは、将軍より召喚獣によく効く札。敵が卵を使ったあとの戦いで役に立つ',
    'デッドガン': 'デッドガンは両軍をどちらも倒れさせる札。味方の将軍も失うので、ほかに手がないときの相打ち狙いになる',
    'ノリウツール': 'ノリウツールは、使う将軍の残りHPの半分をダメージにする札。だから元気なうちに使うほど強い',
    'ブレイコウ': 'ブレイコウはダメージのない札。相手を照れさせて動きを止め、そのすきに攻める',
    'ブンシーン': 'ブンシーンは将軍への威力は小さいが、兵士と召喚獣にはよく効く。兵士の多い相手や召喚獣に向けて使う',
    'ゼンマイン': 'ゼンマインは将軍にも召喚獣にも効き、値段もほどほどの札。相手を選ばないので、組み合わせに入れやすい',
    'バルムンク': 'バルムンクは召喚獣を一撃で倒せる特別な札。ボスへのダメージもとても大きいので、ボス戦のために取っておく',
    'ミックミー': 'ミックミーは将軍へのダメージが大きいが、召喚獣にはほとんど効かない。敵が卵を使う前に、将軍へ当てたい札',
    'ファイアーボイス': 'ファイアーボイスは敵の兵士をまとめて消し去る札。守りの兵士がいなくなれば、将軍へ攻撃が直接届く',
    'グルミー': 'グルミーはダメージが大きく、卵を落とす力も切り札の中でいちばん強い。攻撃力を下げる効果まで付いた万能の札',
    'ブラックホール': 'ブラックホールは両軍の兵士をどちらもいなくする札。将軍どうしの力で勝っているときに使うと、有利になる',
    'シュプレボイス': 'シュプレボイスは敵を退却させる札。倒さずに戦いを終わらせたいときに使う',
    'ころぼぐんだん': 'ころぼぐんだんはダメージがほとんど無いが、卵を落とす力はとても強い。敵の召喚を封じるためだけに使う',
    'バグストーム': 'バグストームは、両軍の将軍と兵士のHPを半分にする札。召喚獣には大きなダメージも入るので、召喚獣を相手に使う',
    'リューキーシ': 'リューキーシは兵士をまとめて倒し、召喚獣やボスにもよく効く。兵士の多い相手に向いた札',
    'ドデカヘー': 'ドデカヘーはボスによく効く札。防御力も半分に下げるので、最初に使うと後の攻撃が伸びる',
    'マグネガキン': 'マグネガキンは、将軍とボスの両方に効き、卵を落とす力もある。相手の攻撃力も下がるので、最初の一枚に向いている',
    'キャトルミュー': 'キャトルミューは、ほとんどの将軍を一撃で倒せる貴重な札。しかも自分のHPは減らない',
    'ビッグウェイブ': 'ビッグウェイブは、将軍にも兵士にもボスにも効く大波の札。兵士を連れた相手をまとめて押し流せる',
    'ハリケーン': 'ハリケーンは将軍にはあまり効かないが、召喚獣とボスには大きなダメージが入る。だからボス戦用に買いためている',
}
CARD_KEYS = {card: 'card_' + card for card in CARDS}

CHAPTERS = {
    1: '第1話は、ゴーメン、カストーラ、スペンソニアの3つの城を順に押さえる。ボスへ出撃できる形を早く作るため',
    2: '第2話は、最初にフーリックを取り、そこから東と西の二手に分かれる。ドミノーラは、まわりの城を取り終えてから攻める',
    3: '第3話は、コラダインを取ると、パタゴーヌとイーピヨルの2方向へ攻め込める。城を取るたびに次の行き先が増えていく',
    4: '第4話は、本城から四季王の城へ直接行けない。先にビクトリアを取って、そこを攻めの拠点にする',
    5: '第5話は、いくつもの方向へ同時に部隊を出す。1か所ずつ攻めるより、行軍の待ち時間がずっと短くなる',
    6: '第6話は、残りの城が少なくなった時点で、先に将軍を前へ動かす。ボスが現れた瞬間に、近くの城から出撃するため',
    7: '第7話は、ベンゴディとレオナールの2方面から攻め上がる。片方が守りに回っても、もう片方で前へ進める',
    8: '第8話は、1つの城へ部隊を3つまで重ねて送る。先の将軍が負けても、あとの部隊がすぐに攻め直せる',
    9: '第9話は、くねくねした一本道。黒い地形は通れないので、となりの城を順番に落としていくしかない',
    10: '第10話のジュアムは、となりのケントルムかカロナックからしか攻められない。両方の道から将軍を送り込む',
    11: '第11話は、敵の城に最初から3人ずつ将軍がいる。奥へ進む道はタタールだけなので、余った将軍をそこへ集める',
    12: '第12話は、手前の城から順に取り、ヘリオポリスに将軍を集める。そこを、最後の戦いの出発点にする',
}
BOSSES = {
    1: 'クイーンは兵士に囲まれていて、切り札のダメージは兵士が先に受ける。だから札を使う順番を決めて、兵士ごと削っていく',
    2: 'にせヒーローは、見た目は将軍でもボス扱い。切り札のダメージは、将軍用ではなくボス用の数字で計算する',
    3: 'プリンスの兵士は、ふつうの兵士よりずっとHPが多い。だからHPを半分にするクースカンが、ここでは特によく効く',
    5: 'だいまおうはHPがとても多い。召喚獣の技の中でも、何度も当たる攻撃を選んでダメージを稼ぐ',
    6: '第6話のボスは、ハードマンを倒すとハードロボに姿を変える。2回戦うつもりで、続けて将軍を送り込む',
    7: 'ランパイアは、こちらが退却するとHPが戻ってしまう。だから退却せず、次の部隊も間をあけずに送る',
    8: 'ノブナーガにはハリケーンを集中させる。ボスに効く札の中では安く、数をそろえやすいため',
    9: '第9話のボスは、せいめいたい。兵士のHPが多くて白兵戦では崩せないので、クースカンで兵士ごと半分に削る',
    10: '第10話のボスへは、本城からしか出撃できない。だから前線の将軍も、いったん本城へ呼び戻して順番に送り出す',
    11: 'エッグママはHPの多いボス。HPを半分にする技もボスには8分の1しか効かないので、切り札と技のダメージを重ねて削る',
    12: '最終話のボスは、倒すたびに次の姿へ変わる。一人で勝ちきれなくても、続けて挑めるように将軍を集めておく',
}
BOSS_GATES = '着ける城は決まっていて、ほかの城から出すと途中で止まることがある。だからボスへの出撃は、前に実際に着けた城から出す'

SKILLS = {
    'skill_self_destruct': '自爆の技は、出した召喚獣も倒れるかわりに、敵の将軍も兵士もまとめて倒れさせる。勝負を一気に決める手段になる',
    'skill_instant_death': '召喚獣の即死技は、将軍が相手なら外れない。HPの多い将軍も一撃なので、使えるときは優先して選ぶ',
    'skill_halve': 'HPを半分にする技は、相手のHPが多いほど得になる。ただし、ボスには8分の1しか減らせない',
    'skill_drain': '吸収の技は、ダメージを与えながら自分のHPを回復する。召喚獣が傷ついているときほど、うまみが大きい',
    'skill_status': '動きを止める技が決まると、相手は反撃できず、こちらの攻撃は外れなくなる。ただし、決まるかどうかは運しだい',
    'skill_first': '召喚獣の技は、速さで先手を取れるものを続けて使うことがある。先に削れば、受けるダメージが減る',
    'skill_table': '召喚獣の2つの技は、威力だけでなく、相手の守りや当たる回数まで計算して比べる。名前の強そうな技が最善とは限らない',
}
MONSTERS = {
    'ダークエルフ': 'ダークエルフは即死の技を持つ召喚獣。将軍のまま戦うと一撃で負けるので、迷わずこちらも卵を使う',
    'ゾンビ': 'ゾンビは攻撃する力を持たない召喚獣。卵も切り札も使わず、普通に殴って倒す',
    'ウゴカザル': 'ウゴカザルは攻撃してこない召喚獣。もったいないので、卵や切り札は使わない',
    'ちきゅうちゃん': 'ちきゅうちゃんは自爆や、全員のHPを半分にする技を持つ召喚獣。長引かせず、早めに終わらせたい',
}
EGGS = {
    'スーパー': 'スーパーエッグから出る召喚獣は、半熟レベルで変わる。城を増やしてレベルを上げることが、卵の強化にもつながる',
    'エラベル': 'エラベルエッグは、出す召喚獣を自分で選べる卵。攻撃力や技まで見て、いちばん頼れるものを選ぶ',
    'いっぱつ': 'いっぱつエッグは一度きりの卵。使うと無くなるので、本当に負けられない戦いまで取っておく',
    'キング': 'キングエッグは一度しか使えない特別な卵。強敵との戦いまで温存しておきたい',
    'まねっこ': 'まねっこエッグは相手の召喚獣をまねる卵。先に使うより、相手が強い召喚獣を出したあとのほうが生きる',
    'サイバー': 'サイバーエッグから出るのはマシンナイト。卵の残り回数によって、召喚獣のHPが変わる',
    'かぼちゃ': 'かぼちゃエッグから出るのはランプキン。残り回数によってHPが変わるので、使うタイミングが大事になる',
    'おそなえ': 'おそなえエッグから出るのは、おめでとり。HPは1000もあるが、普通の技ではダメージを出せない。だから最初の番から自爆で決める',
    'くさってる': 'くさってるエッグから出るのは、攻撃できないゾンビ。頼りにならないので、切り札と白兵戦で勝ちにいく',
}

MORE = {
    'boss_gates': BOSS_GATES,
    'boss_wait': 'ボスへ行けるようになっても、決め手の切り札が足りなければ月はじめの買い物を待つ。手ぶらで挑んで負けるより早いため',
    'hub': '主人公を前線の城へ移すことがある。攻める場所に近い城を拠点にすると、部隊の移動時間が短くなる',
    'general_jump': '遠くにいる将軍へは、将軍一覧からカーソルを飛ばす。地図をたどって探す手間を省いている',
    'castle_jump': '出撃する城へは、城の一覧からカーソルを直接飛ばす。城が増えるほど、この近道が効いてくる',
    'units_map': '全体マップを定期的に開き、味方の部隊がちゃんと進んでいるかを確かめる。途中で止まった部隊は、早く見つけて動かす',
    'flags': '城を持っているかどうかは、全体マップの旗の色で確かめる。奪われた城に早く気づくため',
    'skull': 'ボスの城が現れたかどうかは、全体マップのドクロの印で見分ける。現れたら、すぐボス攻めに切り替える',
    'boss_latch': 'ボスの城は、一度現れるとまわりの城を奪われても消えない。だから取り返しに戻らず、ボスだけに集中する',
    'door': 'ボス城の手前で止まった部隊は、呼び戻さず、その場からもう一度突入させる。出直すよりずっと早い',
    'camp_wait': '城と城の間で止まった部隊は、そこで野営する。放っておくと戦力が遊ぶので、位置を覚えておいて動かす',
    'fortify': '築城で城のレベルを上げると、守りの戦いで味方が有利になる。城に置ける将軍の人数も増えていく',
    'fort_max': '最高レベルの城には、もう築城しない。お金と操作は、まだ伸びる城へ回す',
    'fort_order': '築城は、一覧の城をまとめて続けて頼む。一つずつメニューを開き直さず、月はじめの時間を縮める',
    'month_plan': '月はじめのお金は、使い道の順番を決めている。卵の回復、将軍の募集、兵士の補充を済ませ、余りで切り札を買う',
    'soldiers': '兵士を買いすぎると、募集や切り札に回すお金が減る。いまの人数を確かめて、足りない分だけ補充する',
    'recruit_batch': 'お金に余裕がある月は、将軍を続けて何人も募集する。月はじめのメニューを開き直す手間が省ける',
    'recruit_enough': '将軍の人数が足りている月は、募集をしない。50ゴールドと操作の時間を節約できる',
    'new_face': '新しく入った将軍は、城の一覧で居場所を確かめてから使う。そのまま次の出撃の戦力に組み込む',
    'cheap_only': '将軍や兵士に使うお金が足りない月は、余分な切り札の買い足しをがまんする',
    'gift': 'おねだりを断れない場面では、いちばん安い品を選ぶ。出費を最小限にするため',
    'egg_queue': 'この城には、卵を持つ将軍が後ろに控えている。だから卵のない相手は白兵で倒し、ファバードと卵を落とす札は次の相手まで残す',
    'exchange_id': '持っていく切り札の番号を足して48以上になると、敵は最初から卵を使いやすくなる。だから合計が47以下になる組み合わせを選ぶ',
    'egg_mod': '敵の卵が落ちるかどうかは、両方の将軍の最大HPの合計で決まる。計算して、足りる強さの札を持たせている',
    'dropped': '敵の卵を落とせたら、もう召喚獣は出てこない。あとは白兵戦で押し切るだけなので、余った切り札は温存する',
    'pickup': '戦いのあとに卵を拾えることがある。卵を持たない将軍が拾えば、次の戦いから召喚獣を出せるようになる',
    'castle_look': '将軍を送り出した直後は、カーソルが敵の城に合ったままになる。そこでAを1回押し、守りの将軍と卵の有無を見て、次に送る将軍の切り札を選ぶ',
    'successor': '敵の城に将軍が何人もいると、一人倒しても次が出てくる。HPを残して勝たないと、続く戦いで力尽きてしまう',
    'low_card': 'HPが相手よりずっと少ないときは、切り札より先に卵を使う。切り札を使っているうちに倒されると、卵が無駄になるため',
    'unhurt_cards': '攻める将軍が無傷のうちは、卵より切り札を先に使う。卵は、傷ついたときの保険に残しておく',
    'boss_finish': 'ボスの残りHPが切り札1枚で足りるなら、卵を使わずその1枚で決める。召喚獣の演出を待つより早い',
    'after_egg': '召喚獣がやられても、戦いはまだ終わりではない。将軍に戻ったあとも、残っている切り札で戦い続ける',
    'keep_strong': '白兵戦で圧倒しているときは、強い切り札を使わない。後のボス戦のために残しておく',
    'halve_follow': 'クースカンで相手を弱らせたあとは、すかさずAボタンの連打で押し込む。残りの切り札を使わずに済む',
    'opening_card': '強い切り札は、戦いが始まってすぐに使う。相手が動き出す前に大きく削れば、受ける傷も少なくなる',
    'defense_idle': '守りの戦いでは、敵は体がぶつかった時に卵を使いやすい。だからこちらからは押しすぎず、相手の召喚を避ける',
    'defense_egg': '守りの戦いは途中で逃げられない。危なくなったら、早めに卵を使って城を守りきる',
    'okunote_best': '奥の手は、その場で出た候補から選ぶ。自分が傷つくものを避けて、効果の大きいものを優先する',
    'no_retreat': '普通の将軍は、途中で退却させない。最後まで戦って少しでも相手を削り、次の将軍につなげる',
    'hero_retreat': '主人公だけは、危なくなったら退却を考える。主人公が負けると、そこでゲームが終わってしまうため',
    'speech': '将軍がしゃべっている間は、ボタンを押しても戦闘メニューが開かない。セリフが終わる瞬間をねらって開いている',
    'interrupted': '出撃先を選んでいる最中に戦闘が始まることもある。戦いが終わったら、選び直しではなく続きから再開する',
    'late_general': '出撃した将軍が一覧から消えたかどうかで、本当に出発したかを確かめる。出たつもりで待つ時間をなくすため',
    'chapter_carry': '次の章へは、いっしょに進んだ将軍と切り札が引き継がれる。だから終盤で使う札は、早いうちから集めておく',
    'encounter': '行軍中の部隊が、敵とぶつかって野戦になることもある。道の途中も安全とは限らないので、切り札を持たせて出す',
    'hero_sortie': '主人公が自分で攻めることもある。ただし負けるとゲームオーバーなので、卵が残っているかを確かめてから送り出す',
}

TACTICS = {**{'chapter_%d' % n: text for n, text in CHAPTERS.items()},
           **{'boss_%d' % n: text for n, text in BOSSES.items()},
           **{CARD_KEYS[card]: text for card, text in CARDS.items()},
           **SKILLS, **{'monster_' + name: text for name, text in MONSTERS.items()},
           **{'egg_' + kind: text for kind, text in EGGS.items()}, **MORE}

TRIGGERS = {
    'boss_pursuit_queued': 'general_jump', 'general_jump_open': 'general_jump', 'castle_jump_open': 'castle_jump',
    'world_map_units': 'units_map', 'world_map_owners': 'flags', 'rta_boss_appeared': 'skull',
    'boss_cell_measured': 'skull', 'boss_door_camp_open': 'door', 'camp_boss_door_redirect': 'door',
    'camp_recall_picker_step': 'camp_wait', 'camp_recall_y_route': 'camp_wait',
    'chikujou_confirm': 'fortify', 'chikujou_max_level_seen': 'fort_max', 'chikujou_continue': 'fort_order',
    'month_extras_plan': 'month_plan', 'soldier_refill': 'soldiers', 'recruit_batch_planned': 'recruit_batch',
    'recruit_not_needed': 'recruit_enough', 'recruit_join_observed': 'new_face', 'bargain_deferred': 'cheap_only',
    'gift': 'gift', 'cards_capped': 'exchange_id', 'dropper_card_kit': 'egg_mod',
    'battle_egg_drop_confirmed': 'dropped', 'egg_pickup_applied': 'pickup',
    'castle_look': 'castle_look', 'attack_defender_successor': 'successor', 'battle_egg_opening_preempt': 'low_card',
    'battle_boss_card_before_egg': 'boss_finish',
    'battle_ally_egg_ended': 'after_egg',
    'battle_cards_saved_for_eggs': 'egg_queue',
    'battle_card_advantage_conserved': 'keep_strong', 'battle_card_melee_followup': 'halve_follow',
    'battle_defense_egg_rescue': 'defense_egg', 'battle_okunote_select': 'okunote_best',
    'battle_retreat_banned': 'no_retreat',
    'battle_hero_retreat_select': 'hero_retreat',
    'battle_speech_menu_reopen': 'speech', 'sortie_target_resumed': 'interrupted',
    'sortie_launch_confirmed': 'late_general',
    'starter_departed_observed': 'chapter_carry', 'field_encounter_observed': 'encounter',
}


def _skill(why):
    from docich.hanjuku_speedrun import hanjuku_reference as ref
    chosen = re.match(r'召喚獣の技メニューで「(.+?)」を選択', why)
    if chosen is None:
        return None
    for key, names in (('skill_self_destruct', ref.MONSTER_SELF_DESTRUCT_SKILLS),
                       ('skill_instant_death', ref.MONSTER_INSTANT_DEATH_SKILLS),
                       ('skill_halve', ref.MONSTER_HALVE_SKILLS), ('skill_drain', ref.MONSTER_DRAIN_SKILLS),
                       ('skill_status', ref.MONSTER_STATUS_ONLY_SKILLS)):
        if chosen[1] in names:
            return key
    return 'skill_table' if '実効ダメージ' in why else 'skill_first' if '先手を取れる' in why else None


def shown(record, chapter, policy):
    """The keys of ``TACTICS`` this decision record is evidence of."""
    from docich.hanjuku_speedrun.hanjuku.judgment.battle import _is_hero_general
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    from docich.hanjuku_speedrun.hanjuku.strategy import rta_charts
    kind, why = record.get('decision'), str(record.get('reason') or '')
    seen = record.get('observed_metric')
    seen = seen if isinstance(seen, dict) else {}
    keys = [TRIGGERS.get(kind)]
    if kind == 'battle_card_selected':
        keys.append(CARD_KEYS.get(record.get('card')))
    elif kind == 'battle_card' and '強い切り札' in why and '開幕' in why:
        keys.append('opening_card')
    elif kind == 'battle_survival_select' and seen.get('label') == 'きりふだ':
        keys.append('unhurt_cards')
    elif kind == 'battle_melee' and '連打せず' in why:
        keys.append('defense_idle' if (policy.get('battle') or {}).get('side') == 'defense' else None)
    elif kind == 'monster_menu_choice':
        keys.append(_skill(why))
    elif kind == 'battle_enemy_transform_observed':
        keys.append('monster_' + str(record.get('enemy')))
    elif kind == 'battle_egg_plan':
        profile = seen.get('ally_profile')
        keys.append('egg_' + str((profile if isinstance(profile, dict) else {}).get('egg_type')))
    elif kind == 'boss_battle_seeded':
        keys.append('boss_%s' % chapter)
    elif kind == 'order_launched':
        boss = chart.is_boss_castle(record.get('target'))
        keys.append(None if boss else 'chapter_%s' % chapter)
        keys.append('boss_gates' if boss and chapter in rta_charts.BOSS_GATES else None)
        keys.append('hero_sortie' if _is_hero_general(record.get('general')) else None)
    elif kind == 'castle_lost_observed' and policy.get('rta_boss_open') == chapter:
        keys.append('boss_latch')
    elif kind == 'order_start' and re.search(r'主人公を.+(へ進める|へ移して|へ移す$)', why):
        keys.append('hub')
    elif kind == 'rta_chart':
        rules = [str(rule) for rule in seen.get('rules') or ()]
        keys += ['boss_wait' if any(rule.endswith('-boss-wait') for rule in rules) else None]
    return [key for key in keys if key in TACTICS]
