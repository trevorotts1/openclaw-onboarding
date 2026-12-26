"""U21-AT54: on a Linux box with chat down and no public Command Center address, the new
builder's PowerPoint gets a media-library link, so the gate must accept a new-builder deck.

The old-engine delivery gate stays unchanged; these tests prove the new-builder branch of
gate_delivered_artifact: a genuinely new-builder deck passes with its own ledger provenance
and deck rule, and hand-built or unproven decks in the same folder are still refused.
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import delivery_gate as dg  # noqa: E402
import ghl_media  # noqa: E402
from runner import deliver  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>'

def _png(seed: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + bytes([seed]) * 64

def _write_pptx(path: Path, images, *, overlay: bool = False) -> None:
    """A minimal OOXML deck: one image-only slide per picture (no <a:t> text)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ids = range(1, len(images) + 1)
    with zipfile.ZipFile(path, "w") as deck:
        deck.writestr("ppt/presentation.xml",
                      '<p:presentation xmlns:p="%s" xmlns:r="%s"><p:sldIdLst>%s</p:sldIdLst>'
                      '</p:presentation>' % (P, R, "".join(
                          '<p:sldId id="%d" r:id="rId%d"/>' % (255 + i, i) for i in ids)))
        deck.writestr("ppt/_rels/presentation.xml.rels", RELS % "".join(
            '<Relationship Id="rId%d" Type="%s/slide" Target="slides/slide%d.xml"/>' % (i, R, i)
            for i in ids))
        for i, image in zip(ids, images):
            text = '<p:sp><p:txBody><a:p><a:r><a:t>Hand-built overlay</a:t></a:r></a:p></p:txBody></p:sp>' if overlay else ""
            deck.writestr("ppt/slides/slide%d.xml" % i,
                          '<p:sld xmlns:p="%s" xmlns:a="x"><p:cSld><p:spTree>%s</p:spTree></p:cSld></p:sld>'
                          % (P, text))
            deck.writestr("ppt/slides/_rels/slide%d.xml.rels" % i, RELS %
                          ('<Relationship Id="rId1" Type="%s/image" Target="../media/image%d.png"/>' % (R, i)))
            deck.writestr("ppt/media/image%d.png" % i, image)

def _write_pdf(path: Path, pages: int) -> None:
    from pypdf import PdfWriter
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(612, 792)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        writer.write(handle)

