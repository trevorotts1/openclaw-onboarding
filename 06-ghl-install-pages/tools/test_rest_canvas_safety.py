"""Splice safety for ghl_rest_canvas: head assets kept (S06-09), raw card fields
refused (S06-10), images must be GHL media for funnel builds (S06-11)."""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import ghl_rest_canvas as rc  # noqa: E402
import ghl_verify  # noqa: E402

GHL_IMG = "https://storage.googleapis.com/msgsndr/loc123/media/hero.png"


def _doc(head="", body="<p>MARK</p>"):
    return f"<!DOCTYPE html><html><head>{head}</head><body>{body}</body></html>"


# ── S06-09: head assets ──────────────────────────────────────────────────────
def test_remote_head_assets_are_hoisted():
    head = (
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<link rel="preconnect" href="https://fonts.googleapis.com">'
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">'
        '<script src="https://cdn.example.com/countdown.js"></script>'
        "<script>window.TIMER=1</script>"
        "<style>.a{color:red}</style>"
    )
    out = rc.html_fragment(_doc(head))
    for needle in ('name="viewport"', 'rel="preconnect"', "css2?family=Inter",
                   "cdn.example.com/countdown.js", "window.TIMER=1", ".a{color:red}", "MARK"):
        assert needle in out
    assert "<head" not in out.lower() and "<html" not in out.lower()


def test_local_stylesheet_and_script_are_inlined(tmp_path):
    (tmp_path / "site.css").write_text(".hero{background:#123}", encoding="utf-8")
    (tmp_path / "t.js").write_text("window.LOCAL_JS=1", encoding="utf-8")
    head = '<link rel="stylesheet" href="site.css"><script src="t.js"></script>'
    out = rc.html_fragment(_doc(head), base_dir=tmp_path)
    assert ".hero{background:#123}" in out and "window.LOCAL_JS=1" in out
    assert "site.css" not in out and 'src="t.js"' not in out


def test_local_asset_without_base_dir_raises_naming_the_tag():
    with pytest.raises(ValueError, match="site.css"):
        rc.html_fragment(_doc('<link rel="stylesheet" href="site.css">'))


def test_local_asset_cannot_escape_base_dir(tmp_path):
    inner = tmp_path / "src"
    inner.mkdir()
    (tmp_path / "secret.css").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes base_dir"):
        rc.html_fragment(_doc('<link rel="stylesheet" href="../secret.css">'), base_dir=inner)


def test_uncarriable_head_link_raises():
    with pytest.raises(ValueError, match="icon.png"):
        rc.html_fragment(_doc('<link rel="icon" href="icon.png">'))


# ── S06-10: raw card fields ──────────────────────────────────────────────────
@pytest.mark.parametrize("field", [
    '<input name="cardnumber">',
    '<input id="cc-number" autocomplete="cc-number">',
    '<input type="text" autocomplete="cc-csc">',
    '<input name="cvv">',
    '<input name="card_cvc">',
    "<input name='cc-exp'>",
    '<input name="exp_month">',
])
def test_card_fields_refused(field):
    body = f"<form>{field}</form>"
    with pytest.raises(ValueError, match="card-data fields refused"):
        rc.html_fragment(body)  # bare fragment path
    with pytest.raises(ValueError, match="card-data fields refused"):
        rc.html_fragment(_doc(body=body))  # full-document path
    with pytest.raises(ValueError, match="card-data fields refused"):
        rc.new_page_blob(body, require_ghl_media=False)
    assert not rc.lint_ghl_fragment(body)["ok"]


def test_ordinary_form_fields_pass():
    body = '<form><input name="email"><input name="company"><input name="expand"></form>'
    assert rc.html_fragment(body) == body
    assert rc.lint_ghl_fragment(body)["ok"]


# ── S06-11: images must be GHL media ─────────────────────────────────────────
def test_new_page_blob_funnel_refuses_relative_image():
    with pytest.raises(ValueError, match=r"images/hero\.png"):
        rc.new_page_blob('<p>MARK</p><img src="images/hero.png">')


def test_new_page_blob_funnel_refuses_external_image():
    with pytest.raises(ValueError, match="kie-temp"):
        rc.new_page_blob('<img src="https://kie-temp.example.com/x.png">')


