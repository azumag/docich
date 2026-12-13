"""Japanese rendering of NetHack xlog death reasons for voice announcements."""

from __future__ import annotations

import re

_EXACT_DEATHS = {
    "starvation": "飢餓",
    "died of starvation": "飢餓",
    "quit": "降参",
    "escaped": "脱出",
    "ascended": "昇天",
    "committed suicide": "自害",
    "drowned": "溺死",
    "fell into a pit": "落とし穴への転落",
    "killed by a trap": "罠による死亡",
    "poisoned by a trap": "罠の毒",
}

_MONSTER_EXACT = {
    "grid bug": "グリッドバグ",
    "water elemental": "水のエレメンタル",
    "fire elemental": "火のエレメンタル",
    "earth elemental": "土のエレメンタル",
    "air elemental": "風のエレメンタル",
    "jackal": "ジャッカル",
    "newt": "イモリ",
    "little dog": "子犬",
    "soldier ant": "兵隊アリ",
    "killer bee": "殺人蜂",
    "giant rat": "巨大ネズミ",
    "cave spider": "洞窟蜘蛛",
    "floating eye": "フローティングアイ",
    "rock mole": "ロックモール",
    "shrieker": "シュリーカー",
    "gas spore": "ガススポア",
    "hobgoblin": "ホブゴブリン",
    "large kobold": "大型コボルト",
    "kobold zombie": "コボルトゾンビ",
    "gnome zombie": "ノームゾンビ",
    "orc zombie": "オークゾンビ",
    "dwarf zombie": "ドワーフゾンビ",
    "elf zombie": "エルフゾンビ",
    "human zombie": "人間ゾンビ",
    "vampire bat": "吸血コウモリ",
    "wererat": "ネズミ人間",
    "werejackal": "ジャッカル人間",
    "werewolf": "人狼",
    "winter wolf": "冬狼",
    "hell hound": "地獄の猟犬",
    "shopkeeper": "店主",
    "watchman": "警備兵",
    "watch captain": "警備隊長",
}

_WORDS = {
    "giant": "巨大な", "large": "大型の", "big": "大きな", "small": "小さな",
    "little": "小さな", "baby": "幼い", "young": "若い", "old": "老いた",
    "ancient": "古代の", "red": "赤い", "blue": "青い", "green": "緑の",
    "black": "黒い", "white": "白い", "yellow": "黄色い", "gray": "灰色の",
    "grey": "灰色の", "brown": "茶色い", "purple": "紫の", "orange": "オレンジ色の",
    "fire": "火の", "water": "水の", "air": "風の", "earth": "土の",
    "ice": "氷の", "frost": "霜の", "electric": "電気の", "lightning": "雷の",
    "acid": "酸の", "rock": "岩の", "stone": "石の", "iron": "鉄の",
    "clay": "粘土の", "flesh": "肉の", "gold": "金の", "silver": "銀の",
    "wooden": "木の", "glass": "ガラスの", "crystal": "水晶の",
    "elemental": "エレメンタル", "grid": "グリッド", "bug": "バグ",
    "dog": "犬", "cat": "猫", "horse": "馬", "pony": "ポニー",
    "jackal": "ジャッカル", "fox": "キツネ", "wolf": "狼", "bear": "熊",
    "ape": "類人猿", "monkey": "猿", "bat": "コウモリ", "rat": "ネズミ",
    "mouse": "ネズミ", "rabbit": "ウサギ", "snake": "ヘビ", "cobra": "コブラ",
    "python": "ニシキヘビ", "lizard": "トカゲ", "crocodile": "ワニ",
    "alligator": "ワニ", "newt": "イモリ", "frog": "カエル", "spider": "蜘蛛",
    "scorpion": "蠍", "centipede": "ムカデ", "ant": "アリ", "bee": "蜂",
    "beetle": "甲虫", "worm": "ワーム", "dragon": "ドラゴン", "wyvern": "ワイバーン",
    "basilisk": "バジリスク", "cockatrice": "コカトリス", "unicorn": "ユニコーン",
    "griffin": "グリフィン", "hippogriff": "ヒポグリフ", "pegasus": "ペガサス",
    "goblin": "ゴブリン", "hobgoblin": "ホブゴブリン", "orc": "オーク",
    "kobold": "コボルト", "gnome": "ノーム", "dwarf": "ドワーフ", "elf": "エルフ",
    "human": "人間", "ogre": "オーガ", "troll": "トロル", "golem": "ゴーレム",
    "demon": "悪魔", "devil": "悪魔", "imp": "インプ", "vampire": "吸血鬼",
    "zombie": "ゾンビ", "mummy": "ミイラ", "skeleton": "骸骨", "ghost": "幽霊",
    "shade": "影", "wraith": "レイス", "lich": "リッチ", "wizard": "魔法使い",
    "priest": "僧侶", "soldier": "兵士", "guard": "衛兵", "captain": "隊長",
    "pudding": "プリン", "ooze": "ウーズ", "slime": "スライム", "mold": "カビ",
    "fungus": "菌", "jelly": "ゼリー", "cube": "キューブ", "mimic": "ミミック",
    "nymph": "ニンフ", "harpy": "ハーピー", "minotaur": "ミノタウロス",
    "centaur": "ケンタウロス", "sphinx": "スフィンクス", "medusa": "メデューサ",
    "kraken": "クラーケン", "shark": "サメ", "eel": "ウナギ", "piranha": "ピラニア",
}

