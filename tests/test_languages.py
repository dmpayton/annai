import pytest
from annai.languages import canonical_tag, parse_languages, resolve_sets, tag_slug

L = ["en-US", "es-US"]

@pytest.mark.parametrize("raw, want", [
    ("en-us", "en-US"), ("EN-us", "en-US"), ("en", "en"), ("es-419", "es-419"),
    ("zh-hant-tw", "zh-Hant-TW"), ("SR-LATN", "sr-Latn"), ("de-ch-1996", "de-CH-1996"),
])
def test_canonical_tag(raw, want):
    assert canonical_tag(raw) == want
    assert tag_slug(canonical_tag(raw)) == raw.lower()

@pytest.mark.parametrize("raw", ["", "english", "en_US", "en-", "../x", "en/us", "render",
                                 "voice", "e", 5, None])
def test_canonical_tag_rejects(raw):
    with pytest.raises(ValueError):
        canonical_tag(raw)

def test_underscore_tag_says_write_hyphen():
    with pytest.raises(ValueError, match=r"'en_US' is not a language tag.*, write en-US not en_US$"):
        canonical_tag("en_US")

def test_boolean_tag_says_quote_it():
    with pytest.raises(ValueError, match=r"languages: False is not a language tag.*quote"):
        parse_languages(["en", False])

def test_parse_languages():
    assert parse_languages(["en-us", "ES-us"]) == ["en-US", "es-US"]
    for bad, msg in [([], "non-empty list"), ("en-us", "non-empty list"), (None, "non-empty list"),
                     (["en-us", "EN-US"], "en-us is listed twice")]:
        with pytest.raises(ValueError, match=msg):
            parse_languages(bad)

def test_parse_languages_prefixes_bad_entries():
    with pytest.raises(ValueError, match=r"^languages: 'render' is not a language tag"):
        parse_languages(["en", "render"])

def test_resolves_scalars_mappings_and_lists_at_any_depth():
    data = {"title": {"en-us": "Tour", "ES-US": "Recorrido"},
            "audio": {"tts": {"en-us": ["a", "{out}"], "es-us": ["b", "{out}"]}},
            "scenes": {"o": {"steps": [
                {"click": {"en-us": {"role": "button", "name": "Add"},
                           "es-us": {"role": "button", "name": "Agregar"}}},
                {"hold": {"en-us": "3s", "es-us": "4s"}},
                {"fill": {"css": "#t", "value": {"en-us": "Plants", "es-us": "Plantas"}}}]}}}
    es = resolve_sets(data, L, "es-US")
    assert es["title"] == "Recorrido" and es["audio"]["tts"] == ["b", "{out}"]
    assert es["scenes"]["o"]["steps"] == [{"click": {"role": "button", "name": "Agregar"}},
                                         {"hold": "4s"},
                                         {"fill": {"css": "#t", "value": "Plantas"}}]
    assert resolve_sets(data, L, "en-US")["title"] == "Tour"
    assert data["title"] == {"en-us": "Tour", "ES-US": "Recorrido"}  # input not mutated

def test_missing_language_names_path():
    data = {"scenes": {"overview": {"steps": [{"caption": {"en-us": "Hi"}}]}}}
    with pytest.raises(ValueError, match=r"^scenes\.overview\.steps\[0\]\.caption: no value for es-us$"):
        resolve_sets(data, L, "en-US")

def test_stray_key_beside_languages():
    with pytest.raises(ValueError, match=r"^title: key 'fr' is not one of the languages \(en-us, es-us\)$"):
        resolve_sets({"title": {"en-us": "a", "es-us": "b", "fr": "c"}}, L, "en-US")

def test_stray_keys_are_reported_in_sorted_order():
    with pytest.raises(ValueError, match=r"^title: key 'de' is not one of"):
        resolve_sets({"title": {"en-us": "a", "es-us": "b", "fr": "c", "de": "d"}}, L, "en-US")

def test_boolean_key_in_set_says_quote_it():
    with pytest.raises(ValueError, match=r"^title: key False is not one of the languages.*quote"):
        resolve_sets({"title": {"en-us": "a", "es-us": "b", False: "c"}}, L, "en-US")

def test_nested_set_is_an_error_in_any_branch():
    inner = {"en-us": "x", "es-us": "y"}
    with pytest.raises(ValueError, match=r"^title\.es-us: per-language sets cannot be nested$"):
        resolve_sets({"title": {"en-us": "a", "es-us": inner}}, L, "en-US")

def test_undeclared_tag_keys_with_languages():
    with pytest.raises(ValueError, match=r"^title: key 'fr-fr' is not one of the languages"):
        resolve_sets({"title": {"fr-fr": "a", "de-de": "b"}}, L, "en-US")

def test_set_without_languages_list():
    with pytest.raises(ValueError, match=r"^scenes\.o\.caption: per-language text needs a top-level languages: list$"):
        resolve_sets({"scenes": {"o": {"caption": {"en-us": "a", "es-us": "b"}}}}, [], None)

def test_no_languages_leaves_ordinary_data_alone():
    data = {"scenes": {"en-us": {"still": "a.png"}},  # scene names are never a set
            "steps": [{"click": {"role": "button", "name": "Add"}}, {"fill": {"css": "#t", "value": "x"}}]}
    assert resolve_sets(data, [], None) == data

def test_scenes_mapping_is_never_a_set():
    data = {"scenes": {"en-us": {"caption": {"en-us": "a", "es-us": "b"}, "x": 1}, "es-us": {"still": "b.png"}}}
    assert resolve_sets(data, L, "es-US")["scenes"]["en-us"]["caption"] == "b"

def test_lang_must_be_a_declared_language():
    with pytest.raises(ValueError, match="fr-FR"):
        resolve_sets({"title": "x"}, L, "fr-FR")
    with pytest.raises(ValueError):
        resolve_sets({"title": "x"}, L, None)