def test_new_page_blob_accepts_ghl_media_and_explicit_opt_out():
    assert rc.new_page_blob(f'<p>MARK</p><img src="{GHL_IMG}">')["sections"]
    assert rc.new_page_blob('<img src="images/hero.png">', require_ghl_media=False)["sections"]


def test_lint_errors_on_non_ghl_image_and_passes_ghl_image():
    bad = rc.lint_ghl_fragment('<img src="images/hero.png">')
    assert not bad["ok"] and any("images/hero.png" in e for e in bad["errors"])
    assert rc.lint_ghl_fragment(f'<img src="{GHL_IMG}">')["ok"]
    assert rc.lint_ghl_fragment('<img src="images/hero.png">', require_ghl_media=False)["ok"]


# ── Combined reporting (probe doc, row 3 + row 5) ────────────────────────────
PROBE_DOC = """<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="preconnect" href="https://fonts.gstatic.com"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Anton&display=swap">
<link rel="stylesheet" href="styles.css"><script src="https://cdn.example/countdown.js"></script>
<style>.h{font-family:Anton}</style></head><body><h1 class="h">BF</h1><img src="images/hero.png"><script>startCountdown()</script></body></html>"""


def test_new_page_blob_probe_doc_names_hero_png():
    with pytest.raises(ValueError) as ei:
        rc.new_page_blob(PROBE_DOC)
    assert "images/hero.png" in str(ei.value) and "styles.css" in str(ei.value)


def test_html_fragment_probe_doc_names_dropped_stylesheet():
    with pytest.raises(ValueError, match="styles.css"):
        rc.html_fragment(PROBE_DOC)


def test_head_and_card_problems_reported_together():
    with pytest.raises(ValueError) as ei:
        rc.html_fragment(_doc(head='<link rel="stylesheet" href="site.css">', body='<input name="cvv">'))
    assert "card-data fields refused" in str(ei.value) and "site.css" in str(ei.value)


def test_lint_refuses_79_review_only_drafts():
    from pathlib import Path
    comps = Path(__file__).resolve().parents[2] / "79-signature-order-form" / "references" / "components"
    combined = rc.lint_ghl_fragment(rc.html_fragment((comps / "combined-checkout.html").read_text(encoding="utf-8"), base_dir=comps))
    assert combined["ok"] is False
    joined = " ".join(combined["errors"])
    assert "TEST" in joined and "INCLUDE" in joined
    for name, word in (("order-bump.html", "bump"), ("guarantee-terms.html", "consent")):
        res = rc.lint_ghl_fragment(rc.html_fragment((comps / name).read_text(encoding="utf-8"), base_dir=comps))
        assert res["ok"] is False
        assert word in " ".join(res["errors"]).lower()
    clean = rc.lint_ghl_fragment("<section><h2>Testimonials</h2><p>Hello</p></section>", require_ghl_media=False)
    assert clean["ok"] is True


# ── the page editor's full shape ─────────────────────────────────────────────
def _full_blob():
    return rc.new_page_blob("<p>MARK</p>", page_id="PAGEfake", funnel_id="FUNNELfake",
                            location_id="LOCfake")


def test_new_page_blob_writes_the_full_editor_shape():
    blob = _full_blob()
    assert blob["settings"]["settings"]["background"]["bgImage"]["value"]["options"] == "bgCover"
    assert blob["settings"]["settings"]["typography"]["fonts"]["headlineFont"]["value"]["text"] == "Inter"
    section = blob["sections"][0]
    assert (section["pageId"], section["funnelId"], section["locationId"]) == (
        "PAGEfake", "FUNNELfake", "LOCfake")
    assert section["metaData"]["classStr"] == "fullSection"
    row, col, _ = section["elements"]
    assert row["classStr"] == "row-align-center" and row["tabletStyles"] == {}
    assert row["class"]["entranceAnimation"] == {"value": None}
    assert col["tabletWrapper"] == {} and col["class"]["nestedColumn"] == {"value": ""}
    for node in (section["metaData"], row, col):
        assert "tabletStyles" in node and "tabletWrapper" in node
        assert node["extra"]["visibility"]["value"]["hideTablet"] is False


