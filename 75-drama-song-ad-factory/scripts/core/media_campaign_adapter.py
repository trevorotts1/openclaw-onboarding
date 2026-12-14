"""media_campaign_adapter.py — T12 optional Command Center campaign adapter.

probe -> create -> stage -> block -> complete over the durable cc_sync outbox.
Local first: every intent is persisted (pending) before any optional transport,
keyed tenant/workspace/run on this host, and acked only on the board's
idempotent replay. An unknown/cross-workspace or unbound-host projection is
refused (row stays pending, never sent); local creation continues while the
board is absent. Optional stays optional and disabled stays disabled: nothing
here enables a timer, a runner or an Option 3 gate.

Stdlib only: json, os, sys.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cc_sync  # noqa: E402


def open_outbox(workspace, run_id, db_path=None, base_url=None, sender=None,
                binding=None):
    """Durable outbox bound to tenant/workspace/run on this host. run_id is
    required: the adapter never lands intent in a shared 'default' run file."""
    if not (run_id or "").strip():
        raise cc_sync.BoardSyncError("run_id required (tenant/workspace/run outbox)")
    return cc_sync.Outbox(db_path=db_path, base_url=base_url,
                          workspace=workspace, sender=sender, run_id=run_id,
                          binding=binding)


def probe(outbox):
    """Local capability report (XR4/X09 step 1). Never contacts the board and
    never claims reachability it has not proven."""
    return dict(outbox.binding_state(),
                module="media_campaign_adapter", projection="optional",
                outbox_path=outbox.db_path,
                pending=len(outbox.pending_sync()),
                counts=outbox.counts())


def create(outbox, job_id, show_name, stages=None, **kw):
    return _row(outbox, outbox.enqueue_create(
        job_id, show_name, stages or [], workspace=outbox.workspace, **kw))


def stage(outbox, job_id, stage_slug, status, actor, **kw):
    return _row(outbox, outbox.enqueue_move(
        job_id, stage_slug, status, actor, workspace=outbox.workspace, **kw))


def block(outbox, job_id, stage_slug, actor, blocked_reason, ask, **kw):
    return stage(outbox, job_id, stage_slug, "blocked", actor,
                 blocked_reason=blocked_reason, ask=ask, **kw)


def complete(outbox, job_id, stage_slug, actor, reviewer, evidence, **kw):
    """Completion needs independent review + registered evidence; cc_sync
    enforces both and the CC PRECONDITION_EVIDENCE rule."""
    return stage(outbox, job_id, stage_slug, "done", actor,
                 reviewer=reviewer, evidence=evidence, **kw)


def ensure(outbox, job_id, title, stages, run_dir=None):
    """F11: make sure this run HAS a campaign card before one is parked.

    `enqueue_create` dedupes on the campaign identity key, so a run whose card
    already exists enqueues nothing. This is what makes every run — chat or
    studio — carry the cards, without a second creation site.

    Z19 B4: `run_dir` binds the campaign's ORIGINAL requester — the run's
    canonical origin record (channel + conversation the work was asked in,
    `control/origin.json`), read through the origin reader chat and cards
    already share. The board's create schema carries these fields so report-back
    returns to the conversation that asked for the work; a None run_dir keeps
    today's shape (no fields, no reading).
    """
    requester = _requester_fields(run_dir)
    return _row(outbox, outbox.enqueue_create(
        job_id, (str(title or "Drama Song Ad"))[:500], stages or [],
        workspace=outbox.workspace, department="video",
        title_prefix="Drama Song Ad", **requester))


def _requester_fields(run_dir):
    """The create schema's requester fields from the run's origin record:
    {"requester_channel": ..., "requester_chat_id": ...} or {} — never a guess
    and never a second origin source."""
    if not run_dir:
        return {}
    try:
        from choice_card.intake_card import delivery_outbox as DO  # noqa: PLC0415
        origin = DO.resolve_origin(str(run_dir))
    except Exception:                        # noqa: BLE001 - no origin: no fields
        return {}
    if not isinstance(origin, dict):
        return {}
    channel, chat = str(origin.get("channel") or "").strip(), \
        str(origin.get("conversation_id") or "").strip()
    return {"requester_channel": channel, "requester_chat_id": chat} \
        if channel and chat else {}


def park(outbox, job_id, stage_slug, actor, ask, **kw):
    """F11: park one stage card on the client's approval question.

    The question is the SAME words the client already got in chat, so the card
    and the chat never ask two different things. `asked_in_chat` (F10 a) opens
    the card's own owner question on the block without sending a second push:
    the client has been asked once, in the chat where the work lives.

    The move is built here rather than through `enqueue_move` because this
    module owns the flag and `cc_sync` is not a Skill 75 file: the row keeps
    the same identity key and the same blocked-ask rules.
    """
    ask = str(ask or "")
    if not ask.strip() or "(no ask specified)" in ask:
        raise cc_sync.BlockedGateError("blocked requires a non-empty ask")
    if len(ask) > 500:
        raise cc_sync.BlockedGateError(
            "ask is %d characters; the board accepts 500 at most" % len(ask))
    outbox._bind(outbox.workspace)
    payload = {"stage_slug": stage_slug, "status": "blocked",
               "reason": kw.pop("reason", None) or "waiting on the client's answer",
               "actor": actor, "blocked_reason": "approval",
               "blocked_on_human": "owner", "ask": ask, "asked_in_chat": True}
    return outbox._insert("move", job_id, stage_slug, outbox.workspace, payload)


def release(outbox, job_id, stage_slug, actor, evidence, **kw):
    """F11: take one stage card off blocked once the client has answered.

    `blocked -> in_progress` is the only forward move the board allows, so the
    release is always in_progress; the run's own records still decide the stage.
    """
    return stage(outbox, job_id, stage_slug, "in_progress", actor,
                 evidence=evidence, **kw)


def card_answers(outbox, job_id):
    """F11: the campaign's card questions as the board holds them, or [].

    `GET /api/ad-campaigns/<id>` returns `card_questions` (F10 c). Best effort:
    a board that cannot answer returns [] and the chat path is untouched.
    """
    try:
        status, resp = outbox.sender("GET", "/api/ad-campaigns/" + str(job_id), None)
    except Exception:                        # noqa: BLE001 - a down board answers nothing
        return []
    if status != 200 or not isinstance(resp, dict):
        return []
    rows = resp.get("card_questions") or []
    return [r for r in rows if isinstance(r, dict)]


def flush(outbox):
    """Optional projection. A refused or degraded board leaves rows pending."""
    return outbox.flush()


def _row(outbox, row_id):
    r = outbox.db.execute(
        "SELECT id,kind,job_id,stage_slug,state,updated_at FROM outbox"
        " WHERE id=?", (row_id,)).fetchone()
    return {"id": r[0], "kind": r[1], "job_id": r[2], "stage_slug": r[3],
            "state": r[4], "updated_at": r[5], "outbox_path": outbox.db_path}
