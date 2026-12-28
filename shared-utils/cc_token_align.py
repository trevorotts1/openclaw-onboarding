#!/usr/bin/env python3
"""Keep the agent-side copies of MC_API_TOKEN / WEBHOOK_SECRET equal to the
Command Center's .env.local, which is the source.

Values are read and compared inside this process only: never argv, never output.

  adopt   <.env.local> <agent file>...   fill a code .env.local lacks from the agents
  realign <.env.local> <agent file>...   replace a differing value on an existing line
  split   <.env.local> <agent file>...   exit 1 and name the lines that differ
  guard-file <before> <after> <.env.local>  exit 0 if realign explains every change
  guard-env  <KEY> <.env.local>             exit 0 if the live value is .env.local's
"""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from service_env import encode_assignment, read_env  # noqa: E402

KEYS = ("MC_API_TOKEN", "WEBHOOK_SECRET")
# A value outside this set cannot be put on a line without changing how it reads.
_SAFE = re.compile(rb"[A-Za-z0-9_.~+/=:@%,-]+\Z")
_LINE = re.compile(
    rb"""([ \t]*(?:export[ \t]+)?(MC_API_TOKEN|WEBHOOK_SECRET)[ \t]*=[ \t]*)"""
    rb"""(?:(["'])(.*?)\3|((?:[^ \t\r\n#"'][^ \t\r\n]*)?))(.*)""", re.S)


def parts(line):
    """(head, key, value, tail) of a code line, or None. head+value+tail == line."""
    match = _LINE.match(line)
    if not match:
        return None
    head, key, quote, quoted, bare, tail = match.groups()
    if quote:
        return head + quote, key.decode(), quoted, quote + tail
    return head, key.decode(), bare, tail


def source(envf):
    values = read_env(envf)
    return {key: values[key].encode() for key in KEYS if values.get(key)}


def read(path):
    with open(path, "rb") as handle:
        return handle.read()


def write(path, data):
    """Atomic, mode 600, owner and group kept where the system allows."""
    path = os.path.realpath(path)
    before = os.stat(path)
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".cc-token-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            for uid in (before.st_uid, -1):
                try:
                    os.fchown(out.fileno(), uid, before.st_gid)
                    break
                except PermissionError:
                    pass
            os.fchmod(out.fileno(), 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def label(path):
    return os.path.basename(os.path.dirname(path)) + "/" + os.path.basename(path)


def held(path):
    """(line index, parts) of every non-empty code line in an agent file."""
    if not os.path.isfile(path):
        return [], []
    lines = read(path).splitlines(keepends=True)
    return lines, [(i, p) for i, p in enumerate(map(parts, lines)) if p and p[2]]


def realign(envf, files):
    want = source(envf)
    for path in files:
        lines, found = held(path)
        status = {}
        for index, (head, key, value, tail) in found:
            if key not in want:
                continue
            if value == want[key]:
                status.setdefault(key, "already-equal")
            elif _SAFE.match(want[key]):
                lines[index] = head + want[key] + tail
                status[key] = "realigned(to-cc-.env.local)"
            else:
                status[key] = "not-realigned(unsupported-value)"
        if "realigned(to-cc-.env.local)" in status.values():
            write(path, b"".join(lines))
        for key, state in sorted(status.items()):
            print(f"{key} {label(path)}: {state}")
    return 0


def adopt(envf, files):
    """All copies of a missing code must agree; otherwise nothing at all is written."""
    have, found, problems = source(envf), {}, []
    for path in dict.fromkeys(map(os.path.realpath, files)):
        try:
            lines = held(path)[1]
        except OSError:
            problems.append(f"cannot read {path}")
            continue
        for _, (_, key, value, _) in lines:
            if key not in have:
                found.setdefault(key, {}).setdefault(value, []).append(path)
    for key, values in sorted(found.items()):
        where = ", ".join(dict.fromkeys(p for paths in values.values() for p in paths))
        if len(values) > 1:
            problems.append(f"{key} differs between {where}")
        elif b"$" in next(iter(values)):
            problems.append(f"{key} is a reference, not a value, in {where}")
    if problems:
        print("; ".join(problems))
        return 1
    if not found:
        return 0
    placeholder = re.compile(rb"[ \t]*#?[ \t]*(" + "|".join(found).encode() + rb")=")
    kept = b"".join(l for l in read(envf).splitlines(keepends=True) if not placeholder.match(l))
    if kept and not kept.endswith(b"\n"):
        kept += b"\n"
    for key, values in found.items():
        kept += encode_assignment(key, next(iter(values)).decode()).encode() + b"\n"
    write(envf, kept)
    for key, values in found.items():
        print(f"{key} .env.local: adopted(from {', '.join(next(iter(values.values())))})")
    return 0


def split(envf, files):
    want = source(envf)
    differ = sorted({f"{p[1]} {label(path)}" for path in files for _, p in held(path)[1]
                     if p[1] in want and p[2] != want[p[1]]})
    print(", ".join(differ), end="")
    return 1 if differ else 0


def env_local(given):
    """The given .env.local, else the one in the folder cc_paths resolves."""
    if given:
        return given
    from cc_paths import cc_dir
    home = os.environ.get("PREFLIGHT_HOME")
    found = os.environ.get("CC_APP_DIR") or cc_dir(os.path.join(home, ".openclaw") if home else None)
    folder = str(found) if found else os.path.join(os.path.expanduser("~"), "projects", "mission-control")
    return os.path.join(folder, ".env.local")


def guard_file(before, after, envf):
    want = source(env_local(envf))
    old, new = (read(p).splitlines(keepends=True) for p in (before, after))
    if len(old) != len(new):
        return 1
    for a, b in zip(old, new):
        if a == b:
            continue
        x, y = parts(a), parts(b)
        if not (x and y and x[2] and (x[0], x[1], x[3]) == (y[0], y[1], y[3]) and y[2] == want.get(y[1])):
            return 1
    return 0


def guard_env(key, envf):
    live = os.environ.get(key, "").encode()
    return 0 if key in KEYS and live and live == source(env_local(envf)).get(key) else 1


def main(argv):
    try:
        mode, rest = argv[0], argv[1:]
        if mode in ("adopt", "realign", "split"):
            return {"adopt": adopt, "realign": realign, "split": split}[mode](rest[0], rest[1:])
        return {"guard-file": guard_file, "guard-env": guard_env}[mode](*rest)
    except Exception as error:  # a traceback could carry a line of a secrets file
        print(f"cc_token_align: {type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