@pytest.mark.parametrize("break_it", [
    lambda b: b["settings"]["settings"]["background"].update(bgImage=None),
    lambda b: b["settings"]["settings"]["background"].update(bgImage={}),
    lambda b: b["settings"]["settings"]["background"].update(bgImage={"value": {}}),
    lambda b: b["sections"][0]["elements"][0].update(tabletStyles=None),
    lambda b: b["sections"][0].update(pageId="OTHERfake"),
    lambda b: b["sections"][0].update(pageId=" "),
    lambda b: b["sections"][0].update(locationId="OTHERfake"),
    lambda b: b["sections"][0].update(elements=b["sections"][0]["elements"][2:]),
])
def test_verify_refuses_keys_that_are_there_but_wrong(break_it):
    blob = _full_blob()
    break_it(blob)
    rec = ghl_verify.verify_page(
        {"step": "home", "page_id": "PAGEfake", "marker": "MARK", "page_data": blob,
         "location_id": "LOCfake", "preview_url": "https://www.example.com/p"},
        fetcher=lambda u, m: {"ok": True, "http": 200, "marker_in_rendered_dom": True})
    assert rec["PASS"] is False
    assert any(e.startswith("editor_shape: ") for e in rec["render_errors"])


_BARE = {"step": "home", "page_id": "PAGEfake", "marker": "MARK",
         "preview_url": "https://www.example.com/p"}


def _verify_entry(**extra):
    return ghl_verify.verify_page(
        {**_BARE, **extra},
        fetcher=lambda u, m: {"ok": True, "http": 200, "marker_in_rendered_dom": True})


def test_a_page_with_no_page_data_fails_and_no_surface_settles_it():
    assert _verify_entry()["PASS"] is False
    for surface in ("funnel", "website", *ghl_verify.SHAPE_EXEMPT_SURFACES):
        assert _verify_entry(surface=surface)["PASS"] is False

@pytest.mark.parametrize("surface,key", [("form", "form_id"), ("survey", "survey_id"),
                                         ("quiz", "survey_id"), ("course", "course_slug"),
                                         ("community", "community_id")])
def test_the_runs_own_record_excuses_its_form_survey_quiz_course_or_community_page(tmp_path, surface, key):
    page = {**_BARE, "surface": surface, "page_id": "PAGEfake"}
    assert ghl_verify._shape_exempt(page, str(tmp_path)) is False  # no record yet
    record = tmp_path / "routing" / ("survey-built.json" if surface == "quiz" else f"{surface}-built.json")
    record.parent.mkdir()
    record.write_text(json.dumps({key: "PAGEfake", "name": "x"}))
    assert ghl_verify._shape_exempt(page, str(tmp_path)) is True
    assert ghl_verify._editor_shape_errors(page, None, False, str(tmp_path)) == []
    assert ghl_verify._shape_exempt({**page, "page_id": "OTHERfake"}, str(tmp_path)) is False
    assert ghl_verify._shape_exempt(page, "") is False  # a run with no folder records nothing
    assert ghl_verify._shape_exempt({**page, "funnel_id": "FUNNELfake"}, str(tmp_path)) is False

@pytest.mark.parametrize("sign", [
    {"funnel_id": "FUNNELfake"}, {"page_data": {"sections": []}},
    {"preview_url": "https://www.example.com/preview/PAGEfake"},
])
def test_a_surface_never_excuses_a_page_that_is_a_funnel_page(sign):
    for surface in ghl_verify.SHAPE_EXEMPT_SURFACES:
        assert _verify_entry(surface=surface, **sign)["PASS"] is False

def test_a_page_that_names_another_account_than_the_run_fails():
    blob = _full_blob()
    assert ghl_verify._editor_shape_errors(
        {**_BARE, "location_id": "LOCfake", "page_data": blob}, "LOCfake", False) == []
    blob["sections"][0]["locationId"] = "OTHERfake"
    page = {**_BARE, "location_id": "OTHERfake", "page_data": blob}
    assert "another account" in ghl_verify._editor_shape_errors(page, "LOCfake", False)[0]
    assert ghl_verify._editor_shape_errors({**page, "surface": "form"}, "LOCfake", False)


def test_live_verify_reads_the_saved_page_itself(monkeypatch):
    saved, asked = [_full_blob()], []
    monkeypatch.setattr(ghl_verify, "read_page_data",
                        lambda page_id, loc: asked.append((page_id, loc)) or saved[-1])
    check = lambda: ghl_verify._editor_shape_errors(_BARE, "LOCfake", True)
    assert check() == [] and asked == [("PAGEfake", "LOCfake")]
    saved.append({"sections": []})
    assert check() == ["editor_shape: page data has no sections"]

    def boom(*_):
        raise RuntimeError("https://signed.invalid/?token=hidden")
    monkeypatch.setattr(ghl_verify, "read_page_data", boom)
    assert check() and "hidden" not in check()[0]
    assert ghl_verify._editor_shape_errors(_BARE, None, True)  # no location, no read


