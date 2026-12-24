"""Recheck the Command Center lease before each managed provider write."""
from contextvars import ContextVar
from functools import wraps
from uuid import UUID

from .journal import InstallationBlocked

_work = ContextVar("ats_crm_fence", default=None)


def fenced(entrypoint):
    @wraps(entrypoint)
    def call(job, *args, **kwargs):
        token = _work.set((job.get("runId"), job.get("fence")))
        try:
            return entrypoint(job, *args, **kwargs)
        finally:
            _work.reset(token)
    return call


def valid_fence(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        return str(UUID(value)) == value.lower()
    except ValueError:
        return False


def require_fence():
    work = _work.get()
    if not work or not isinstance(work[0], str) or not work[0] or not valid_fence(work[1]):
        raise InstallationBlocked("CRM mutation requires an active fenced Command Center run")
    try:
        from connection import post
        verdict = post("fence", {"runId": work[0], "fence": work[1]}, signed=True)
    except Exception:
        raise InstallationBlocked("Command Center could not confirm the CRM write lease") from None
    if not isinstance(verdict, dict) or verdict.get("ok") is not True:
        raise InstallationBlocked("Command Center CRM write lease is no longer current")
