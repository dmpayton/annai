import pytest

from annai.hooks import load_hook
from annai.models import ScenarioError


def test_load_hook_returns_callable(tmp_path):
    f = tmp_path / "h.py"
    f.write_text("def step(page, ctx):\n    return (page, ctx)\n")
    fn = load_hook(f, "step")
    assert fn(1, 2) == (1, 2)


def test_load_hook_missing_function(tmp_path):
    f = tmp_path / "h.py"
    f.write_text("def other(): pass\n")
    with pytest.raises(ScenarioError, match=r"h\.py.*step"):
        load_hook(f, "step")


def test_load_hook_missing_file(tmp_path):
    with pytest.raises(ScenarioError, match="nope.py"):
        load_hook(tmp_path / "nope.py", "setup")


def test_load_hook_not_callable(tmp_path):
    f = tmp_path / "h.py"
    f.write_text("setup = 3\n")
    with pytest.raises(ScenarioError, match="setup"):
        load_hook(f, "setup")
