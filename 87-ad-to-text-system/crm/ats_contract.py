"""Produce an ATS build contract from an already reviewed, frozen capture.

No approval, provider write or saved-graph evidence is created here.
"""
import hashlib
import importlib.util
from pathlib import Path
import re

from .ats_bridge import expected_ats_trigger
from .journal import InstallationBlocked, digest
from .plan import identity


def _engine():
    # Load only the colocated Skill 38 implementation, not a packet-supplied path.
    path = Path(__file__).resolve().parents[2] / '38-conversational-ai-system/tools/playbook_engine.py'
    if not path.is_file():
        raise InstallationBlocked('The installed Skill 38 playbook engine is unavailable')
    spec = importlib.util.spec_from_file_location('ats_skill38_playbook', path)
    if spec is None or spec.loader is None:
        raise InstallationBlocked('The installed Skill 38 playbook engine cannot load')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scope_matches(value, scope):
    try:
        return isinstance(value, dict) and identity(value) == scope and value == scope
    except (AttributeError, KeyError, TypeError, InstallationBlocked):
        return False


def _is_external(plan, bindings):
    try:
        from .plan import EXTERNAL_RESPONDERS
    except ImportError:
        responders = ("openclaw", "crm_sender_pro")
    else:
        responders = tuple(EXTERNAL_RESPONDERS)
    for source in (plan, bindings):
        if isinstance(source, dict):
            if "conversationResponder" in source or "responderBinding" in source:
                return True
            if source.get("runtime") in responders:
                return True
    return False


def _external_evidence_matches(plan, capture, bindings):
    """Certification evidence uses responderBinding instead of nativeTranslation."""
    try:
        from .plan import EXTERNAL_RESPONDERS
    except ImportError:
        responders = ("openclaw", "crm_sender_pro")
    else:
        responders = tuple(EXTERNAL_RESPONDERS)
    if not isinstance(plan, dict) or not isinstance(capture, dict) or not isinstance(bindings, dict):
        return False
    if any(key in source for source in (plan, capture, bindings)
           for key in ("agentId", "agentName", "translationReceipt")):
        return False
    responder = bindings.get("conversationResponder")
    responder_digest = bindings.get("responderDigest")
    if (type(responder) is not str or responder not in responders
            or type(responder_digest) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", responder_digest)
            or plan.get("conversationResponder") != responder
            or plan.get("responderDigest") != responder_digest):
        return False
    if "conversationResponder" in capture and capture.get("conversationResponder") != responder:
        return False
    if "responderDigest" in capture and capture.get("responderDigest") != responder_digest:
        return False
    for source in (plan, bindings, capture):
        record = source.get("responderBinding") if isinstance(source, dict) else None
        if record is None:
            continue
        if (not isinstance(record, dict)
                or record.get("schema") != "ats.responder-binding.v1"
                or record.get("conversationResponder") != responder
                or not isinstance(record.get("scope"), dict)
                or any(record["scope"].get(key) != plan.get(key)
                       for key in ("companyId", "workspaceId", "locationId", "installationId")
                       if key in plan)
                or digest(record) != responder_digest):
            return False
    return True


def produce_contract(plan, proof, capture, bindings):
    """Compile only content bound by both existing reviewed capability sections."""
    scope = identity(plan)
    source = proof.get('reviewedPlaybook') if isinstance(proof, dict) else None
    if not isinstance(source, dict) or not isinstance(capture, dict) or not isinstance(bindings, dict):
        raise InstallationBlocked('A reviewed and content-bound Skill 38 playbook is required')
    text, ref, playbook_id, sha = (source.get(k) for k in ('content', 'ref', 'id', 'sha256'))
    external = _is_external(plan, bindings)
    if external:
        evidence_ok = _external_evidence_matches(plan, capture, bindings)
    else:
        if any(key in capture for key in
               ("conversationResponder", "responderDigest", "responderBinding")):
            evidence_ok = False
        else:
            evidence_ok = (isinstance(capture.get('translationReceipt'), str)
                           and bool(capture['translationReceipt'].strip())
                           and capture['translationReceipt'] == bindings.get('translationReceipt'))
    if (not isinstance(plan.get('prompt'), str) or not plan['prompt'].strip()
            or not isinstance(plan.get('knowledgeVersion'), str) or not plan['knowledgeVersion'].strip()
            or set(source) != {'scope', 'content', 'ref', 'id', 'sha256', 'evidenceRef'}
            or source.get('scope') != scope or proof.get('scope') != scope
            or not _scope_matches(source.get('scope'), scope) or not _scope_matches(proof.get('scope'), scope)
            or not _scope_matches(capture.get('scope'), scope) or capture.get('locationId') != scope['locationId']
            or type(capture.get('revision')) is not int or capture['revision'] != scope['revision']
            or capture.get('schema') != 'ats.ghl.actions-capture.v1'
            or capture.get('goal') != plan.get('goal')
            or capture.get('knowledgeVersion') != plan.get('knowledgeVersion')
            or capture.get('promptDigest') != digest(plan.get('prompt'))
            or not evidence_ok
            or not isinstance(capture.get('buildPromptRef'), str) or not capture['buildPromptRef'].strip()
            or not isinstance(ref, str) or not ref.strip() or len(ref) > 512
            or capture.get('playbookRef') != ref
            or not isinstance(playbook_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', playbook_id)
            or not isinstance(source.get('evidenceRef'), str) or not source['evidenceRef'].strip()
            or not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 262144
            or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha)
            or hashlib.sha256(text.encode('utf-8')).hexdigest() != sha
            or capture.get('playbookSha256') != sha):
        raise InstallationBlocked('The reviewed playbook, prompt and translation capture do not match')
    engine = _engine()
    parsed = engine.parse_playbook(text)
    if engine.validate_playbook(parsed):
        raise InstallationBlocked('The reviewed Skill 38 playbook is invalid')
    try:
        contract = engine.write_build_contract(parsed, playbook_id, ref,
                                               ats_trigger=expected_ats_trigger(plan))
    except (ValueError, TypeError, engine.BuildContractRefused) as exc:
        raise InstallationBlocked('Skill 38 cannot build the reviewed ATS contract') from exc
    # A preexisting reviewed contract may be stricter; never silently discard it.
    prior = proof.get('buildContract')
    if prior is not None:
        if not isinstance(prior, dict):
            raise InstallationBlocked('The previously reviewed Skill 44 contract is invalid')
        without_time = lambda x: {k: v for k, v in x.items() if k != 'generated_at'}
        if without_time(prior) != without_time(contract):
            raise InstallationBlocked('The generated contract differs from the previously reviewed contract')
    return contract
