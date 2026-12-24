"""The writing desk: what stands between the engine and Skill 71's own scripts while a page is written.

    desk.py answers <Skill 71 folder> <run folder>          writing/facts.json -> intake/answers.json, writing/attestation.json
    desk.py brief   <Skill 71 folder> <run folder>          the owner's pictures -> image map; writing/copy.md, writing/font-action-plan.md
    desk.py version_b <Skill 71 folder> <run folder> <idea> <reason>   what Version B may change -> writing/version-b.md
    desk.py primary <Skill 71 folder> <run folder>          the page's first button is named its main one in the copy manifest
    desk.py check   <Skill 71 folder> <run folder> <stage>  Skill 71's own checks of the stage, and one trial build of the page

The adapter and the page worker run this as a child process, because it loads Skill 71's own modules; it writes no word of a
page. Exit 0: done. Exit 1: refused, one plain line for each reason.
"""
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HOSTED = re.compile(r"(?:storage\.googleapis\.com/msgsndr|assets\.cdn\.filesafe\.space)/([A-Za-z0-9_-]+)/media/([A-Za-z0-9_.-]+)")
MOST_BYTES = 25_000_000
WRITING = "writing"
# shortcut: the public typefaces whose running lines were measured to stay within the page check's 75 characters; most others go over it. Measure the chosen one when a client needs more.
BODY_FACES = ("Source Sans 3", "Source Serif 4", "Spectral", "PT Serif", "Assistant")
# a typeface set that only stands in while the words are tried, before the font stage has chosen the page's own
TRIAL_FONTS = {"display": "Playfair Display", "body": "Source Sans 3", "accent": "Jost"}