def test_read_page_data_signs_in_reads_the_record_and_closes(monkeypatch):
    import contextlib
    import io

    import ghl_form_builder as fb
    closed, evals = [], []

    def seed(session, location_id, folder):
        os.makedirs(os.path.join(folder, "auth"))
        with open(os.path.join(folder, "auth", "ghl-auth-seed.json"), "w") as f:
            json.dump({"indexeddb": {"entry": {"value": {"stsTokenManager": {
                "accessToken": "TOKENfake"}}}}}, f)

    record = {"status": 200, "body": {"pageDataDownloadUrl": "https://blob.invalid/p"}}
    monkeypatch.setattr(fb, "_seed_and_land", seed)
    monkeypatch.setattr(fb, "_eval", lambda s, js, timeout=20: evals.append(js) or json.dumps(record))
    monkeypatch.setattr(fb, "_close_session", closed.append)
    monkeypatch.setattr(ghl_verify, "_live_browser_session",
                        lambda slug: contextlib.nullcontext(slug))
    monkeypatch.setattr(ghl_verify.urllib.request, "urlopen",
                        lambda url, timeout: io.BytesIO(b'{"sections": []}'))
    assert ghl_verify.read_page_data("PAGEfake", "LOCfake") == {"sections": []}
    assert "/funnels/page/PAGEfake" in evals[-1] and closed == ["LOCfake"]
    # the page record says which funnel the page is in
    monkeypatch.setattr(ghl_verify.urllib.request, "urlopen",
                        lambda url, timeout: io.BytesIO(json.dumps(_full_blob()).encode()))
    record["body"]["funnelId"] = "FUNNELfake"
    assert ghl_verify._editor_shape_errors(_BARE, "LOCfake", True) == []
    record["body"]["funnelId"] = "OTHERfake"
    assert "another funnel" in ghl_verify._editor_shape_errors(_BARE, "LOCfake", True)[0]
    closed[:] = ["LOCfake"]
    record["status"] = 401
    with pytest.raises(RuntimeError):
        ghl_verify.read_page_data("PAGEfake", "LOCfake")
    assert closed == ["LOCfake", "LOCfake"]


def test_autosave_fills_only_the_empty_section_names():
    blob = rc.new_page_blob("<p>MARK</p>")
    blob["sections"].append({"pageId": "KEPT"})
    step = rc.page_autosave("PAGEfake", blob, funnel_id="FUNNELfake", page_version=1,
                            location_id="LOCfake")
    first, second = step["body"]["pageData"]["sections"]
    assert (first["pageId"], first["funnelId"], first["locationId"]) == (
        "PAGEfake", "FUNNELfake", "LOCfake")
    assert second == {"pageId": "KEPT"}
    assert blob["sections"][0]["pageId"] == ""  # the caller's blob is untouched

# ── drafts made before the editor keys were written ──────────────────────────
def _old_draft(blob):
    """*blob* as new_page_blob wrote it before v27.1.143."""
    old = copy.deepcopy(blob)
    old["settings"] = {"settings": {"typography": {
        "colors": old["settings"]["settings"]["typography"]["colors"]}}}
    old["general"] = {"general": {"colors": old["general"]["general"]["colors"]}}
    section = old["sections"][0]
    section.update(pageId="", funnelId="", locationId="")
    row, col, code = section["elements"]
    for node in (section["metaData"], row, col):
        for key in ("tabletStyles", "tabletWrapper", "classStr"):
            node.pop(key, None)
        for key in (*rc._EDITOR_ANIMATION_CLASS, "nestedColumn"):
            node["class"].pop(key, None)
    for node in (section["metaData"], row, col, code):
        del node["extra"]["visibility"]["value"]["hideTablet"]
    return old

def _draft_save(blob, page_id="PAGEfake", funnel_id="FUNNELfake", location_id="LOCfake"):
    return rc.page_autosave(page_id, blob, funnel_id=funnel_id, page_version=1,
                            location_id=location_id)["body"]["pageData"]

