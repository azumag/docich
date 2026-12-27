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
* four trick archetypes rotate by seed. The trick is the deduction rule,
  not decorative flavour:

  - ``time_shift``     — the scene clock is fake; true-time corroboration
                         clears every innocent and leaves exactly one person;
  - ``slip_of_tongue`` — location alone stays ambiguous, but only the
                         culprit uses a non-public scene detail during
                         interrogation. Innocents receive harmless extra
                         statements so "has an extra statement" is not a tell;
  - ``frame_swap``     — a planted trait first points at an innocent decoy,
                         then reverses when the decoy's corroborated alibi
                         and the pre-incident borrowing record are read;
  - ``two_factor``     — the method needs two physical conditions, each
                         satisfied by multiple suspects, whose intersection
                         is exactly one person.

* each archetype owns its linked anomaly/method/how/evidence text, so the
  prologue mystery is recovered in the timeline instead of being a random
  unrelated detail;
* :func:`contradicted_suspects` / :func:`solve` expose the archetype-specific
  derivation from published material only, and generation is fail-closed on
  both the structured solver and a text-only viewer-side check.

All strings are bounded (view payload / poll titles / spoken text) and the
module is pure: no I/O, no clock, no environment.
"""
from __future__ import annotations

import hashlib
import random
import secrets

#: Bumped to 6 for the archetype-based redesign: the trick itself is now the
#: deduction rule (time-shift, slip of tongue, frame swap, or two-factor
#: physical constraint) instead of decorative flavour around a one-step
#: trait/role match. A corner session records the version it started with
#: and fails closed instead of silently re-reading the seed under new rules.
VERSION = 6
COMMITMENT_PREFIX = "docich-mystery-v1"

#: Poll choice limits (Twitch Helix: 2..5 choices, <=25 chars, title <=60).
MAX_SUSPECTS = 5
MIN_SUSPECTS = 4
MAX_ROOMS = 4
MIN_ROOMS = 3

# --- Deduction shapes --------------------------------------------------------

PATTERN_TIME_SHIFT = "time_shift"
PATTERN_SLIP_OF_TONGUE = "slip_of_tongue"
PATTERN_FRAME_SWAP = "frame_swap"
PATTERN_TWO_FACTOR = "two_factor"
PATTERNS = (
    PATTERN_TIME_SHIFT,
    PATTERN_SLIP_OF_TONGUE,
    PATTERN_FRAME_SWAP,
    PATTERN_TWO_FACTOR,
)
PATTERN_LABELS = {
    PATTERN_TIME_SHIFT: "時刻偽装トリック",
    PATTERN_SLIP_OF_TONGUE: "犯人しか知り得ない失言",
    PATTERN_FRAME_SWAP: "持ち物のすり替え",
    PATTERN_TWO_FACTOR: "物理条件の2条件交差",
}
# Back-compat names for external readers of the old constants. They are not
# generated in v6 cases.
PATTERN_TRACE = "trace"
PATTERN_WITNESS = "witness"
PATTERN_RECORD = "record"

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

# --- Per-family content ------------------------------------------------------
#
# Motives/prologues/flavour phrasing/relations are shared inside a family;
# victims/places/times/suspects/rooms/sub-motives/occasion live on each theme
# pack so venues stay coherent. Method text is archetype-owned, not random.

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

#: Flavour-only room clues used when an archetype does not assign evidence
#: to a room. Deduction-bearing clue text is owned by the archetype builders
#: below; no trace/record template is randomly attached to the solution.
CLUES_BY_FAMILY = {
    "classic": {
        "flavour": (
            "「{room}の隅に、飲みかけの紅茶のカップ」",
            "「{room}に、誰かが落とした懐中時計（10分前で止まっている）」",
            "「{room}の戸棚に、開かれたままの料理の本」",
            "「{room}のカーペットに、小さな虫の死骸と雨粒」",
        ),
    },
    "soviet": {
        "flavour": (
            "「{room}の隅に、配給の空き缶とコップ」",
            "「{room}に、誰かが落とした腕時計（10分前で止まっている）」",
            "「{room}の棚に、開かれたままの点呼簿」",
            "「{room}の床に、焼け残った書類の切れ端」",
        ),
    },
    "capitalist": {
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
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
        "patterns": PATTERNS,
    },
)


# --- Linked trick definitions -------------------------------------------------
#
# v6 tricks are not interchangeable flavour. Each archetype owns the anomaly
# announced in the prologue, the method explanation, the evidence left behind
# and the solver rule. The text is deliberately compact: room clues stay within
# the broadcast bound while still carrying the facts a viewer needs.

TRICKS = {
    "time_shift": {
        "classic": {
            "method": "進められた古時計",
            "how": "{victim}を襲ったあと現場の古時計を{fake}へ進め、{true}の犯行を隠した",
            "evidence": "裏蓋の開いた古時計と新しい針の擦れ",
            "anomaly": "現場の古時計は{fake}を示し、別室の記録とずれていた",
            "source": "停電記録",
        },
        "soviet": {
            "method": "ずらされた警備時刻",
            "how": "{victim}を襲ったあと警備時計を{fake}へ進め、{true}の犯行を隠した",
            "evidence": "針を回した跡のある警備時計",
            "anomaly": "現場の警備時計は{fake}を示し、別室の記録とずれていた",
            "source": "配電盤の瞬停ログ",
        },
        "capitalist": {
            "method": "ずらされた監視時刻",
            "how": "{victim}を襲ったあと監視記録の表示を{fake}へずらし、{true}の犯行を隠した",
            "evidence": "時刻補正の残った監視端末",
            "anomaly": "現場の監視時刻は{fake}を示し、別室の記録とずれていた",
            "source": "サーバー室の温度ログ",
        },
    },
    "slip_of_tongue": {
        "classic": {
            "method": "隠された現場の細部",
            "how": "{victim}を襲ったあと、{detail}を現場だけに残して立ち去った",
            "anomaly": "現場には公開前の細部が残されていた",
            "details": ("杯の底の白い粉", "燭台に巻かれた細い針金", "窓枠の青い漆かす"),
        },
        "soviet": {
            "method": "秘された現場の細部",
            "how": "{victim}を襲ったあと、{detail}を現場だけに残して立ち去った",
            "anomaly": "現場には公開前の細部が残されていた",
            "details": ("配給容器の白い沈殿", "非常ベルの切れた赤線", "凍った紙の青い印"),
        },
        "capitalist": {
            "method": "伏せられた現場の細部",
            "how": "{victim}を襲ったあと、{detail}を現場だけに残して立ち去った",
            "anomaly": "現場には公開前の細部が残されていた",
            "details": ("茶葉の青い変色", "非常口の削れた鍵刃", "停止コードの黄い銅線"),
        },
    },
    "frame_swap": {
        "classic": {
            "method": "持ち物のすり替え",
            "how": "事件前に{decoy}の{trait}を借りて現場に残し、{victim}を襲った跡を別人に見せかけた",
            "evidence": "貸し出しを記した返却メモ",
            "anomaly": "現場には被害者と無関係な持ち物が残されていた",
        },
        "soviet": {
            "method": "貸出品のすり替え",
            "how": "事件前に{decoy}の{trait}を持ち出して現場に残し、{victim}を襲った跡を別人に見せかけた",
            "evidence": "貸出を記した配給控え",
            "anomaly": "現場には被害者と無関係な持ち物が残されていた",
        },
        "capitalist": {
            "method": "私物のすり替え",
            "how": "事件前に{decoy}の{trait}を借りて現場に残し、{victim}を襲った跡を別人に見せかけた",
            "evidence": "貸し出しを記したチャット履歴",
            "anomaly": "現場には被害者と無関係な私物が残されていた",
        },
    },
    "two_factor": {
        "classic": {
            "method": "外側から掛けた内鍵",
            "how": "細い針金で外側から内鍵を掛け、{victim}を密室に残した",
            "evidence": "扉の隙間に残った針金の擦れ",
            "anomaly": "{scene}の扉は内側から施錠されていた",
            "ledger": "合鍵と細工道具の貸出簿",
            "action": "貸出",
        },
        "soviet": {
            "method": "止められた非常ベル",
            "how": "非常ベルの回路を細工して警報を止め、{victim}を襲った",
            "evidence": "配電盤に残った新しい配線痕",
            "anomaly": "事件の直前、{scene}の非常ベルが鳴らず電灯が落ちた",
            "ledger": "配電盤の点検権限簿",
            "action": "点検",
        },
        "capitalist": {
            "method": "止められた監視装置",
            "how": "監視装置を停止させる手順を使い、{victim}を襲った",
            "evidence": "停止操作の残った管理端末",
            "anomaly": "{scene}の監視装置は事件の直前に止まっていた",
            "ledger": "監視装置の管理者台帳",
            "action": "操作",
        },
    },
}

_CLOCK_PAIRS = (("22:00", "21:30"), ("23:00", "22:20"), ("21:00", "20:30"))
_NEUTRAL_STATEMENTS = (
    "部屋の前で足音を聞いたが、顔は見ていない",
    "被害者が書類を気にしていたことだけは知っている",
    "物音は聞こえたが、時刻までは分からない",
    "飲み物を運んだ以外、現場には近づいていない",
    "会話の途中で被害者が席を立ったことは覚えている",
)
_CULPRIT_SLIP_STATEMENTS = (
    "{detail}には触れていない",
    "{detail}など初めて聞いた",
    "{detail}を見た覚えはない",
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
        self.trait = _short(trait, 25, "suspect trait")
        self.relation = _short(relation, 25, "suspect relation") if relation else ""
        self.sub_motive = (_short(sub_motive, 60, "suspect sub-motive")
                           if sub_motive else None)

    @property
    def trace(self) -> str:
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
    """One room clue. ``kind``/``suspects`` are engine annotations aligned
    with facts a viewer can read out of the published text."""

    __slots__ = ("room_id", "text", "key", "kind", "suspects", "time_label", "detail")

    def __init__(self, room_id, text, *, key, kind="flavour", suspects=(),
                 time_label=None, detail=None):
        self.room_id = _short(room_id, 32, "clue room")
        self.text = _short(text, 120, "clue text")
        self.key = bool(key)
        self.kind = _short(kind, 32, "clue kind")
        self.suspects = tuple(int(index) for index in suspects)
        self.time_label = time_label
        self.detail = detail

    def as_dict(self):
        return {"room_id": self.room_id, "text": self.text, "key": self.key}


class Sighting:
    """One interrogation statement by a suspect.

    The field name is kept for board/view compatibility. In v6 it is a
    testimony slot, not necessarily an eyewitness sighting.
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
        "motive_room_id", "true_time_label", "fake_time_label", "alibi_times",
        "secret_detail", "decoy_index", "frame_link_room_id", "factor_a_indexes",
        "factor_b_indexes",
    )

    def __init__(self, *, version, seed, theme, theme_label, pattern, victim,
                 place, time_label, suspects, rooms, culprit_index, method,
                 motive, clues, sightings, alibis, intro, alibi_style,
                 method_how, method_evidence, motive_reason, motive_evidence,
                 culprit_alibi_room_id, culprit_evidence_room_id, motive_room_id,
                 true_time_label, fake_time_label, alibi_times, secret_detail=None,
                 decoy_index=None, frame_link_room_id=None, factor_a_indexes=(),
                 factor_b_indexes=()):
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
        self.true_time_label = true_time_label
        self.fake_time_label = fake_time_label
        self.alibi_times = tuple(alibi_times)
        self.secret_detail = secret_detail
        self.decoy_index = decoy_index
        self.frame_link_room_id = frame_link_room_id
        self.factor_a_indexes = tuple(factor_a_indexes)
        self.factor_b_indexes = tuple(factor_b_indexes)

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

    def alibi_time_of(self, index) -> str:
        if index < len(self.alibi_times):
            return self.alibi_times[index]
        return self.time_label

    def alibi_of(self, index) -> str:
        """The bounded spoken alibi for one suspect, or a fixed unknown."""
        value = self.alibis[index]
        if value is None:
            return ALIBI_UNKNOWN
        room, partners = value
        style = self.alibi_style
        names = [partner.name for partner in partners[:2]]
        extra = len(partners) - len(names)
        time_label = self.alibi_time_of(index)
        if not names:
            return ALIBI_SOLO[style % len(ALIBI_SOLO)].format(
                time=time_label, room=room.name)
        joined = "、".join(names)
        if extra > 0:
            joined = f"{joined}ほか{extra}人"
        return ALIBI_GROUP[style % len(ALIBI_GROUP)].format(
            time=time_label, room=room.name, names=joined)

    def sighting_of(self, index):
        """The interrogation statement this suspect gave, or ``None``."""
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

    The draw is fail-closed twice: the structured solver must single out the
    culprit, and the viewer-side text check must derive the same answer from
    clue and interrogation text alone.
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
    motives = MOTIVES_BY_FAMILY[family]
    pattern = pack["patterns"][rng.randrange(len(pack["patterns"]))]
    if pattern not in PATTERNS:
        raise _RetryCase()

    victim = pack["victims"][rng.randrange(len(pack["victims"]))]
    place = pack["places"][rng.randrange(len(pack["places"]))]
    fake_time, true_time = _CLOCK_PAIRS[rng.randrange(len(_CLOCK_PAIRS))]
    if pattern != PATTERN_TIME_SHIFT:
        fake_time = true_time
    time_label = fake_time if pattern == PATTERN_TIME_SHIFT else true_time

    count = rng.randint(MIN_SUSPECTS, MAX_SUSPECTS)
    rows = rng.sample(pack["suspects"], count)
    culprit_index = rng.randrange(count)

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

    # Four rooms give every archetype enough independent evidence surfaces
    # while staying inside the Twitch/view bounds.
    room_rows = rng.sample(pack["rooms"], MAX_ROOMS)
    rooms = [Room(id_, name) for id_, name in room_rows]
    scene_room, special_a_room, special_b_room, motive_room = rooms

    trick = TRICKS[pattern][family]
    secret_detail = None
    decoy_index = None
    if pattern == PATTERN_SLIP_OF_TONGUE:
        secret_detail = trick["details"][rng.randrange(len(trick["details"]))]
    elif pattern == PATTERN_FRAME_SWAP:
        decoy_index = rng.choice([index for index in range(count) if index != culprit_index])
    decoy = suspects[decoy_index] if decoy_index is not None else None

    format_fields = {
        "victim": victim, "culprit": culprit.name, "fake": fake_time,
        "true": true_time, "place": place,
        "decoy": decoy.name if decoy is not None else "",
        "trait": decoy.trait if decoy is not None else "",
        "detail": secret_detail or "", "scene": scene_room.name,
    }
    method_name = trick["method"]
    method_how = _short(trick["how"].format(**format_fields), 120, "method how")
    if pattern == PATTERN_SLIP_OF_TONGUE:
        method_evidence = secret_detail
    else:
        method_evidence = trick["evidence"]
    motive_name, motive_reason_raw, motive_evidence = motives[rng.randrange(len(motives))]
    motive_reason = _short(
        motive_reason_raw.format(victim=victim, culprit=culprit.name), 120,
        "motive reason")

    alibis, alibi_times, corroboration_groups = _build_v6_alibis(
        rng, suspects, culprit_index, rooms, scene_room, special_b_room,
        pattern, fake_time, true_time, decoy_index)

    factor_a_indexes = ()
    factor_b_indexes = ()
    if pattern == PATTERN_TWO_FACTOR:
        innocents = [index for index in range(count) if index != culprit_index]
        first, second = rng.sample(innocents, 2)
        factor_a_indexes = tuple(sorted((culprit_index, first)))
        factor_b_indexes = tuple(sorted((culprit_index, second)))

    clues = _build_v6_clues(
        rng, rooms, suspects, culprit_index, scene_room, special_a_room,
        special_b_room, motive_room, victim, pattern, trick, method_evidence,
        motive_evidence, fake_time, true_time, secret_detail, decoy_index,
        corroboration_groups, factor_a_indexes, factor_b_indexes, clues_style)
    sightings = _build_v6_statements(
        rng, suspects, culprit_index, scene_room, pattern, secret_detail)
    intro = _build_v6_prologue(
        rng, prologue_style, pack, victim, place, time_label, count,
        trick["anomaly"].format(**format_fields))
    alibi_style = rng.randrange(len(ALIBI_SOLO))

    culprit_alibi_room_id = alibis[culprit_index][0].id
    frame_link_room_id = special_a_room.id if pattern == PATTERN_FRAME_SWAP else None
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
        culprit_alibi_room_id=culprit_alibi_room_id,
        culprit_evidence_room_id=scene_room.id,
        motive_room_id=motive_room.id,
        true_time_label=true_time,
        fake_time_label=fake_time,
        alibi_times=alibi_times,
        secret_detail=secret_detail,
        decoy_index=decoy_index,
        frame_link_room_id=frame_link_room_id,
        factor_a_indexes=factor_a_indexes,
        factor_b_indexes=factor_b_indexes,
    )
    if (contradicted_suspects(case) != (culprit_index,)
            or solve(case) != culprit_index
            or _textual_contradicted(case) != (culprit_index,)):
        raise _RetryCase()
    return case


