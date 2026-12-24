"""The stable step map and the route law of a multi-step page set (F23).

The engine's seven funnel steps are main, checkout, upsell, downsell, upsell_2, downsell_2 and
thank_you. Which page type, page role, skill and wrapper builds each one is read from Skill 49's
own tables (`structure/page_types.json`, `structure/funnel_structure.json`); nothing here repeats
them by hand. A step's page key is `<set_key>-<slug>` and never changes between builds.

The route law is MASTERDOC section 3: every path starts at main, an upsell's decline falls to its
downsell, an accept jumps past it, and every path ends at thank-you. A step set whose paths do not
all end at thank-you has a dead end and is refused before anything is built.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

STEPS = ("main", "checkout", "upsell", "downsell", "upsell_2", "downsell_2", "thank_you")
MATRIX_SLUG = {"main": "main", "checkout": "checkout", "upsell": "upsell", "downsell": "downsell",
               "upsell_2": "upsell-2", "downsell_2": "downsell-2", "thank_you": "thank-you"}
PAGE_SLUG = {"main": "main", "checkout": "checkout", "upsell": "upsell", "downsell": "downsell",
             "upsell_2": "upsell-2", "downsell_2": "downsell-2", "thank_you": "thanks"}
PAGE_KIND = {"main": "sales", "checkout": "checkout", "upsell": "upsell", "downsell": "downsell",
             "upsell_2": "upsell", "downsell_2": "downsell", "thank_you": "thank_you"}
# The consumer-adapter key of each step: one entry per page role, and downsell_2 its own extra-page lane.
ADAPTER_KEY = {"main": "landing", "checkout": "checkout", "upsell": "upsell_1", "downsell": "downsell_1",
               "upsell_2": "upsell_2", "downsell_2": "downsell_2", "thank_you": "thank_you"}
ENTRY, TERMINAL = "main", "thank_you"
UPSELL = ("upsell", "upsell_2")
DOWNSELL_OF = {"upsell": "downsell", "upsell_2": "downsell_2"}
# Skill 56's direct-response stack builds no checkout, upsell_2 or downsell_2 page.
DR_STEPS = ("main", "upsell", "downsell", "thank_you")
ID_FORM = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")


def line_text(text):
    """One plain line for a Result message or a record: no line breaks, at most 300 characters."""
    flat = " ".join(str(text).split())
    return flat[:300] if flat else "-"


class SetError(Exception):
    """A named stop for one page set; `state` is the Result state it becomes."""

    def __init__(self, state, message, failure_code, recovery, *, retry="never"):
        super().__init__(message)
        self.state, self.failure_code, self.recovery, self.retry = state, failure_code, recovery, retry
        self.message = line_text(message)


class StepTable:
    """The step map read from Skill 49's tables: step -> its page identity and builder."""

    def __init__(self, rows, order):
        self.rows, self.order = rows, order

    def __getitem__(self, step):
        return self.rows[step]


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SetError("failed", f"Skill 49's structure table {Path(path).name} cannot be read: {exc}",
                       "missing_prerequisite", "Install or update Skill 49, then ask again.") from None


def load_step_map(skill_folder):
    """The seven steps mapped onto Skill 49's own page types, in its 7-step route order."""
    root = Path(skill_folder)
    types = _read_json(root / "structure" / "page_types.json")
    structure = _read_json(root / "structure" / "funnel_structure.json")
    if not isinstance(types, dict) or types.get("contract") != "signature-funnel-page-types/v1" \
            or not isinstance(types.get("pages"), dict):
        raise SetError("failed", "Skill 49's structure/page_types.json is not the page-type table this adapter reads "
                       "(signature-funnel-page-types/v1).", "missing_prerequisite",
                       "Install or update Skill 49, then ask again.")
    matrix = (structure.get("funnel_matrix") or {}).get("7") if isinstance(structure, dict) else None
    if not isinstance(matrix, list):
        raise SetError("failed", "Skill 49's structure/funnel_structure.json names no 7-step funnel matrix.",
                       "missing_prerequisite", "Install or update Skill 49, then ask again.")
    by_slug = {}
    for page_type, page in types["pages"].items():
        if isinstance(page, dict) and isinstance(page.get("matrix_slug"), str):
            by_slug[page["matrix_slug"]] = (page_type, page)
    order, rows = [], {}
    for slug in matrix:
        step = next((s for s in STEPS if MATRIX_SLUG[s] == slug), None)
        if step is None:
            raise SetError("failed", f"Skill 49's 7-step matrix names a stage this adapter does not know: {slug!r}.",
                           "missing_prerequisite", "Install the Skill 49 build this engine knows, then ask again.")
        found = by_slug.get(slug)
        if not found:
            raise SetError("failed", f"Skill 49's page-type table has no page for the {slug!r} stage.",
                           "missing_prerequisite", "Install or update Skill 49, then ask again.")
        page_type, page = found
        order.append(step)
        rows[step] = {
            "step": step, "page_type": page_type, "matrix_slug": slug,
            "page_role": page.get("role"), "skill": page.get("skill"), "wrapper": page.get("wrapper"),
            "label": page.get("label"), "page_kind": page.get("page_kind") or PAGE_KIND[step],
            "adapter_key": ADAPTER_KEY[step],
        }
    if tuple(order) != STEPS:
        raise SetError("failed", f"Skill 49's 7-step matrix is {order}; this engine's seven steps are {list(STEPS)}.",
                       "missing_prerequisite", "Install the Skill 49 build this engine knows, then ask again.")
    return StepTable(rows, tuple(order))