def _new_run(tmp_path, *, task_ids=("kie-task-001", "kie-task-002"), overlay=False,
             bad_image=False, swap_name=False, ledger_submit=True):
    root = tmp_path / "run"
    RunFolder.create(root, run="run-1", title="The Calm Week", asked=["deck"])
    (root / "plan" / "outline.json").write_text(json.dumps({"title": "The Calm Week", "slides": [
        {"slide": 1, "title": "One"}, {"slide": 2, "title": "Two"}]}), encoding="utf-8")
    pictures = [_png(1), _png(2)]
    lines = []
    for number, image in enumerate(pictures, start=1):
        (root / "renders" / ("slide-%03d.png" % number)).write_bytes(image)
        if ledger_submit:
            lines.append({"t": "2026-12-25T10:00:00-05:00", "lane": "deck",
                          "unit": "picture/slide-%03d" % number, "event": "submitted", "rung": 1,
                          "tag": "tag-%d" % number, "task_id": task_ids[number - 1]})
        lines.append({"t": "2026-12-25T10:00:05-05:00", "lane": "deck",
                      "unit": "picture/slide-%03d" % number, "event": "done", "rung": 1,
                      "file": "renders/slide-%03d.png" % number, "credits": 0.0, "dollars": 0.0})
    (root / "ledger.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    _write_pdf(root / "delivery" / "deck.pdf", 2)
    embedded = [_png(1), _png(99 if bad_image else 2)]
    pptx = root / "delivery" / ("other.pptx" if swap_name else "deck.pptx")
    _write_pptx(pptx, embedded, overlay=overlay)
    return root, pptx

def test_a_new_builder_deck_passes_the_delivery_gate(tmp_path):
    root, pptx = _new_run(tmp_path)
    assert dg.gate_delivered_artifact(pptx, root, verify_destinations=False) == (True, [])
    assert dg.gate_delivered_artifact(pptx, None, verify_destinations=False) == (True, [])

def test_the_new_builder_powerpoint_uploads_to_the_library_for_a_link(tmp_path, monkeypatch):
    """deliver._upload is the exact media-library path used when chat is down on Linux."""
    root, pptx = _new_run(tmp_path)
    seen = {}

    def upload(path, location_id, name, pit, **kwargs):
        seen.update(path=str(path), location_id=location_id, name=name, require_png=kwargs.get("require_png"))
        return {"fileId": "file-9", "url": "https://files.test/file-9"}

    monkeypatch.setattr(ghl_media, "resolve_location_pit", lambda: "a pretend token")
    monkeypatch.setattr(ghl_media, "resolve_location_id", lambda: "place-1")
    monkeypatch.setattr(ghl_media._canon, "upload_media", upload)
    assert deliver._upload(str(root), str(pptx), "The Calm Week: PowerPoint.pptx") == \
        ["file-9", "https://files.test/file-9"]
    assert seen == {"path": str(pptx), "location_id": "place-1",
                    "name": "The Calm Week: PowerPoint.pptx", "require_png": False}

def test_a_hand_built_overlay_in_a_new_builder_folder_is_still_refused(tmp_path):
    root, pptx = _new_run(tmp_path, overlay=True)
    ok, reasons = dg.gate_delivered_artifact(pptx, root, verify_destinations=False)
    assert not ok and any("AF-OVERLAY-DELIVERED" in r for r in reasons), reasons

def test_a_new_builder_deck_with_another_slide_picture_is_still_refused(tmp_path):
    root, pptx = _new_run(tmp_path, bad_image=True)
    ok, reasons = dg.gate_delivered_artifact(pptx, root, verify_destinations=False)
    assert not ok and any("AF-NOT-KIE-RENDERED" in r for r in reasons), reasons

def test_a_new_builder_deck_without_a_real_kie_task_id_is_still_refused(tmp_path):
    root, pptx = _new_run(tmp_path, task_ids=("kie-task-001", "native"))
    ok, reasons = dg.gate_delivered_artifact(pptx, root, verify_destinations=False)
    assert not ok and any("AF-NOT-KIE-RENDERED" in r for r in reasons), reasons
    root, pptx = _new_run(tmp_path / "none", ledger_submit=False)
    ok, reasons = dg.gate_delivered_artifact(pptx, root, verify_destinations=False)
    assert not ok and any("AF-NOT-KIE-RENDERED" in r for r in reasons), reasons

def test_another_file_in_a_new_builder_folder_is_not_taken_for_the_deck(tmp_path):
    root, pptx = _new_run(tmp_path, swap_name=True)
    ok, reasons = dg.gate_delivered_artifact(pptx, root, verify_destinations=False)
    assert not ok and any("new-builder gate accepts only" in r for r in reasons), reasons

def test_a_missing_pdf_still_fails_the_new_builder_deck_rule(tmp_path):
    root, pptx = _new_run(tmp_path)
    (root / "delivery" / "deck.pdf").unlink()
    ok, reasons = dg.gate_delivered_artifact(pptx, root, verify_destinations=False)
    assert not ok and any("AF-BUNDLE-COMPLETE" in r for r in reasons), reasons

def test_the_old_engine_gate_still_refuses_a_loose_powerpoint(tmp_path):
    loose = tmp_path / "loose.pptx"
    _write_pptx(loose, [_png(1)])
    ok, reasons = dg.gate_delivered_artifact(loose, None)
    assert not ok and any("AF-NO-RUN-DIR" in r for r in reasons), reasons