def _build_v6_prologue(rng, style, pack, victim, place, time_label, count, anomaly):
    fields = {
        "occasion": pack["occasion"], "place": place, "victim": victim,
        "time": time_label, "count": count,
    }
    lines = [
        rng.choice(style["situation"]).format(**fields),
        rng.choice(style["spark"]).format(**fields),
        anomaly,
    ]
    return tuple(_short(line, 80, "prologue line") for line in lines)


def _build_v6_alibis(rng, suspects, culprit_index, rooms, scene_room,
                     shared_room, pattern, fake_time, true_time, decoy_index):
    """Build time-aware claims. Culprit group alibis occur naturally in
    time-shift cases and sometimes in the other archetypes, so a solo claim is
    never a reliable guilt marker."""
    count = len(suspects)
    innocent_indexes = [index for index in range(count) if index != culprit_index]
    other_rooms = [room for room in rooms if room.id != scene_room.id]
    culprit_room = other_rooms[0]
    alibi_room_by_index = {}
    alibi_times = [true_time for _ in suspects]

    if pattern == PATTERN_TIME_SHIFT:
        # At the fake time the culprit really was with several people. The
        # trick is that the murder happened earlier, so this true statement is
        # irrelevant rather than a crude solo-alibi lie.
        culprit_room = shared_room
        for index in innocent_indexes:
            alibi_room_by_index[index] = shared_room
    elif pattern == PATTERN_FRAME_SWAP and decoy_index is not None:
        others = [index for index in innocent_indexes if index != decoy_index]
        decoy_partner = others[0] if others else None
        alibi_room_by_index[decoy_index] = shared_room
        if decoy_partner is not None:
            alibi_room_by_index[decoy_partner] = shared_room
        non_shared = [room for room in other_rooms if room.id != shared_room.id]
        for offset, index in enumerate(index for index in innocent_indexes
                                       if index not in alibi_room_by_index):
            # Keep at least one innocent genuinely solo. If every innocent is
            # grouped while the culprit is alone, "solo means guilty" becomes
            # a case-level meta-rule again.
            alibi_room_by_index[index] = non_shared[offset % len(non_shared)]
    else:
        for offset, index in enumerate(innocent_indexes):
            alibi_room_by_index[index] = other_rooms[offset % len(other_rooms)]

    alibis = {}
    # time_shift always gives the culprit a group claim. Other archetypes use
    # a mix of solo and group claims so "solo" itself cannot become a pattern
    # tell either.
    if pattern == PATTERN_TIME_SHIFT:
        culprit_partner_count = 2
    else:
        # Outside the time-shift archetype a false group claim would create a
        # second, unintended contradiction (the named partners would not
        # confirm it). The anti-meta requirement is still satisfied because
        # every time-shift culprit has a genuine multi-person alibi, while
        # innocents across all archetypes use a mix of solo and group claims.
        culprit_partner_count = 0
    culprit_partners = tuple(
        suspects[index] for index in innocent_indexes[:culprit_partner_count])
    alibis[culprit_index] = (culprit_room, culprit_partners)
    alibi_times[culprit_index] = fake_time if pattern == PATTERN_TIME_SHIFT else true_time

    for index in innocent_indexes:
        room = alibi_room_by_index[index]
        room_members = [other for other in innocent_indexes
                        if other != index and alibi_room_by_index.get(other) is room]
        # In non-time patterns some innocents are alone or only loosely
        # corroborated. Location is therefore insufficient by design in
        # slip/two-factor cases and is not the sole proof in frame cases.
        partners = tuple(suspects[other] for other in room_members[:2])
        alibis[index] = (room, partners)

    groups = {}
    for index in innocent_indexes:
        room = alibi_room_by_index[index]
        members = [other for other in innocent_indexes
                   if alibi_room_by_index.get(other) is room]
        if len(members) >= 2:
            groups[room.id] = tuple(sorted(members))
    return alibis, alibi_times, groups


