import os, pathlib, sys
try:
    import playwright.sync_api as p
except Exception:
    p = None
PICS = pathlib.Path(__file__).resolve().parents[1] / "pics"
def play(route):
    f = PICS / route.request.url.split("?")[0].rsplit("/", 1)[1]
    route.fulfill(body=f.read_bytes(), content_type="image/png" if f.suffix == ".png" else "image/jpeg") if f.is_file() else route.abort()
if p:
    for name in ("launch_persistent_context",):
        real = getattr(p.BrowserType, name)
        def made(self, *a, _real=real, **k):
            ctx = _real(self, *a, **k); ctx.route("**/msgsndr/location-a/media/**", play); return ctx
        setattr(p.BrowserType, name, made)
    real_ctx = p.Browser.new_context
    def new_context(self, *a, **k):
        ctx = real_ctx(self, *a, **k); ctx.route("**/msgsndr/location-a/media/**", play); return ctx
    p.Browser.new_context = new_context
