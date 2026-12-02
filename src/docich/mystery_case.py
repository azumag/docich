"""Deterministic murder-mystery case engine for the participatory corner.

The engine is the single authority on the case truth. The corner loop, the
broadcast view and the LLM narration may display or dramatize what this
module returns, but can never change who the culprit is, which clue sits in
which room, or which alibi contradicts the evidence. Game state is never an
LLM output (the same trust boundary the #380 selfmade engine established).

Everything derives from one integer seed via the stdlib ``random.Random``, so
a reveal that publishes ``(engine VERSION, seed, commitment)`` lets anyone
recompute the whole case with the public code and verify that the final
answer was fixed before any poll or channel-point prediction started. The
commitment is ``sha256(COMMITMENT_PREFIX + ":" + seed)`` and is shown on the
broadcast board from the moment the case is generated.

World packs (#new): every case belongs to one theme pack — Soviet-bloc venues
(night train, research academy, heavy industry, kolkhoz HQ, border checkpoint),
capitalist venues (investment bank, tech HQ, casino liner, exchange floor) or
the classic manor/travel setting. A pack owns its victims, places, suspects
(name/role/trait), rooms, sub-motives and gathering occasion, so worlds never
bleed into each other; the seed picks the pack deterministically.

Deducibility is a structural guarantee, not a hope:

* every room holds one clue and every suspect gives one alibi, and the
  corner publishes all of them before the prediction opens;
* every innocent suspect spent the murder hour with at least one other
  suspect, and the room clue for that group says the same thing — so each
  innocent alibi is corroborated by two independent statements;
* the culprit claims to have been alone in one room, while published
  material places the culprit somewhere else at the murder hour. Three
  deduction shapes rotate by seed:

  - ``trace``   — a physical trace matching the culprit's carried item
                  (``trait``) is found in a different room;
  - ``witness`` — an innocent suspect's interrogation testimony places a
                  person carrying the culprit's ``trait`` at the room that
                  innocent claims for the murder hour;
  - ``record``  — the room's access log shows the door opened under the
                  culprit's unique ``role`` authority.

* :func:`contradicted_suspects` / :func:`solve` expose exactly that
  derivation from published material only, so tests can sweep seeds and
  assert the answer is unique (fail-closed at generation time).

All strings are bounded (view payload / poll titles / spoken text) and the
module is pure: no I/O, no clock, no environment.
"""
from __future__ import annotations

import hashlib
import random
import secrets

#: Bumped to 5 for the #6073 post-review fixes: the witness sighting is now
#: anchored to the speaker's own alibi room (it was a random room, which
#: broke the witness's alibi and could collide with innocent alibi rooms),
#: and sub-motives are drawn from every suspect instead of innocents only
#: (the innocent-only draw made "no sub-motive" a 100% guilt tell). Both
#: changes alter the generated case, so a seed now means a different case
#: than under v4. A corner session records the version it started with and
#: fails closed instead of silently re-reading the seed under new rules.
VERSION = 5
COMMITMENT_PREFIX = "docich-mystery-v1"

#: Poll choice limits (Twitch Helix: 2..5 choices, <=25 chars, title <=60).
MAX_SUSPECTS = 5
MIN_SUSPECTS = 4
MAX_ROOMS = 4
MIN_ROOMS = 3

# --- Deduction shapes --------------------------------------------------------

PATTERN_TRACE = "trace"
PATTERN_WITNESS = "witness"
PATTERN_RECORD = "record"
PATTERN_LABELS = {
    PATTERN_TRACE: "物的痕跡の照合",
    PATTERN_WITNESS: "目撃・すれ違い証言",
    PATTERN_RECORD: "権限・入退室記録",
}

# --- Shared bounded phrasing -------------------------------------------------

#: Culprit and solo-innocent alibis draw from the same "alone" pool on
#: purpose: "was alone" must never be a giveaway, so both the liar and the
#: corroborated innocent can say it. Phrasing varies so the claim itself is
#: not a meta-tell either.
ALIBI_SOLO = (
    "{time}、{room}に一人だったと証言",
    "{time}は{room}に一人でいたと証言",
    "{time}、{room}にずっと一人でいたと証言",
    "{time}は誰とも会わず{room}にいたと証言",
)
ALIBI_GROUP = (
    "{time}、{room}で{names}と一緒だったと証言",
    "{time}は{room}で{names}と過ごしていたと証言",
    "{time}、{room}に{names}といたと証言",
    "{time}は{room}で{names}と飲み物を交わしていたと証言",
)
ALIBI_UNKNOWN = "アリバイは誰も証明できなかった"

#: The witness pattern's seed: an innocent saw a person carrying the
#: culprit's ``trait`` at the room that innocent claims as their alibi —
#: the testimony must be placeable at the speaker's own location (#6073).
SIGHTING_TEXTS = (
    "{time}、{room}の出入口で{trait}を持った人影を見た",
    "{time}に{room}の方から{trait}を持った人影が見えた",
    "{time}、{room}を{trait}を持った者が出ていくのを見た",
)

# --- Per-family content ------------------------------------------------------
#
# Methods/motives/prologues/clue phrasing/relations are shared inside a
# family; victims/places/times/suspects/rooms/sub-motives/occasion live on
# each theme pack so venues stay coherent.

#: (name, how the culprit did it {victim}, what the scene keeps as proof)
METHODS_BY_FAMILY = {
    "classic": (
        ("毒入りの杯", "杯に毒を盛って{victim}に差し出した", "飲みかけの杯の底に残った白い粉"),
        ("凍りついた賞状の筒", "冷凍庫で固めた賞状の筒を振り下ろした", "筒から滴った水滴と冷凍庫の扉の手形"),
        ("仕掛けのある燭台", "燭台の台座に細工をして倒れるように仕掛けた", "台座に巻かれた細い針金と倒れた燭台"),
        ("投げ込まれた古時計の錘", "古時計の錘を窓から投げ入れた", "窓枠の擦り跡と散らばったガラス"),
        ("扉に仕掛けた細工の梁", "扉の上に梁を仕掛けて倒れるようにした", "扉の上框に残った梁の圧痕"),
        ("外された手すりの留め具", "手すりの留め具を外して足場を崩した", "手すりに残った新しい傷と外れた留め具"),
        ("締めすぎたガス栓", "ガス栓を閉めすぎて戻らないように細工した", "栓の軸に巻かれた細い糸"),
    ),
    "soviet": (
        ("仕込まれた配給の毒", "配給容器の底に仕込んだ薬を{victim}の茶に混ぜた", "容器の底に残った白い沈殿"),
        ("細工した暖房器具", "暖房器具の燃焼部に細工をしてガスを漏らした", "器具の煤のついた焼け跡"),
        ("仕掛けのある非常ベル", "非常ベルの回路を細工して警報が鳴らないようにした", "切れたベルの配線"),
        ("すり替えられた試薬", "試薬瓶の中身をすり替えて{victim}を倒した", "中身の違う試薬瓶"),
        ("凍らせた証拠品", "冷凍庫で固めた証拠品を振り下ろした", "床に散った凍った紙の破片"),
    ),
    "capitalist": (
        ("改ざんされた監視記録", "監視装置の記録時刻をずらして動機の時間を偽装した", "ずれたタイムスタンプの記録"),
        ("仕込まれた一服の毒", "来客用の茶葉に薬を混ぜた", "残った茶葉の異常な色"),
        ("細工した非常口", "非常口の鍵を細工して閉じ込めた", "外れた鍵の削れた刃"),
        ("すり替えられた救急箱", "救急箱の中身を無力なものにすり替えた", "空になった救急箱の棚"),
        ("停止させられた動く歩道", "動く歩道の非常停止装置を細工した", "切れた非常停止のコード"),
    ),
}

