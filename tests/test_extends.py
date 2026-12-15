import copy
import pickle

import pytest

from annai.extends import FromFile, merge, origin, split_blur, tag_strings


def test_merge_mappings_key_by_key():
    assert merge({"style": {"accent": "#111", "logo": "a.svg"}}, {"style": {"accent": "#222"}}) == \
        {"style": {"accent": "#222", "logo": "a.svg"}}


def test_merge_lists_and_scalars_replace():
    assert merge({"style": {"k": [1]}, "title": "A"}, {"style": {"k": [2]}, "title": "B"}) == \
        {"style": {"k": [2]}, "title": "B"}


def test_merge_blur_adds_instead_of_replacing():
    # a secret blurred in a base must never be dropped by a scenario that blurs more
    assert merge({"blur": [".a", ".b"]}, {"blur": [".b", ".c", ".c"]}) == {"blur": [".a", ".b", ".c"]}
    assert merge({"blur": [".a"]}, {"blur": []}) == {"blur": [".a"]}
    assert merge({"blur": [".a"]}, {"blur": None}) == {"blur": [".a"]}
    assert merge({}, {"blur": [".a"]}) == {"blur": [".a"]}


def test_merge_blur_with_per_language_sets():
    assert merge({"blur": [".a"]}, {"blur": {"en-us": [".e"], "es-us": [".s"]}}) == \
        {"blur": {"en-us": [".a", ".e"], "es-us": [".a", ".s"]}}
    assert merge({"blur": {"en-us": [".e"], "es-us": [".s"]}}, {"blur": [".a"]}) == \
        {"blur": {"en-us": [".e", ".a"], "es-us": [".s", ".a"]}}
    assert merge({"blur": {"en-us": [".e"]}}, {"blur": {"en-us": [".x"], "es-us": [".s"]}}) == \
        {"blur": {"en-us": [".e", ".x"], "es-us": [".s"]}}


def test_merge_null_keeps_base():
    assert merge({"timing": {"fade": 0.6}, "title": "A"}, {"timing": {"fade": None}, "title": None}) == \
        {"timing": {"fade": 0.6}, "title": "A"}


def test_merge_top_level_null_without_base_is_omitted():
    assert merge({}, {"title": None, "style": {"accent": "red"}}) == {"style": {"accent": "red"}}


def test_merge_nested_null_without_base_stays():
    # a per-language set may say "nothing in this language": with no base value to keep,
    # the null is what the file says (as before extends)
    over = {"intro": {"en-us": {"card": "Hi"}, "es-us": None}, "style": {"accent": None}}
    assert merge({}, over) == over
    assert merge({"intro": {"es-us": {"card": "Hola"}}}, over)["intro"]["es-us"] == {"card": "Hola"}


def test_merge_scenes_by_name_base_first_same_name_replaced_whole():
    out = merge({"scenes": {"a": {"steps": [1], "caption": "x"}, "b": {"still": "b.png"}}},
                {"scenes": {"c": {"still": "c.png"}, "a": {"steps": [2]}}})
    assert list(out["scenes"]) == ["a", "b", "c"]
    assert out["scenes"]["a"] == {"steps": [2]}          # no "caption" left over from the base


def test_merge_null_scene_replaces_instead_of_keeping_base():
    out = merge({"scenes": {"a": {"still": "a.png"}}}, {"scenes": {"a": None}})
    assert out["scenes"] == {"a": None}


@pytest.mark.parametrize("base, over, expected", [
    ({"scenes": "oops"}, {"scenes": {"a": {}}}, {"scenes": {"a": {}}}),
    ({"scenes": {"a": {}}}, {"scenes": ["x"]}, {"scenes": ["x"]}),
    ({"scenes": {"a": {}}}, {"scenes": 3}, {"scenes": 3}),
    ({"scenes": {"a": {}}}, {}, {"scenes": {"a": {}}}),
    ({}, {"scenes": [1]}, {"scenes": [1]}),
    ({"scenes": {"a": {}}}, {"scenes": None}, {"scenes": {"a": {}}}),
])
def test_merge_tolerates_non_mapping_scenes(base, over, expected):
    assert merge(base, over) == expected


