import pytest

from annai.locators import nth_index


@pytest.mark.parametrize(
    "nth, count, expected",
    [(None, 3, 0), (0, 10, 0), (-1, 10, 9), (3, 10, 3), ("15%", 10, 1), ("0%", 10, 0),
     ("100%", 10, 9), ("50%", 1, 0)],
)
def test_nth_index(nth, count, expected):
    assert nth_index(nth, count) == expected


@pytest.mark.parametrize("nth", [11, 10, -11])
def test_nth_index_out_of_range_names_count(nth):
    with pytest.raises(IndexError, match="10"):
        nth_index(nth, 10)


def test_nth_index_no_matches():
    with pytest.raises(IndexError, match="0"):
        nth_index("50%", 0)
