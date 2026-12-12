import pytest

from annai.durations import parse_duration


def test_parse_duration():
    assert parse_duration("3s") == 3.0
    assert parse_duration("1.5s") == 1.5
    assert parse_duration("500ms") == 0.5
    assert parse_duration(2) == 2.0
    assert parse_duration(0.25) == 0.25
    assert parse_duration("2") == 2.0
    with pytest.raises(ValueError):
        parse_duration("abc")


@pytest.mark.parametrize("bad", [-1, -0.5, float("inf"), float("nan"), "-3s", "inf"])
def test_parse_duration_rejects_negative_and_nonfinite(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)
