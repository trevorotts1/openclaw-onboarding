"""script_approval: the client reads and approves the script before the song is made."""
from .script_approval import (  # noqa: F401
    QUESTION_ID, REASON, UNKNOWN_QUESTION, check_script_approval, handle_reply, lyrics_sha,
    mark_sent, record_for, record_near, render_presentation, render_script, request_approval,
    script_sha, script_sha_near, wants_approval,
    SELF_APPROVAL, INSTRUCTION, lyric_word_digest, normalize_lyric_words,
    approval_file_path, build_approval_file, legacy_lyrics_sha, migrate_legacy_digest,
)
