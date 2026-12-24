"""Fixtures for the F13 graphics tests: a scripted child process, a world of frozen stand-ins
and a compliant prompt. Nothing here reaches a network or a provider."""
from __future__ import annotations

import copy
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SKILL_DIRS = {45: str(ROOT / "45-design-intelligence-library"),
              66: str(ROOT / "66-kie-image"),
              74: str(ROOT / "74-kie-live-adapter")}
REAL_SCRIPTS = ("diu_validator.py", "select_image_model.py")
COPY = "Outline it tonight"

NEGATIVE_BLOCK = (
    "NEGATIVE BLOCK — DO NOT: do not render any garbled, misspelled or fragmented text; render this exact "
    "string, letter-for-letter, correctly spelled. Do not redraw, recolor, restyle or reinterpret any logo, "
    "monogram or tagline lockup. Do not produce anatomical artifacts such as a fused hand, extra limb or "
    "malformed fingers. Do not let a busy, cluttered background compete behind any text zone. Do not leave a "
    "placeholdered or bracketed token visible. Do not default to a mono-cast skin tone or lighten deep skin. "
    "Do not add a watermark, emoji, clipart or a system default font. Do not drift off-brand or off-palette."
)

VOCAB = (
    "amber apothecary archival artisan asymmetric backdrop balance baroque bespoke botanical boutique "
    "brushed burnished canvas cedar ceramic charcoal chiaroscuro cinematic clay cobalt collage copper coral "
    "cream crimson crystalline curated daylight diagonal dialogue editorial emerald enamel engraved espresso "
    "fabric fascia filament filmic flax floral forest fresco gallery garnet geometric gilded glass graphite "
    "grunge handcrafted handwritten hessian horizon indigo inkstone ivory jade jasper joinery journaled "
    "kerning lacquer lantern lapis lavender ledger lens linen luminous mahogany marble matte memoir "
    "minimalist monochrome mosaic mural ochre offset olive onyx opaline origami parchment patina pearl "
    "pewter pigment plaster porcelain portrait prism prose quartz quilted radiant recessed reclaimed "
    "reflection relief ribbon rustic saffron sable satin scrim seascape sepia sgraffito shadow shelving "
    "signet silver slate smoke softness somber specular spruce stencil stonework studio terracotta texture "
    "threshold timber tonal topaz tracery umber velvet verdigris vermilion walnut watercolor weave wicker "
    "window wisteria woodcut woven zinc"
).split()


def _distinct_body(size):
    sentences, i = [], 0
    while sum(len(s) + 1 for s in sentences) < size:
        words = [VOCAB[(i * 5 + k) % len(VOCAB)] for k in range(5)]
        sentences.append(
            f"Clause {i:03d}: the {words[0]} {words[1]} surface sits beside the {words[2]} detail under the "
            f"{words[3]} light so the {words[4]} finish reads clearly at feed size with its own stage {i}.")
        i += 1
    return " ".join(sentences)


def compliant_prompt(target=19400):
    """A Skill 45 prompt-band compliant text_bearing_long prompt whose exact copy is the overlay."""
    head = "\n\n".join([
        "ASSET: ad creative | BAND: text_bearing_long",
        "SUBJECT + SCENE: a calm author at a linen-covered desk drafting a book outline by lamplight, "
        "an open notebook and printed chapter cards in soft focus beside a warm ceramic mug.",
        f"EXACT ON-IMAGE WORDS: \"{COPY}\" — render this exact string, letter-for-letter, correctly spelled; "
        "the words are the headline zone and nothing else is written in the frame.",
        "COMPOSITION GRID: rule-of-thirds placement, subject anchored left, headline zone held open in "
        "the upper right with at least six percent safe margins for the square feed crop.",
        "STYLE BLOCK: warm editorial palette, humanist sans display for the headline zone, restrained "
        "grain and a quiet premium finish; no platform default typography.",
        "LIGHTING + COLOUR GRADE: soft directional key from camera-left, gentle fill, warm amber and "
        "deep indigo grade with legible contrast behind the text zone.",
        "PEOPLE / REPRESENTATION: a confident adult author drawn from the client's own captured audience, "
        "natural skin tones, relaxed posture, realistic hands resting on the notebook.",
        "TECHNICAL: endpoint gpt-image-2-6/sunburst-text-to-image, aspect ratio 1:1, output format png, "
        "no watermark, crisp text edges for mobile viewing.",
    ])
    room = target - len(head) - len(NEGATIVE_BLOCK) - 4
    return head + "\n\n" + _distinct_body(room)[:room] + "\n\n" + NEGATIVE_BLOCK