#: (name, why {victim}/{culprit}, what survives as proof of the motive)
MOTIVES_BY_FAMILY = {
    "classic": (
        ("消された古い借金の証文", "{victim}に借金の証文を焼かれ、返済の当てを断たれた",
         "焼け残った借用書の端"),
        ("封を切られた手紙の差出人", "{victim}が手紙の差出人を公にし、隠していた素性が暴かれそうになった",
         "封を切られた手紙の切れ端"),
        ("替えられていた遺言書", "{victim}が遺言書を書き替え、{culprit}への相続分を消した",
         "書き替える前の遺言書の下書き"),
        ("盗まれた設計図の件", "{culprit}の設計図を{victim}が無断で売り、手柄を横取りした",
         "設計図の写しと売買の覚書"),
        ("焼かれた日記の内容", "{victim}が日記に{culprit}の弱みを書き、それを盾に脅していた",
         "焼け残った日記のページ"),
        ("横取りされた発明の記録", "{culprit}の発明を{victim}が自分の名で発表し、評価を奪った",
         "発表前の試作メモと日付の入った写真"),
        ("取り消された推薦状", "{victim}が{culprit}の推薦状を取り消し、約束の地位を反故にした",
         "取り消しの書き置きと破れた封筒"),
    ),
    "soviet": (
        ("改ざんされた生産台帳", "{victim}が台帳の改ざんを発見し、{culprit}を粛清対象にしようとした",
         "書き換えた跡のある台帳の頁"),
        ("横流しされた暗号表", "{culprit}が暗号乱数表を外部に売り、{victim}がそれを突き止めた",
         "暗号表の写しと受け渡しの記録"),
        ("横領された特別配給", "{culprit}が特別配給品を売り、{victim}が帳簿の不一致を追及していた",
         "配給台帳と売買の控え"),
        ("揉み消された粛清リスト", "{victim}が{culprit}を粛清リストに載せ、{culprit}がそれを知った",
         "破られたリストの断片"),
        ("奪われた研究の功績", "{culprit}の研究を{victim}が自分の名で発表し、評価を奪った",
         "発表前の研究ノート"),
    ),
    "capitalist": (
        ("インサイダー取引の発覚", "{culprit}のインサイダー取引を{victim}が監査に回そうとした",
         "取引記録と内部告発の走り書き"),
        ("横取りされた特許", "{culprit}の特許を{victim}が無断で出願し、発明の名を奪った",
         "出願書類と日付の記録"),
        ("粉飾決算の共犯", "{culprit}と{victim}が粉飾を共にしていたが、{victim}が告白に転じた",
         "裏帳簿の該当頁"),
        ("敵対的買収の密約破り", "{culprit}が買収の密約を{victim}に破られ、計画が漏れた",
         "破られた契約書の写し"),
        ("解雇される側の逆襲", "{culprit}が解雇を告げられ、{victim}の失脚を狙った",
         "解雇通知書の写し"),
    ),
}

#: Three-part prologue templates. The first two lines are the public intro
#: (situation → spark → anomaly); ``timeline`` reuses the spark and anomaly
#: so the reveal story connects back to the opening.
PROLOGUES_BY_FAMILY = {
    "classic": {
        "situation": (
            "{time}の{occasion}のため、{count}人が{place}に集まっていた",
            "{occasion}の夜、{count}人が{place}に泊まり込むことになった",
        ),
        "spark": (
            "{victim}が{time}に{place}での争いの真相を明かそうとしていた",
            "{victim}が{time}にある人物の不正を外部へ知らせる手紙を書いていた",
            "{victim}が{time}の集まりで{place}にまつわる秘密を公表するつもりだった",
        ),
        "anomaly": (
            "事件の直前、{place}で停電があり数分間暗かった",
            "{place}の扉は内側から施錠されていた",
            "{time}、{place}の廊下で物音を聞いた者がいる",
            "現場の電話は{time}に切られていた",
        ),
    },
    "soviet": {
        "situation": (
            "{time}の{occasion}のため、{count}人が{place}に集まっていた",
            "{occasion}を終えた一行が{place}に泊まることになり、{count}人が顔を合わせていた",
        ),
        "spark": (
            "{victim}が{place}での不正を{time}の集会で公表しようとしていた",
            "{victim}が{time}に証拠を持って{place}を訪れる約束をしていた",
            "{victim}が{time}の会議で告発する書類を用意していた",
        ),
        "anomaly": (
            "事件の直前、{place}の電灯が数分間落ちた",
            "{place}の記録装置は{time}で止まっていた",
            "{time}、{place}のどこかで物音を聞いた者がいる",
            "{place}の扉は内側から施錠されたままだった",
        ),
    },
    "capitalist": {
        "situation": (
            "{occasion}のため、{count}人が{place}に集まっていた",
            "{occasion}の前夜、{count}人が{place}に残っていた",
        ),
        "spark": (
            "{victim}が{place}の不正を{time}に公表しようとしていた",
            "{victim}が{time}に内部告発の書類を{place}へ持ち込む予定だった",
            "{victim}が{time}の会見で{place}の闇を暴露するつもりだった",
        ),
        "anomaly": (
            "事件の直前、{place}の照明が数分間落ちた",
            "{place}の監視装置は{time}で止まっていた",
            "{time}、{place}の廊下で物音を聞いた者がいる",
            "{place}の扉は内側から施錠されたままだった",
        ),
    },
}

#: How each suspect relates to the victim / tonight's gathering. Public
#: character colour; deliberately never names the culprit's guilt.
RELATIONS_BY_FAMILY = {
    "classic": (
        "被害者の古い友人", "今夜の世話役", "被害者に疎まれていた元同僚",
        "被害者の仕事仲間", "今夜初めて屋敷に来た客",
    ),
    "soviet": (
        "党の古参幹部", "被害者の直属の部下", "保安部の監視対象だった者",
        "今夜の査問の立会人", "被害者に借りのある同僚",
    ),
    "capitalist": (
        "被害者の元部下", "今夜の取引の当事者", "被害者と敵対する役員",
        "共同創業者の一人", "被害者に逆らった側の人間",
    ),
}

