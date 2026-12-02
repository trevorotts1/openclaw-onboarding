"""screen_composite: green plate + exact perspective paste. Synthetic pictures only.

Needs Pillow and numpy; skipped where either is missing. No network, no key."""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import sys

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
from PIL import ImageDraw  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from screen_composite import screen_composite as SC  # noqa: E402

SKIN = (140, 92, 66)


def background(w=1100, h=2000):
    yy, xx = np.mgrid[0:h, 0:w]
    arr = np.stack([90 + (xx * 60 // w), 80 + (yy * 50 // h), 100 + ((xx + yy) * 30 // (w + h))], -1)
    return Image.fromarray(arr.astype(np.uint8))


def screenshot(w, h):
    """A synthetic app screen: a blue header bar, white body, dark text blocks."""
    im = Image.new("RGB", (w, h), (250, 250, 250))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, h // 9), fill=(20, 60, 180))
    for k in range(6):
        d.rectangle((w // 12, h // 5 + k * h // 9, w * 11 // 12, h // 5 + k * h // 9 + h // 20),
                    fill=(40 + k * 10, 40, 40))
    return im


def plate(quad, thumb=None, decoy=True, size=(1100, 2000)):
    im = background(*size)
    d = ImageDraw.Draw(im)
    c = np.mean(quad, 0)
    d.polygon([tuple(c + (np.array(p) - c) * 1.07) for p in quad], fill=(18, 18, 22))
    d.polygon([tuple(p) for p in quad], fill=(0, 255, 0))
    if thumb:
        d.ellipse(thumb, fill=SKIN)
    if decoy:
        d.rectangle((40, 40, 90, 70), fill=(20, 220, 30))
    return im


PHONE_QUAD = [(300, 800), (720, 860), (680, 1640), (250, 1580)]
LAPTOP_QUAD = [(160, 600), (940, 590), (900, 1100), (190, 1110)]


def green_left(img):
    a = np.array(img).astype(int)
    return int(((a[..., 1] - np.maximum(a[..., 0], a[..., 2])) > 60).sum())


def test_phone_corners_thumb_and_colors():
    p = plate(PHONE_QUAD, thumb=(200, 1380, 330, 1540))
    img, rep = SC.composite(p, screenshot(390, 844), portrait=True)
    assert rep["outcome"] == "ok" and rep["green_fill"] > 0.8
    err = np.abs(np.array(rep["quad_tl_tr_br_bl"]) - np.array(PHONE_QUAD)).max()
    assert err <= 3.0
    a = np.array(img).astype(int)
    assert tuple(a[1460, 265]) == SKIN                      # the thumb stays on top
    header = a[int(PHONE_QUAD[0][1]) + 25, int(PHONE_QUAD[0][0]) + 60]
    assert header[2] > header[0] + 80                       # the blue header, not green
    # only the small decoy keeps its green: every other green pixel is gone
    assert green_left(img) < 2 * 51 * 31


def test_portrait_phone_has_its_short_edge_on_top_and_laptop_its_long_edge():
    q = np.array(SC.order(np.array(PHONE_QUAD, float)[::-1], True))
    assert np.linalg.norm(q[1] - q[0]) < np.linalg.norm(q[3] - q[0])
    q2 = np.array(SC.order(np.array(LAPTOP_QUAD, float)[::-1], False))
    assert np.linalg.norm(q2[1] - q2[0]) > np.linalg.norm(q2[3] - q2[0])
    assert q[0][1] <= q[3][1] and q2[0][1] <= q2[3][1]       # top row above bottom row
    # a wide shape asked for as a portrait phone puts its SHORT edge on top
    q3 = np.array(SC.order(np.array(LAPTOP_QUAD, float), True))
    assert np.linalg.norm(q3[1] - q3[0]) < np.linalg.norm(q3[3] - q3[0])


def test_laptop_landscape():
    p = plate(LAPTOP_QUAD, decoy=False)
    img, rep = SC.composite(p, screenshot(1920, 1080), portrait=False)
    assert rep["outcome"] == "ok"
    assert np.abs(np.array(rep["quad_tl_tr_br_bl"]) - np.array(LAPTOP_QUAD)).max() <= 3.0
    assert green_left(img) < 50


def test_no_green_screen_is_refused_not_found():
    img, rep = SC.composite(background(), screenshot(390, 844), portrait=True)
    assert img is None and rep["reason_code"] == "SCREEN_NOT_FOUND"


def test_a_mostly_covered_screen_is_refused_not_flat_green():
    p = plate(PHONE_QUAD, thumb=(280, 790, 740, 1400), decoy=False)
    img, rep = SC.composite(p, screenshot(390, 844), portrait=True, quad=np.array(PHONE_QUAD))
    assert img is None and rep["reason_code"] == "SCREEN_NOT_FLAT_GREEN"


def test_manual_quad_overrides_the_search():
    p = plate(PHONE_QUAD, decoy=False)
    img, rep = SC.composite(p, screenshot(390, 844), True, quad=np.array(PHONE_QUAD, float))
    assert rep["outcome"] == "ok"


class _R:
    def __init__(self, rc, out):
        self.returncode, self.stdout = rc, out


def _cli(*args):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = SC.main([str(a) for a in args])
    return _R(rc, buf.getvalue())


def test_cli_writes_once_never_overwrites_and_refuses_safely(tmp_path):
    plate(PHONE_QUAD, decoy=False).save(tmp_path / "plate.png")
    screenshot(390, 844).save(tmp_path / "app.png")
    out = tmp_path / "keyframe-seg-5-start.png"
    r = _cli("--plate", tmp_path / "plate.png", "--screen", tmp_path / "app.png",
             "--out", out, "--orient", "portrait")
    assert r.returncode == 0 and json.loads(r.stdout)["outcome"] == "ok" and out.exists()
    before = out.read_bytes()
    out.write_bytes(before + b"\0")                          # a second run must not touch it
    r = _cli("--plate", tmp_path / "plate.png", "--screen", tmp_path / "app.png",
             "--out", out, "--orient", "portrait")
    assert r.returncode == 0 and json.loads(r.stdout)["outcome"] == "exists"
    assert out.read_bytes() == before + b"\0"
    assert not [f for f in os.listdir(tmp_path) if ".tmp-" in f]
    background().save(tmp_path / "none.png")
    out2 = tmp_path / "keyframe-seg-6-start.png"
    r = _cli("--plate", tmp_path / "none.png", "--screen", tmp_path / "app.png",
             "--out", out2, "--orient", "portrait")
    assert r.returncode == 3 and json.loads(r.stdout)["reason_code"] == "SCREEN_NOT_FOUND"
    assert not out2.exists()
    r = _cli("--plate", tmp_path / "missing.png", "--screen", tmp_path / "app.png",
             "--out", out2, "--orient", "portrait")
    assert r.returncode == 2
    r = _cli("--plate", tmp_path / "none.png", "--screen", tmp_path / "app.png", "--out", out2,
             "--orient", "portrait", "--quad", "300,800,720,860,680,1640,250,1580")
    assert r.returncode == 3 and json.loads(r.stdout)["reason_code"] == "SCREEN_NOT_FLAT_GREEN"
