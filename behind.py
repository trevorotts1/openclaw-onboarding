"""behind.py <onboarding checkout> <999 checkout> <from commit>: every 999 file whose bytes are an OLDER version of an
onboarding file that changed between <from commit> and HEAD. This is what a sync has not brought in.
Then, for a person to read: files 999 keeps in its own words whose onboarding side changed."""
import subprocess, sys
onb, nine, base = sys.argv[1:]
git = lambda repo, *a: subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True, text=True).stdout
now = {}
for row in git(onb, "ls-tree", "-r", "HEAD").splitlines():
    meta, path = row.split("\t", 1); now[path] = meta.split()[2]
old = {}
for row in git(onb, "log", "-m", "--raw", "--no-renames", "--no-abbrev", "--format=", f"{base}..HEAD").splitlines():
    meta, path = row.split("\t", 1); was = meta.split()[2]
    if was.strip("0") and was != now.get(path): old.setdefault(was, set()).add(path)
current, found = set(now.values()), 0
for row in git(nine, "ls-tree", "-r", "HEAD").splitlines():
    meta, path = row.split("\t", 1); blob = meta.split()[2]
    # the same file name is asked for, so two unrelated small files (an empty __init__.py) are not taken for a copy
    src = [p for p in old.get(blob, ()) if p.rsplit("/", 1)[-1] == path.rsplit("/", 1)[-1]]
    if src and blob not in current: found += 1; print(f"BEHIND {path}  <-  {', '.join(sorted(src))}")
print(f"{found} file(s) of 999 are an older copy of an onboarding file"); 
HOME = {"06-ghl-install-pages": "ghl-install-pages", "44-convert-and-flow-operator": "convert-and-flow-operator",
        "49-signature-funnel": "signature-funnel", "50-email-engine": "email-engine", "71-blackceo-signature-page": "blackceo-signature-page",
        "78-signature-product-selection": "signature-product-selection", "79-signature-order-form": "signature-order-form",
        "80-signature-upsell": "signature-upsell", "81-signature-downsell": "signature-downsell",
        "82-signature-thank-you": "signature-thank-you", "83-black-friday-launcher": "black-friday-launcher"}
here = {r.split("\t", 1)[1]: r.split()[2] for r in git(nine, "ls-tree", "-r", "HEAD").splitlines()}
for path in git(onb, "diff", "--name-only", base, "HEAD").splitlines():
    top, _, rest = path.partition("/")
    dest = f".claude/skills/{HOME[top]}/{rest}" if top in HOME else path if top == "shared-utils" else None
    if dest in here and path in now and here[dest] != now[path]: print(f"OWN WORDS {dest}  (onboarding changed {path})")