#: Clue sentence shapes per family and deduction pattern.
#: {room}/{time}/{victim}/{evidence}/{trait}/{role}/{name}/{names} fill in.
CLUES_BY_FAMILY = {
    "classic": {
        "trace": (
            "「{room}の床に、{evidence}。そばに{trait}が{time}のぶんだけ新しいまま残っていた」",
            "「{room}の棚の影に、{evidence}と{trait}。どちらも{time}のものだ」",
            "「{room}の窓辺に、{evidence}。そして{trait}が{time}の時刻で止まっていた」",
        ),
        "record": (
            "「{room}の入退室簿に、{time}の記録と{evidence}。{room}を開けられる権限は{role}だけだ」",
            "「{room}の合鍵の使用記録に{time}の一件と{evidence}。合鍵を持つのは{role}だけ」",
            "「{room}の警備ログに{time}の開錠記録と{evidence}。権限を持つのは{role}のみ」",
        ),
        "scene": (
            "「{room}で{victim}が倒れていた。そばに{evidence}。時計は{time}を示していた」",
            "「{room}に{victim}の遺体。{evidence}が{time}の状態で残っていた」",
        ),
        "motive": (
            "「{room}の暖炉の灰から、{evidence}が見つかった」",
            "「{room}の机の引き出しの奥に、{evidence}」",
            "「{room}の本棚の裏から、{evidence}の切れ端」",
        ),
        "corroboration_group": (
            "「{room}のテーブルに、{names}の名が並んだ得点表。{time}の書き込みで止まっている」",
            "「{room}の戸棚に、{names}の湯呑みが{time}の茶殻ごと並んでいた」",
            "「{room}のカーペットに、{names}の靴跡が{time}のぶんだけ並んでいた」",
        ),
        "corroboration_solo": (
            "「{room}の卓上に、{name}あての{time}の配達控えと{trait}」",
            "「{room}の電話の記録に、{time}の{name}からの発信が残っていた」",
            "「{room}の窓に、{name}の{trait}と、内側から{time}に閉められた鍵」",
        ),
        "flavour": (
            "「{room}の隅に、飲みかけの紅茶のカップ」",
            "「{room}に、誰かが落とした懐中時計（10分前で止まっている）」",
            "「{room}の戸棚に、開かれたままの料理の本」",
            "「{room}のカーペットに、小さな虫の死骸と雨粒」",
        ),
    },
    "soviet": {
        "trace": (
            "「{room}の床に、{evidence}。そばに{trait}が{time}のぶんだけ新しく残っていた」",
            "「{room}の帳簿棚の陰に、{evidence}と{trait}。どちらも{time}のものだ」",
            "「{room}の窓辺に、{evidence}。そして{trait}が{time}の時刻で止まっていた」",
        ),
        "record": (
            "「{room}の入退室記録に、{time}の開錠と{evidence}。{room}を開けられる権限は{role}だけだ」",
            "「{room}の合鍵台帳に{time}の貸出記録と{evidence}。合鍵を持つのは{role}だけ」",
            "「{room}の警備記録に{time}の開錠記録と{evidence}。権限を持つのは{role}のみ」",
        ),
        "scene": (
            "「{room}で{victim}が倒れていた。そばに{evidence}」",
            "「{room}に{victim}の遺体。{evidence}が{time}の状態で残っていた」",
        ),
        "motive": (
            "「{room}の書類棚から、{evidence}が見つかった」",
            "「{room}の机の引き出しの奥に、{evidence}」",
            "「{room}の金庫の前に、{evidence}の写し」",
        ),
        "corroboration_group": (
            "「{room}の長机に、{names}の名が並んだ点呼簿。{time}の確認印がある」",
            "「{room}の戸棚に、{names}の食器が{time}の配膳跡ごと並んでいた」",
            "「{room}の床に、{names}の靴跡が{time}のぶんだけ並んでいた」",
        ),
        "corroboration_solo": (
            "「{room}の窓辺に、{name}の{trait}と、内側から{time}に閉められた鍵」",
            "「{room}の電話台に、{time}の{name}からの発信記録が残っていた」",
            "「{room}の机に、{name}あての{time}の配給控えと{trait}」",
        ),
        "flavour": (
            "「{room}の隅に、配給の空き缶とコップ」",
            "「{room}に、誰かが落とした腕時計（10分前で止まっている）」",
            "「{room}の棚に、開かれたままの点呼簿」",
            "「{room}の床に、焼け残った書類の切れ端」",
        ),
    },
    "capitalist": {
        "trace": (
            "「{room}の床に、{evidence}。そばに{trait}が{time}のぶんだけ新しく残っていた」",
            "「{room}の応接セットの陰に、{evidence}と{trait}。どちらも{time}のものだ」",
            "「{room}の窓辺に、{evidence}。そして{trait}が{time}の時刻で止まっていた」",
        ),
        "record": (
            "「{room}の入退室カードに、{time}の記録と{evidence}。{room}を開けられる権限は{role}だけだ」",
            "「{room}のセキュリティログに{time}の開錠と{evidence}。権限を持つのは{role}のみ」",
            "「{room}の合鍵の貸出台帳に{time}の一件と{evidence}。合鍵を持つのは{role}だけ」",
        ),
        "scene": (
            "「{room}で{victim}が倒れていた。そばに{evidence}」",
            "「{room}に{victim}の遺体。{evidence}が{time}の状態で残っていた」",
        ),
        "motive": (
            "「{room}の金庫から、{evidence}が見つかった」",
            "「{room}の会議室の机に、{evidence}」",
            "「{room}の書庫の奥から、{evidence}の写し」",
        ),
        "corroboration_group": (
            "「{room}の会議テーブルに、{names}の名が並んだ出席簿。{time}のサインがある」",
            "「{room}の給湯室に、{names}のマグカップが{time}のまま並んでいた」",
            "「{room}の床に、{names}の靴跡が{time}のぶんだけ並んでいた」",
        ),
        "corroboration_solo": (
            "「{room}の窓辺に、{name}の{trait}と、内側から{time}に閉められた鍵」",
            "「{room}の内線記録に、{time}の{name}からの発信が残っていた」",
            "「{room}のデスクに、{name}あての{time}の書類と{trait}」",
        ),
        "flavour": (
            "「{room}の隅に、飲みかけのコーヒーカップ」",
            "「{room}に、誰かが落とした腕時計（10分前で止まっている）」",
            "「{room}の棚に、開かれたままの報告書」",
            "「{room}の床に、誰かの落としたペン」",
        ),
    },
}

# --- Theme packs -------------------------------------------------------------
#
# Each pack is one coherent venue. ``suspects`` are (name, role, trait)
# triples: ``trait`` is the concrete object/mark the culprit carries and may
# leave at the scene — it must be unique inside the pack so a clue or
# testimony can single one suspect out. ``sub_motives`` are grievance hooks
# for 1-2 suspects (the culprit included since #6073): public suspicion
# material that must never resolve the case by itself.