def _build_v6_clues(rng, rooms, suspects, culprit_index, scene_room,
                    special_a_room, special_b_room, motive_room, victim,
                    pattern, trick, method_evidence, motive_evidence,
                    fake_time, true_time, secret_detail, decoy_index,
                    corroboration_groups, factor_a_indexes, factor_b_indexes,
                    style):
    culprit = suspects[culprit_index]
    by_room = {}

    if pattern == PATTERN_TIME_SHIFT:
        scene_text = (f"「{scene_room.name}で{victim}が倒れていた。{method_evidence}。"
                      f"時計は{fake_time}を示していた」")
        by_room[scene_room.id] = Clue(
            scene_room.id, _short(scene_text, 120, "clue text"),
            key=False, kind="scene", time_label=fake_time)
        truth_text = (f"「{special_a_room.name}の{trick['source']}は{true_time}の異常を記録し、"
                      f"時計の{fake_time}とずれていた」")
        by_room[special_a_room.id] = Clue(
            special_a_room.id, _short(truth_text, 120, "clue text"),
            key=True, kind="time_truth", time_label=true_time)
        for room_id, members in corroboration_groups.items():
            names = "、".join(suspects[index].name for index in members)
            text = (f"「{room_by_id_tuple(rooms, room_id).name}の点呼記録には、"
                    f"{true_time}に{names}がそろっていた」")
            by_room[room_id] = Clue(
                room_id, _short(text, 120, "clue text"),
                key=False, kind="corroboration", suspects=members,
                time_label=true_time)
    elif pattern == PATTERN_SLIP_OF_TONGUE:
        scene_text = (f"「{scene_room.name}で{victim}が倒れていた。"
                      f"{secret_detail}は公開前の細部として押収された」")
        by_room[scene_room.id] = Clue(
            scene_room.id, _short(scene_text, 120, "clue text"),
            key=True, kind="scene_secret", detail=secret_detail,
            time_label=true_time)
    elif pattern == PATTERN_FRAME_SWAP:
        decoy = suspects[decoy_index]
        scene_text = (f"「{scene_room.name}で{victim}が倒れていた。"
                      f"そばに{decoy.trait}が残っていた」")
        by_room[scene_room.id] = Clue(
            scene_room.id, _short(scene_text, 120, "clue text"),
            key=False, kind="decoy_trace", suspects=(decoy_index,),
            time_label=true_time)
        frame_text = (f"「{special_a_room.name}のメモ: 事件前、{culprit.name}が"
                      f"{decoy.name}の{decoy.trait}を借りた。{method_evidence}」")
        by_room[special_a_room.id] = Clue(
            special_a_room.id, _short(frame_text, 120, "clue text"),
            key=True, kind="frame_link", suspects=(culprit_index, decoy_index),
            detail=decoy.trait, time_label=true_time)
        for room_id, members in corroboration_groups.items():
            if decoy_index not in members:
                continue
            names = "、".join(suspects[index].name for index in members)
            room = room_by_id_tuple(rooms, room_id)
            text = f"「{room.name}の記録には、{true_time}に{names}がいた」"
            by_room[room_id] = Clue(
                room_id, _short(text, 120, "clue text"),
                key=False, kind="corroboration", suspects=members,
                time_label=true_time)
    else:  # two_factor
        scene_text = (f"「{scene_room.name}で{victim}が倒れていた。"
                      f"{method_evidence}が残っていた」")
        by_room[scene_room.id] = Clue(
            scene_room.id, _short(scene_text, 120, "clue text"),
            key=False, kind="scene", time_label=true_time)
        names_a = "、".join(suspects[index].name for index in factor_a_indexes)
        names_b = "、".join(suspects[index].name for index in factor_b_indexes)
        text_a = (f"「{special_a_room.name}の{trick['ledger']}（条件A）には、"
                  f"{names_a}の{trick['action']}記録があった」")
        text_b = (f"「{special_b_room.name}の通行記録（条件B）には、{true_time}前後に"
                  f"{names_b}だけが現場側へ通れたとある」")
        by_room[special_a_room.id] = Clue(
            special_a_room.id, _short(text_a, 120, "clue text"),
            key=True, kind="factor_a", suspects=factor_a_indexes,
            time_label=true_time)
        by_room[special_b_room.id] = Clue(
            special_b_room.id, _short(text_b, 120, "clue text"),
            key=True, kind="factor_b", suspects=factor_b_indexes,
            time_label=true_time)

    motive_text = (f"「{motive_room.name}の奥に、{motive_evidence}」")
    if motive_room.id not in by_room:
        by_room[motive_room.id] = Clue(
            motive_room.id, _short(motive_text, 120, "clue text"),
            key=False, kind="motive", suspects=())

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


