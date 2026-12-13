"""docich#6022: an old camp's first_month must match its measured age."""
from docich.hanjuku import month_audit as A


def test_the_first_month_is_derived_from_the_age():
    assert A._camp_first_month('22-11', 3) == '22-9'
    assert A._camp_first_month('22-11', 1) == '22-11'


def test_an_unparseable_month_keeps_the_observation_month():
    assert A._camp_first_month('22-11', None) == '22-11'
    assert A._camp_first_month(None, 3) is None
    assert A._camp_first_month('night', 3) == 'night'
    assert A._camp_first_month('22-11', 0) == '22-11'


def test_the_label_never_goes_before_the_first_month():
    assert A._camp_first_month('22-1', 4) == '22-1'