THEME_PACKS = (
    # --- Soviet-bloc family ---------------------------------------------------
    {
        "id": "soviet_train", "family": "soviet",
        "label": "党幹部専用夜行列車",
        "occasion": "五カ年計画の査問を終えた帰路",
        "victims": ("書記タチアナ", "技師長ボリス", "配給局長ミラ",
                    "機関士セミョン", "学者イーゴリ", "検問官ナターリア"),
        "places": ("党幹部専用夜行列車", "特急『赤い星号』の個室車",
                   "夜行列車の食堂車"),
        "times": ("停車中", "深夜", "発車前", "車掌の交代時間"),
        "suspects": (
            ("書記・オレグ", "党書記", "赤い表紙の手帳"),
            ("ヴラド", "保安部員", "黒い外套の肩章"),
            ("パヴェル", "機関士", "油のついた手袋"),
            ("ジーナ", "車掌", "改札ばさみ"),
            ("ソーニャ", "配給係", "配給券の束"),
            ("アントン", "主任技師", "図面をしまう筒"),
        ),
        "rooms": (("private", "個室"), ("dining", "食堂車"), ("engine", "機関室"),
                  ("luggage", "荷物車"), ("crew", "乗務員室"), ("vestibule", "連結部")),
        "sub_motives": (
            "賭けポーカーの借りを被害者に握られていた",
            "昇進の推薦を被害者に止められた",
            "密告されかけていた",
            "酒の席の借りを返せと言われていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "soviet_academy", "family": "soviet",
        "label": "秘密都市の科学アカデミー",
        "occasion": "極秘研究の進捗査問会",
        "victims": ("研究所長アカデミーク", "主任研究員ヴェーラ",
                    "技師ミハイル", "翻訳官リュドミラ",
                    "警備主任カザン", "会計係オクサナ"),
        "places": ("秘密都市の科学アカデミー", "極秘研究棟", "地下実験室"),
        "times": ("査問の終了後", "深夜の施錠時間", "換気停止のあいだ"),
        "suspects": (
            ("スタシン", "主任研究員", "鉛筆の削りかすのついた指"),
            ("グリシャ", "主任技師", "真鍮のものさし"),
            ("イローナ", "翻訳官", "辞書の付箋"),
            ("ボルク", "警備主任", "懐中電灯"),
            ("タマラ", "会計係", "そろばんの玉"),
            ("ペトル", "守衛", "合鍵の束"),
        ),
        "rooms": (("lab", "研究室"), ("archive", "資料室"), ("experiment", "実験室"),
                  ("corridor", "廊下"), ("office", "控室")),
        "sub_motives": (
            "研究の盗用を被害者に咎められていた",
            "査問で落第点をつけられそうだった",
            "機密書類の紛失を疑われていた",
            "共同研究者の地位を奪われるところだった",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "soviet_factory", "family": "soviet",
        "label": "国営重工業工場",
        "occasion": "五カ年計画の生産量査定",
        "victims": ("工場長セルゲイ", "主任技師ニコライ",
                    "組合委員長ワレンチナ", "配給係ジューン",
                    "夜勤監督フェドール", "経理係ルージャ"),
        "places": ("国営重工業工場", "鋳造棟", "動力室"),
        "times": ("交代時間の隙", "深夜の点検中", "査定前の残業"),
        "suspects": (
            ("マルク", "鋳造職長", "炉のスケール"),
            ("ボリス", "主任技師", "ねじ回し"),
            ("オリガ", "組合委員", "赤い腕章"),
            ("セヴェル", "夜勤監督", "作業帽"),
            ("アーリャ", "配給係", "配給券"),
            ("ジノヴィ", "経理係", "帳簿の皮紐"),
        ),
        "rooms": (("foundry", "鋳造棟"), ("power", "動力室"),
                  ("storage", "資材置場"), ("office", "事務所"), ("canteen", "食堂")),
        "sub_motives": (
            "出来高の水増しを被害者に見抜かれた",
            "安全違反を被害者に告発されかけた",
            "配給の不正を被害者が調べていた",
            "昇進試験で被害者に負けた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "soviet_kolkhoz", "family": "soviet",
        "label": "コルホーズ本部",
        "occasion": "収穫高の報告と分配の確認",
        "victims": ("委員長アグラル", "会計係ニーナ",
                    "農場主任ヴァシリー", "配給係ジューン", "指導員ターニャ"),
        "places": ("コルホーズ本部", "集会所", "穀物倉庫"),
        "times": ("収穫祭の夜", "報告会議のあと", "分配の確認中"),
        "suspects": (
            ("ゴルデイ", "副委員長", "金属の委員章"),
            ("リュボフ", "会計係", "帳簿の赤い紐"),
            ("セミョン", "農場主任", "麦わら帽子"),
            ("ザクル", "配給係", "米俵のひも"),
            ("マラ", "若手指導員", "記録ノート"),
            ("カンジ", "守衛", "鍵束"),
        ),
        "rooms": (("hall", "集会所"), ("barn", "穀物倉庫"),
                  ("office", "事務室"), ("greenhouse", "温室"), ("yard", "作業場")),
        "sub_motives": (
            "収穫量の申告をごまかしていた",
            "分配金を横取りしていた",
            "被害者に過去の不正を知られていた",
            "土地の割当で被害者に逆らっていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "soviet_checkpoint", "family": "soviet",
        "label": "国境検問所の官舎",
        "occasion": "越境者の取り調べが終わった夜",
        "victims": ("検問所長ゴルコワ", "通訳マヤ",
                    "査察官ヴラジミル", "無線士トカル", "食堂係ズラタ"),
        "places": ("国境検問所の官舎", "検問ゲート", "監視塔"),
        "times": ("交代のあいだ", "深夜の巡回中", "無線の静寂時間"),
        "suspects": (
            ("ペトロフ", "副所長", "将校の双眼鏡"),
            ("アーラ", "通訳", "辞書と鉛筆"),
            ("セリオージャ", "査察官", "検査印"),
            ("ニコライ", "無線士", "ヘッドセット"),
            ("ヴァーリャ", "食堂係", "おたま"),
            ("シェリフ", "門衛", "合鍵と腕時計"),
        ),
        "rooms": (("post", "詰所"), ("radio", "通信室"),
                  ("dorm", "宿泊棟"), ("canteen", "食堂"), ("store", "倉庫")),
        "sub_motives": (
            "賄賂を被害者に断られていた",
            "越境者の見逃しを被害者に疑われていた",
            "書類の改ざんを被害者が調べていた",
            "職務怠慢を告発されかけていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    # --- Capitalist family ----------------------------------------------------
    {
        "id": "capital_bank", "family": "capitalist",
        "label": "ウォール街の投資銀行",
        "occasion": "粉飾決算の疑惑が浮上した取締役会",
        "victims": ("CEOヴァン・デル・ベルグ", "CFOアリシア・チェン",
                    "法務部長ロバート・クレイン", "監査役ヘレン・モース",
                    "トレーダー・パーク", "IR部長ソフィア・レイノルズ"),
        "places": ("ウォール街の投資銀行本社", "役員フロア", "金庫室"),
        "times": ("取締役会の前夜", "深夜の残業", "決算発表の直前"),
        "suspects": (
            ("マーカス", "常務執行役員", "万年筆"),
            ("ジェイク", "主席トレーダー", "複数画面の端末"),
            ("パトリシア", "法務部次長", "分厚い契約書"),
            ("ケン", "主任エンジニア", "USBメモリ"),
            ("リンダ", "広報部長", "スマートフォン"),
            ("サム", "経理部長", "電卓"),
        ),
        "rooms": (("exec", "役員室"), ("meeting", "会議室"),
                  ("server", "サーバールーム"), ("lounge", "応接室"),
                  ("vault", "金庫室")),
        "sub_motives": (
            "インサイダー取引を被害者に気取られていた",
            "ストックオプションを止められた",
            "解雇通告を受けていた",
            "横領を疑われていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "capital_it", "family": "capitalist",
        "label": "巨大IT企業本社",
        "occasion": "特許を巡る訴訟を控えた全社会議",
        "victims": ("CEOエミリー・チェン", "CTOラジェシュ・パテル",
                    "法務部長グレゴリー・ベイン", "主任エンジニアユウキ",
                    "プロダクト責任者ナタリー", "監査役ケン・オルセン"),
        "places": ("巨大IT企業の本社タワー", "開発フロア", "役員ラウンジ"),
        "times": ("全社会議の夜", "深夜のデプロイ作業中", "訴訟前の最終確認"),
        "suspects": (
            ("ダイアン", "副社長", "タブレット"),
            ("マルコ", "主任エンジニア", "ノートPC"),
            ("ハンナ", "法務部次長", "契約書の束"),
            ("ティム", "広報部長", "プレスリリースの下書き"),
            ("リサ", "品質保証責任者", "不具合チケット"),
            ("ジョン", "人事部長", "採用ファイル"),
        ),
        "rooms": (("dev", "開発フロア"), ("server", "サーバールーム"),
                  ("meeting", "会議室"), ("break", "休憩室"), ("exec", "役員室")),
        "sub_motives": (
            "特許の共同発明者から外されそうだった",
            "訴訟で敗訴の責任を押し付けられそうだった",
            "社外秘の流出を疑われていた",
            "解雇対象リストに載っていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "capital_casino", "family": "capitalist",
        "label": "豪華カジノ客船",
        "occasion": "VIP客の横領疑惑を巡る招待パーティ",
        "victims": ("カジノ支配人ヴィットリオ", "財務部長カレン・オドネル",
                    "ディーラー・ルイ・ベルタン", "警備主任マルコ・リッティ",
                    "VIP担当イザベル・フォン"),
        "places": ("豪華カジノ客船", "メインフロア", "船長室"),
        "times": ("パーティの真夜中", "ディーラー交代の隙", "航海中の停泊時間"),
        "suspects": (
            ("エンリコ", "副支配人", "ディーラーの袖章"),
            ("フランソワ", "主任ディーラー", "トランプの一組"),
            ("ボルジア", "警備主任", "無線機"),
            ("アンジェラ", "財務部長", "金庫の鍵"),
            ("ピエトロ", "給仕長", "銀のトレイ"),
            ("ヴァレリア", "ゲスト歌手", "羽根付きの扇"),
        ),
        "rooms": (("floor", "メインフロア"), ("vault", "金庫室"),
                  ("captain", "船長室"), ("bar", "バー"), ("cabin", "船室")),
        "sub_motives": (
            "賭けの借金を被害者に握られていた",
            "売上の中抜きを被害者に見抜かれた",
            "不正を黙認する見返りを断られた",
            "契約更新を止められそうだった",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "capital_exchange", "family": "capitalist",
        "label": "証券取引所VIPフロア",
        "occasion": "敵対的買収の密約が破られそうな役員会",
        "victims": ("理事長ロバート・ギル", "CEOメアリー・スミス",
                    "チーフエコノミストデヴィッド", "法務顧問パメラ・ウッズ",
                    "アナリストジェイソン", "コンプライアンス責任者ナンシー"),
        "places": ("証券取引所のVIPフロア", "執行フロア", "取引所アーカイブ"),
        "times": ("立会時間後の残務", "深夜の清算作業中", "買収発表の直前"),
        "suspects": (
            ("ジョージ", "副理事長", "会員証"),
            ("スーザン", "主席エコノミスト", "経済指標のプリント"),
            ("マイク", "主任アナリスト", "チャートの板"),
            ("リンダ", "法務顧問", "M&A契約書"),
            ("トム", "清算責任者", "決済端末"),
            ("サラ", "フロア受付", "来訪者バッジ"),
        ),
        "rooms": (("vip", "VIPフロア"), ("floor", "執行フロア"),
                  ("archive", "アーカイブ室"), ("meeting", "会議室"),
                  ("cafe", "喫茶室")),
        "sub_motives": (
            "インサイダー情報を漏らした疑いをかけられていた",
            "買収の相手方と密約していた",
            "報酬の横領を疑われていた",
            "解任をちらつかされていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    # --- Classic family --------------------------------------------------------
    {
        "id": "classic_mansion", "family": "classic",
        "label": "クラシック洋館",
        "occasion": "被害者の誕生会",
        "victims": ("城主・ゴロー", "冒険家・ノック", "評論家・ペン太",
                    "歌姫・ウタ子", "商人・ゼニ郎", "画家・パレット",
                    "棋士・フクスケ", "記者・スクープ"),
        "places": ("霧がかった洋館", "灯台のうらの別荘", "古城ホテル",
                   "山中のペンション", "湖上の遊覧船", "港の倉庫",
                   "雪の山小屋", "植物園の温室", "遊園地の休憩所",
                   "劇場の楽屋", "屋敷の地下書庫", "海辺のカフェ"),
        "times": ("夜半", "黄昏どき", "明け方", "深夜2時", "夕暮れ", "昼下がり", "嵐の夜"),
        "suspects": (
            ("クロやま", "執事", "白い手袋"),
            ("ミケーネ", "料理人", "小麦粉のエプロン"),
            ("ヤマネコ", "使用人", "上履き"),
            ("シャーロ", "客", "泥のついた外靴"),
            ("アリサ", "医者", "消毒液の瓶"),
            ("ゴン太", "運転手", "革手袋"),
            ("ツル子", "家政婦", "洗剤のボトル"),
            ("カゲロー", "庭師", "土のついた軍手"),
            ("ワトすけ", "弁護士", "インク瓶"),
            ("ニャンコ", "秘書", "細いヒールの靴"),
            ("イヌダ", "猟師", "猟銃の油さし"),
            ("ウサギ", "給仕", "銀の盆"),
            ("トリコ", "歌手", "香水瓶"),
            ("カメ吉", "管理人", "鍵束"),
        ),
        "rooms": (("study", "書斎"), ("kitchen", "台所"), ("cellar", "地下酒蔵"),
                  ("garden", "裏庭"), ("attic", "屋根裏"), ("hall", "応接間"),
                  ("library", "書庫"), ("studio", "画室"), ("greenhouse", "温室"),
                  ("deck", "甲板")),
        "sub_motives": (
            "借金を被害者に肩代わりしてもらった",
            "愛人関係を被害者に知られていた",
            "遺産の分与で揉めていた",
            "失敗作の著作権を被害者に奪われた",
            "賭け事の借りを被害者に握られていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
    {
        "id": "classic_villa", "family": "classic",
        "label": "湖畔の別荘",
        "occasion": "遺産確認のための集まり",
        "victims": ("隠居の将軍", "老画家オールド", "銀行家サー・マネー",
                    "航海者キャプテン", "老紳士ロード", "歌手ディーヴァ"),
        "places": ("霧がかった洋館", "灯台のうらの別荘", "湖上の遊覧船",
                   "山中のペンション", "海辺のカフェ", "屋敷の地下書庫"),
        "times": ("夜半", "黄昏どき", "明け方", "深夜2時", "夕暮れ", "嵐の夜"),
        "suspects": (
            ("クロやま", "執事", "白い手袋"),
            ("ミケーネ", "料理人", "小麦粉のエプロン"),
            ("ヤマネコ", "使用人", "上履き"),
            ("シャーロ", "客", "泥のついた外靴"),
            ("アリサ", "医者", "消毒液の瓶"),
            ("ゴン太", "運転手", "革手袋"),
            ("ツル子", "家政婦", "洗剤のボトル"),
            ("カゲロー", "庭師", "土のついた軍手"),
            ("ワトすけ", "弁護士", "インク瓶"),
            ("ニャンコ", "秘書", "細いヒールの靴"),
        ),
        "rooms": (("study", "書斎"), ("kitchen", "台所"), ("cellar", "地下酒蔵"),
                  ("garden", "裏庭"), ("attic", "屋根裏"), ("hall", "応接間"),
                  ("library", "書庫"), ("studio", "画室")),
        "sub_motives": (
            "遺産の分与額に不満を持っていた",
            "被害者に過去の失敗を握られていた",
            "借金を被害者に肩代わりしてもらった",
            "愛人関係を被害者に知られていた",
        ),
        "patterns": (PATTERN_TRACE, PATTERN_WITNESS, PATTERN_RECORD),
    },
)


# --- Dataclasses ------------------------------------------------------------


class CaseError(ValueError):
    """A fixed, non-sensitive case engine rejection."""


def _short(value, limit, what):
    if not isinstance(value, str) or not 1 <= len(value) <= limit:
        raise CaseError(f"invalid {what}")
    return value


class Suspect:
    __slots__ = ("name", "role", "trait", "relation", "sub_motive")

    def __init__(self, name, role, trait, relation="", sub_motive=None):
        self.name = _short(name, 25, "suspect name")
        self.role = _short(role, 25, "suspect role")
        # ``trait`` is the concrete object/mark this suspect carries — the
        # public token a trace clue or witness sighting matches against.
        self.trait = _short(trait, 25, "suspect trait")
        self.relation = _short(relation, 25, "suspect relation") if relation else ""
        self.sub_motive = (_short(sub_motive, 60, "suspect sub-motive")
                           if sub_motive else None)

    @property
    def trace(self) -> str:
        """Back-compat alias: the identity marker is the carried trait."""
        return self.trait

    def as_dict(self):
        out = {"name": self.name, "role": self.role,
               "trait": self.trait, "relation": self.relation}
        if self.sub_motive:
            out["sub_motive"] = self.sub_motive
        return out


class Room:
    __slots__ = ("id", "name")

    def __init__(self, id_, name):
        self.id = _short(id_, 32, "room id")
        self.name = _short(name, 25, "room name")

    def as_dict(self):
        return {"id": self.id, "name": self.name}


class Clue:
    """One room clue. ``kind``/``suspects`` are engine truth, never broadcast."""

    __slots__ = ("room_id", "text", "key", "kind", "suspects")

    def __init__(self, room_id, text, *, key, kind="flavour", suspects=()):
        self.room_id = _short(room_id, 32, "clue room")
        self.text = _short(text, 120, "clue text")
        self.key = bool(key)
        self.kind = _short(kind, 32, "clue kind")
        self.suspects = tuple(int(index) for index in suspects)

    def as_dict(self):
        return {"room_id": self.room_id, "text": self.text, "key": self.key}


class Sighting:
    """One witness testimony placing a trait-carrying person at a room.

    ``speaker_index`` is the innocent suspect who saw it; ``suspects`` names
    who the described person *is* (engine truth — the published text only
    carries the trait). Only the culprit is ever sighted, which keeps the
    deduction unique.
    """

    __slots__ = ("speaker_index", "room_id", "text", "suspects")

    def __init__(self, speaker_index, room_id, text, suspects=()):
        self.speaker_index = int(speaker_index)
        self.room_id = _short(room_id, 32, "sighting room")
        self.text = _short(text, 120, "sighting text")
        self.suspects = tuple(int(index) for index in suspects)


class Case:
    """The full (truth-bearing) case. Never serialized to the broadcast."""

    __slots__ = (
        "version", "seed", "commitment", "theme", "theme_label", "pattern",
        "victim", "place", "time_label", "suspects", "rooms", "culprit_index",
        "method", "motive", "clues", "sightings", "alibis", "intro",
        "alibi_style", "method_how", "method_evidence", "motive_reason",
        "motive_evidence", "culprit_alibi_room_id", "culprit_evidence_room_id",
        "motive_room_id",
    )

    def __init__(self, *, version, seed, theme, theme_label, pattern, victim,
                 place, time_label, suspects, rooms, culprit_index, method,
                 motive, clues, sightings, alibis, intro, alibi_style,
                 method_how, method_evidence, motive_reason, motive_evidence,
                 culprit_alibi_room_id, culprit_evidence_room_id, motive_room_id):
        self.version = version
        self.seed = seed
        self.commitment = commitment(version, seed)
        self.theme = theme
        self.theme_label = theme_label
        self.pattern = pattern
        self.victim = victim
        self.place = place
        self.time_label = time_label
        self.suspects = suspects
        self.rooms = rooms
        self.culprit_index = culprit_index
        self.method = method
        self.motive = motive
        self.clues = clues
        self.sightings = sightings
        self.alibis = alibis
        self.intro = intro
        self.alibi_style = alibi_style
        self.method_how = method_how
        self.method_evidence = method_evidence
        self.motive_reason = motive_reason
        self.motive_evidence = motive_evidence
        self.culprit_alibi_room_id = culprit_alibi_room_id
        self.culprit_evidence_room_id = culprit_evidence_room_id
        self.motive_room_id = motive_room_id

    @property
    def culprit(self) -> Suspect:
        return self.suspects[self.culprit_index]

    def headline(self) -> str:
        return f"{self.place}で{self.victim}が殺された"

    @property
    def motive_room(self) -> str:
        return room_by_id(self, self.motive_room_id).name

    def alibi_room_id(self, index) -> str:
        return self.alibis[index][0].id

    def alibi_of(self, index) -> str:
        """The bounded spoken alibi for one suspect, or a fixed unknown."""
        value = self.alibis[index]
        if value is None:
            return ALIBI_UNKNOWN
        room, partners = value
        style = self.alibi_style
        names = [partner.name for partner in partners[:2]]
        extra = len(partners) - len(names)
        if not names:
            return ALIBI_SOLO[style % len(ALIBI_SOLO)].format(
                time=self.time_label, room=room.name)
        joined = "、".join(names)
        if extra > 0:
            joined = f"{joined}ほか{extra}人"
        return ALIBI_GROUP[style % len(ALIBI_GROUP)].format(
            time=self.time_label, room=room.name, names=joined)

    def sighting_of(self, index):
        """The witness testimony this suspect gave, or ``None``."""
        for sighting in self.sightings:
            if sighting.speaker_index == index:
                return sighting
        return None


# --- Deterministic generation ----------------------------------------------


def commitment(version, seed) -> str:
    """The public pre-commitment over (engine version, seed)."""
    if type(version) is not int or version < 1:
        raise CaseError("invalid engine version")
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise CaseError("invalid seed")
    return hashlib.sha256(f"{COMMITMENT_PREFIX}:{version}:{seed}".encode()).hexdigest()


def new_seed() -> int:
    """A fresh cryptographically random case seed."""
    return secrets.randbits(64)


class _RetryCase(Exception):
    """Internal: this draw cannot yield a publicly deducible case."""


def generate(seed: int) -> Case:
    """Derive the whole case from ``seed``. Same seed, same case, always.

    Generation is fail-closed *and* viewer-checked: besides the structured
    ``solve`` derivation, the published clue/sighting texts are matched the
    way a viewer would (a suspect's name, trait or role appearing in a
    room's clue, or a trait-matched sighting naming a room) and the draw is
    retried until exactly the culprit is contradicted. The retry consumes
    the same ``random.Random`` stream, so the mapping stays deterministic.
    """
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise CaseError("invalid seed")
    rng = random.Random(seed)
    for _ in range(32):
        try:
            return _generate_case(rng, seed)
        except _RetryCase:
            continue
    raise CaseError("generated case is not uniquely deducible")


def _generate_case(rng, seed) -> Case:
    pack = THEME_PACKS[rng.randrange(len(THEME_PACKS))]
    family = pack["family"]
    clues_style = CLUES_BY_FAMILY[family]
    prologue_style = PROLOGUES_BY_FAMILY[family]
    relations = RELATIONS_BY_FAMILY[family]
    methods = METHODS_BY_FAMILY[family]
    motives = MOTIVES_BY_FAMILY[family]
    pattern = pack["patterns"][rng.randrange(len(pack["patterns"]))]

    victim = pack["victims"][rng.randrange(len(pack["victims"]))]
    place = pack["places"][rng.randrange(len(pack["places"]))]
    time_label = pack["times"][rng.randrange(len(pack["times"]))]

    count = rng.randint(MIN_SUSPECTS, MAX_SUSPECTS)
    rows = rng.sample(pack["suspects"], count)
    culprit_index = rng.randrange(count)

    # 1-2 suspects carry a public sub-motive (grievance hook): suspicion
    # material that must never resolve the case by itself. The draw covers
    # every suspect, culprit included (#6073): restricting it to innocents
    # made "no sub-motive" a perfect meta-tell for guilt.
    order = list(range(count))
    rng.shuffle(order)
    sub_count = (1 if len(order) < 3 or rng.random() < 0.6 else 2)
    sub_pool = rng.sample(pack["sub_motives"], min(sub_count, len(pack["sub_motives"])))
    sub_map = {order[i]: sub_pool[i] for i in range(len(sub_pool))}

    suspects = [
        Suspect(name, role, trait,
                relation=relations[rng.randrange(len(relations))],
                sub_motive=sub_map.get(index))
        for index, (name, role, trait) in enumerate(rows)
    ]
    culprit = suspects[culprit_index]

    room_rows = rng.sample(pack["rooms"], rng.randint(MIN_ROOMS, MAX_ROOMS))
    rooms = [Room(id_, name) for id_, name in room_rows]

    # The culprit's claimed alibi room and the room that contradicts it are
    # always distinct: that pair *is* the deduction.
    alibi_index, evidence_index = rng.sample(range(len(rooms)), 2)
    alibi_room, evidence_room = rooms[alibi_index], rooms[evidence_index]

    method_name, method_how_raw, method_evidence = methods[rng.randrange(len(methods))]
    motive_name, motive_reason_raw, motive_evidence = motives[rng.randrange(len(motives))]
    method_how = _short(method_how_raw.format(victim=victim), 120, "method how")
    motive_reason = _short(
        motive_reason_raw.format(victim=victim, culprit=culprit.name), 120,
        "motive reason")

    free_rooms = [room for room in rooms if room.id not in
                  (alibi_room.id, evidence_room.id)]
    groups = _innocent_groups(rng, suspects, culprit_index, free_rooms)
    alibis = _build_alibis(suspects, culprit_index, alibi_room, groups)
    clues = _build_clues(rng, rooms, suspects, culprit_index, evidence_room,
                         alibi_room, groups, method_evidence, motive_evidence,
                         time_label, victim, pattern, clues_style)
    sightings = _build_sightings(rng, suspects, culprit_index, alibis,
                                 time_label, pattern)
    intro = _build_prologue(rng, prologue_style, pack, victim, place,
                            time_label, count)
    alibi_style = rng.randrange(len(ALIBI_SOLO))

    case = Case(
        version=VERSION, seed=seed, theme=pack["id"],
        theme_label=pack["label"], pattern=pattern,
        victim=victim, place=place, time_label=time_label,
        suspects=suspects, rooms=rooms, culprit_index=culprit_index,
        method=method_name, motive=motive_name, clues=clues,
        sightings=sightings, alibis=alibis, intro=intro,
        alibi_style=alibi_style,
        method_how=method_how,
        method_evidence=_short(method_evidence, 60, "method evidence"),
        motive_reason=motive_reason,
        motive_evidence=_short(motive_evidence, 60, "motive evidence"),
        culprit_alibi_room_id=alibi_room.id,
        culprit_evidence_room_id=evidence_room.id,
        motive_room_id=alibi_room.id,
    )
    # Fail closed: generation must never emit an unsolvable or ambiguous
    # case — neither to the structured solver nor to a viewer matching the
    # published texts (names/traits/roles can collide with victim titles or
    # static phrasing, e.g. role "通訳" inside victim "通訳マヤ").
    if (contradicted_suspects(case) != (culprit_index,)
            or _textual_contradicted(case) != (culprit_index,)):
        raise _RetryCase()
    return case


def _textual_contradicted(case: Case) -> tuple:
    """The deduction a viewer can run on the published board alone.

    A suspect is anchored to a room when their name, trait or role appears
    in that room's clue text, or when a sighting naming their key resolves
    to a room. Returns the indices whose anchoring contradicts their own
    alibi claim — a well-formed case yields exactly the culprit.
    """
    keys = [[key for key in (s.name, s.trait, s.role) if key]
            for s in case.suspects]
    anchors = {index: set() for index in range(len(case.suspects))}
    for clue in case.clues:
        for index, suspect_keys in enumerate(keys):
            if any(key in clue.text for key in suspect_keys):
                anchors[index].add(clue.room_id)
    for sighting in case.sightings:
        room_ids = {room.id for room in case.rooms if room.name in sighting.text}
        for index, suspect_keys in enumerate(keys):
            if any(key in sighting.text for key in suspect_keys):
                anchors[index].update(room_ids)
    found = []
    for index in range(len(case.suspects)):
        alibi_room = case.alibi_room_id(index)
        if any(room_id != alibi_room for room_id in anchors[index]):
            found.append(index)
    return tuple(found)


def _build_prologue(rng, style, pack, victim, place, time_label, count):
    """The three-part public intro: situation → spark → anomaly."""
    fields = {
        "occasion": pack["occasion"], "place": place, "victim": victim,
        "time": time_label, "count": count,
    }
    lines = [
        rng.choice(style["situation"]).format(**fields),
        rng.choice(style["spark"]).format(**fields),
        rng.choice(style["anomaly"]).format(**fields),
    ]
    return tuple(_short(line, 80, "prologue line") for line in lines)


def _innocent_groups(rng, suspects, culprit_index, free_rooms):
    """Split the innocents into corroborated alibi groups.

    A group of 2+ shares one room for the murder hour and names each other, so
    every member's alibi is confirmed by another suspect. A group of one gets
    material corroboration instead (see ``corroboration_solo`` clue shapes). Groups
    never land in the culprit's claimed room or in the contradiction room.
    """
    members = [index for index in range(len(suspects)) if index != culprit_index]
    rng.shuffle(members)
    if not members:
        return []
    if len(free_rooms) >= 2 and len(members) >= 3:
        if len(members) == 4 and rng.random() < 0.5:
            return [(free_rooms[0], members[:2]), (free_rooms[1], members[2:])]
        return [(free_rooms[0], members[:1]), (free_rooms[1], members[1:])]
    return [(free_rooms[0], members)]


def _build_alibis(suspects, culprit_index, alibi_room, groups):
    """Culprit: alone in the claimed room. Innocents: with their group."""
    alibis = {culprit_index: (alibi_room, ())}
    for room, members in groups:
        for index in members:
            partners = tuple(suspects[other] for other in members if other != index)
            alibis[index] = (room, partners)
    return alibis


def _build_clues(rng, rooms, suspects, culprit_index, evidence_room, alibi_room,
                 groups, method_evidence, motive_evidence, time_label, victim,
                 pattern, style):
    """One clue per room; the decisive seed follows the case's pattern."""
    culprit = suspects[culprit_index]
    by_room = {}
    if pattern == PATTERN_WITNESS:
        # The crime-scene clue stays neutral: the decisive seed is the
        # witness sighting, delivered through interrogation instead.
        by_room[evidence_room.id] = Clue(
            evidence_room.id,
            _short(rng.choice(style["scene"]).format(
                room=evidence_room.name, victim=victim,
                evidence=method_evidence, time=time_label),
                120, "clue text"),
            key=True, kind="scene", suspects=())
    elif pattern == PATTERN_RECORD:
        by_room[evidence_room.id] = Clue(
            evidence_room.id,
            _short(rng.choice(style["record"]).format(
                room=evidence_room.name, evidence=method_evidence,
                role=culprit.role, time=time_label),
                120, "clue text"),
            key=True, kind="contradiction", suspects=(culprit_index,))
    else:
        by_room[evidence_room.id] = Clue(
            evidence_room.id,
            _short(rng.choice(style["trace"]).format(
                room=evidence_room.name, evidence=method_evidence,
                trait=culprit.trait, time=time_label),
                120, "clue text"),
            key=True, kind="contradiction", suspects=(culprit_index,))
    by_room[alibi_room.id] = Clue(
        alibi_room.id,
        _short(rng.choice(style["motive"]).format(
            room=alibi_room.name, evidence=motive_evidence, victim=victim),
            120, "clue text"),
        key=False, kind="motive", suspects=())
    for room, members in groups:
        if len(members) == 1:
            index = members[0]
            by_room[room.id] = Clue(
                room.id,
                _short(rng.choice(style["corroboration_solo"]).format(
                    room=room.name, name=suspects[index].name,
                    trait=suspects[index].trait, time=time_label),
                    120, "clue text"),
                key=False, kind="corroboration", suspects=(index,))
            continue
        names = "、".join(suspects[index].name for index in members)
        by_room[room.id] = Clue(
            room.id,
            _short(rng.choice(style["corroboration_group"]).format(
                room=room.name, names=names, time=time_label),
                120, "clue text"),
            key=False, kind="corroboration", suspects=tuple(members))
    clues = []
    for room in rooms:
        clue = by_room.get(room.id)
        if clue is None:
            clue = Clue(
                room.id,
                _short(rng.choice(style["flavour"]).format(room=room.name),
                      120, "clue text"),
                key=False, kind="flavour")
        clues.append(clue)
    return clues


def _build_sightings(rng, suspects, culprit_index, alibis, time_label, pattern):
    """The witness pattern's seed: one innocent saw the culprit's trait.

    The sighting room is the speaker's own alibi room (#6073). The
    testimony reads "{time}、{room}…見た" while the speaker's alibi claims
    "{time}、{room}…いた", so anchoring it anywhere else put the witness in
    two places at the murder hour and broke an innocent's alibi. The
    speaker's alibi room is always one of the corroborated innocent rooms
    (never the culprit's claimed room or the evidence room), so the
    culprit's placement still contradicts exactly one alibi.
    """
    if pattern != PATTERN_WITNESS:
        return ()
    innocents = [index for index in range(len(suspects)) if index != culprit_index]
    speaker = innocents[rng.randrange(len(innocents))]
    room = alibis[speaker][0]
    text = _short(rng.choice(SIGHTING_TEXTS).format(
        time=time_label, room=room.name,
        trait=suspects[culprit_index].trait), 120, "sighting text")
    return (Sighting(speaker, room.id, text, suspects=(culprit_index,)),)


# --- Public projection ------------------------------------------------------


def clue_for_room(case: Case, room_id: str) -> Clue | None:
    if not isinstance(room_id, str):
        raise CaseError("invalid room id")
    for clue in case.clues:
        if clue.room_id == room_id:
            return clue
    return None


def room_by_id(case: Case, room_id: str) -> Room | None:
    for room in case.rooms:
        if room.id == room_id:
            return room
    return None


def placements(case: Case) -> dict:
    """``suspect index -> room ids`` where a time-anchored clue places them.

    Only the contradiction/corroboration clues and witness sightings anchor a
    suspect to a room at the murder hour; the motive and scene clues are
    time-less facts and are therefore excluded (a suspect may have been in
    that room earlier).
    """
    found = {index: [] for index in range(len(case.suspects))}
    for clue in case.clues:
        if clue.kind not in ("contradiction", "corroboration"):
            continue
        for index in clue.suspects:
            if index in found and clue.room_id not in found[index]:
                found[index].append(clue.room_id)
    for sighting in case.sightings:
        for index in sighting.suspects:
            if index in found and sighting.room_id not in found[index]:
                found[index].append(sighting.room_id)
    return {index: tuple(room_ids) for index, room_ids in found.items()}


def contradicted_suspects(case: Case) -> tuple:
    """Suspects whose published clue contradicts their own alibi.

    This is the whole deduction, computed from published material only: no
    engine truth beyond "which clue/sighting names whom" is used. A
    well-formed case yields exactly one entry, the culprit (:func:`solve`).
    """
    placed = placements(case)
    found = []
    for index in range(len(case.suspects)):
        alibi_room = case.alibi_room_id(index)
        if any(room_id != alibi_room for room_id in placed.get(index, ())):
            found.append(index)
    return tuple(found)


def solve(case: Case) -> int | None:
    """The culprit index derivable from the published case, or ``None``."""
    found = contradicted_suspects(case)
    return found[0] if len(found) == 1 else None


def poll_actions(case: Case, phase: str, exclude=()) -> tuple[tuple[str, str], ...]:
    """Bounded poll choices for one phase as ``(value, label)`` pairs.

    ``investigate`` offers the searchable rooms; ``interrogate`` offers the
    suspects. ``exclude`` drops values already covered by an earlier round.
    Both respect the Helix 2..5 choice limit by construction (MIN/MAX_SUSPECTS
    and MIN/MAX_ROOMS) whenever ``exclude`` is empty.
    """
    skip = {str(value) for value in exclude}
    if phase == "investigate":
        return tuple((room.id, room.name) for room in case.rooms
                     if room.id not in skip)
    if phase == "interrogate":
        return tuple(
            (str(index), f"{s.name}（{s.role}）")
            for index, s in enumerate(case.suspects)
            if str(index) not in skip
        )
    raise CaseError("unknown poll phase")


def poll_question(case: Case, phase: str) -> str:
    if phase == "investigate":
        return "次に調べる場所は？"
    if phase == "interrogate":
        return "次に尋問するのは？"
    raise CaseError("unknown poll phase")


def ai_detective_choice(case: Case, phase: str, rng: random.Random,
                        exclude=()) -> str:
    """The solo-mode action: a seeded pick the AI detective "investigates".

    Part of the published engine so solo runs are verifiable from the seed
    too. It never looks at the solution directly beyond what a viewer could
    derive, and it is only used when no live poll input exists.
    """
    actions = poll_actions(case, phase, exclude)
    if not actions:
        raise CaseError("no actions for phase")
    return actions[rng.randrange(len(actions))][0]


def timeline(case: Case) -> list:
    """The murder narrative, in order, from engine-owned facts only.

    Opens with the prologue's spark and anomaly so the story connects the
    setup (why everyone gathered, what the victim was about to expose, what
    was off at the scene) to the murder itself.
    """
    culprit, victim = case.culprit, case.victim
    evidence_room = room_by_id(case, case.culprit_evidence_room_id)
    alibi_room = room_by_id(case, case.culprit_alibi_room_id)
    lines = [case.intro[1] + "。", case.intro[2] + "。"]
    lines.append(
        f"{case.time_label}の少し前、{culprit.name}は{victim}を"
        f"{evidence_room.name}へ呼び出した。")
    lines.append(
        f"{case.time_label}、{evidence_room.name}で{culprit.name}は"
        f"{case.method_how}。")
    if case.pattern == PATTERN_WITNESS:
        sighting = next(
            (s for s in case.sightings if case.culprit_index in s.suspects), None)
        if sighting is not None:
            witness = case.suspects[sighting.speaker_index]
            sighting_room = room_by_id(case, sighting.room_id)
            lines.append(
                f"{witness.name}は{case.time_label}、"
                f"{sighting_room.name}で{culprit.trait}を持った人影を"
                f"見たと証言した。")
    elif case.pattern == PATTERN_RECORD:
        lines.append(
            f"{evidence_room.name}の入退室記録には{case.time_label}に"
            f"{culprit.role}の権限での開錠が残っていた。")
    else:
        lines.append(
            f"{evidence_room.name}には{case.time_label}の{culprit.trait}が"
            f"新しく残っていた。")
    lines.append(
        f"その後{culprit.name}は{alibi_room.name}へ移り、"
        f"{case.alibi_of(case.culprit_index)}。")
    lines.append(
        f"やがて{victim}が{evidence_room.name}で見つかり、そばには"
        f"{case.method_evidence}が残っていた。")
    return lines


def contradiction_text(case: Case) -> str:
    """Why the culprit's alibi fails, stated with the published clue."""
    culprit = case.culprit
    evidence_room = room_by_id(case, case.culprit_evidence_room_id)
    alibi_room = room_by_id(case, case.culprit_alibi_room_id)
    claim = (f"{culprit.name}は{case.time_label}、{alibi_room.name}に"
             f"一人だったと証言したが、")
    if case.pattern == PATTERN_WITNESS:
        sighting = next(
            (s for s in case.sightings if case.culprit_index in s.suspects), None)
        witness = (case.suspects[sighting.speaker_index]
                   if sighting is not None else culprit)
        sighting_room = (room_by_id(case, sighting.room_id)
                         if sighting is not None else evidence_room)
        return (claim + f"{witness.name}の証言では{case.time_label}に"
                f"{sighting_room.name}で{culprit.trait}を持った人影が"
                f"目撃されている。この二つは両立しない。")
    if case.pattern == PATTERN_RECORD:
        return (claim + f"{evidence_room.name}の入退室記録は"
                f"{case.time_label}に{culprit.role}の権限で開かれていた。"
                f"{culprit.role}の権限を持つのは{culprit.name}だけだ。"
                f"この二つは両立しない。")
    return (claim + f"{evidence_room.name}の手がかりには"
            f"{case.time_label}の{culprit.trait}が新しく残っていた。"
            f"{culprit.trait}を持つのは{culprit.name}だけだ。"
            f"この二つは両立しない。")


def exclusion_texts(case: Case) -> list:
    """Why every innocent suspect is cleared (one sentence per suspect)."""
    out = []
    for index, suspect in enumerate(case.suspects):
        if index == case.culprit_index:
            continue
        room, partners = case.alibis[index]
        if partners:
            names = "、".join(partner.name for partner in partners)
            support = (f"{room.name}で{names}と一緒だったと互いの証言が一致し、"
                       f"{room.name}の手がかりとも食い違わない。")
        else:
            support = (f"{room.name}にいたことは{room.name}の手がかりが"
                       f"{case.time_label}の時刻で裏づけており、"
                       f"事件の現場とは重ならない。")
        if suspect.sub_motive:
            support = f"被害者との確執（{suspect.sub_motive}）はあったが、{support}"
        out.append(f"{suspect.name}は{case.time_label}、{support}")
    return out


def reveal(case: Case) -> dict:
    """The end-of-case publication: solution plus the full explanation."""
    return {
        "version": case.version,
        "seed": case.seed,
        "commitment": case.commitment,
        "theme": case.theme_label,
        "pattern": PATTERN_LABELS.get(case.pattern, case.pattern),
        "culprit": case.culprit.as_dict(),
        "method": case.method,
        "motive": case.motive,
        "timeline": timeline(case),
        "method_how": case.method_how,
        "method_evidence": case.method_evidence,
        "motive_reason": case.motive_reason,
        "motive_evidence": case.motive_evidence,
        "motive_room": room_by_id(case, case.motive_room_id).name,
        "contradiction": contradiction_text(case),
        "exclusions": exclusion_texts(case),
    }


#: Every key a published reveal must carry; ``verify_reveal`` compares them all.
REVEAL_KEYS = (
    "version", "seed", "commitment", "theme", "pattern", "culprit", "method",
    "motive", "timeline", "method_how", "method_evidence", "motive_reason",
    "motive_evidence", "motive_room", "contradiction", "exclusions",
)


def verify_reveal(revealed: dict, case: Case) -> bool:
    """Fail-closed check that a published reveal matches this case."""
    if not isinstance(revealed, dict):
        return False
    expected = reveal(case)
    return all(revealed.get(key) == expected[key] for key in REVEAL_KEYS)


def public_board(case: Case, *, revealed_rooms: tuple[str, ...] = (),
                 revealed_suspects: tuple[int, ...] = (), revealed: dict | None = None) -> dict:
    """The bounded broadcast payload: everything except the hidden truth.

    The commitment is always included; the culprit, method and motive appear
    only through ``revealed`` (the end-of-case publication). Never include
    the seed or any per-suspect knowledge that pinpoints the culprit.
    """
    rooms_state = []
    for room in case.rooms:
        entry = {"id": room.id, "name": room.name, "searched": room.id in revealed_rooms}
        if room.id in revealed_rooms:
            clue = clue_for_room(case, room.id)
            entry["clue"] = clue.text if clue is not None else None
        rooms_state.append(entry)

    suspects_state = []
    for index, suspect in enumerate(case.suspects):
        entry = dict(suspect.as_dict())
        entry["index"] = index
        if index in revealed_suspects:
            entry["alibi"] = case.alibi_of(index)
            entry["alibi_room"] = case.alibis[index][0].name
            sighting = case.sighting_of(index)
            if sighting is not None:
                entry["sighting"] = sighting.text
        suspects_state.append(entry)

    board = {
        "schema": "mystery-case",
        "version": case.version,
        "commitment": case.commitment,
        "theme": case.theme_label,
        "headline": case.headline(),
        "victim": case.victim,
        "place": case.place,
        "time": case.time_label,
        "intro": list(case.intro),
        "rooms": rooms_state,
        "suspects": suspects_state,
    }
    if revealed is not None:
        if not verify_reveal(revealed, case):
            raise CaseError("reveal does not match the case")
        board["reveal"] = dict(revealed)
    return board