def room_by_id_tuple(rooms, room_id):
    return next(room for room in rooms if room.id == room_id)


def _build_v6_statements(rng, suspects, culprit_index, scene_room, pattern,
                         secret_detail):
    """Interrogation additions. In slip-of-tongue cases every suspect says
    something extra, so having an extra statement is not itself a tell."""
    if pattern != PATTERN_SLIP_OF_TONGUE:
        return ()
    out = []
    for index in range(len(suspects)):
        if index == culprit_index:
            template = _CULPRIT_SLIP_STATEMENTS[
                rng.randrange(len(_CULPRIT_SLIP_STATEMENTS))]
            text = template.format(detail=secret_detail)
        else:
            text = _NEUTRAL_STATEMENTS[rng.randrange(len(_NEUTRAL_STATEMENTS))]
        out.append(Sighting(index, scene_room.id, _short(text, 120, "sighting text")))
    return tuple(out)


# --- Public projection and solvers ------------------------------------------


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
    """``suspect index -> room ids`` anchored by time-specific public facts.

    This compatibility projection is intentionally only a projection. v6's
    authoritative deduction is archetype-specific and lives in
    :func:`contradicted_suspects` / :func:`solve`.
    """
    found = {index: [] for index in range(len(case.suspects))}
    for clue in case.clues:
        if clue.kind not in ("corroboration", "decoy_trace", "frame_link", "factor_b"):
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
    """The unique suspect derivable from the published evidence.

    The name is kept for API compatibility; in v6 the answer is not always a
    literal one-step room contradiction. Each branch implements the public
    rule of its trick archetype.
    """
    if case.pattern == PATTERN_TIME_SHIFT:
        covered = set()
        for clue in case.clues:
            if clue.kind == "corroboration" and clue.time_label == case.true_time_label:
                covered.update(clue.suspects)
        return tuple(index for index in range(len(case.suspects)) if index not in covered)

    if case.pattern == PATTERN_SLIP_OF_TONGUE:
        detail = case.secret_detail
        if not detail:
            return ()
        return tuple(sighting.speaker_index for sighting in case.sightings
                     if detail in sighting.text)

    if case.pattern == PATTERN_FRAME_SWAP:
        if case.decoy_index is None:
            return ()
        decoy_cleared = any(
            clue.kind == "corroboration" and case.decoy_index in clue.suspects
            for clue in case.clues)
        linked = set()
        for clue in case.clues:
            if clue.kind == "frame_link" and clue.detail:
                linked.update(clue.suspects)
        linked.discard(case.decoy_index)
        if not decoy_cleared:
            return ()
        return tuple(sorted(linked))

    if case.pattern == PATTERN_TWO_FACTOR:
        factor_a = set(case.factor_a_indexes)
        factor_b = set(case.factor_b_indexes)
        return tuple(sorted(factor_a & factor_b))

    return ()


