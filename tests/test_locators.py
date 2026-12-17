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


class FakeBase:
    def __init__(self, count):
        self._count = count
        self.waited = False
        self.first = self

    def wait_for(self, state):
        self.waited = True

    def count(self):
        return self._count

    def nth(self, i):
        return ("nth", i)


class FakePage:
    def __init__(self, count):
        self.base = FakeBase(count)

    def locator(self, css):
        return self.base


def test_resolve_out_of_range_int_fails_fast():
    from annai.locators import resolve
    from annai.models import Locator
    with pytest.raises(IndexError, match="nth=5.*3"):
        resolve(FakePage(3), Locator(css="a", nth=5))


def test_resolve_int_in_range_and_negative():
    from annai.locators import resolve
    from annai.models import Locator
    assert resolve(FakePage(3), Locator(css="a", nth=2)) == ("nth", 2)
    assert resolve(FakePage(3), Locator(css="a", nth=-1)) == ("nth", 2)