_WHILE = {
    "frozen": "凍結中に", "helpless": "無抵抗なまま", "sleeping": "睡眠中に",
    "paralyzed": "麻痺中に", "praying": "祈っている最中に",
}

_ARTICLE = re.compile(r"^(?:a|an|the|some)\s+", re.IGNORECASE)
_CALLED = re.compile(r"^(.*?)\s+called\s+(.+)$", re.IGNORECASE)
_KILLED = re.compile(r"^killed by\s+(.+?)(?:,\s*while\s+(.+))?$", re.IGNORECASE)
_POISONED = re.compile(r"^poisoned by\s+(.+)$", re.IGNORECASE)
_CHOKED = re.compile(r"^choked on\s+(.+)$", re.IGNORECASE)
_DIED_OF = re.compile(r"^died of\s+(.+)$", re.IGNORECASE)


def _monster_ja(name: str) -> str:
    raw = _ARTICLE.sub("", name.strip())
    called = _CALLED.match(raw)
    suffix = ""
    if called:
        raw, pet_name = called.group(1).strip(), called.group(2).strip()
        if pet_name:
            suffix = f"（{pet_name}）"
    text = raw.lower()
    exact = _MONSTER_EXACT.get(text)
    if exact:
        return exact + suffix
    words = text.split()
    translated = []
    for word in words:
        value = _WORDS.get(word)
        if value is None and word.endswith("es"):
            value = _WORDS.get(word[:-2])
        if value is None and word.endswith("s"):
            value = _WORDS.get(word[:-1])
        if value is None:
            return "名称未翻訳の魔物" + suffix
        translated.append(value)
    return "".join(translated) + suffix if translated else "名称未翻訳の魔物" + suffix


def death_reason_ja(reason: object) -> str | None:
    """Return a Japanese noun clause for one xlog death reason.

    Unknown monster names intentionally do not leak English into the voice
    announcement; they are read as an untranslated monster rather than left in
    English. The stored xlog reason itself remains unchanged.
    """
    if not isinstance(reason, str) or not reason.strip():
        return None
    text = reason.strip().rstrip(".")
    exact = _EXACT_DEATHS.get(text.lower())
    if exact:
        return exact
    killed = _KILLED.fullmatch(text)
    if killed:
        monster = _monster_ja(killed.group(1))
        while_ = _WHILE.get((killed.group(2) or "").strip().lower(), "")
        return f"{while_}{monster}に殺されたこと"
    poisoned = _POISONED.fullmatch(text)
    if poisoned:
        return f"{_monster_ja(poisoned.group(1))}の毒"
    choked = _CHOKED.fullmatch(text)
    if choked:
        return "食べ物による窒息"
    died = _DIED_OF.fullmatch(text)
    if died:
        cause = died.group(1).strip().lower()
        if "starvation" in cause:
            return "飢餓"
        if "poison" in cause:
            return "毒"
    return "英語の未翻訳死因"
