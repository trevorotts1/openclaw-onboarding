"""Run the saved quiz page's own adding-up script with Node, for F63-A5 and F63-A7."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

DATA_RE = re.compile(r'<script type="application/json" id="ufa-quiz-data">(.*?)</script>', re.S)
LOGIC_RE = re.compile(r"<script>\n((?:\(function \(\) \{).*?\}\)\(\);)\n</script>", re.S)


def scripts_from(code):
    data = DATA_RE.search(code)
    logic = LOGIC_RE.findall(code)
    if data is None or len(logic) != 1:
        raise AssertionError("the saved page does not carry one answer table and one adding-up script")
    return data.group(1), logic[0]


def run_paths_with_node(code, paths, which=shutil.which):
    """Play every path through the saved page's own script in Node; None (after printing) when Node is missing."""
    if which("node") is None:
        print("script not run")
        return None
    data_json, logic = scripts_from(code)
    node_code = (
        "globalThis.__UFA_QUIZ_DATA__ = JSON.parse(" + json.dumps(data_json) + ");\n"
        + logic + "\n"
        + "const paths = " + json.dumps(paths) + ";\n"
        + "const out = paths.map(p => { const k = globalThis.UFAQuiz.resolve(p);"
          " return {key: k, link: globalThis.UFAQuiz.linkFor(k)}; });\n"
        + "console.log(JSON.stringify(out));\n")
    done = subprocess.run(["node", "-e", node_code], capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise AssertionError("node failed: " + (done.stderr or done.stdout)[:500])
    return json.loads(done.stdout)
