"""Strict proof for a promoted legacy draft whose final role changed.

The frozen draft remains byte-identical in its mapped archive. The legacy
symlink must resolve to the promoted final and an exact, separately ledgered
change must connect that final's own frozen hash to its current bytes.
"""
import hashlib
import os
import re


def _hash(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for part in iter(lambda: stream.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def _inside(root, path):
    resolved = os.path.realpath(path)
    return os.path.commonpath((root, resolved)) == root


def promoted_alias_is_proven(root, row, declared, archived, baseline_by_after, changes):
    root = os.path.realpath(root)
    old = row.get('path_before', '')
    if '/_stage1_drafts/' not in old:
        return False
    target = declared.get(old)
    archive = archived.get(old)
    if not target or not archive or archive != row.get('path_after') or target == archive:
        return False
    original = os.path.join(root, old)
    final = os.path.join(root, target)
    saved = os.path.join(root, archive)
    if not all(_inside(root, x) and os.path.isfile(x) for x in (original, final, saved)):
        return False
    if os.path.realpath(original) != os.path.realpath(final) or _hash(saved) != row.get('sha256'):
        return False
    candidates = baseline_by_after.get(target, [])
    if len(candidates) != 1:
        return False
    final_row = candidates[0]
    new_hash = _hash(final)
    for entry in changes:
        if (entry.get('key') == final_row.get('key') and entry.get('path') == target
                and entry.get('old_sha256') == final_row.get('sha256')
                and entry.get('new_sha256') == new_hash
                and re.fullmatch(r'[a-f0-9]{64}', new_hash)
                and (entry.get('ledger_row') or '').strip()
                and (entry.get('reason') or '').strip()):
            return True
    return False
