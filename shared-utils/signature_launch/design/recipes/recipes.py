"""Layouts: pick one of ten page layouts for a client's page.

Owner: S71, design system 2. One call:

- choose(brand, intake, direction, last_layout) returns (layout, reason): one
  entry of layouts.json and one sentence saying why.

A layout says how each of Trevor's sections is drawn: the section design, the
photo treatment and the ground. It never reorders, drops, merges or adds a
section.

Deterministic, standard library only. No model, no network. From a shell it
reads the client's files and prints the layout and the reason:

    python3 recipes.py --brand brand.json --intake intake.json \
        --answers client-answers.json --last-layout cover-story
"""

import argparse
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def load():
    """The layouts document: `layouts`, and the copy forms each page kind may use."""
    return _json(os.path.join(HERE, "layouts.json"))


def _count(rows, wanted):
    return sum(row["treatment"] in wanted for row in rows)


def choose(brand, intake, direction, last_layout=None):
    """Return (layout, reason) for one page.

    brand is the client's parsed brand file, intake the run's intake.json,
    direction the entry art_direction.choose() returned, and last_layout the
    layout id recorded for this client's last page (None when there is none).

    A layout stays in when it suits the client's style and the art direction and
    uses no treatment the brand forbids. When the intake says how many pictures
    more a layout shows than the client sent (`pictures_short`, by layout id),
    only those that lack the fewest stay. Then the client's last layout goes out,
    unless it is the only one left. The rest are ranked by how many sections use
    a treatment the brand prefers, then one the art direction favors; file order
    breaks a full tie.

    Raises ValueError, naming the field, when the page kind, copy form, style or
    last layout is not one this library knows, or when no layout fits.
    """
    document = load()
    layouts = document["layouts"]
    kind, form, style = (intake.get(key) for key in ("page_kind", "copy_version", "design_style"))
    if kind not in document["page_kinds"]:
        raise ValueError("page_kind %r is not one of %s" % (kind, ", ".join(document["page_kinds"])))
    if form not in document["page_kinds"][kind]:
        raise ValueError("copy_version %r is not a copy form of the page kind %s; expected %s"
                         % (form, kind, " or ".join(document["page_kinds"][kind])))
    if style not in ("A", "B", "C"):
        raise ValueError("design_style %r is not A, B or C; the client chooses it at intake" % (style,))
    names = {layout["id"]: layout["name"] for layout in layouts}
    if last_layout is not None and last_layout not in names:
        raise ValueError("last_layout %r is not one of %s" % (last_layout, ", ".join(names)))

    fits = [layout for layout in layouts
            if style in layout["suits_styles"] and direction["id"] in layout["art_directions"]]
    if not fits:
        raise ValueError("no layout suits style %s with the art direction %s" % (style, direction["name"]))
    cues = brand.get("composition_cues") or {}
    forbidden = cues.get("forbidden") or []
    left = [layout for layout in fits if not _count(layout["forms"][form], forbidden)]
    if not left:
        raise ValueError("every layout that suits style %s and the art direction %s uses a treatment the brand "
                         "forbids (%s): %s" % (style, direction["name"], ", ".join(forbidden), "; ".join(
                             "%s uses %s" % (layout["name"], ", ".join(sorted(
                                 {row["treatment"] for row in layout["forms"][form]} & set(forbidden))))
                             for layout in fits)))

    because = ["it suits the page kind %s, the %s copy form, the client's style %s and the %s direction"
               % (kind, form, style, direction["name"])]
    if forbidden:
        because.append("it uses no treatment the brand forbids (%s)" % ", ".join(forbidden))
    short = intake.get("pictures_short") or {}
    fewest = min(short.get(layout["id"], 0) for layout in left)
    roomy = [layout for layout in left if short.get(layout["id"], 0) == fewest]
    if len(roomy) < len(left):
        because.append("it lacks the fewest pictures (%d)" % fewest)
    left = roomy
    others = [layout for layout in left if layout["id"] != last_layout]
    last_note = None
    if len(others) < len(left):
        last_note = ("%s, this client's last layout, was left out" % names[last_layout] if others
                     else "no other layout fits, so this client's last one is used again")
        left = others or left

    if len(left) > 1:
        for who, wanted in (("the brand prefers", cues.get("preferred") or []),
                            ("the direction favors", direction["photo_treatments"])):
            counts = [_count(layout["forms"][form], wanted) for layout in left]
            kept = [layout for layout, count in zip(left, counts) if count == max(counts)]
            if len(kept) < len(left):
                because.append("it has the most sections in a photo treatment %s (%d of %d)"
                               % (who, max(counts), len(kept[0]["forms"][form])))
            left = kept
        if len(left) > 1:
            because.append("it comes first among the layouts still level")
    if last_note:
        because.append(last_note)
    return left[0], "%s, because %s." % (left[0]["name"], " and ".join(because))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Choose the art direction and the layout for one page.")
    parser.add_argument("--brand", required=True, help="the client's brand file")
    parser.add_argument("--intake", required=True, help="the run's intake.json")
    parser.add_argument("--answers", help="the client's answers file, when intake.json names one")
    parser.add_argument("--last-layout", help="the layout id recorded for this client's last page")
    args = parser.parse_args(argv)
    spec = importlib.util.spec_from_file_location(
        "sl_art_direction", os.path.join(HERE, "..", "art_direction", "art_direction.py"))
    art_direction = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(art_direction)
    try:
        brand = _json(args.brand)
        intake = dict(_json(args.answers) if args.answers else {}, **_json(args.intake))
        direction, why_direction = art_direction.choose(brand, intake)
        layout, why_layout = choose(brand, intake, direction, args.last_layout or intake.get("last_layout"))
    except (OSError, TypeError, ValueError) as refusal:
        print("REFUSED: %s" % refusal, file=sys.stderr)
        return 1
    print("direction: %s\nreason: %s\nlayout: %s\nreason: %s"
          % (direction["id"], why_direction, layout["id"], why_layout))
    return 0


if __name__ == "__main__":
    sys.exit(main())