def solve(case: Case) -> int | None:
    """The culprit index derivable from the published case, or ``None``."""
    found = contradicted_suspects(case)
    return found[0] if len(found) == 1 else None


def _named_suspects(case: Case, text: str) -> set:
    return {index for index, suspect in enumerate(case.suspects)
            if suspect.name in text}


def _textual_contradicted(case: Case) -> tuple:
    """Viewer-side deduction from clue/testimony text, without annotations."""
    if case.pattern == PATTERN_TIME_SHIFT:
        covered = set()
        for clue in case.clues:
            if case.true_time_label in clue.text:
                covered.update(_named_suspects(case, clue.text))
        return tuple(index for index in range(len(case.suspects)) if index not in covered)

    if case.pattern == PATTERN_SLIP_OF_TONGUE:
        detail = case.secret_detail
        if not detail or not any(detail in clue.text for clue in case.clues):
            return ()
        return tuple(sighting.speaker_index for sighting in case.sightings
                     if detail in sighting.text)

    if case.pattern == PATTERN_FRAME_SWAP:
        scene = clue_for_room(case, case.culprit_evidence_room_id)
        link = next((clue for clue in case.clues if "を借りた" in clue.text), None)
        if scene is None or link is None:
            return ()
        decoys = [index for index, suspect in enumerate(case.suspects)
                  if suspect.trait in scene.text]
        if len(decoys) != 1:
            return ()
        decoy = decoys[0]
        # The decoy must be publicly cleared before the frame clue is read as
        # a plant rather than as simple ownership evidence.
        if not any(case.true_time_label in clue.text and
                   case.suspects[decoy].name in clue.text for clue in case.clues):
            return ()
        named = _named_suspects(case, link.text) - {decoy}
        return tuple(sorted(named))

    if case.pattern == PATTERN_TWO_FACTOR:
        clue_a = next((clue for clue in case.clues if "条件A" in clue.text), None)
        clue_b = next((clue for clue in case.clues if "条件B" in clue.text), None)
        if clue_a is None or clue_b is None:
            return ()
        return tuple(sorted(_named_suspects(case, clue_a.text)
                            & _named_suspects(case, clue_b.text)))
    return ()


