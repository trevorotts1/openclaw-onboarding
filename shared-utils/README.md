# OpenClaw Shared Utilities

Common utility modules that can be imported by all OpenClaw skills.

## Available Modules

### api_key_utils.py

Unified API key detection and retrieval from multiple sources.

**Features:**
- Checks multiple env file locations in priority order
- Fuzzy name matching for common services
- Context-aware key lookup
- Security-conscious (masks keys in debug output)

**Sources checked (in order of priority):**
1. Environment variables (os.environ)
2. ~/.openclaw/.env
3. ~/clawd/secrets/.env
4. ~/.clawdbot/.env

**Usage:**

```python
from shared_utils.api_key_utils import find_api_key, get_api_key

# Find a key with fuzzy matching
openai_key = find_api_key("openai")

# Get a specific key by exact name
api_key = get_api_key("OPENAI_API_KEY")

# Find all keys for a service
aws_keys = find_all_keys_for_service("aws")
# Returns: {"AWS_ACCESS_KEY_ID": "...", "AWS_SECRET_ACCESS_KEY": "..."}

# Check if a key exists
if check_key_exists("SLACK_BOT_TOKEN"):
    print("Slack is configured")

# Find where a key is stored
source = get_key_source("OPENAI_API_KEY")
# Returns: "environment", "~/.openclaw/.env", etc.

# List all available keys (names only, for security)
available = list_all_available_keys()
```

**Supported services for fuzzy matching:**
- openai, anthropic, google, gemini
- github, slack, telegram
- stripe, twilio, sendgrid, mailgun
- notion, airtable, supabase, mongodb, redis
- aws, azure
- moonshot, kimi, minimax, deepseek
- perplexity, tavily, context7, rtrvr, kie
- n8n, ghl (GoHighLevel), convertflow, zoom
- nounproject, agentmail, toggl, linear
- asana, trello, jira, clickup

**Adding to a skill:**

1. Copy the import statement to your skill's Python script:
```python
import sys
sys.path.insert(0, '/path/to/openclaw-onboarding/shared-utils')
from api_key_utils import find_api_key, get_api_key
```

2. Or use relative imports if your skill is in the same repo:
```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent / 'shared-utils'))
from api_key_utils import find_api_key
```

## Version History

**1.0.0** (March 13, 2026)
- Initial release
- API key detection from 4 sources
- Fuzzy matching for 30+ services
- Security-conscious design

### kie_prompt_enforcer.py

The ONE Python enforcer of KIE prompt rule 12 (owner order 2026-10-05). A descriptive KIE prompt (image prompt,
video prompt, music style) is 95 to 100 percent of the model's maxLength, hard floor 80 percent, hard ceiling 100
percent; verbatim fields (TTS script, user lyrics) are exempt from the floor. The numbers come from Skill 74
`kie_live_adapter.py prompt-budget --check` (live schema, registry fallback); this module only runs that command.

```python
import kie_prompt_enforcer as K
v = K.check("gpt-image-2-6/sunburst-text-to-image", prompt)        # ok, status, chars, add, cut, message
K.require(model, prompt)                                           # raises PromptBudgetError naming the chars to add or cut
K.rewrite_to_band(model, prompt, rewriter)                         # up to 3 automatic rewrites, then PromptBudgetEscalation
K.budget_for(model)                                                # {max, floor, target_min} for sizing a prompt
```

Every gate listed in `kie_prompt_gates.json` imports it and keeps no band of its own;
`tests/unit/kie-prompt-enforcer-and-gates.test.py` fails if one stops or a separate hard-coded band returns.

### safe_http.py

A request that carries a key (in a header, the body or the address) never follows a redirect, because the tool would send
the same key on to the new address. `safe_http.py` is the one opener for Python's `urllib`. It takes what
`urllib.request.urlopen` takes (`request`, `timeout=`, `context=`) and gives back the same answer and the same errors.

| Call | On a redirect |
|------|---------------|
| `open_keyed(request, timeout=30)` | refused: `urllib.error.HTTPError` with the 3xx code and a plain sentence. The second address gets nothing. |
| `open_download(request, timeout=30)` | only for a file that lies behind a redirect. Followed for GET, without the key (only User-Agent, Accept and Range go on), only to https and only to a public address. |

Put this function in the file that sends and take the opener once at the top of the file. It finds `shared-utils` the way
the other helpers are found. On a box whose `shared-utils` is older it does the same in short: the skill keeps working and
the key still goes nowhere else, only the look at the new address (https and public) is missing there. A file in
`shared-utils/` that already imports its neighbours by name may write `from safe_http import open_keyed` instead, but not
`fleet_preflight.py` and `embedding_health.py`: `update-skills.sh` also fetches those two without the rest.

```python
def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed        # then: with _open_keyed(req, timeout=15) as resp:
```

Everything else has the switch built in, so it needs no file of ours:

| Sender | Refuse a redirect with |
|--------|------------------------|
| `requests` | `session.max_redirects = 0` on the `requests.Session` (raises `TooManyRedirects`). Not `allow_redirects=False`: a 3xx answer then counts as `ok`. |
| Google's `AuthorizedSession` | the same line on it, and on the session of its token call: `AuthorizedSession(creds, auth_request=Request(session))` |
| `curl` | `--location --max-redirs 0`, in a config file `location` and `max-redirs = 0` (exit code 47). Without them a 3xx answer is exit code 0. |
| `fetch` in a browser page or Node | `redirect: 'error'` |
| `fetch` in a Cloudflare Worker | `redirect: 'manual'`, then treat a 3xx status as an error. `'error'` fails every call when the Worker's compatibility date is before 2026-12-22. |
| `google-genai` | `types.HttpOptions(client_args={"follow_redirects": False})` |
| `openai` | `http_client=openai.DefaultHttpxClient(follow_redirects=False)` |

`tests/unit/safe-http.test.py` proves the Python calls, this function, `requests`, `curl` and `fetch` (in Node) on two
local servers. A test that replaces `urllib.request.urlopen` has to replace `_open_keyed` in the sending file instead.
