#!/usr/bin/env python3
"""
AI Provider Interface
Handles connections to various AI video generation services.
"""

import os
import time
import json
import math
import re
import subprocess
import sys
import tempfile
import importlib.util
import shutil
import requests
from pathlib import Path
from typing import Optional, Dict, Any


# KIE.ai: every upload, createTask, poll and download goes through Skill 74's CLI (the one KIE path).
# Skill 25 keeps its own policy (model from Skill 67, which models it maps, output path) and reads the
# per-model input facts and prices from Skill 74's one model list; it has no KIE HTTP client of its own
# and if Skill 74 is missing it fails with a clear error (no second client).
KIE_UPLOAD_PATH = 'video-creator/inputs'  # no leading/trailing slash (KIE requirement)
KIE_AUTH_CODES = (401, 403)
KIE_POLL_DEADLINE = 900  # seconds; video jobs are slow
KIE_VIDEO_SKILL = '67-kie-video'
KIE_ADAPTER_SKILL = '74-kie-live-adapter'
# Skill 74 owns the KIE model facts: ids, input fields, types, allowed values, limits and prices
# (74-kie-live-adapter/references/kie-model-registry.json; KIE_LIVE_REGISTRY overrides the path the
# way Skill 74 reads it). Skill 25 keeps only its policy: which models it maps, and the rules its own
# docs pin that the registry snapshot does not state.
KIE_HAPPYWAN = 'happywan/video'  # owner order 2026-12-29: replaces Gemini Omni; 480P by default, 720P at most
_KIE_GEMINI_OMNI = re.compile(r'gemini[-_ ]?omni', re.I)
KIE_I2V_MODELS = (
    'wan/3-0-video', 'wan/3-0-video-prime', 'wan/2-7-image-to-video', 'minimax-h3/image-to-video',
    'kling/v2-5-turbo-image-to-video-pro', 'kling-3.0-omni/image-to-video', 'kling-3.0/video',
    'pixverse-v6/image-to-video', 'happyhorse-1-1/image-to-video', 'happyhorse/image-to-video',
    KIE_HAPPYWAN, 'veo-3-1', 'veo3_lite',
)
_KIE_MODEL_ALIASES = {'veo3_lite': 'veo-3-1'}  # Skill 67 id for Skill 74's veo-3-1 (Veo 3.1 Lite)
_KIE_I2V_IMAGE_KEYS = ('first_frame_url', 'image_url', 'image_urls')
# Rules Skill 25 pins from its own docs that Skill 74's registry snapshot does not state.
KIE_INPUT_POLICY = {
    'wan/3-0-video': {'fields': {'duration': {'kind': 'int', 'min': 2, 'max': 30, 'also': (-1,)}}},
    'wan/3-0-video-prime': {'fields': {'duration': {'kind': 'int', 'min': 2, 'max': 30, 'also': (-1,)}}},
    KIE_HAPPYWAN: {'fields': {'duration': {'kind': 'int', 'min': 2, 'max': 45},
                              'resolution': {'kind': 'enum', 'values': ['480P', '720P']}}},
    'kling-3.0/video': {'required': ['sound', 'aspect_ratio', 'mode', 'multi_shots', 'multi_prompt']},
}


def _kie_registry_path() -> Optional[Path]:
    """Skill 74's one model list (74-kie-live-adapter/references/kie-model-registry.json)."""
    override = os.environ.get('KIE_LIVE_REGISTRY')
    if override:
        path = Path(override)
        return path if path.is_file() else None
    roots = list(Path(__file__).resolve().parents)
    skills_env = os.environ.get('OPENCLAW_SKILLS_DIR')
    if skills_env:
        roots.append(Path(skills_env))
    roots += [Path.home() / '.openclaw' / 'skills', Path('/data/.openclaw/skills')]
    for root in roots:
        path = root / KIE_ADAPTER_SKILL / 'references' / 'kie-model-registry.json'
        if path.is_file():
            return path
    return None


def _kie_registry_models() -> Dict[str, dict]:
    path = _kie_registry_path()
    if path is None:
        return {}
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {m['id']: m for m in doc.get('models') or [] if isinstance(m, dict) and m.get('id')}


_KIE_MODELS = _kie_registry_models()


