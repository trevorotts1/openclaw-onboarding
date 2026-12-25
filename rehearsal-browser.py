# rehearsal only (the test Python's sitecustomize): the company's own pictures come from their files instead of the web
import os, sys
MEDIA = "msgsndr/fixture-location/media/"


def picture(url):
    with open(os.path.expanduser("~/company-pictures/" + os.path.basename(url.split("?")[0])), "rb") as file:
        return file.read()


class Find:
    def find_spec(self, name, path=None, target=None):
        if name != "playwright.sync_api":
            return None
        sys.meta_path.remove(self)
        import importlib
        api = importlib.import_module(name)
        goto, get = api.Page.goto, api.APIRequestContext.get

        def new_goto(self, *a, **k):
            self.route("**/" + MEDIA + "**", lambda r: r.fulfill(status=200, content_type="image/jpeg", body=picture(r.request.url)))
            return goto(self, *a, **k)

        class Own:
            ok, status = True, 200
            def __init__(self, url): self.url = url
            def body(self): return picture(self.url)
        api.Page.goto = new_goto
        api.APIRequestContext.get = lambda self, url, **k: Own(url) if MEDIA in url else get(self, url, **k)
        return api.__spec__


sys.meta_path.insert(0, Find())
