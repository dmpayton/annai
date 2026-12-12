from pathlib import Path

import pytest

from annai.models import Scenario, Site
from annai.recorder import Ctx, RecordError


def ctx():
    sc = Scenario(name="s", path=Path("/x/s.yaml"), root=Path("/x"),
                  site=Site(base_url="http://h:1/app/"), scenes={})
    return Ctx(None, sc, "a", 0.0)


@pytest.mark.parametrize("value, expected", [
    ("/a", "http://h:1/app/a"),
    ("a/b", "http://h:1/app/a/b"),
    ("https://other/x", "https://other/x"),
    ("file:///tmp/x.html", "file:///tmp/x.html"),
    ("localhost:3000/x", "http://h:1/app/localhost:3000/x"),
])
def test_url(value, expected):
    assert ctx().url(value) == expected


def test_record_error_message():
    err = RecordError("a", 2, RuntimeError("boom"))
    assert str(err) == "step 2: boom" and err.scene == "a" and err.step_index == 2
    assert str(RecordError("a", 0, RuntimeError("x"), "setup")) == "setup: x"