def page_key_for(set_key, step):
    """The stable page key of one step: `<set_key>-<slug>` (thank_you is `thanks`)."""
    return f"{set_key}-{PAGE_SLUG[step]}"


def page_key_problem(page_key):
    """None when the stable page key is a valid engine id, else the reason."""
    if not isinstance(page_key, str) or not ID_FORM.fullmatch(page_key):
        return (f"the page key {page_key!r} is not a valid id (1 to 128 letters, digits or _ . : -): "
                "use a shorter set_key")
    return None


def canonical(steps, order=STEPS):
    """The requested steps in route order (the order of the funnel, never the order of the request)."""
    wanted = set(steps)
    return [step for step in order if step in wanted]


def graph_for(steps, order=STEPS):
    """The one-click branch graph of a step set: nodes in route order and {"from","to","on"} edges."""
    spine = [step for step in canonical(steps, order) if step != TERMINAL]
    edges = []

    def next_after(index):
        return spine[index + 1] if index + 1 < len(spine) else TERMINAL

    for index, node in enumerate(spine):
        if node in UPSELL:
            downsell = DOWNSELL_OF[node]
            if downsell in spine:
                edges.append({"from": node, "to": next_after(spine.index(downsell)), "on": "accept"})
                edges.append({"from": node, "to": downsell, "on": "decline"})
            else:
                edges.append({"from": node, "to": next_after(index), "on": "accept"})
                edges.append({"from": node, "to": next_after(index), "on": "decline"})
        else:
            edges.append({"from": node, "to": next_after(index), "on": "proceed"})
    return {"entry": ENTRY, "terminal": TERMINAL, "nodes": canonical(steps, order), "edges": edges}


def dead_ends(steps, order=STEPS):
    """Every reason the requested steps make a funnel with a dead end; [] when every path ends at thank-you."""
    wanted, problems = set(steps), []
    if ENTRY not in wanted:
        problems.append("the set has no main page: every path starts at main")
    if TERMINAL not in wanted:
        problems.append("the set has no thank_you page: every path must end at thank-you, so the last offer page is a dead end")
    for upsell, downsell in DOWNSELL_OF.items():
        if downsell in wanted and upsell not in wanted:
            problems.append(f"{downsell} is only the decline of {upsell} and the set has no {upsell} page")
    if problems:
        return problems
    graph = graph_for(steps, order)
    spine = [step for step in canonical(steps, order) if step != TERMINAL]
    for upsell, downsell in DOWNSELL_OF.items():
        if downsell in wanted and spine.index(downsell) != spine.index(upsell) + 1:
            problems.append(f"{downsell} does not sit immediately after {upsell}")
    adjacency = {node: [] for node in graph["nodes"]}
    for edge in graph["edges"]:
        adjacency[edge["from"]].append((edge["to"], edge["on"]))
    if adjacency.get(TERMINAL):
        problems.append(f"{TERMINAL} has outgoing edges and must be the end of every path")
    for node in graph["nodes"]:
        if node != TERMINAL and not adjacency[node]:
            problems.append(f"{node} has no next page: a dead end")
        if node in UPSELL and {on for _, on in adjacency[node]} != {"accept", "decline"}:
            problems.append(f"{node} must carry both an accept and a decline branch")
    seen, stack = set(), [ENTRY]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(to for to, _ in adjacency.get(node, []))
    for node in graph["nodes"]:
        if node not in seen:
            problems.append(f"{node} cannot be reached from {ENTRY}")
    reverse = {node: [] for node in graph["nodes"]}
    for node, outs in adjacency.items():
        for to, _ in outs:
            reverse.setdefault(to, []).append(node)
    can_reach, stack = set(), [TERMINAL]
    while stack:
        node = stack.pop()
        if node in can_reach:
            continue
        can_reach.add(node)
        stack.extend(reverse.get(node, []))
    for node in graph["nodes"]:
        if node not in can_reach:
            problems.append(f"{node} cannot reach {TERMINAL}: every path must terminate at thank-you")
    return problems