def _kie_field_spec(key: str, field: dict) -> Optional[dict]:
    """Skill 25's input rule for one Skill 74 field, derived from its type, enum and bounds."""
    kind, enum = field.get('type'), field.get('enum')
    if key == 'duration':
        if kind in ('integer', 'number') and (kind == 'integer' or field.get('multipleOf') == 1):
            if isinstance(enum, list) and enum:
                values = [int(v) for v in enum]
                if (len(values) > 1 and values == list(range(values[0], values[-1] + 1))
                        and field.get('minimum') == values[0] and field.get('maximum') == values[-1]):
                    return {'kind': 'int', 'min': values[0], 'max': values[-1]}
                return {'kind': 'intenum', 'values': values}
            return {'kind': 'int', 'min': field.get('minimum'), 'max': field.get('maximum')}
        if kind == 'string' and isinstance(enum, list) and all(str(v).lstrip('-').isdigit() for v in enum):
            return {'kind': 'numstr', 'values': [str(v) for v in enum]}
        return None
    if key == 'seed':
        if kind == 'integer' and 'minimum' in field and 'maximum' in field:
            return {'kind': 'int', 'min': field['minimum'], 'max': field['maximum']}
        return None
    if kind == 'string' and isinstance(enum, list) and enum:
        return {'kind': 'enum', 'values': list(enum)}
    return None


def _kie_tables():
    """(image-field table, input-spec table) derived from Skill 74's one model list."""
    image_fields, specs = {}, {}
    for model in KIE_I2V_MODELS:
        record = _KIE_MODELS.get(_KIE_MODEL_ALIASES.get(model, model))
        if not record:
            continue  # Skill 74 does not list it, so Skill 25 keeps no local copy of it
        fields = record.get('input_fields') or {}
        image_key = next((k for k in _KIE_I2V_IMAGE_KEYS if k in fields), None)
        if image_key is None:
            continue
        image_fields[model] = (image_key, 'str' if fields[image_key].get('type') == 'string' else 'list')
        spec_fields = {}
        for key in ('duration', 'resolution', 'quality', 'aspect_ratio', 'seed', 'mode'):
            if key in fields:
                rule = _kie_field_spec(key, fields[key])
                if rule is not None:
                    spec_fields[key] = rule
        policy = KIE_INPUT_POLICY.get(model, {})
        spec_fields.update(policy.get('fields', {}))
        spec = {'fields': spec_fields}
        if 'quality' in fields and 'resolution' not in fields:  # pixverse calls resolution "quality"
            spec['rename'] = {'resolution': 'quality'}
        required = policy.get('required')
        if required is None:
            required = [k for k in record.get('required_inputs') or []
                        if k not in ('prompt', 'duration', image_key)]
        if required:
            spec['required'] = list(required)
        specs[model] = spec
    return image_fields, specs


KIE_I2V_IMAGE_FIELD, KIE_INPUT_SPECS = _kie_tables()


def kie_model_price(model: str) -> Optional[dict]:
    """Skill 74's registry price record (price_units) for a KIE model, or None.

    Skill 25 keeps no price table; Skill 74's own price/preflight stays the paid-request authority."""
    record = _KIE_MODELS.get(_KIE_MODEL_ALIASES.get(model, model))
    return (record or {}).get('price_units')


class KieAPIError(RuntimeError):
    """KIE returned a non-200 body `code` (HTTP 200 does not mean success)."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


# Per-model input TYPES and allowed values: derived above from Skill 74's one model list
# (KIE_INPUT_SPECS), never kept as a second table here.

# Video ids KIE no longer sells (Seedance, Runway, Veo 3.1 Quality and Fast). Seedream is an image model.
_KIE_RETIRED = re.compile(r'(bytedance/(seedance|v\d).*|seedance.*|runway.*|veo-?3([_-]fast)?)', re.I)


def _kie_current_model(model):
    """A saved Gemini Omni model name runs as HappyWan, and says so."""
    if _KIE_GEMINI_OMNI.search(str(model)):
        print(f"   {model} is no longer used; this run uses {KIE_HAPPYWAN} instead.")
        return KIE_HAPPYWAN
    return model


def _kie_refuse_retired(model):
    if _KIE_RETIRED.fullmatch(str(model).strip()):
        raise ValueError(f"KIE no longer sells model '{model}', so nothing was sent. Use a model KIE still sells, "
                         "for example veo-3-1 (Veo 3.1 Lite), minimax-h3/image-to-video or wan/3-0-video, or omit --model.")


def _kie_number(value):
    """Parse int/float/numeric string to a number, rejecting bool and junk. Returns None if not numeric."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            try:
                return float(value.strip())
            except ValueError:
                return None
    return None