def test_merge_drops_extends_and_leaves_inputs_alone():
    base, over = {"extends": "x.yaml", "style": {"a": 1}}, {"extends": ["y.yaml"], "style": {"b": 2}}
    assert "extends" not in merge(base, over)
    assert base == {"extends": "x.yaml", "style": {"a": 1}} and over["style"] == {"b": 2}


def test_merge_strips_only_the_top_level_extends():
    out = merge({"style": {"extends": "x"}}, {"auth": {"extends": "y"}})
    assert out == {"style": {"extends": "x"}, "auth": {"extends": "y"}}


def test_merge_result_does_not_alias_inputs():
    base = {"blur": [".a"], "style": {"k": [1]}, "scenes": {"a": {"steps": [1]}}}
    out = merge(base, {})
    out["blur"].append(".b")
    out["style"]["k"].append(2)
    out["scenes"]["a"]["steps"].append(2)
    assert base == {"blur": [".a"], "style": {"k": [1]}, "scenes": {"a": {"steps": [1]}}}


def test_tag_strings_tags_leaves_not_keys(tmp_path):
    out = tag_strings({"style": {"logo": "l.svg"}, "blur": [".a"], "hold": 2}, tmp_path)
    assert out["style"]["logo"].base_dir == tmp_path and out["blur"][0].base_dir == tmp_path
    assert type(next(iter(out["style"]))) is str and out["hold"] == 2


def test_from_file_strip_returns_plain_str(tmp_path):
    assert type(FromFile(" x ", tmp_path).strip()) is str


def test_from_file_survives_deepcopy_and_pickle(tmp_path):
    f = FromFile("hook.py", tmp_path / "shared")
    for clone in (copy.deepcopy(f), copy.copy(f), pickle.loads(pickle.dumps(f))):
        assert type(clone) is FromFile and clone == "hook.py" and clone.base_dir == tmp_path / "shared"
    tagged = tag_strings({"a": ["x"]}, tmp_path)
    assert copy.deepcopy(tagged)["a"][0].base_dir == tmp_path


def test_origin(tmp_path):
    assert origin(FromFile("x", tmp_path / "b"), tmp_path) == tmp_path / "b"
    assert origin(["piper", FromFile("v.onnx", tmp_path / "b")], tmp_path) == tmp_path / "b"
    assert origin("x", tmp_path) == tmp_path


@pytest.mark.parametrize("inherited, effective, expected", [
    ([".api-key"], [".api-key"], ([".api-key"], [])),
    (None, None, ([], [])),
    (None, [".s"], ([], [".s"])),
    ([".api-key"], [".api-key", ".secret"], ([".api-key"], [".secret"])),   # the compat fixture
    ([".a", ".a"], [".a", ".b", ".b"], ([".a"], [".b"])),                   # duplicates removed
    ([".a"], "oops", ([".a"], "oops")),                                     # pydantic reports it
])
def test_split_blur(inherited, effective, expected):
    assert split_blur(inherited, effective) == expected


def test_split_blur_compares_tagged_with_plain(tmp_path):
    inherited = tag_strings([".api-key"], tmp_path)
    assert split_blur(inherited, [".api-key", ".secret"]) == ([".api-key"], [".secret"])


def test_resolve_uses_the_strings_folder(tmp_path):
    from annai.models import _resolve
    assert _resolve(FromFile("hook.py", tmp_path / "shared"), tmp_path) == (tmp_path / "shared" / "hook.py").resolve()
    assert _resolve("hook.py", tmp_path) == (tmp_path / "hook.py").resolve()


def test_parse_blocks_resolves_base_strings_against_their_folder(tmp_path):
    from annai.settings import parse_blocks
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "bed.wav").write_bytes(b"x")
    tree = parse_blocks({"music": FromFile("bed.wav", tmp_path / "shared")}, tmp_path, "audio", ["audio"])
    assert tree["audio"]["music"] == (tmp_path / "shared" / "bed.wav").resolve()


def test_card_background_image_resolves_against_its_folder(tmp_path):
    from annai.models import _parse_card
    d = tmp_path / "shared"
    d.mkdir()
    (d / "bg.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    card = _parse_card("intro", {"card": "Hi", "background": FromFile("bg.svg", d)}, tmp_path)
    assert card.background == str((d / "bg.svg").resolve())
