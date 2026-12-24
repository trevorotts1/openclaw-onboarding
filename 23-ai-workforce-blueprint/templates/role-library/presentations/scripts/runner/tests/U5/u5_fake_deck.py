"""A small stand-in for the prompt assembler (U13 builds the real one).

Code pastes every part. The writer adds one word, "scene", as many times as it is asked for.
`broken` swaps one part for another, so a test can show that the part is what makes a rule true.
"""
import json

HOOK = "Your calendar is not the boss"
STYLE = """Style: a bright, honest photo look with soft natural color and clean paper grain. Main colors are
cream #F7F3EA, navy #1F3A5F and gold #E0A526. Headline 72pt heavy, second line 32pt regular, both in one plain
modern typeface with open spacing. Use a twelve column grid, keep a wide safe margin on every side, and leave calm
negative space around the words so they read from the back row. The camera sits at chest height with a normal lens
and shallow depth, so the subject stays sharp while shelves, plants and notebooks behind turn gentle and quiet.
Surfaces feel used: oak desk, linen curtain, ceramic mug, brass lamp, woven basket, folded blanket, open laptop.
Edges stay crisp, shadows fall long and pale, highlights never blow out, and fabric shows its weave. Balance the
heavier side with one simple object, never more than two. Every slide in this deck shares the same grain, warmth,
contrast, angle family and border width, so all hundred pictures belong together like pages from one printed book.
Numbers, arrows, charts, badges, ribbons, stickers and borders are left out unless the words above call for them."""


def quoted(words):
    return " ".join(f'"{w}"' for w in words)


PARTS = {
    "layout": lambda w: "[ARCHETYPE: person on the left third, words on the right third]",
    "style": lambda w: STYLE,
    "words": lambda w: f"Words on the slide, each one time: {quoted(w)}",
    "lock": lambda w: "Spelling lock: draw them letter-for-letter and render every letter as it is above.",
    "cast": lambda w: "Cast: a Black woman in her forties, coily natural hair, navy jacket, small gold earrings.",
    "face": lambda w: "Face: soft confident smile, settled and certain, looking direct to camera.",
    "light": lambda w: "Light: key light from the upper left, low fill light, rim light on top of the hair.",
    "place": lambda w: "Place: her own home office. She is here because this is where she works each day.",
    "avoid": lambda w: "DO-NOT BLOCK. Do not misspell a word. Do not redraw the brand mark. Do not leave a placeholder. "
                       "Do not narrate the picture. Do not add a finger or a malformed hand. Do not put a busy "
                       "backdrop behind any text. Do not change her skin tone. Do not add a watermark or an emoji.",
    "avoid_skin_hair": lambda w: "Do not render melanated skin as gray. Do not crush black hair flat; show "
                                 "individual strands. Keep fine microtexture. Do not replace a specified hairstyle. "
                                 "Do not lighten deep skin in aspirational scenes.",
}


def writer(room):
    return ("scene " * room)[:room]


def assemble(run, band, structure, count=100, broken=None):
    """Write a run folder with `count` picture prompts and the small files code writes beside them."""
    broken = broken or {}
    hook_slides = {2, count // 2, count - 1}
    slides = [{"slide": n, "copy": [HOOK] if n in hook_slides else
               [f"Step {n} starts small", f"Show the team what day {n} looks like"]} for n in range(1, count + 1)]
    copy, prompts = run / "working" / "copy", run / "working" / "prompts"
    for folder in (copy, prompts, run / "working" / "typography", run / "working" / "research"):
        folder.mkdir(parents=True)

    for s in slides:
        fixed = "\n\n".join(t for t in (p(s["copy"]) for p in {**PARTS, **broken.get("parts", {})}.values()) if t)
        scene = broken.get("writer", writer)(band["target_min"] - len(fixed) - 2)
        name = broken.get("name", "slide-{:02d}.txt").format(s["slide"])
        (prompts / name).write_text(f"{fixed}\n\n{scene}")

    def save(path, obj):
        path.write_text(json.dumps(obj))

    save(copy / "slides.json", slides)
    save(copy / "intake.json", {
        "deck_type": "signature_presentation", "presentation_type": "signature", "creation_mode": "from_scratch",
        "signature_frame": "original", "pitch_included": True, "asset_intake_question_asked": True,
        "target_talk_minutes": count * 0.75, "hook": HOOK, "representation_mix": "founders, forties"})
    save(copy / "mission_prd.json", {"source_slide_count": count // 2})
    save(copy / "sp_intake.json", {
        "deck_type": "signature_presentation", "record_committed_atomically": True, "record_commit_ids": "r1",
        "answers": {f"q{i}": "an answer" for i in range(1, 9)}, "signature_frame": "original",
        "offer_token_ledger": ["The offer"]})
    save(copy / "sp_structure.json", outline(structure))
    save(run / "working" / "research" / "research_map.json", {"slides": [
        {"slide": s["slide"], "assigned": [{"item_id": f"r{s['slide']}", "anchor": s["copy"][0]}]} for s in slides]})
    (run / "working" / "typography" / "type_layout_system.md").write_text(
        "min_body_pt: 32\ntype_scale_steps: 4\nmin_contrast_ratio: 7.2\n")


def outline(structure):
    """The Signature outline, laid out by code from the structure file and nothing else."""
    slides = []
    for part in structure["phases"]:
        for i in range(part["min_slides"]):
            slides.append({"slide": len(slides) + 1, "phase": part["id"], "label_slide": i == 0, "tags": [],
                           "suggested_image": "a picture idea"})
        first = slides[-part["min_slides"]]
        if part["requires_neeit"]:
            first["tags"] += ["N.E.E.I.T.", "4-Quadrant"]
        if part["id"] == "teaching":
            for i in range(part["teaching_steps"]["min"]):
                slides[len(slides) - part["min_slides"] + i]["tags"].append(f"STEP-{i + 1}")
    slides[0]["tags"] += structure["movement_message_methodology"]["required_markers"]
    slides[-1]["tags"].append(structure["case_studies"]["tag"])
    return {"slides": slides, "hook_package": {"central_hook": HOOK, "section_hooks": ["one", "two", "three", "four"]}}
