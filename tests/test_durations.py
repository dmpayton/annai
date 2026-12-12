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
