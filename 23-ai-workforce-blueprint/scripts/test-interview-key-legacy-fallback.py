#!/usr/bin/env python3
"""
test-interview-key-legacy-fallback.py — regression lock: a transcript encrypted
with the LEGACY key (SHA-256(hostname + .interview-key-salt)) must still open
after a v2 key file (.interview-key-salt.v2) was generated later. The reader
tries v2 then legacy, like crypto.ts decryptEnvelope(); it never writes.

  L1  legacy-encrypted + v2 salt present -> reader decrypts, qc PASSes (rc=0)
  L2  v2-encrypted + legacy salt present -> still decrypts, qc PASSes
  L3  neither key matches -> fails cleanly ('undecryptable', qc rc=1)
  L5  corrupt (wrong-size) v2 file + valid legacy salt -> fails closed, legacy not tried
  L4  the reader never wrote anything (files and dir listing unchanged)

Hermetic: fake $HOME under a tempdir. Usage: python3 test-interview-key-legacy-fallback.py
"""
import base64, hashlib, importlib.util, os, socket, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("u048", HERE / "test-interview-transcript-decryption.py")
U = importlib.util.module_from_spec(spec)
spec.loader.exec_module(U)  # main() is guarded by __main__
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

sys.path.insert(0, str(HERE))
import _interview_transcript as T

FAILS = []


def check(cond, msg):
    print(("  [PASS] " if cond else "  [FAIL] ") + msg)
    if not cond:
        FAILS.append(msg)


def enc(plaintext: str, key: bytes) -> str:
    nonce = os.urandom(12)
    ct = ChaCha20Poly1305(key).encrypt(nonce, plaintext.encode(), None)
    return "enc:v1:" + base64.b64encode(nonce + ct[-16:] + ct[:-16]).decode()


def snapshot(home: Path):
    return sorted((str(p.relative_to(home)), p.read_bytes()) for p in home.rglob("*") if p.is_file())


def main():
    legacy_salt, v2_blob = os.urandom(32), os.urandom(64)
    legacy_key = hashlib.sha256((socket.gethostname() or "unknown-box").encode() + legacy_salt).digest()
    v2_key = v2_blob[32:]
    transcript = U.make_transcript(28)
    tmp = Path(tempfile.mkdtemp(prefix="key-fallback-test-"))
    saved_home = os.environ.get("HOME")
    for v in ("MC_INTERVIEW_SECRET", "MC_BOX_SECRET"):
        os.environ.pop(v, None)

    def fixture(name, envelope, *, legacy=True, v2=True):
        home = U.build_fixture_home(tmp, name, enc_content=envelope)
        if legacy:
            (home / ".openclaw" / ".interview-key-salt").write_bytes(legacy_salt)
        if v2:
            (home / ".openclaw" / ".interview-key-salt.v2").write_bytes(v2_blob)
        return home

    try:
        for label, envelope, want_ok in (
            ("L1 legacy-encrypted, v2 salt present", enc(transcript, legacy_key), True),
            ("L2 v2-encrypted, legacy salt present", enc(transcript, v2_key), True),
            ("L3 wrong key everywhere", enc(transcript, os.urandom(32)), False),
        ):
            print(f"\n[{label}]")
            home = fixture(label[:2], envelope)
            before = snapshot(home)
            os.environ["HOME"] = str(home)
            text, reason = T.decrypt_envelope(envelope)
            check((text == transcript) if want_ok else (text is None and reason.startswith("decrypt-failed")),
                  f"decrypt_envelope -> {'plaintext' if want_ok else 'clean failure'}")
            qc = U.run_qc(home, None)
            if want_ok:
                check(qc.returncode == 0, f"qc-interview-completion rc=0 (got {qc.returncode})")
            else:
                check(qc.returncode == 1 and "undecryptable" in (qc.stdout + qc.stderr),
                      f"qc rc=1 undecryptable (got {qc.returncode})")
            check(snapshot(home) == before, "reader wrote nothing")
        print("\n[L5 corrupt v2 file, legacy-encrypted]")
        envelope = enc(transcript, legacy_key)
        home = fixture("L5", envelope)
        (home / ".openclaw" / ".interview-key-salt.v2").write_bytes(os.urandom(10))
        os.environ["HOME"] = str(home)
        text, reason = T.decrypt_envelope(envelope)
        check(text is None and reason.startswith("no key material") and "10 bytes" in reason,
              f"corrupt v2 fails closed, legacy not tried (got {text and 'plaintext'!r}, {reason[:60]!r})")
        qc = U.run_qc(home, None)
        check(qc.returncode != 0, f"qc fails on corrupt v2 (rc={qc.returncode})")
    finally:
        if saved_home is not None:
            os.environ["HOME"] = saved_home

    print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
