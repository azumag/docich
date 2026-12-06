from docich.nethack_death_ja import death_reason_ja


def test_common_monster_death_is_japanese():
    assert death_reason_ja("killed by a water elemental") == "水のエレメンタルに殺されたこと"
    assert death_reason_ja("killed by a grid bug") == "グリッドバグに殺されたこと"


def test_death_context_and_pet_name_are_rendered_in_japanese():
    assert death_reason_ja("killed by a jackal, while frozen") == "凍結中にジャッカルに殺されたこと"
    assert death_reason_ja("killed by a little dog called Slinky") == "子犬（Slinky）に殺されたこと"


def test_non_combat_death_causes_are_japanese():
    assert death_reason_ja("starvation") == "飢餓"
    assert death_reason_ja("committed suicide") == "自害"


def test_unknown_death_never_falls_back_to_english():
    translated = death_reason_ja("killed by an incomprehensible monster")
    assert translated == "名称未翻訳の魔物に殺されたこと"
    assert "incomprehensible" not in translated