def poll_actions(case: Case, phase: str, exclude=()) -> tuple[tuple[str, str], ...]:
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
    actions = poll_actions(case, phase, exclude)
    if not actions:
        raise CaseError("no actions for phase")
    return actions[rng.randrange(len(actions))][0]


# --- Explanation --------------------------------------------------------------


def timeline(case: Case) -> list:
    """The murder narrative, in order, from engine-owned facts only."""
    culprit, victim = case.culprit, case.victim
    scene_room = room_by_id(case, case.culprit_evidence_room_id)
    alibi_room = room_by_id(case, case.culprit_alibi_room_id)
    true_time = case.true_time_label
    lines = [case.intro[1] + "。", case.intro[2] + "。"]
    lines.append(
        f"{true_time}の少し前、{culprit.name}は{victim}を"
        f"{scene_room.name}へ呼び出した。")
    lines.append(
        f"{true_time}、{scene_room.name}で{culprit.name}は"
        f"{case.method_how}。")

    if case.pattern == PATTERN_TIME_SHIFT:
        truth = next(clue for clue in case.clues if clue.kind == "time_truth")
        lines.append(
            f"しかし{room_by_id(case, truth.room_id).name}の記録は{true_time}を示し、"
            f"現場の{case.fake_time_label}という時刻だけが偽装だと分かった。")
        deduction = (f"{case.fake_time_label}の同行は事実でも、{true_time}に"
                     f"居場所を示せないのは{culprit.name}だけだった。")
    elif case.pattern == PATTERN_SLIP_OF_TONGUE:
        lines.append(
            f"現場の{case.secret_detail}は公開前の細部として押収された。")
        deduction = (f"尋問でその細部を前提に話したのは、"
                     f"{culprit.name}だけだった。")
    elif case.pattern == PATTERN_FRAME_SWAP:
        decoy = case.suspects[case.decoy_index]
        lines.append(
            f"現場の{decoy.trait}は{decoy.name}を犯人に見せかけるための偽装だった。")
        deduction = (f"{decoy.name}には確かなアリバイがあり、事件前に"
                     f"{decoy.trait}を持ち出したのは{culprit.name}だった。")
    else:
        lines.append(
            f"トリックには権限と、実行時間帯に現場側へ通れる条件の両方が必要だった。")
        deduction = (f"二つの条件を両方満たしたのは、"
                     f"{culprit.name}だけだった。")

    alibi_move = (f"その後{culprit.name}は{alibi_room.name}を使い、"
                  f"{case.alibi_of(case.culprit_index)}。")
    discovery = (f"やがて{victim}が{scene_room.name}で見つかり、"
                 f"残された手がかりと{case.method_evidence}が真相を結んだ。")
    lines.extend((deduction, alibi_move, discovery))
    return lines


