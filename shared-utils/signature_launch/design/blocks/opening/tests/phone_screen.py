"""A stand-in for the browser's layout: where each box of a section sits on a phone.

It reads what a browser would read: the rendered HTML, the real stylesheet and
the real tokens. It knows only what the opening sections use on a phone (blocks,
one-column grids and flex boxes with a gap, margins, padding, left borders,
smallest and largest sizes, picture ratios, wrapped words). A style it does not
know raises, so nothing is ever measured by leaving a style out.

Letters get a wide average width, capitals 0.72 and small letters 0.54 of the
type size, so the words here take at least the room they take in most fonts.
"""

import re
from html.parser import HTMLParser

WIDTH, HEIGHT = 390, 844
VOID = {"img", "br"}
# What a browser gives these elements before any stylesheet. A forgotten reset shows as height.
BROWSER = {"h1": {"margin": "0.67em 0", "font-size": "2em"}, "p": {"margin": "1em 0"},
           "ul": {"margin": "1em 0", "padding": "0 0 0 40px"}, "figure": {"margin": "1em 40px"}}
NO_ROOM = set("""align-items justify-content justify-self background color border-radius box-shadow cursor
    font-family font-weight isolation list-style object-fit object-position overflow-wrap text-align
    text-decoration text-wrap top right bottom left z-index box-sizing""".split())
ROOM = set("""aspect-ratio border border-left display font-size gap height line-height margin max-width
    min-height padding padding-top padding-right padding-bottom padding-left position width""".split())
EDGES = ("top", "right", "bottom", "left")


