#!/usr/bin/env python3
"""frame_paths: the ONE place that finds a segment's start or end picture.

Every reader of an Agnes clip's pictures (``factory._agnes_frame_path``,
``approved_frames.segment_path``, ``agnes_dispatch.frame_picture_path`` and so
every sender built on them) calls ``picture_path`` so they can never disagree.

The picture's own name is ``generation/segments/segment-N/keyframe-seg-N-ROLE``
plus ``.png`` or ``.jpg`` (whatever Agnes sent). An agent that met a busy
refusal used to invent a new logical key to try again, which saved the picture
under a retry name such as ``keyframe-seg-N-ROLE-r2.png`` or
``segment-N-ROLE-r2.png``. Those pictures are real work already paid for in
quota, so a reader finds them too: the plain name wins; otherwise the highest
``-rN`` for that segment and role. A retry name for a DIFFERENT segment or role
never matches. stdlib only; reads the run folder, writes nothing.
"""
from __future__ import annotations

import os
import re

FRAME_EXTS = (".png", ".jpg")        # the still door saves what Agnes sent


def _usable(path):
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def retry_pattern(n, role):
    """Regex for a retry-named picture of segment ``n`` and ``role``."""
    return re.compile(
        r"^(?:keyframe-seg-%d-%s|segment-%d-%s)-r(\d+)(%s)$"
        % (int(n), re.escape(str(role)), int(n), re.escape(str(role)),
           "|".join(re.escape(e) for e in FRAME_EXTS)))


def retry_pictures(run_dir, n, role):
    """Non-empty retry-named pictures, best first: ``[(rN, path), ...]``.

    Looked for in the segment's own folder and in ``generation/segments``
    (where a hand-run job with a looser save folder leaves them). Highest
    ``rN`` first; at equal ``rN`` the segment folder, then ``.png``, wins.
    """
    seg_root = os.path.join(str(run_dir), "generation", "segments")
    seg_dir = os.path.join(seg_root, "segment-%d" % int(n))
    pattern = retry_pattern(n, role)
    found = []
    for rank, folder in enumerate((seg_dir, seg_root)):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            m = pattern.match(name)
            path = os.path.join(folder, name)
            if m and _usable(path):
                found.append((-int(m.group(1)), rank,
                              FRAME_EXTS.index(m.group(2)), path))
    found.sort()
    return [(-neg, path) for neg, _rank, _ext, path in found]


def plain_base(run_dir, n, role):
    """The picture's own name, without an extension."""
    return os.path.join(str(run_dir), "generation", "segments",
                        "segment-%d" % int(n), "keyframe-seg-%d-%s"
                        % (int(n), role))


def picture_path(run_dir, n, role):
    """Segment ``n``'s ``role`` picture -> path (a ``str``).

    1. the plain name, ``.png`` first then ``.jpg``, when non-empty;
    2. else the highest ``-rN`` retry name for that segment and role;
    3. else the plain ``.png`` path (where the picture will be saved, and what
       a "missing" message names).
    """
    base = plain_base(run_dir, n, role)
    for ext in FRAME_EXTS:
        if _usable(base + ext):
            return base + ext
    retried = retry_pictures(run_dir, n, role)
    if retried:
        return retried[0][1]
    return base + FRAME_EXTS[0]