def test_a_draft_save_turns_an_old_draft_into_what_a_new_build_writes():
    new = _full_blob()
    old = _old_draft(new)
    kept = copy.deepcopy(old)
    why = rc.editor_shape_refusals(old)
    assert any("bgImage" in w for w in why) and any("tabletStyles" in w for w in why)
    assert any("page_autosave" in w for w in why)  # the refusal names the way out
    assert _draft_save(old) == new
    assert old == kept  # the caller's page is untouched, so a revert stays exact

def test_a_draft_save_repairs_the_captured_funnel_page():
    golden = os.path.join(os.path.dirname(rc.__file__), "..", "references", "golden",
                          "funnel-optin.page-data.json")
    with open(golden, encoding="utf-8") as f:
        page = json.load(f)
    section = page["sections"][0]
    ids = dict(page_id=section["pageId"], funnel_id=section["funnelId"],
               location_id=section["locationId"])
    assert rc.editor_shape_refusals(page, **ids)
    saved = _draft_save(page, **ids)
    assert rc.editor_shape_refusals(saved, **ids) == []
    assert saved["sections"][0]["elements"][2]["extra"]["customCode"] == \
        section["elements"][2]["extra"]["customCode"]
    assert saved["pageStyles"] == page["pageStyles"]

def test_a_draft_save_refuses_sections_that_name_another_funnel_or_account():
    for key, other in (("funnelId", "OTHERfunnel"), ("locationId", "OTHERaccount")):
        page = _full_blob()
        page["sections"][0][key] = other
        kept = copy.deepcopy(page)
        kw = dict(funnel_id="FUNNELfake", page_version=1, location_id="LOCfake")
        for call in (lambda: rc.page_autosave("PAGEfake", page, **kw),
                     lambda: rc.autosave_body("FUNNELfake", page, page_version=1,
                                              page_id="PAGEfake", location_id="LOCfake")):
            with pytest.raises(ValueError) as caught:
                call()
            assert str(caught.value) == ("REFUSE draft: the page editor could not open this page: "
                                         f"sections[0].{key} is not the {key} being saved")
        assert page == kept  # nothing was written or changed

def test_a_draft_save_still_saves_a_section_with_another_page_id():
    page = _full_blob()
    page["sections"][0]["pageId"] = "OTHERpage"  # only funnel and account ids are held to the save
    step = rc.page_autosave("PAGEfake", page, funnel_id="FUNNELfake", page_version=1,
                            location_id="LOCfake")
    assert step["body"]["pageData"]["sections"][0]["pageId"] == "OTHERpage"

def test_a_draft_save_still_saves_sections_with_no_names():
    page = _full_blob()
    for key in ("pageId", "funnelId", "locationId"):
        page["sections"][0][key] = ""
    step = rc.page_autosave("PAGEfake", page, funnel_id="FUNNELfake", page_version=1,
                            location_id="LOCfake")
    section = step["body"]["pageData"]["sections"][0]
    assert (section["pageId"], section["funnelId"], section["locationId"]) == (
        "PAGEfake", "FUNNELfake", "LOCfake")
    assert page["sections"][0]["funnelId"] == ""  # the caller's page is untouched

def test_editor_keys_never_replace_what_a_page_holds():
    whole = _full_blob()
    del whole["sections"][0]["elements"][0]["class"]["animationScale"]  # not required
    assert rc.add_editor_keys(copy.deepcopy(whole)) == whole  # accepted: not touched
    picture = {"value": {"url": "https://example.com/a.png", "options": "bgFixed"}}
    page = _full_blob()
    page["settings"]["settings"]["background"]["bgImage"] = picture
    page["sections"][0]["elements"][0].update(tabletStyles={"paddingTop": {"value": 1}}, tabletWrapper=None)
    filled = rc.add_editor_keys(copy.deepcopy(page))
    assert filled["settings"]["settings"]["background"]["bgImage"] == picture
    assert filled["sections"][0]["elements"][0]["tabletStyles"] == {"paddingTop": {"value": 1}}
    assert filled["sections"][0]["elements"][0]["tabletWrapper"] == {}

def test_a_class_with_no_known_class_string_stays_refused():
    page = _old_draft(_full_blob())
    page["sections"][0]["metaData"]["class"]["width"] = {"value": "someOtherWidth"}
    assert any("metaData lacks classStr" in w for w in rc.editor_shape_refusals(_draft_save(page)))