def rules(css):
    """[(media condition or None, selector, {property: value})] in the stylesheet's order."""
    found, open_blocks = [], []
    for text, brace in re.findall(r"([^{}]*)([{}])", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        if brace == "{":
            open_blocks.append(" ".join(text.split()))
            continue
        selector = open_blocks.pop()
        style = dict((part.strip() for part in line.split(":", 1)) for line in text.split(";") if line.strip())
        media = next((b for b in open_blocks if b.startswith("@")), None)
        found += [(media, one.strip(), style) for one in selector.split(",") if style]
    return found


class Element:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.kids, self.text = tag, dict(attrs), parent, [], ""
        self.classes = set((self.attrs.get("class") or "").split())

    def down(self):
        yield self
        for kid in self.kids:
            yield from kid.down()


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.at = Element("body", (), None)

    def handle_starttag(self, tag, attrs):
        element = Element(tag, attrs, self.at)
        self.at.kids.append(element)
        if tag not in VOID:
            self.at = element

    def handle_endtag(self, tag):
        if self.at.tag != tag:
            raise ValueError("<%s> is closed by </%s>" % (self.at.tag, tag))
        self.at = self.at.parent

    def handle_data(self, data):
        self.at.text += data


def read(markup):
    """The elements of the markup; an element left open or closed out of order raises."""
    reader = _Reader()
    reader.feed(markup)
    reader.close()
    if reader.at is not reader.root:
        raise ValueError("<%s> is never closed" % reader.at.tag)
    return reader.root


def _matches(element, compound):
    names, attrs = re.findall(r"\.([\w-]+)", compound), re.findall(r'\[([\w-]+)="([^"]*)"\]', compound)
    if compound != "".join("." + n for n in names) + "".join('[%s="%s"]' % a for a in attrs):
        raise ValueError("cannot read the selector %r" % compound)
    return set(names) <= element.classes and all(element.attrs.get(k) == v for k, v in attrs)


def _split(value):
    """The parts of a shorthand: spaces inside parentheses do not split."""
    return re.findall(r"(?:[^\s()]|\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))+", value)


class Phone:
    """Lays markup out; boxes is [(element, top, right, bottom, left)] in page order."""

    def __init__(self, css, tokens_css):
        self.rules = [r for r in rules(css) if r[0] is None]  # every @media here starts wider than a phone
        self.tokens = dict(re.findall(r"^\s*(--sl-[\w-]+): (.*);$", tokens_css, re.M))
        self.boxes = []

    def show(self, markup):
        self.boxes, top = [], 0
        for section in read(markup).kids:
            top += self._place(section, 0, top, WIDTH, 16, 1.2)
        return self

    def _style(self, element):
        """The element's own declarations: more classes win, then the later rule."""
        won = [(-1, at, name, value) for at, (name, value) in enumerate(BROWSER.get(element.tag, {}).items())]
        for at, (_, selector, style) in enumerate(self.rules):
            if "::" in selector:
                if "content" in style and style.get("position") != "absolute":
                    raise ValueError("%s takes room in the page" % selector)
                continue
            *above, last = selector.split()
            if not _matches(element, last):
                continue
            node = element.parent
            while above and node is not None:
                if _matches(node, above[-1]):
                    above.pop()
                node = node.parent
            if not above:
                strength = selector.count(".") + selector.count("[")
                won += [(strength, at, name, value) for name, value in style.items()]
        style = {}
        for _, _, name, value in sorted(won, key=lambda w: w[:2]):
            if name not in ROOM | NO_ROOM:
                raise ValueError("the phone stand-in does not know the style %s" % name)
            if name.startswith("padding-"):
                sides = self._sides(style.get("padding", "0"))
                sides[EDGES.index(name[len("padding-"):])] = value
                name, value = "padding", " ".join(sides)
            style[name] = value
        return style

    @staticmethod
    def _sides(value):
        parts = _split(value)
        return [parts[0], parts[1 % len(parts)], parts[2] if len(parts) > 2 else parts[0],
                parts[3] if len(parts) > 3 else parts[1 % len(parts)]]

    def px(self, value, type_size, whole=None):
        while "var(" in value:
            value = re.sub(r"var\((--sl-[\w-]+)\)", lambda m: "(%s)" % self.tokens[m.group(1)], value)
        size = {"px": 1, "rem": 16, "em": type_size, "vw": WIDTH / 100, "ch": type_size / 2,
                "%": None if whole is None else whole / 100, "": 1}
        sum_ = re.sub(r"(\d*\.?\d+)(px|rem|em|vw|ch|%|)(?![\w.])",
                      lambda m: repr(float(m.group(1)) * size[m.group(2)]), value.replace("calc(", "("))
        return eval(sum_, {"__builtins__": {}}, {"clamp": lambda low, v, high: max(low, min(v, high))})

    def _lines(self, text, type_size, width):
        """How many lines the words take; a word wider than the line breaks."""
        def wide(word):
            return type_size * sum(0.72 if c.isupper() else 0.54 if c.isalnum() else 0.3 for c in word)
        lines, used = 1, 0
        for word in text.split():
            room = wide(word)
            if used and used + 0.28 * type_size + room > width:
                lines, used = lines + 1, 0
            used += (0.28 * type_size if used else 0) + room
            while used > width:
                lines, used = lines + 1, used - width
        return lines

    def _place(self, element, left, top, width, type_size, leading):
        """Lay one element out in `width` from (left, top); return the height it takes, margins included."""
        style = self._style(element)
        if style.get("display") == "none" or style.get("position") in ("absolute", "fixed"):
            return 0
        if style.get("display", "block") not in ("block", "grid", "flex"):
            raise ValueError("the phone stand-in does not know display: %s" % style["display"])
        type_size = self.px(style["font-size"], type_size) if "font-size" in style else type_size
        leading = self.px(style["line-height"], type_size) if "line-height" in style else leading
        above, after, below, before = self._sides(style.get("margin", "0"))
        pads = [self.px(p, type_size, width) for p in self._sides(style.get("padding", "0"))]
        if "border-left" in style:
            pads[3] += self.px(_split(style["border-left"])[0], type_size)
        if style.get("border", "0") != "0":
            raise ValueError("the phone stand-in does not know border: %s" % style["border"])

        own = width - sum(self.px(side, type_size, width) for side in (after, before) if side != "auto")
        if style.get("width", "auto") != "auto":
            own = min(own, self.px(style["width"], type_size, width))
        if "max-width" in style:
            own = min(own, self.px(style["max-width"], type_size, width))
        x = left + ((width - own) / 2 if before == "auto" else self.px(before, type_size, width))
        y = top + self.px(above, type_size)

        box = [element, y, x + own, y, x]
        self.boxes.append(box)
        inside, room = y + pads[0], own - pads[1] - pads[3]
        if element.tag == "img":
            if style.get("height", "auto") != "auto":
                inside += self.px(style["height"], type_size)
            else:
                ratio = [float(n) for n in style["aspect-ratio"].split("/")]
                inside += own * (ratio[1] if len(ratio) > 1 else 1) / ratio[0]
        elif element.text.strip():
            if element.kids:
                raise ValueError("the phone stand-in cannot mix words and elements in <%s>" % element.tag)
            inside += self._lines(element.text, type_size, room) * type_size * leading
        gap = self.px(_split(style.get("gap", "0"))[0], type_size) if style.get("display") in ("grid", "flex") else 0
        first = True
        for kid in element.kids:
            taken = self._place(kid, x + pads[3], inside + (0 if first else gap), room, type_size, leading)
            if taken:
                inside, first = inside + taken + (0 if first else gap), False
        box[3] = max(inside + pads[2], y + self.px(style.get("min-height", "0"), type_size))
        return box[3] + self.px(below, type_size) - top

    def off_screen(self, *names):
        """What is wrong with the named boxes (a tag or a class) on the first screen: [] when all sit in it."""
        wrong = []
        for name in names:
            found = [b for b in self.boxes if b[0].tag == name or name in b[0].classes]
            if not found:
                wrong.append("no %s is shown" % name)
            for _, top, right, bottom, left in found[:1]:
                if top < 0 or left < 0 or right > WIDTH or bottom > HEIGHT:
                    wrong.append("%s runs to %d of %d down and from %d to %d of %d across"
                                 % (name, bottom, HEIGHT, left, right, WIDTH))
        return wrong