def _kie_coerce(model, key, value, spec):
    """Coerce one value to the documented type, or raise ValueError naming the allowed values."""
    kind = spec['kind']
    lo, hi = spec.get('min'), spec.get('max')
    also = tuple(spec.get('also', ()))

    def bad(allowed):
        return ValueError(f"KIE model {model}: {key}={value!r} is not valid; allowed: {allowed}")

    if kind == 'enum':
        for allowed in spec['values']:
            if isinstance(value, str) and value.strip().lower() == allowed.lower():
                return allowed
        raise bad('one of ' + ', '.join(spec['values']))
    num = _kie_number(value)
    if kind == 'intenum':  # documented integer enum, sent as an integer
        if num is not None and float(num) == int(num) and int(num) in spec['values']:
            return int(num)
        raise bad('one of ' + ', '.join(str(v) for v in spec['values']))
    if kind == 'numstr':  # documented as a string enum of numbers, for example "5"
        if num is not None and float(num) == int(num) and str(int(num)) in spec['values']:
            return str(int(num))
        raise bad('one of ' + ', '.join(spec['values']) + ' (sent as a string)')
    rng = ('' if lo is None else f"{'integer ' if kind == 'int' else ''}{lo} to {hi}") + \
          (' or ' + ', '.join(str(a) for a in also) if also else '')
    if num is None or (kind == 'int' and float(num) != int(num)):
        raise bad(rng or 'an integer')
    num = int(num) if kind == 'int' else num
    if num in also:
        return num
    if (lo is not None and num < lo) or (hi is not None and num > hi):
        raise bad(rng)
    return num


def kie_validate_input(model, payload, provided_by_caller=()):
    """Rename, coerce, and check the createTask input for a mapped model, in place. No-op for other models.

    `provided_by_caller` names inputs that will be added later (the image field)."""
    spec = KIE_INPUT_SPECS.get(model)
    if not spec:
        return payload
    for old, new in spec.get('rename', {}).items():
        if old not in payload:
            continue
        if new in payload and str(payload[new]).lower() != str(payload[old]).lower():
            raise ValueError(f"KIE model {model} uses '{new}' instead of '{old}': got {old}={payload[old]!r} "
                             f"and {new}={payload[new]!r}. Give only one (the model's own key is '{new}').")
        value = payload.pop(old)  # never send the option under the name the model does not have
        payload.setdefault(new, value)
    for key, value in list(payload.items()):
        field_spec = spec['fields'].get(key)
        if field_spec is not None and value is not None:
            payload[key] = _kie_coerce(model, key, value, field_spec)
    missing = [r for r in spec.get('required', []) if r not in payload and r not in provided_by_caller]
    if missing:
        hints = {k: v for k, v in spec['fields'].items() if k in missing}
        allowed = '; '.join(f"{k}: {v.get('values')}" for k, v in hints.items() if v.get('values'))
        raise ValueError(
            f"KIE model {model} requires {', '.join(missing)} (documented required inputs). Supply them with "
            "input_extra (CLI --input-extra '{\"key\": value}')" + (f"; allowed values: {allowed}" if allowed else ''))
    return payload


def _skills_dirs():
    """Skill roots to search for sibling skills / shared-utils.

    The directory two levels above this file is the skills dir for both the
    numbered source (<skills>/25-video-creator/scripts) and the runtime copy
    (<skills>/video-creator/scripts). Well-known box paths are the fallback.
    """
    dirs = [Path(__file__).resolve().parents[2],
            Path.home() / '.openclaw' / 'skills',
            Path('/data/.openclaw/skills')]
    return [d for i, d in enumerate(dirs) if d not in dirs[:i]]


def _resolve_kie_key() -> Optional[str]:
    """KIE key via the shared canon (shared-utils/key_resolver.py), else env."""
    for skills in _skills_dirs():
        shared = skills / 'shared-utils'
        if (shared / 'key_resolver.py').is_file():
            if str(shared) not in sys.path:
                sys.path.append(str(shared))
            try:
                from key_resolver import resolve_key
                key = resolve_key('kie')
                if key:
                    return key
            except Exception:
                pass
            break
    return os.getenv('KIE_API_KEY') or os.getenv('KIEAI_API_KEY')


def _find_kie_video_skill() -> Optional[Path]:
    for skills in _skills_dirs():
        root = skills / KIE_VIDEO_SKILL
        if (root / 'scripts' / 'select_video_model.py').is_file() and (root / 'models.json').is_file():
            return root
    return None


def _find_kie_adapter() -> Optional[Path]:
    """Skill 74's CLI, resolved the same way Skill 67 is (sibling skill directory)."""
    for skills in _skills_dirs():
        script = skills / KIE_ADAPTER_SKILL / 'scripts' / 'kie_live_adapter.py'
        if script.is_file():
            return script
    return None


