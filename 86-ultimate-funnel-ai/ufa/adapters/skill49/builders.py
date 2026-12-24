"""How a step page is built: Skill 49's consumer adapters (signature) or Skill 56's front door.

A signature set is built through Skill 49's consumer-adapter config (the shape
`dispatch_launch.executor_from_config` reads: {"adapters": {"<page role>": {"command": [...],
"timeout_s": ...}}}), one entry per page role and its own lane for downsell_2. The command's
placeholders {request}, {result}, {work_dir}, {image_inputs}, {landing_pages}, {page_key},
{review} and {role_instance} are filled here, and a wrapper's {design_system} flag is added only
when the wrapper itself accepts it.

A direct-response set is one certified Skill 56 run (its front door): its step pages come from the
funnel manifest's fragment paths.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .steps import SetError, line_text

# Skill 56's stage and preferred variant for each direct-response step it builds.
DR_STAGES = {"main": ("main", "a"), "upsell": ("upsell-1", "a"), "downsell": ("downsell-1", ""),
             "thank_you": ("thank-you", "")}


def output_lines(answer):
    """The child's own named failure lines: stdout lines that are not progress notes."""
    lines = []
    for raw in (answer.get("output") or "").splitlines():
        text = raw.strip()
        if not text or text.startswith(("PREVIEW", "NOTE", "NEXT", "MODE=", "PASS", "wrote ")):
            continue
        lines.append(line_text(text))
    if not lines and (answer.get("error_output") or "").strip():
        lines = [line_text((answer.get("error_output") or "").strip().splitlines()[-1])]
    if not lines:
        lines = [f"exit code {answer.get('exit_code')}"]
    return lines[:8]


def load_adapters(work_dir):
    """The consumer-adapter config staged at <work>/adapters.json."""
    path = Path(work_dir) / "adapters.json"
    if not path.is_file():
        raise SetError("failed",
                       "The run has no page-set adapter config (page-set/<set_key>/work/adapters.json): nothing can be built.",
                       "missing_prerequisite", "Stage Skill 49's consumer-adapter config for the set, then ask again.")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SetError("failed", f"The page-set adapter config cannot be read: {exc}", "missing_prerequisite",
                       "Fix page-set/<set_key>/work/adapters.json, then ask again.") from None
    adapters = doc.get("adapters") if isinstance(doc, dict) else None
    if not isinstance(adapters, dict):
        raise SetError("failed", "The page-set adapter config has no 'adapters' object.", "missing_prerequisite",
                       "Fix the adapter config, then ask again.")
    for key, spec in adapters.items():
        if not isinstance(spec, dict) or not isinstance(spec.get("command"), list) or not spec["command"] \
                or not all(isinstance(part, str) and part for part in spec["command"]):
            raise SetError("failed", f"The adapter entry for {key!r} has no command list of strings.",
                           "missing_prerequisite", "Fix the adapter config, then ask again.")
        if spec.get("timeout_s") is not None:
            try:
                float(spec["timeout_s"])
            except (TypeError, ValueError):
                raise SetError("failed", f"The adapter entry for {key!r} has a timeout_s that is not a number.",
                               "missing_prerequisite", "Fix the adapter config, then ask again.") from None
    return adapters


def adapter_for(adapters, entry):
    """The consumer adapter for one step. A lane never borrows another lane's adapter."""
    key = entry["adapter_key"]
    spec = adapters.get(key)
    if not isinstance(spec, dict) or not spec.get("command"):
        raise SetError("failed",
                       f"The {entry['step']} page has no consumer adapter configured (adapters.{key} is missing).",
                       "missing_prerequisite", f"Add the {key} adapter to the page-set adapter config, then ask again.")
    return spec


def fill_command(template, *, request, result, work_dir, image_inputs, landing_pages, page_key, review, role_instance):
    """The wrapper command with dispatch_launch's placeholders filled in."""
    return [part.replace("{request}", str(request)).replace("{result}", str(result))
                .replace("{work_dir}", str(work_dir)).replace("{image_inputs}", str(image_inputs))
                .replace("{landing_pages}", landing_pages).replace("{page_key}", page_key)
                .replace("{review}", str(review)).replace("{role_instance}", role_instance)
            for part in template]