class Stop(Exception):
    """One reason, or a list of them, said plainly."""

    def __init__(self, *lines):
        super().__init__("; ".join(lines))
        self.lines = lines


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class Desk:
    def __init__(self, skill, run_dir):
        self.skill, self.run = Path(skill).resolve(), Path(run_dir).resolve()
        self.shared = self.skill.parent / "shared-utils"
        for folder in (self.shared, self.shared / "signature_launch", self.shared / "signature_launch" / "design", self.skill / "scripts"):
            sys.path.insert(0, str(folder))
        self.facts = read(self.run / WRITING / "facts.json")

    # ---- the owner's stored answers become Skill 71's intake --------------------------------------------------------
    def answers(self):
        from client_intake import engine as intake

        said, sales = dict(self.facts["answers"]), self.facts["page_kind"] == "sales"
        # Every value here is one the owner confirmed word for word, so the intake's proof of it is the kept fact itself.
        intake.TRANSCRIPT_LOOKUP = lambda ref: {"role": "client", "text": "yes" if ref == "owner:yes" else said.get(ref.partition(":")[2])}
        doc = intake.new_doc("page", run_id=self.facts["run_id"], page_kind=self.facts["page_kind"])
        bank = {q["id"] for q in intake.load_bank()["questions"]}
        stopped = []
        for name, value in said.items():
            if name not in bank or (name == "price" and not sales):
                continue
            kept = intake.record(doc, name, value, source_message_ref=f"fact:{name}")
            if kept.get("action") == "confirm_price":
                kept = intake.record(doc, "price", "yes", source_message_ref="owner:yes")
            if not kept.get("ok"):
                stopped.append(f"The answer to {name.replace('_', ' ')} cannot be used yet: {kept.get('message') or intake.question(name)['text']}")
        if sales:
            price, asked = intake._parse_money(said["price"])
            shown, asked_too = intake._parse_money(said["checkout_price"])
            if not price or not shown:
                raise Stop(*stopped, asked or asked_too)
            if price != shown:
                raise Stop(f"You said the price is {said['price']}, but that the checkout page shows {said['checkout_price']}. They must be the same.")
            if not re.match(r"https://[^\s/]+\.[^\s]+$", said["checkout_url"]):
                raise Stop("The address of the checkout page must be one full address that starts with https://.")
            amount = price["amount_minor"] / 100
            amount = int(amount) if amount == int(amount) else amount
            write(self.run / WRITING / "attestation.json", {"url": said["checkout_url"], "attested_by": "the owner", "product": said["offer_name"],
                                                            "price": {"amount": amount, "currency": price["currency"]}})
        if stopped:
            raise Stop(*stopped)
        intake.finalize(doc)
        (self.run / "intake").mkdir(exist_ok=True)
        intake.save(doc, self.run / "intake" / "answers.json")

    # ---- the layout this page gets, and the owner's pictures ------------------------------------------------------------
    def brand(self):
        """The run's own brand file says what Skill 71 asks it to say of a page made only from the owner's photos."""
        import assemble

        intake = read(self.run / "intake.json")
        brand = read(self.run / intake["brand_file"])
        # A logo colour the client never gave is no colour: left out, so the page check allows none where it would stop at the blank.
        brand["logo_only_colors"] = {name: value for name, value in (brand.get("logo_only_colors") or {}).items() if value != "CLIENT_MUST_SUPPLY"}
        limits = brand.setdefault("layout_thresholds", {})
        limits["card_grid_allowlist"] = sorted({*(limits.get("card_grid_allowlist") or ()), *assemble.CARD_GRID_ALLOWLIST})
        # The pale line pattern of such a band is drawn for the page, never photographed, and nothing here draws pictures.
        cues = brand.setdefault("composition_cues", {})
        cues["forbidden"] = sorted({*(cues.get("forbidden") or ()), "band-light-field"})
        write(self.run / intake["brand_file"], brand)
        try:
            self.layout()
        except ValueError:
            raise Stop("Every layout for this kind of page in your style needs a pale background pattern, and the app cannot draw one yet. "
                       "Choose another style for this page.") from None

    def layout(self):
        import assemble

        intake = read(self.run / "intake.json")
        brand, merged = read(self.run / intake["brand_file"]), {**read(self.run / intake["answers_file"]), **intake}
        direction = assemble.art_direction.choose(brand, merged)[0]
        chosen = assemble.recipes.choose(brand, merged, direction, merged.get("last_layout"))[0]
        rows = []
        for row in chosen["forms"][intake["copy_version"]]:
            spec = assemble.GROUPS[assemble.GROUP_OF[row["block"]]].BLOCKS[row["block"]]
            shown = {name: rule for name, rule in spec["pictures"].items() if rule["required"] or rule["treatment"] == row.get("treatment")}
            rows.append({"section": row["section"], "block": row["block"], "drawing": spec["drawing"], "copy": spec["copy"], "pictures": shown})
        return assemble, intake, chosen, rows

    def pictures(self):
        from PIL import Image

        found, stopped = [], []
        for line in re.split(r"\n+|(?<=\S)\s+(?=https?://)", self.facts["answers"]["page_pictures"].strip()):
            address = re.search(r"https?://\S+", line)
            if not address:
                continue
            words = re.sub(r"\s+", " ", line.replace(address.group(0), " ")).strip(" -:|,;")
            hosted = HOSTED.search(address.group(0))
            if not hosted or hosted.group(1) != self.facts["location_id"]:
                stopped.append(f"This picture is not in your own Convert & Flow media library: {address.group(0)[:120]}")
            elif not words:
                stopped.append(f"Say in a few words what this picture shows: {address.group(0)[:120]}")
            else:
                found.append((f"https://storage.googleapis.com/msgsndr/{hosted.group(1)}/media/{hosted.group(2)}", words[:200]))
        if stopped:
            raise Stop(*stopped)
        if len(found) < self.facts["fewest_pictures"]:
            raise Stop(f"This page needs at least {self.facts['fewest_pictures']} of your own pictures, and {len(found)} were given.")
        entries = []
        for number, (address, words) in enumerate(found, 1):
            try:
                with urllib.request.urlopen(address, timeout=60) as answer:
                    data = answer.read(MOST_BYTES + 1)
                width, height = Image.open(io.BytesIO(data)).size
            except (OSError, ValueError) as why:
                raise Stop(f"Picture {number} ({words[:60]}) could not be opened in your media library: {type(why).__name__}.") from None
            if len(data) > MOST_BYTES:
                raise Stop(f"Picture {number} ({words[:60]}) is too big for a page. Use one under 25 megabytes.")
            entries.append({"id": f"IMG-{number:03d}", "alt_text": words, "ghl_media_url": address,
                            "sha256": hashlib.sha256(data).hexdigest(), "width": width, "height": height})
        write(self.run / "image-map-upload" / "image-map.json", {"images": entries, "brand_assets": []})
        return entries

    # ---- the brief the writer and the reviewer both read ----------------------------------------------------------------
    def brief(self):
        import validate_handoff

        self.brand()
        assemble, intake, chosen, rows = self.layout()
        pictures, form = self.pictures(), intake["copy_version"]
        references = self.skill / "references"
        spec = read(references / "copy-specs" / f"{form}-v6.json")
        sales = validate_handoff.handoff_route(intake)["action"] != validate_handoff.FORM_ROUTE
        action = assemble.cp.main_action(intake)
        if not action["target"]:
            raise Stop("This page needs its form first: make the form, then build the page with that form's id." if not sales
                       else "This page needs its checkout page's address first.")
        link = action["target"] if sales else "#" + assemble.POPUP_PREFIX
        temperature, offer = intake.get("traffic_temperature"), self.facts["answers"]["offer_name"]
        buttons = spec["cta_map"]["required_in_sections"]
        said = {name: value for name, value in self.facts["answers"].items() if name not in ("page_pictures", "checkout_price")}
        limits = [{"section": s["id"], "name": s["framework_name"], "job": s.get("job"),
                   "limits": [{k: v for k, v in one.items() if k in ("kind", "min", "max", "unit", "scope")} for one in s.get("limits", [])]}
                  for s in spec["sections"]]
        manifest = {
            "copy_version": form, "page_version": form, "offer_name": offer, "title": "<the page's title for a browser tab>",
            "cta_destination": link, "sections": [row["section"] for row in rows],
            "ctas": [{"section": one, "label": "<the button's words>", "handoff_type": "external_link" if sales else "form_pop"} for one in buttons],
            "copy": {"<section>": {"<block>": "<words, as the layout below asks for them>"}},
            "pictures": {row["section"]: {slot: ["<picture id>"] * 3 if rule.get("per_entry") else "<picture id>"
                                          for slot, rule in row["pictures"].items()} for row in rows if row["pictures"]},
            "parts": {"closing": {"headline": "<one last invitation>"}, "footer": {"name": said["business_name"]}}}
        write(self.run / WRITING / "copy.md", "\n\n".join([
            "# This page",
            f"One {'sales page' if sales else 'sign-up page'} in the {form} form. Visitors arrive {temperature}. "
            + (f"It repeats the ad's own promise word for word: {self.facts['ad_promise']}" if self.facts.get("ad_promise") else ""),
            "## What the owner said (the only facts there are)",
            json.dumps(said, indent=2, ensure_ascii=False),
            "Claim nothing the owner did not say: no result, number, guarantee, deadline, quote, name or event. "
            + ("" if said.get("proof") else "No proof was given, so the page shows none. ")
            + ("" if said.get("founder_story") else "No founder story was given, so the letter speaks only from the answers above and invents no scene."),
            "## The sections, their work and their limits",
            json.dumps(limits, indent=1, ensure_ascii=False),
            "## copy/internal-manuscript.md",
            "Every section in the order above, each under its own heading `## Section <id>: <name>`. "
            f"Sections {', '.join(buttons)}, and no other, each end with one button: `**[CTA BUTTON: <words>]**` and under it "
            "`[CTA MICROCOPY: <one short line>]`. Section 12 is the founder's letter, its six parts under `### Part <n>: <label>`: "
            + "; ".join(f"{part['n']} {part['label']}" for part in spec["founder_letter"]["parts"])
            + f". The first section and part 5 of the letter name the offer exactly: {offer}. Count the words and characters before you answer.",
            "## copy/public-copy.md",
            "The same public words without a section heading, a part heading, a CTA marker or any note. One text on each paragraph, in page order: "
            f"every line the copy manifest uses stands here word for word. Each button is `[<its words>]({link})` on its own line, its short line under it. "
            "A numbered step is `1. <text>`, and its `number` in the manifest is then `1.`. The closing headline and the footer's name stand at the end."
            + (f" One whole sentence outside section 1 names {offer}." if temperature in ("warm", "hot") else ""),
            "## copy/copy-manifest.json",
            "Exactly these keys, every <...> filled in. Every sentence in `copy` and `parts` is a whole sentence of copy/public-copy.md. "
            "A section with a `cta` block gets no words for it here: the button's words stand once, in `ctas`.",
            json.dumps(manifest, indent=1, ensure_ascii=False),
            f"## The layout ({chosen['id']})",
            "What each section can show. kind text is one string; paragraphs is a list of strings; items is a list of objects with these fields, "
            "at least `min` and at most `max` of them. A picture slot marked per_entry takes one picture for each item: give exactly three such items.",
            json.dumps([{**row, "copy": {k: v for k, v in row["copy"].items() if v["kind"] != "button"}} for row in rows], indent=1, ensure_ascii=False),
            "## The owner's pictures",
            "Choose for each slot the picture whose words fit it. Use a picture twice only when there are too few; never use one of a person who is "
            "not the founder as the founder's portrait when another is given.",
            "\n".join(f"- {one['id']}: {one['alt_text']} ({one['width']} x {one['height']})" for one in pictures),
            "## Read", "\n".join(f"- references/{name}" for name in (
                "BlackCEO-Page-Brand-Law.md", f"copy-specs/{form}-v6.json", f"copy-specs/{form}-emotional-quality.md",
                f"BlackCEO-Signature-Landing-Page-{'Standard' if form == 'standard' else 'Long-Form'}-v6.md"))]) + "\n")
        brand = read(self.run / intake["brand_file"])
        write(self.run / WRITING / "font-action-plan.md", "\n\n".join([
            "# The page's three typefaces, and what each button does",
            "The client's brand names " + (json.dumps(brand["fonts"]) if "CLIENT_MUST_SUPPLY" not in brand["fonts"].values() else
                                           "no fonts, so choose three from Google Fonts that fit this client and these words. "
                                           "The body family is one of these, whose lines are short enough for this design: " + ", ".join(BODY_FACES)) + ".",
            "Never use: " + ", ".join(brand.get("banned_fonts") or []) + ".",
            "## font-action-plan/font-map.json", json.dumps({
                "artifact": "font-map", "stage": "font-action-plan",
                "fonts": {role: f"<the {role} family>" for role in TRIAL_FONTS}, "fonts_source": "derived",
                "font_rationale": "<why each of the three fits this page's words and readers>",
                "font_reviewer": "the visual-mockup stage's independent bible reviewer",
                "families": {role: {"family": f"<the {role} family>", "role": role, "provider": "Google Fonts",
                                    "css2_request": "https://fonts.googleapis.com/css2?family=<Family+Name>:wght@<weights>&display=swap",
                                    "fallback_stack": [f"<the {role} family>", "Georgia", "serif"]} for role in TRIAL_FONTS}}, indent=1),
            "## font-action-plan/action-plan.md",
            f"One row for each button of the page (sections {', '.join(buttons)}): its words and where it leads, which is {link} for all of them.",
            "## Read", "- copy/public-copy.md\n- references/BlackCEO-Page-Brand-Law.md"]) + "\n")

    @staticmethod
    def primary(run):
        """Skill 71 disagrees with itself about a page that sells: its copy check takes only a button to a form as the main one, and
        its page builder wants the one to the checkout page. Both accept a main button that is named between the two."""
        held = read(run / "copy" / "copy-manifest.json")
        for number, one in enumerate(held["ctas"]):
            one.pop("primary", None)
            if not number:
                one["primary"] = True
        write(run / "copy" / "copy-manifest.json", held)

    def version_b(self, idea, reason):
        """What Version B may change for this idea, beside the words version A has there (version_b.py's own rule)."""
        from version_b import version_b as builder

        assemble, intake, chosen, rows = self.layout()
        manifest, form = read(self.run / "copy" / "copy-manifest.json"), intake["copy_version"]
        hero = rows[0]["section"]
        if idea == "B0":
            blocks = {row["section"]: {name for name, rule in row["copy"].items() if rule["kind"] in builder.TEXT_KINDS} for row in rows}
            now = {"copy": {one: {name: value for name, value in manifest["copy"].get(one, {}).items() if name in blocks[one]}
                            for one in (hero, builder._statement_section(chosen, form)) if one},
                   "form_headline": manifest["parts"]["closing"]["headline"]}
        elif idea == "B3":
            now = {"claim": manifest["copy"][hero]["headline"]}
        else:
            now = {"button_label": next(one["label"] for one in manifest["ctas"] if one.get("primary"))}
        said = {name: value for name, value in self.facts["answers"].items() if name not in ("page_pictures", "checkout_price")}
        write(self.run / WRITING / "version-b.md", "\n\n".join([
            f"# Version B of this page: {builder.IDEAS[idea]['name']}", f"Version B changes {builder.IDEAS[idea]['changes']}, and nothing else. Why: {reason}",
            "## What the owner said (the only facts there are)", json.dumps(said, indent=1, ensure_ascii=False),
            "Claim nothing the owner did not say.", "## Version A's words in the places that change", json.dumps(now, indent=1, ensure_ascii=False),
            "Write new words for every place, as one JSON object with exactly these keys and shapes, each about as long as the words it replaces. "
            "A second angle says the same offer another way; it is never the same line with a word changed."]) + "\n")

    # ---- Skill 71's own checks, before the stage is asked to close ---------------------------------------------------------
    def check(self, stage):
        import stage_gate

        copy, stopped = self.run / "copy", []
        intake = read(self.run / "intake.json")
        if stage == "copy":
            for argv in (["validate_copy_structure.py", self.run, "--spec", f"references/copy-specs/{intake['copy_version']}-v6.json"],
                         ["validate_public_copy.py", copy / "public-copy.md"]):
                done = subprocess.run([sys.executable, str(self.skill / "scripts" / argv[0]), *map(str, argv[1:])], cwd=self.skill,
                                      capture_output=True, text=True, timeout=120)
                if done.returncode:
                    said = [line.strip() for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()]
                    stopped += [line for line in said if "FAIL" in line.upper()] or said[-3:]
            stopped.append(stage_gate.copy_handoff_failure(copy / "copy-manifest.json", copy / "public-copy.md", copy / "internal-manuscript.md"))
        else:
            stopped.append(stage_gate.run_builtin("gate:brand_fonts", [
                "--font-map", str(self.run / "font-action-plan" / "font-map.json"), "--brand", str(self.run / intake["brand_file"])], self.run))
            body = (read(self.run / "font-action-plan" / "font-map.json").get("fonts") or {}).get("body")
            if "CLIENT_MUST_SUPPLY" in read(self.run / intake["brand_file"])["fonts"].values() and body not in BODY_FACES:
                stopped.append(f"font-action-plan/font-map.json: the body family {body} makes lines too long for this design; use one of " + ", ".join(BODY_FACES))
        stopped = [line for line in stopped if line]
        stopped += self.trial(stage)
        if stopped:
            raise Stop(*stopped)

    def trial(self, stage):
        """What stops the page from being put together from these words, tried in a folder of its own."""
        assemble, _intake, chosen, rows = self.layout()
        with tempfile.TemporaryDirectory(prefix="ufa-desk-") as kept:
            copy = Path(kept) / "run"
            # Where nothing else may be written, Python keeps its temporary folder in the run folder itself: never copied into itself.
            shutil.copytree(self.run, copy, ignore=shutil.ignore_patterns("private", "commands", "render", "*.png", "ufa-desk-*"))
            if stage == "copy":
                write(copy / "font-action-plan" / "font-map.json", {"fonts": TRIAL_FONTS, "families": {
                    role: {"family": name, "css2_request": f"https://fonts.googleapis.com/css2?family={name.replace(' ', '+')}&display=swap"}
                    for role, name in TRIAL_FONTS.items()}})
            try:
                self.primary(copy)
                pictures = read(copy / "copy" / "copy-manifest.json").get("pictures") or {}
                empty = [f"section {row['section']} slot {slot}" for row in rows for slot in row["pictures"]
                         if not (pictures.get(row["section"]) or {}).get(slot)]
                if empty:
                    return ["copy/copy-manifest.json names no picture for " + ", ".join(empty)]
                plan = assemble.cp.build_plan(copy)
                if plan["needs"]:
                    return [f"the page's plan still needs: {need}" for need in plan["needs"]]
                write(copy / assemble.cp.PLAN_FILE, plan)
                assemble.assemble(copy)
            except (assemble.cp.PlanError, ValueError, KeyError, TypeError, AttributeError, OSError) as why:
                return [f"the page cannot be put together from this: {why}"]
        return []


def main(what, skill, run_dir, *rest):
    try:
        desk = Desk(skill, run_dir)
        {"answers": desk.answers, "brief": desk.brief, "primary": lambda: desk.primary(desk.run), "version_b": desk.version_b, "check": desk.check}[what](*rest)
    except Stop as stop:
        for line in stop.lines:
            print(" ".join(str(line).split()))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