def kie74(command, *args, api_key=None, request=None, timeout=300):
    """Run `kie_live_adapter.py <command> --mode active --json ...` and return its JSON result.

    The key travels in the child's environment, never on the command line. `request` (a dict) is written to a
    temp file and passed as --request. Raises RuntimeError if Skill 74 is not installed or prints no JSON."""
    script = _find_kie_adapter()
    if script is None:
        raise RuntimeError(
            f"Skill {KIE_ADAPTER_SKILL} (the single KIE transport) is not installed, so no KIE call can be made. "
            "Install/update it (run update-skills.sh). Skill 25 has no KIE client of its own and does not "
            "fall back to one.")
    env = dict(os.environ)
    if api_key:
        env['KIE_API_KEY'] = api_key
    with tempfile.TemporaryDirectory(prefix='kie74-') as work:
        cmd = [sys.executable, str(script), command, '--mode', 'active', '--json', *map(str, args)]
        if request is not None:
            req_file = Path(work) / 'request.json'
            req_file.write_text(json.dumps(request), encoding='utf-8')
            cmd += ['--request', str(req_file)]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Skill {KIE_ADAPTER_SKILL} {command} did not finish within {timeout}s") from exc
    try:
        return json.loads(done.stdout)
    except ValueError:
        raise RuntimeError(f"Skill {KIE_ADAPTER_SKILL} {command} returned no JSON (exit {done.returncode}): "
                           f"{(done.stderr or done.stdout).strip()[:300]}") from None


