"""U22 test helper: take a worker intake record, write the run-dir record with
the bridge's writer, then run Skill 51's prover on the block it wrote."""
import base64, importlib.util, json, os, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[8]
APP = ROOT / "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app"
sys.path.insert(0, str(APP / "bridge"))


def main():
    record_path, run_dir, tamper = sys.argv[1], pathlib.Path(sys.argv[2]), (sys.argv[3] if len(sys.argv) > 3 else "")
    os.environ.setdefault("PRESENTATION_SP_TURN_LEDGER_CURRENT_KEY", base64.b64encode(os.urandom(32)).decode())
    os.environ.setdefault("PRESENTATION_SP_TURN_LEDGER_CURRENT_KEY_ID", "u22-test-key")
    os.environ.setdefault("PRESENTATION_SP_TURN_LEDGER_ROTATION_STARTED_AT", "2026-12-01T00:00:00Z")
    intake = json.loads(pathlib.Path(record_path).read_text(encoding="utf-8"))
    if tamper == "drop-teaching-tap":
        intake["answers"].pop("teaching_steps_tap", None)
    import intake_writer as iw
    iw.write_intake_file(run_dir, intake)
    saved = json.loads((run_dir / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    check = saved.get("signature_check") or {}
    sp = run_dir / "working" / "copy" / "sp_intake.json"
    exit_code = None
    if sp.is_file():
        spec = importlib.util.spec_from_file_location("prove_sp_intake", ROOT / "51-signature-presentation/scripts/prove_sp_intake.py")
        prover = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prover)
        exit_code = prover.decide_exit(prover.evaluate(json.loads(sp.read_text(encoding="utf-8"))))
    print(json.dumps({"passed": bool(check.get("passed")), "problems": check.get("problems", []),
                      "prover_exit": exit_code, "sp_written": sp.is_file()}))


if __name__ == "__main__":
    main()
