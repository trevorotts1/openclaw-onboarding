"""How often is the logo, or a photo, missing from the shot of a page with Skill 71's own motion kit?"""
import contextlib, io, sys, time
from pathlib import Path
from PIL import Image
sys.path.insert(0, "71-blackceo-signature-page/scripts")
import render_page as R
import playwright.sync_api as P
R.VIEWPORT_HEIGHT = 900; N = 8
D = Path("/tmp/site"); D.mkdir(exist_ok=True); K = Path("shared-utils/signature_launch/design/motion")
for n in range(6): Image.effect_noise((2400, 1600), 60).convert("RGB").save(D / f"p{n}.webp", quality=80)
Image.new("RGB", (400, 150), (255, 0, 0)).save(D / "logo.png")
f = D / "page.html"
f.write_text("<!doctype html><style>:root{--sl-duration-steady:400ms;--sl-duration-slow:600ms;--sl-ease-enter:ease-out;--sl-space-4:16px;--sl-space-6:24px}" + (K / "motion.css").read_text()
  + "</style><body style='margin:0'><div data-section=logo style='height:100px'><img src='logo.png' width=240 height=90></div>"
  + "".join(f"<section data-section={n} style='height:900px'><h2>Section {n}</h2><img src='p{n}.webp' style='width:100%;height:800px;object-fit:cover'></section>" for n in range(6))
  + "<script data-sl-motion=soft>" + (K / "motion.js").read_text() + "</script>")
real = P.BrowserType.launch_persistent_context
for rate in (1, 4, 10, 20):
    for how in ("base", "reduced"):
        def launch(s, *a, **k):
            c = real(s, *a, **({"reduced_motion": "reduce"} if how == "reduced" else {}), **k)
            c.new_cdp_session(c.pages[0]).send("Emulation.setCPUThrottlingRate", {"rate": rate}); return c
        P.BrowserType.launch_persistent_context = launch
        gone, blank, faint, t = 0, 0, 0, time.time()
        for i in range(N):
            with contextlib.redirect_stdout(io.StringIO()) as o, contextlib.redirect_stderr(o):
                code = R.main([str(f), "--out", "/tmp/out", "--widths", "1440"])
            if code: print("code", code, o.getvalue()[:300]); continue
            im = Image.open("/tmp/out/1440.png").convert("RGB"); p = im.getpixel((100, 40)); gone += p == (255, 255, 255); faint += p not in ((255, 255, 255), (255, 0, 0))
            blank += sum(len(set(im.crop((200, 400 + 900 * n, 260, 460 + 900 * n)).getdata())) < 5 for n in range(6))
        print(f"cpu 1/{rate} {how}: logo missing {gone}/{N}, faint {faint}, photos missing {blank}/{6*N}, {time.time()-t:.0f}s", flush=True)