def wrapper_script(argv):
    """The script path when argv runs one Python script directly, else None."""
    if len(argv) < 2 or "python" not in Path(str(argv[0])).name.lower():
        return None
    script = str(argv[1])
    return script if script.lower().endswith(".py") else None


def probe_design_system(host, argv, timeout=60):
    """Whether the wrapper behind argv accepts --design-system, asked of its own --help.

    Design system 2 is asked for only where the wrapper accepts it; a wrapper that does not offer
    the flag (or a chained shell command, where no flag can be handed to one script alone) is left
    as it is.
    """
    script = wrapper_script(argv)
    if not script:
        return False
    answer = host.run_child([sys.executable, script, "--help"], timeout_seconds=min(int(timeout), 60))
    if answer.get("exit_code") != 0:
        return False
    return "--design-system" in (answer.get("output") or "")


def pick_html(paths):
    """The one HTML artifact to picture: a page fragment or assembled page, never a paste copy first."""
    def rank(path):
        name = Path(path).name.lower()
        return ("paste" in name, 0 if any(k in name for k in ("fragment", "index", "page")) else 1, path)
    ordered = sorted(paths, key=rank)
    return ordered[0] if ordered else None


def load_result(result_path):
    """The builder's page result as a dict, or None when it wrote none it could read."""
    try:
        doc = json.loads(Path(result_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def result_html(result, work_dir, run_dir, matrix_slug):
    """The step page's HTML file: one of the page result's HTML artifacts, else Skill 49's P5
    fragment `pages/<matrix slug>.fragment.html`, else None."""
    artifacts = result.get("artifacts") if isinstance(result, dict) else None
    paths = [a["path"] for a in (artifacts or [])
             if isinstance(a, dict) and isinstance(a.get("path"), str) and a["path"].lower().endswith((".html", ".htm"))]
    chosen = pick_html(paths) if paths else None
    if chosen:
        path = Path(chosen)
        if not path.is_absolute():
            path = (Path(work_dir) / path) if (Path(work_dir) / path).is_file() else (Path(run_dir) / path)
        if path.is_file():
            return path
    for base in (Path(work_dir), Path(run_dir)):
        candidate = base / "pages" / f"{matrix_slug}.fragment.html"
        if candidate.is_file():
            return candidate
    return None


def dr_page(work_dir, manifest, step):
    """(page html Path, stage name) for one direct-response step from Skill 56's funnel manifest."""
    if step not in DR_STAGES:
        raise SetError("refused",
                       f"Skill 56's direct-response stack builds no {step} page: it builds main, upsell, downsell and thank_you.",
                       "invalid_input",
                       "Ask for a direct-response set of main, upsell, downsell and thank_you, or use the signature style.")
    stage, variant = DR_STAGES[step]
    if not isinstance(manifest, dict) or not isinstance(manifest.get("steps"), list):
        raise SetError("failed", "Skill 56's funnel manifest carries no steps list.", "missing_prerequisite",
                       "Stage Skill 56's funnel-manifest.json in the run's work folder, then ask again.")
    rows = [row for row in manifest["steps"] if isinstance(row, dict) and row.get("stage") == stage]
    if variant:
        preferred = [row for row in rows if str(row.get("variant", "")).lower() == variant]
        rows = preferred or rows
    if not rows:
        raise SetError("failed", f"The direct-response funnel manifest has no page for the {step} step (stage {stage!r}).",
                       "missing_prerequisite", "Fix the funnel manifest, then ask again.")
    rel = rows[0].get("fragment_path")
    if not isinstance(rel, str) or not rel.strip():
        raise SetError("failed", f"The direct-response page for the {step} step names no fragment_path.",
                       "missing_prerequisite", "Fix the funnel manifest, then ask again.")
    path = Path(work_dir) / rel
    if not path.is_file():
        raise SetError("failed", f"The direct-response page for the {step} step is missing: {rel}.",
                       "missing_prerequisite", "Build the fragments the funnel manifest names, then ask again.")
    return path, stage
