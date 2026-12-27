import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

REPO = Path(__file__).resolve().parents[2]


class ArchiveDownload(unittest.TestCase):
    def test_both_download_loops(self):
        for name, url in (("install.sh", "_ONBOARDING_ZIP_URL"), ("update-skills.sh", "_release_zip_url")):
            text = (REPO / name).read_text()
            start = text.index("_dl_ok=0")
            stop = text.index('\n', text.index('\nfi' if name == 'install.sh' else '\n    fi', text.index('exit 1', start)) + 1)
            block = text[start:stop]
            for mode, rc, tries in (("good", 0, 1), ("retry", 0, 3), ("bad-crc", 1, 3), ("broken", 1, 3)):
                with self.subTest(name=name, mode=mode), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    with zipfile.ZipFile(root / "good.zip", "w") as archive:
                        archive.writestr("test.txt", b"payload-proof")
                    (root / "bad.zip").write_bytes((root / "good.zip").read_bytes().replace(b"payload-proof", b"wrong-content"))
                    script = '''set -euo pipefail
_OC_DL_DIR="$1/work"; mkdir "$_OC_DL_DIR"
TEMP_ZIP="$_OC_DL_DIR/archive.zip"; TEMP_EXTRACT="$_OC_DL_DIR/source"
mode="$2"; calls=0
sleep() { :; }
warn() { printf '%s\\n' "$*" >&2; }
error() { warn "$@"; }
send_telegram_progress() { :; }
curl() {
    calls=$((calls + 1)); printf '%s\\n' "$calls" > "$ROOT/count"
    case "$mode:$calls" in
        retry:1|broken:*) printf 'partial' > "$TEMP_ZIP"; return 22 ;;
        retry:2|bad-crc:*) cp "$ROOT/bad.zip" "$TEMP_ZIP" ;;
        *) cp "$ROOT/good.zip" "$TEMP_ZIP" ;;
    esac
}
'''
                    script += f'{url}="https://example.test/source.zip"\n' + block + '\nprintf "validated\\n"\n'
                    run = subprocess.run(["bash", "-c", script, "_", tmp, mode], text=True, capture_output=True,
                                         env={**os.environ, "ROOT": tmp})
                    self.assertEqual(run.returncode, rc, run.stderr)
                    self.assertEqual(int((root / "count").read_text()), tries)
                    self.assertEqual("validated" in run.stdout, rc == 0)
                    if rc:
                        self.assertIn("after 3 attempts: https://example.test/source.zip", run.stderr)


if __name__ == "__main__":
    unittest.main()
