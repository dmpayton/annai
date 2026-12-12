import json

from annai.blur import blur_script


def test_blur_script_embeds_selectors_as_json():
    sels = ['input[name="email"]', ".secret", "</script>"]
    script = blur_script(sels)
    assert json.dumps(sels).replace("</", "<\\/") in script
    assert "</script>" not in script
    assert "annai-blur" in script and "blur(9px)" in script


def test_blur_script_adds_nothing_else():
    script = blur_script([".secret"])
    assert "padding" not in script
    assert "window.annai" not in script
    assert "annai-" not in script.replace("annai-blur", "")