def contradiction_text(case: Case) -> str:
    """Why the apparent trick fails and why the culprit is unique."""
    culprit = case.culprit
    alibi_room = room_by_id(case, case.culprit_alibi_room_id)
    if case.pattern == PATTERN_TIME_SHIFT:
        return (f"{culprit.name}は{case.fake_time_label}、{alibi_room.name}で"
                f"他の者と一緒だったと証言したが、犯行は{case.true_time_label}だった。"
                f"その時刻に居場所を裏づけられないのは{culprit.name}だけで、"
                f"時計の時刻とは両立しない。")
    if case.pattern == PATTERN_SLIP_OF_TONGUE:
        return (f"{case.secret_detail}は公開前の現場細部だったのに、"
                f"{culprit.name}は尋問でその細部を前提に話した。"
                f"現場に入っていない者には分からないため、無実の説明とは両立しない。")
    if case.pattern == PATTERN_FRAME_SWAP:
        decoy = case.suspects[case.decoy_index]
        return (f"現場の{decoy.trait}は{decoy.name}を指すように見えるが、"
                f"{decoy.name}のアリバイは裏づけられている。事件前に"
                f"{decoy.trait}を借りたのは{culprit.name}で、濡れ衣と"
                f"両立しない。")
    if case.pattern == PATTERN_TWO_FACTOR:
        return (f"このトリックには条件Aの権限・道具と、条件Bの時間帯の位置が"
                f"必要だった。両方を満たすのは{culprit.name}だけで、"
                f"片方だけの容疑者とは両立しない。")
    return ""