def png_bytes(width, height):
    return (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", width, height)
            + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00IEND\xaeB`\x82")


def _child(exit_code=0, output="", error_output="", timed_out=False):
    return {"exit_code": exit_code, "output": output, "error_output": error_output, "timed_out": timed_out}


def _json(value, exit_code=0):
    return _child(exit_code=exit_code, output=json.dumps(value))


class FakeChild:
    """A stand-in for the helper processes. `world` is works, refuses or no_answer; `real` holds
    script basenames that really run (for the wiring test); every call is logged."""

    def __init__(self, world="works", *, real=(), wait_plan=None, max_chars=20000, force_status=None,
                 render_size=(1500, 1500), price_data=None, model_answer=None, validator_exit=0, save_fail=False):
        self.world, self.real, self.log = world, set(real), []
        self.wait_plan = list(wait_plan or [])
        self.max_chars, self.force_status = max_chars, force_status
        self.render_size, self.price_data, self.model_answer = render_size, price_data, model_answer
        self.validator_exit, self.save_fail = validator_exit, save_fail
        self._submits = 0
        self._home = tempfile.TemporaryDirectory(prefix="f13-home-")
        self.home = self._home.name

    def close(self):
        self._home.cleanup()

    def __call__(self, argv, env, folder, input_text, timeout):
        script = os.path.basename(argv[1])
        args = list(argv[2:])
        if script in self.real:
            self.log.append({"script": script, "skill": self._skill(script), "command": self._command(script, args),
                             "argv": argv})
            return self._real(argv[1], args, folder, input_text)
        if script == "diu_validator.py":
            self.log.append({"script": script, "skill": 45, "command": "prompt-band", "argv": argv})
            if self.validator_exit == 0:
                return _child(output="OK: prompt-band passed")
            return _child(exit_code=self.validator_exit, error_output="FATAL AF-GIP-PROMPT-QUALITY: test failure")
        if script == "select_image_model.py":
            self.log.append({"script": script, "skill": 66, "command": "select", "argv": argv})
            answer = self.model_answer or {"valid": True, "selected_model_id": "gpt-image-2-6/sunburst-text-to-image",
                                           "reason": "default", "alternative": None}
            return _json(answer, 0 if answer.get("valid") else 1)
        if script == "kie_live_adapter.py":
            command = args[0] if args else ""
            self.log.append({"script": script, "skill": 74, "command": command, "argv": argv})
            return self._kie(command, args, folder, input_text)
        return _child(exit_code=127, error_output="unknown script")

    @staticmethod
    def _skill(script):
        return {"diu_validator.py": 45, "select_image_model.py": 66, "kie_live_adapter.py": 74}.get(script)

    @staticmethod
    def _command(script, args):
        if script == "select_image_model.py":
            return "select"
        if script == "diu_validator.py":
            return args[0] if args else ""
        return args[0] if args else ""

    def _real(self, script_path, args, folder, input_text):
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": self.home, "KIE_LIVE_ADAPTER_PATH": "",
               "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run([sys.executable, script_path, *args], cwd=folder, input=input_text,
                              capture_output=True, text=True, timeout=120, env=env)
        return _child(exit_code=done.returncode, output=done.stdout, error_output=done.stderr)

    def _kie(self, command, args, folder, input_text):
        if command == "price":
            data = self.price_data or {"credits_estimate": 7.82, "preflight_required": 10.17,
                                       "unit": "per-image", "price_source": "reference-evidence"}
            return _json({"state": "validated", "data": data, "error": None, "warnings": []})
        if command == "prompt-budget":
            return self._budget(input_text or "")
        if command == "submit":
            if self.world == "refuses":
                return _json({"state": "fail", "task_id": None,
                              "error": {"code": "validation_failed", "msg": "the provider refused the payload"}})
            if self.world == "no_answer":
                return _child(exit_code=-1, timed_out=True)
            self._submits += 1
            return _json({"state": "queued", "task_id": f"task-{self._submits}", "model_id": "gpt-image-2-6/sunburst-text-to-image",
                          "data": {"callback_sent": False}, "error": None, "warnings": []})
        if command == "wait":
            if self.wait_plan:
                state = self.wait_plan.pop(0)
            elif self.world == "refuses":
                state = "fail"
            elif self.world == "no_answer":
                return _child(exit_code=-1, timed_out=True)
            else:
                state = "success"
            if state == "fail":
                return _json({"state": "fail", "task_id": self._arg(args, "--task-id"),
                              "error": {"code": "provider_failed", "msg": "the provider failed this task"},
                              "credits_consumed": None, "warnings": []})
            if state == "success":
                return _json({"state": "success", "task_id": self._arg(args, "--task-id"),
                              "result_urls": ["https://www.example.com/task-1.png"], "credits_consumed": 12,
                              "error": None, "warnings": []})
            return _json({"state": "running", "task_id": self._arg(args, "--task-id"),
                          "error": {"code": "timeout", "msg": "still rendering"}, "warnings": []}, exit_code=1)
        if command == "save":
            if self.world == "no_answer":
                return _child(exit_code=-1, timed_out=True)
            if self.save_fail:
                return _json({"state": "fail", "error": {"code": "download_failed", "msg": "the link had expired"}})
            task_id = self._arg(args, "--task-id") or "task-1"
            save_dir = self._arg(args, "--save-dir") or "."
            dest_dir = Path(folder or ".") / save_dir
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / f"{task_id}_0.png"
            width, height = self.render_size
            dest.write_bytes(png_bytes(width, height))
            return _json({"state": "success", "task_id": task_id, "saved_paths": [os.path.realpath(str(dest))],
                          "credits_consumed": 12, "error": None, "warnings": []})
        return _json({"state": "fail", "error": {"code": "bad_request", "msg": f"unknown command {command}"}}, exit_code=1)

    def _budget(self, text):
        chars = len(text.strip())
        if self.force_status == "UNKNOWN_MAX" or self.max_chars is None:
            data = {"status": "UNKNOWN_MAX", "max": None, "max_known": False, "chars": chars, "exit_code": 5}
            return _json({"state": "fail", "data": data, "error": {"code": "prompt_max_unknown", "msg": "unknown"},
                          "warnings": []}, exit_code=5)
        mx = self.max_chars
        status = self.force_status
        if status is None:
            if chars > mx:
                status = "ABOVE_MAX"
            elif chars < -(-mx * 80 // 100):
                status = "BELOW_FLOOR"
            elif chars < -(-mx * 95 // 100):
                status = "BELOW_TARGET"
            else:
                status = "PASS"
        ok = status in ("PASS", "BELOW_TARGET")
        data = {"status": status, "max": mx, "max_known": True, "chars": chars,
                "floor": -(-mx * 95 // 100), "target_min": -(-mx * 95 // 100), "target_max": mx,
                "limit_source": "owner-ruling:66-kie-image", "exit_code": 0 if status == "PASS" else 5}
        code = {"PASS": 0, "BELOW_TARGET": 5, "BELOW_FLOOR": 3, "ABOVE_MAX": 4}.get(status, 5)
        error = None if ok else {"code": f"prompt_{status.lower()}", "msg": f"the prompt is {status}"}
        return _json({"state": "validated" if ok else "fail", "data": data, "error": error, "warnings": []},
                     exit_code=code)

    @staticmethod
    def _arg(args, name):
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


class World:
    """The frozen stand-ins wired around one Graphics module."""

    def __init__(self, world="works", *, seed=True, brief=True, brief_changes=None, fake=None):
        self.world = world
        self.fake = fake or FakeChild(world)
        self.tmp = tempfile.TemporaryDirectory(prefix="f13-")
        self.host = stand_ins.OpenClawHostStandIn(self.tmp.name, skills=SKILL_DIRS, child=self._child)
        self.clock = stand_ins.Clock()
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.clock)
        self.approvals = stand_ins.ApprovalsStandIn(now=self.clock)
        self._plant_approval()
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.clock)
        self.creative = copy.deepcopy(contract_tests.example("creative"))
        self.store.put("creative", self.creative)
        if brief:
            self.store.put("picture_brief", self._brief(**(brief_changes or {})))
        if seed:
            self.store.put("picture_job", self._seed_job())
        from ufa.adapters.graphics import Graphics
        self.module = Graphics(host=self.host, store=self.store, authority=self.authority, now=self.clock)

    def _child(self, argv, env, folder, input_text, timeout):
        return self.fake(argv, env, folder, input_text, timeout)

    def _plant_approval(self, **changes):
        approval = {
            "approval_id": "approval-1", "client_id": "client-a", "location_id": "location-a", "run_id": "run-a",
            "request": {"kind": "paid_asset_budget", "action": "picture.make",
                        "object": {"kind": "creative", "id": "creative-1", "revision": 1},
                        "plan": "Render the square feed ad picture.", "audience": "Solo owners",
                        "amount": {"amount_minor": 50, "currency": "USD"}, "expires_at": "2027-01-01T00:00:00Z",
                        "undo": "Cancel the order; ad spend is not touched."},
            "status": "approved", "decided_by": {"kind": "owner", "id": "owner-1"},
            "decided_at": "2026-12-22T14:00:00Z", "decided_in": "chat",
        }
        approval.update(changes)
        self.approvals.plant(records.check_shape("approval", approval))
        return approval

    @staticmethod
    def _brief(revision=1, **changes):
        body = {"creative_id": "creative-1", "creative_revision": 1, "band": "text_bearing_long",
                "prompt": compliant_prompt(), "copy": [COPY], "placements": ["facebook_feed"]}
        body.update(changes)
        return records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                           run_id="run-a", kind="picture_brief", record_id="brief-creative-1", revision=revision, body=body)

    @staticmethod
    def _seed_job(**changes):
        body = {"job_key": "seed-job", "creative_id": "creative-1", "creative_revision": 1,
                "prompt_sha256": "0" * 64, "prompt_chars": 19400, "prompt_max": 20000, "band": "text_bearing_long",
                "copy": [COPY], "placements": ["facebook_feed"], "width": 1500, "height": 1500,
                "model_id": "gpt-image-2-6/sunburst-text-to-image",
                "estimated_cost": {"amount_minor": 6, "currency": "USD"},
                "reserved_cost_limit": {"amount_minor": 50, "currency": "USD"},
                "grant_id": "grant:approval-1", "approval_id": "approval-1",
                "state": "submitted", "task_id": "task-1", "provider_id": "task-1", "file": None, "sha256": None,
                "cost": None, "credits_consumed": None, "created_at": "2026-12-22T14:30:00Z"}
        body.update(changes)
        return records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                           run_id="run-a", kind="picture_job", record_id="seed-job", revision=1, body=body)

    def close(self):
        self.tmp.cleanup()
        self.fake.close()


def ask(action="picture.make", **changes):
    """A valid Command for a graphics action, with some fields changed (inputs included)."""
    example = tables.actions()[action]["example"]
    command = contract_tests.example("command", action=action, target=dict(example["target"]),
                                     inputs=copy.deepcopy(example["inputs"]), expected_revision=0,
                                     approval_refs=["approval-1"] if tables.actions()[action]["approval"] else [])
    command.update(copy.deepcopy(changes))
    return records.check("command", command)


def calls(fake, skill, command=None):
    return [entry for entry in fake.log if entry["skill"] == skill and (command is None or entry["command"] == command)]
