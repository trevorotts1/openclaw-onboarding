"""How often is a picture that has arrived missing from the shot? base code against two ways of drawing."""
import http.server, os, sys, threading, time, random, re, contextlib, io
from pathlib import Path
from PIL import Image
sys.path.insert(0, "71-blackceo-signature-page/scripts")
import render_page as R
R.VIEWPORT_HEIGHT = 900; KIND = sys.argv[1]; N = 5
import playwright.sync_api as P
D = Path("/tmp/site"); D.mkdir(exist_ok=True); os.chdir
random.seed(1)
if not (D / "logo.png").exists():
    for n in range(6):
        im = Image.effect_noise((2400, 1600), 60).convert("RGB"); im.save(D / f"p{n}.webp", quality=80); 
    for name, size in (("logo", (1600, 600)), ("small", (400, 150)), ("huge", (8000, 3000))):
        Image.new("RGBA", size, (255, 0, 0, 255)).save(D / f"{name}.png")
class H(http.server.SimpleHTTPRequestHandler):
    def __init__(s, *a): super().__init__(*a, directory=str(D))
    def log_message(s, *a): pass
    def do_GET(s): time.sleep(random.random() * SLOW); super().do_GET()
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
def page(logo):
    f = D / f"page-{logo}.html"
    f.write_text("<!doctype html><body style='margin:0'><header style='height:100px'><picture><source type='image/png' srcset='%s/%s.png'><img src='%s/%s.png' width=240 height=90 loading=eager></picture></header>" % (base, logo, base, logo)
      + "".join(f"<section style='height:900px'><h2>Section {n}</h2><img src='{base}/p{n}.webp' style='width:100%;height:800px;object-fit:cover' width=2400 height=1600></section>" for n in range(6)))
    return f
real = P.BrowserType.launch_persistent_context
eager = R.EAGER_JS
for slow in (0, 0.4):
    SLOW = slow
    for logo in (KIND,):
        for how in ("base", "sync", "flag"):
            R.EAGER_JS = eager if how != "sync" else eager.replace("i.loading = 'eager';", "i.loading = 'eager'; i.decoding = 'sync';")
            P.BrowserType.launch_persistent_context = (lambda s, *a, **k: real(s, *a, args=["--disable-checker-imaging"], **k)) if how == "flag" else real
            gone, blank, t = 0, 0, time.time()
            for i in range(N):
                with contextlib.redirect_stdout(io.StringIO()) as o:
                    code = R.main([str(page(logo)), "--out", "/tmp/out", "--widths", "1440"])
                if code: print("code", code, o.getvalue()[:200]); continue
                im = Image.open("/tmp/out/{6*N}0.png").convert("RGB")
                gone += im.getpixel((100, 40))[0:3] != (255, 0, 0)
                for n in range(6):
                    box = im.crop((200, 100 + 900 * n + 300, 260, 100 + 900 * n + 360)); blank += len(set(box.getdata())) < 5
            print(f"slow={slow} logo={logo} {how}: logo missing {gone}/{N}, photos missing {blank}/{6*N}, {time.time()-t:.0f}s", flush=True)