def exclusion_texts(case: Case) -> list:
    """Why every innocent suspect is cleared (one sentence per suspect)."""
    out = []
    for index, suspect in enumerate(case.suspects):
        if index == case.culprit_index:
            continue
        room, partners = case.alibis[index]
        prefix = f"{suspect.name}は"
        if case.pattern == PATTERN_TIME_SHIFT:
            support = (f"{case.true_time_label}に{room.name}へいたことが"
                       f"時刻つきの記録で裏づけられ、偽装時計とは無関係だった。")
        elif case.pattern == PATTERN_SLIP_OF_TONGUE:
            support = (f"尋問では{case.secret_detail}に触れず、公開前の細部を"
                       f"知っている形跡がなかった。場所のあいまいさだけでは罪にならない。")
        elif case.pattern == PATTERN_FRAME_SWAP:
            decoy = case.suspects[case.decoy_index]
            if index == case.decoy_index:
                support = (f"{case.true_time_label}のアリバイが裏づけられ、"
                           f"現場の{decoy.trait}は犯人に持ち出されたものだった。")
            else:
                support = (f"{decoy.trait}を事件前に持ち出した記録には名前がなく、"
                           f"濡れ衣の筋道にも乗らなかった。")
        else:
            in_a = index in case.factor_a_indexes
            in_b = index in case.factor_b_indexes
            if in_a and not in_b:
                support = "条件Aは満たしたが、実行時間帯の条件Bを満たさなかった。"
            elif in_b and not in_a:
                support = "条件Bは満たしたが、権限・道具の条件Aを満たさなかった。"
            else:
                support = "条件Aも条件Bも満たさなかった。"
        if suspect.sub_motive:
            support = f"被害者との確執（{suspect.sub_motive}）はあったが、{support}"
        out.append(prefix + support)
    return out


def reveal(case: Case) -> dict:
    """The end-of-case publication: solution plus the full explanation."""
    return {
        "version": case.version,
        "seed": case.seed,
        "commitment": case.commitment,
        "theme": case.theme_label,
        "pattern": PATTERN_LABELS.get(case.pattern, case.pattern),
        "pattern_id": case.pattern,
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
        "true_time": case.true_time_label,
        "fake_time": case.fake_time_label,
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


#: clue.kind → 配信向けの証拠分類ラベル。投票で選ばれた調査だけが載せる
#: 詳細（アンケート参加の報酬: 選んだ対象の情報が深くなる）。
CLUE_KIND_LABELS = {
    "scene": "現場の状況",
    "time_truth": "記録上の矛盾手がかり",
    "corroboration": "在廊・点呼記録",
    "scene_secret": "押収された細部",
    "decoy_trace": "残置物",
    "frame_link": "関係性メモ",
    "factor_a": "条件証拠A",
    "factor_b": "条件証拠B",
    "motive": "動機の品",
    "flavour": "所見",
}


def public_board(case: Case, *, revealed_rooms: tuple[str, ...] = (),
                 revealed_suspects: tuple[int, ...] = (), revealed: dict | None = None,
                 detail_rooms: tuple[str, ...] = (),
                 detail_suspects: tuple[int, ...] = ()) -> dict:
    """The bounded broadcast payload: everything except the hidden truth.

    ``detail_rooms`` / ``detail_suspects`` は投票で選ばれた調査対象。
    選ばれた対象には証拠分類・記録時刻・精密証言時刻・裏付け状況などの
    詳細を載せる（選ばれなかった対象は従来どおり粗い公開のみ）。
    裏付けは公開済み部屋の記録だけから計算し、未調査の証拠は漏らさない。
    """
    detail_rooms = set(detail_rooms)
    detail_suspects = set(detail_suspects)
    corroborated = set()
    for clue in case.clues:
        if clue.room_id in revealed_rooms and clue.kind == "corroboration":
            corroborated.update(clue.suspects)

    rooms_state = []
    for room in case.rooms:
        entry = {"id": room.id, "name": room.name, "searched": room.id in revealed_rooms}
        if room.id in revealed_rooms:
            clue = clue_for_room(case, room.id)
            entry["clue"] = clue.text if clue is not None else None
            if clue is not None and room.id in detail_rooms:
                entry["clue_kind"] = CLUE_KIND_LABELS.get(clue.kind, "所見")
                if clue.time_label:
                    entry["clue_time"] = clue.time_label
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
            if index in detail_suspects:
                entry["alibi_time"] = case.alibi_time_of(index)
                if corroborated:
                    # 裏付け記録が一件でも公開済みのときだけ出す（記録ゼロで
                    # 全員「未確認」だと、まだ判定不能なのに否の印象を与える）。
                    entry["corroborated"] = index in corroborated
                if sighting is not None and sighting.suspects:
                    names = [case.suspects[i].name for i in sighting.suspects
                             if 0 <= i < len(case.suspects)]
                    if names:
                        entry["sighting_names"] = names
        suspects_state.append(entry)

    board = {
        "schema": "mystery-case",
        "version": case.version,
        "commitment": case.commitment,
        "theme": case.theme_label,
        "pattern": PATTERN_LABELS.get(case.pattern, case.pattern),
        "pattern_id": case.pattern,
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
