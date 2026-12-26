"""Kept egg holders (まねっこ・かぼちゃ・スロット) are no advance-party pick."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import starter
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_hanjuku_starter import feed_starter, keys, picture, state


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def test_advance_party_skips_kept_generals_and_departs_without_them():
    names = ('ランプータン', 'ゼウス', 'ヴィーナス')
    records, s = [], state()
    first, second = sorted(
        [n for n in names if not rta_chart.kept(n)],
        key=lambda n: starter._sortie_key(n, names.index(n)))[:2]
    # The cursor starts on the kept general; the first A must not take him.
    actions, s = feed_starter(s, picture(names, on='ランプータン').frame(), records)
    assert 'a' not in keys(actions)
    actions, s = feed_starter(s, picture(names, on=first).frame(), records)
    assert keys(actions) == ['a']
    actions, s = feed_starter(
        s, picture(('ランプータン', second), (first,), on=second).frame(), records)
    assert keys(actions) == ['a']
    actions, s = feed_starter(
        s, picture(('ランプータン',), (first, second), on='ランプータン').frame(), records)
    assert keys(actions) == ['b']
    assert s['policy']['starter_party']['selected'] == [first, second]
    actions, s = feed_starter(
        s, picture((), (first, second), confirm=True).frame(), records)
    assert keys(actions) == ['a']
    assert records[-1]['decision'] == 'starter_confirm'


def test_all_kept_candidates_still_leave_with_one_selected():
    names = ('ランプータン', 'ショコラ', 'バゲット')
    records, s = [], state()
    target = min(names, key=lambda n: starter._sortie_key(n, names.index(n)))
    actions, s = feed_starter(s, picture(names, on=target).frame(), records)
    assert keys(actions) == ['a']
    actions, s = feed_starter(
        s, picture(tuple(n for n in names if n != target), (target,), on=names[0]).frame(), records)
    assert keys(actions) == ['b']
    assert s['policy']['starter_party']['selected'] == [target]
    actions, s = feed_starter(
        s, picture((), (target,), confirm=True).frame(), records)
    assert keys(actions) == ['a']
    assert records[-1]['decision'] == 'starter_confirm'
