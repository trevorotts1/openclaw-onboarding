"""Version B of a design system 2 page (D15)."""
from .version_b import (ALLOWED_CHANGES, DIFF_FILE, IDEAS, IDEA_ORDER, VERSION_B_FILE, VersionBError,
                        build, build_version_b, check_record, offer_gate, page_parts)

__all__ = ["IDEAS", "IDEA_ORDER", "ALLOWED_CHANGES", "VERSION_B_FILE", "DIFF_FILE", "VersionBError",
           "build", "build_version_b", "check_record", "offer_gate", "page_parts"]