def select_kie_video_model(task: str, duration=None) -> str:
    """Ask Skill 67's selector for the model id. Never guesses a model."""
    root = _find_kie_video_skill()
    if root is None:
        raise RuntimeError(
            f"Skill {KIE_VIDEO_SKILL} (KIE Video) is not installed, so no KIE video model can be "
            "chosen. Install/update it (run update-skills.sh), or pass an explicit KIE model id "
            "(--model <id>, e.g. one listed by Skill 74: kie_live_adapter.py discover)."
        )
    spec = importlib.util.spec_from_file_location('kie67_select_video_model',
                                                  root / 'scripts' / 'select_video_model.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    request = f"{task} {int(duration)} seconds" if duration else task
    choice = module.select(request)
    if not choice.get('valid') or not choice.get('selected_model_id'):
        raise RuntimeError(f"Skill {KIE_VIDEO_SKILL} could not select a model for '{request}': "
                           f"{choice.get('reason')}")
    return choice['selected_model_id']


def _kie_resolution(model: str, resolution: Optional[str]) -> Optional[str]:
    """Use Skill 67's registry spelling for the model (e.g. 1080p -> 1080P)."""
    if not resolution:
        return None
    root = _find_kie_video_skill()
    if root is None:
        return resolution
    with open(root / 'models.json', encoding='utf-8') as fh:
        entry = next((m for m in json.load(fh)['models'] if m['canonical_model_id'] == model), None)
    if entry is None or not entry.get('resolutions'):
        return resolution
    for allowed in entry['resolutions']:
        if allowed.lower() == resolution.lower():
            return allowed
    raise ValueError(f"Resolution '{resolution}' is not supported by KIE model {model} "
                     f"(supported: {', '.join(entry['resolutions'])})")


class AIProvider:
    """Unified interface for AI video generation providers."""
    
    def __init__(self, provider_name: str, config: Dict[str, Any]):
        """
        Initialize AI provider.
        
        Args:
            provider_name: Name of provider (kieai, runway, pika, etc.)
            config: Configuration dict with API keys and endpoints
        """
        self.provider = provider_name.lower()
        self.config = config.get(provider_name, {})

        # API key policy:
        # - KIE.ai uses KIE_API_KEY (preferred). KIEAI_API_KEY is accepted as a fallback.
        # - Other providers use {PROVIDER}_API_KEY (for example RUNWAY_API_KEY).
        self.api_key = self.config.get('api_key')
        if not self.api_key:
            if self.provider == 'kieai':
                self.api_key = _resolve_kie_key()
            else:
                self.api_key = os.getenv(f'{provider_name.upper()}_API_KEY')

        # kieai has no endpoint here: Skill 74 owns the KIE API host (an old 'endpoint' config key is ignored).
        self.endpoint = self.config.get('endpoint', self._default_endpoint())
        
    def _default_endpoint(self) -> str:
        """Get default endpoint for provider."""
        endpoints = {
            'kieai': None,
            'runway': 'https://api.runwayml.com/v1',
            'pika': 'https://api.pika.art/v1',
            'stability': 'https://api.stability.ai/v2beta',
            'mock': None
        }
        return endpoints.get(self.provider)
    
    def generate_video(self, prompt: str, duration: int = 5, 
                       resolution: str = "1080p", style: str = "cinematic",
                       output: Optional[Path] = None, **kwargs) -> Path:
        """
        Generate video from text prompt.
        
        Args:
            prompt: Text description
            duration: Video length in seconds
            resolution: Output resolution
            style: Visual style
            output: Output file path
            **kwargs: Additional provider-specific options
            
        Returns:
            Path to generated video
        """
        if self.provider != 'kieai':
            if str(resolution).lower() not in ('720p', '1080p', '4k'):
                raise ValueError(f"Provider '{self.provider}' does not support resolution {resolution!r} "
                                 "(supported: 720p, 1080p, 4k)")
            resolution = str(resolution).lower()
            unsupported_options = [
                option for option in ('seed', 'negative_prompt', 'model', 'input_extra')
                if kwargs.get(option) is not None
            ]
            if unsupported_options:
                option_list = ', '.join(f"--{option.replace('_', '-')}" for option in unsupported_options)
                raise ValueError(
                    f"Provider '{self.provider}' does not support: {option_list}"
                )

        if self.provider == 'kieai':
            return self._generate_kieai(prompt, duration, resolution, style, output, **kwargs)
        elif self.provider == 'runway':
            return self._generate_runway(prompt, duration, resolution, style, output, **kwargs)
        elif self.provider == 'pika':
            return self._generate_pika(prompt, duration, resolution, style, output, **kwargs)
        elif self.provider == 'mock':
            return self._generate_mock(prompt, duration, resolution, style, output, **kwargs)
        else:
            raise ValueError(f"Unknown provider: {self.provider}")
    
    def _check_prompt_budget(self, prompt: str, model: Optional[str]) -> None:
        """KIE prompt rule 12 (owner order 2026-10-05) before any submit: a descriptive video prompt is
        95 to 100 percent of the model maxLength, never below 80 percent, never above 100 percent. The
        shared enforcer (shared-utils/kie_prompt_enforcer.py, Skill 74 prompt-budget) holds the numbers.
        No model id means no known limit: UNKNOWN, no floor, nothing to enforce."""
        if not model:
            print("   Prompt budget: UNKNOWN (no model id given), no floor enforced")
            return
        here = Path(__file__).resolve()
        envd = os.environ.get("OPENCLAW_SKILLS_DIR")
        dirs = [p / "shared-utils" for p in here.parents]
        dirs += ([Path(envd) / "shared-utils"] if envd else []) + [
            Path.home() / ".openclaw" / "skills" / "shared-utils", Path("/data/.openclaw/skills/shared-utils")]
        for d in dirs:
            if (d / "kie_prompt_enforcer.py").is_file():
                import sys
                sys.path.insert(0, str(d))
                break
        else:
            raise RuntimeError("shared-utils/kie_prompt_enforcer.py not found; install or update the onboarding skills")
        import kie_prompt_enforcer
        verdict = kie_prompt_enforcer.require(model, prompt)  # raises ValueError naming the chars to add or cut
        for w in verdict["warnings"]:
            print(f"   Prompt budget: {w}")

    def _generate_kieai(self, prompt, duration, resolution, style, output, **kwargs):
        """Text-to-video through Skill 74, the single KIE transport."""
        self._require_kie_key()
        model = _kie_current_model(kwargs.get('model') or select_kie_video_model('text to video', duration))
        payload = {'prompt': prompt, 'duration': duration}
        self._kie_common_input(payload, model, resolution, kwargs)
        return self._kie_run(model, payload, output, kwargs)

    def _image_to_video_kieai(self, image_path, prompt, duration, **kwargs):
        """Image-to-video: upload the local image, then createTask with its URL."""
        self._require_kie_key()
        image_path = Path(image_path)
        asked = kwargs.get('model') or select_kie_video_model('image to video', duration)
        model = _kie_current_model(asked)
        _kie_refuse_retired(model)
        override = kwargs.get('image_field') if model == asked else None  # a Gemini Omni field name is not HappyWan's
        if override:
            kind = {'string': 'str', 'array': 'list'}.get(kwargs.get('image_field_type'))
            field = override
            if kind is None:
                if model in KIE_I2V_IMAGE_FIELD and KIE_I2V_IMAGE_FIELD[model][0] == override:
                    kind = KIE_I2V_IMAGE_FIELD[model][1]
                else:
                    raise ValueError(
                        f"image_field '{override}' needs an explicit type: pass --image-field-type string|array "
                        "(image_field_type='string'|'array' in code); the type is never guessed from the name.")
        elif model in KIE_I2V_IMAGE_FIELD:
            field, kind = KIE_I2V_IMAGE_FIELD[model]
        else:
            raise RuntimeError(
                f"Image field for KIE model '{model}' is not established (Skill 67 and the KIE docs "
                "do not pin it here), so no guess is sent. Pass --image-field <input key> with "
                "--image-field-type string|array (image_field=..., image_field_type=... in code; see "
                "https://docs.kie.ai/llms.txt for the model's page) or choose a supported model: "
                + ", ".join(sorted(KIE_I2V_IMAGE_FIELD)))
        payload = {'prompt': prompt or '', 'duration': duration}
        self._kie_common_input(payload, model, kwargs.get('resolution'), kwargs, image_field=field)  # validates before any HTTP
        image_url = self._kie_upload(image_path)
        payload[field] = [image_url] if kind == 'list' else image_url
        output = kwargs.get('output') or image_path.with_suffix('.mp4')
        return self._kie_run(model, payload, output, kwargs)

    def _require_kie_key(self):
        if not self.api_key:
            raise ValueError("KIE_API_KEY not configured (set it in your environment to use provider=kieai)")

    def _kie_common_input(self, payload, model, resolution, kwargs, image_field=None):
        d = payload.get('duration')
        if isinstance(d, float) and d.is_integer() and model not in KIE_INPUT_SPECS:
            payload['duration'] = int(d)  # unmapped model: 5.0 -> 5; mapped models coerce per their own docs
        if model == KIE_HAPPYWAN:
            kwargs = dict(kwargs)
            payload['resolution'] = '720P' if str(resolution).upper() == '720P' else '480P'
            if resolution and str(resolution).upper() not in ('480P', '720P'):
                print(f"   {KIE_HAPPYWAN} runs at 480P (asked: {resolution}); pass 720p for the larger size.")
            for key in ('seed', 'negative_prompt'):
                if kwargs.pop(key, None) is not None:
                    print(f"   {KIE_HAPPYWAN} has no {key} input; it is not sent.")
        elif resolution:
            # mapped models: the docs enum is applied below; others: Skill 67's registry spelling
            payload['resolution'] = resolution if model in KIE_INPUT_SPECS else _kie_resolution(model, resolution)
        for key in ('aspect_ratio', 'seed', 'negative_prompt'):
            if kwargs.get(key) is not None:
                payload[key] = kwargs[key]
        payload.update(kwargs.get('input_extra') or {})  # model-specific fields (validated if the model is mapped)
        _kie_refuse_retired(model)
        _kie_refuse_retired(payload.get('model', ''))  # veo-3-1 takes a tier in input.model
        kie_validate_input(model, payload, provided_by_caller=(image_field,) if image_field else ())

    def _kie_check(self, result, deadline=None):
        """Turn a Skill 74 result into this client's errors; returns the result when state is success."""
        if result.get('state') == 'success':
            return result
        err = result.get('error') or {}
        code, msg, task_id = err.get('code'), err.get('msg') or 'no message', result.get('task_id')
        if code == 'timeout':
            raise RuntimeError(f"KIE task {task_id} timed out after {deadline}s (last state: {result.get('state')})")
        if (result.get('data') or {}).get('state_raw') == 'fail':
            raise RuntimeError(f"KIE task {task_id} failed: {code} {msg}")
        if code in KIE_AUTH_CODES:
            # Fail closed (AGENTS.md N40): never loop on an unauthorized/forbidden key.
            raise KieAPIError(f"KIE.AI rejected the API key (code {code}): {msg}. "
                              "Stopping; do not retry. Check KIE_API_KEY.", code)
        raise KieAPIError(f"KIE.AI error code {code}: {msg}", code)

    def _kie_upload(self, image_path: Path) -> str:
        """Upload a local file through Skill 74; return its download URL."""
        if not image_path.is_file():
            raise FileNotFoundError(f"Image not found: {image_path}")
        result = kie74('upload', '--file', str(image_path), '--upload-path', KIE_UPLOAD_PATH,
                       api_key=self.api_key, timeout=300)
        url = (self._kie_check(result).get('data') or {}).get('download_url')
        if not url:
            raise RuntimeError("KIE.AI upload returned no download URL")
        return url

    def _kie_run(self, model, payload, output, kwargs) -> Path:
        """Skill 74 `run`: validate, createTask (or the schema's own path), poll, save; then verify the video."""
        if payload.get('prompt'):  # an image-to-video call may carry no prompt: nothing to measure
            self._check_prompt_budget(payload['prompt'], model)  # rule 12, before any spend
        request = {'model': model, 'input': payload}
        if kwargs.get('callback_url'):
            request['callBackUrl'] = kwargs['callback_url']
        deadline = kwargs.get('timeout', KIE_POLL_DEADLINE)
        with tempfile.TemporaryDirectory(prefix='kie-video-') as work:
            result = self._kie_check(
                kie74('run', '--save-dir', work, '--timeout', deadline, request=request,
                      api_key=self.api_key, timeout=deadline + 600), deadline)
            task_id = result.get('task_id')
            print(f"   KIE task finished: {task_id} (model {model})")
            saved = [Path(p) for p in result.get('saved_paths') or []]
            if not saved:
                raise RuntimeError(f"KIE task {task_id} for model {model} returned no result file "
                                   f"(Skill 74 saved nothing; response: {str(result.get('data'))[:200]})")
            return self._install_video(saved[0], output or Path(f"kie_{task_id}.mp4"))

    def _install_video(self, source: Path, output: Path) -> Path:
        """Verify a file Skill 74 saved is a real video, then publish it atomically at `output`."""
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        size = source.stat().st_size
        if size < 1024:
            raise RuntimeError(f"Invalid downloaded video: payload is too small ({size} bytes)")
        self._validate_downloaded_video(source)
        temp_path = output.parent / f".{output.name}.part"
        try:
            shutil.copyfile(source, temp_path)
            os.replace(temp_path, output)
        finally:
            temp_path.unlink(missing_ok=True)
        print(f"   Downloaded and verified: {output}")
        return output

    def _generate_runway(self, prompt, duration, resolution, style, output, **kwargs):
        """Generate video using Runway ML API."""
        if not self.api_key:
            raise ValueError("Runway API key not configured")
        
        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json'
        }
        
        res_map = {"720p": "720p", "1080p": "1080p", "4k": "4k"}
        
        payload = {
            'prompt': prompt,
            'duration': duration,
            'resolution': res_map.get(resolution, "1080p"),
            'style': style
        }
        
        try:
            session = requests.Session()
            session.max_redirects = 0  # a key never follows a redirect
            response = session.post(
                f"{self.endpoint}/video",
                headers=headers,
                json=payload,
                timeout=30
            )
            response.raise_for_status()
            result = response.json()
            
            job_id = result.get('id')
            return self._poll_job(job_id, headers, output)
            
        except requests.RequestException as e:
            raise RuntimeError(f"Runway API error: {e}")
    
    def _generate_pika(self, prompt, duration, resolution, style, output, **kwargs):
        """Generate video using Pika Labs API."""
        if not self.api_key:
            raise ValueError("Pika API key not configured")
        
        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json'
        }
        
        payload = {
            'prompt': prompt,
            'video_length': duration,
            'aspect_ratio': '16:9' if resolution != 'vertical' else '9:16',
            'style': style
        }
        
        try:
            session = requests.Session()
            session.max_redirects = 0  # a key never follows a redirect
            response = session.post(
                f"{self.endpoint}/videos",
                headers=headers,
                json=payload,
                timeout=30
            )
            response.raise_for_status()
            result = response.json()
            
            job_id = result.get('id')
            return self._poll_job(job_id, headers, output)
            
        except requests.RequestException as e:
            raise RuntimeError(f"Pika API error: {e}")
    
    def _generate_mock(self, prompt, duration, resolution, style, output, **kwargs):
        """Generate a mock video for testing without API calls."""
        print("   Using mock provider (no API call)")
        
        # Create a simple colored video with text using MoviePy
        try:
            from moviepy.editor import ColorClip, TextClip, CompositeVideoClip
            
            res_map = {"720p": (1280, 720), "1080p": (1920, 1080), "4k": (3840, 2160)}
            width, height = res_map.get(resolution, (1920, 1080))
            
            # Create gradient background
            bg = ColorClip(size=(width, height), color=(30, 30, 60)).set_duration(duration)
            
            # Add animated text
            text_content = f"MOCK VIDEO\n\nPrompt:\n{prompt[:150]}"
            text = TextClip(
                text_content,
                fontsize=36,
                color='white',
                size=(width - 100, None),
                method='caption',
                align='center',
                font='Arial-Bold'
            ).set_duration(duration).set_position('center')
            
            # Add style label
            style_text = TextClip(
                f"Style: {style} | Duration: {duration}s",
                fontsize=24,
                color='yellow'
            ).set_duration(duration).set_position(('center', height - 100))
            
            video = CompositeVideoClip([bg, text, style_text])
            video.write_videofile(str(output), fps=30, codec='libx264', audio=False, verbose=False)
            video.close()
            
            return output
            
        except ImportError:
            raise RuntimeError("MoviePy required for mock generation")
    
    def _poll_job(self, job_id: str, headers: dict, output: Path, 
                  max_attempts: int = 60, delay: int = 5) -> Path:
        """
        Poll for job completion and download result.
        
        Args:
            job_id: Job identifier
            headers: Request headers
            output: Output file path
            max_attempts: Maximum poll attempts
            delay: Seconds between polls
            
        Returns:
            Path to downloaded video
        """
        session = requests.Session()
        session.max_redirects = 0  # a key never follows a redirect
        for attempt in range(max_attempts):
            time.sleep(delay)
            
            try:
                status_resp = session.get(
                    f"{self.endpoint}/jobs/{job_id}",
                    headers=headers,
                    timeout=30
                )
                status_resp.raise_for_status()
                status = status_resp.json()
                
                state = status.get('status') or status.get('state')
                print(f"   Status: {state} (attempt {attempt + 1}/{max_attempts})")
                
                if state in ('completed', 'done', 'success'):
                    video_url = status.get('video_url') or status.get('output_url')
                    if video_url:
                        return self._download_video(video_url, output)
                    raise RuntimeError("No video URL in completed job")
                    
                elif state in ('failed', 'error'):
                    error_msg = status.get('error', 'Unknown error')
                    raise RuntimeError(f"Generation failed: {error_msg}")
                    
            except requests.RequestException as e:
                print(f"   Poll error: {e}")
                continue
        
        raise RuntimeError(f"Job polling timeout after {max_attempts} attempts")
    
    def _download_video(self, url: str, output: Path) -> Path:
        """Download and validate a provider video before publishing it."""
        print(f"   Downloading video...")

        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        response = requests.get(url, stream=True, timeout=120)
        response.raise_for_status()

        content_type = response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
        if not content_type.startswith('video/'):
            raise RuntimeError(
                f"Invalid downloaded video: expected video Content-Type, got "
                f"{content_type or 'missing'}"
            )

        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='wb',
                dir=output.parent,
                prefix=f".{output.name}.",
                suffix='.part',
                delete=False,
            ) as temp_file:
                temp_path = Path(temp_file.name)
                byte_count = 0
                for chunk in response.iter_content(chunk_size=8192):
                    if not chunk:
                        continue
                    temp_file.write(chunk)
                    byte_count += len(chunk)

            if byte_count < 1024:
                raise RuntimeError(
                    f"Invalid downloaded video: payload is too small ({byte_count} bytes)"
                )

            self._validate_downloaded_video(temp_path)
            os.replace(temp_path, output)
            temp_path = None
        except Exception as exc:
            if isinstance(exc, RuntimeError) and str(exc).startswith('Invalid downloaded video:'):
                raise
            raise RuntimeError(f"Invalid downloaded video: {exc}") from exc
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

        print(f"   Downloaded and verified: {output}")
        return output

    @staticmethod
    def _validate_downloaded_video(video_path: Path) -> None:
        """Require ffprobe to find a video stream with positive duration."""
        command = [
            'ffprobe',
            '-v', 'error',
            '-show_entries', 'stream=codec_type,duration:format=duration',
            '-of', 'json',
            str(video_path),
        ]
        try:
            probe = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"ffprobe validation unavailable: {exc}") from exc

        if probe.returncode != 0:
            detail = probe.stderr.strip() or f"ffprobe exited {probe.returncode}"
            raise RuntimeError(f"ffprobe could not decode video: {detail}")

        try:
            metadata = json.loads(probe.stdout)
            video_streams = [
                stream for stream in metadata.get('streams', [])
                if stream.get('codec_type') == 'video'
            ]
            if not video_streams:
                raise ValueError("no video stream")

            duration_value = metadata.get('format', {}).get('duration')
            if duration_value is None:
                duration_value = next(
                    (stream.get('duration') for stream in video_streams if stream.get('duration')),
                    None,
                )
            duration = float(duration_value)
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("duration is not positive")
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"ffprobe returned invalid video metadata: {exc}") from exc
    
    def image_to_video(self, image_path: Path, prompt: str = None,
                       duration: int = 5, **kwargs) -> Path:
        """
        Animate an image into video.
        
        Args:
            image_path: Path to input image
            prompt: Optional motion description
            duration: Video length
            **kwargs: Additional options
            
        Returns:
            Path to generated video
        """
        if self.provider == 'kieai':
            generator = getattr(self, '_image_to_video_kieai', None)
        elif self.provider == 'runway':
            generator = getattr(self, '_image_to_video_runway', None)
        elif self.provider == 'pika':
            generator = getattr(self, '_image_to_video_pika', None)
        elif self.provider == 'local':
            return self._image_to_video_local(image_path, prompt, duration, **kwargs)
        else:
            raise ValueError(f"Unknown image-to-video provider: {self.provider}")

        if generator is None:
            raise NotImplementedError(
                f"Image-to-video provider '{self.provider}' is not implemented"
            )
        return generator(image_path, prompt, duration, **kwargs)
    
    def _image_to_video_local(self, image_path, prompt, duration, **kwargs):
        """Create video from image using MoviePy effects."""
        from moviepy.editor import ImageClip
        
        motion = kwargs.get('motion', 'ken_burns')
        
        clip = ImageClip(str(image_path))
        
        if motion == 'zoom':
            # Zoom in effect
            clip = clip.resize(lambda t: 1 + 0.2 * t / duration).set_duration(duration)
        elif motion == 'ken_burns':
            # Pan and zoom
            from moviepy.editor import vfx
            clip = clip.resize(1.2).set_duration(duration)
            clip = vfx.scroll(clip, w=clip.w*0.1, h=clip.h*0.05, x_speed=10, y_speed=5)
        else:
            clip = clip.set_duration(duration)
        
        output = kwargs.get('output', image_path.stem + '_video.mp4')
        clip.write_videofile(str(output), fps=30, codec='libx264')
        clip.close()
        
        return Path(output)
