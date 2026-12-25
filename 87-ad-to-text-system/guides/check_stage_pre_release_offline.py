"""Exercise the staging CLI with temporary synthetic files and no network access."""

if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run the check without optimization.")
    import hashlib, json, os, sqlite3, subprocess, sys, tempfile, shutil
    from pathlib import Path
    root = Path(os.environ['ROOT'])
    here = Path(os.environ['TMPDIR'])
    out = Path(__file__).resolve().parent

    def sha(x):
        return hashlib.sha256(x).hexdigest()

    def write(p, x):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(x))
        p.chmod(384)
    with tempfile.TemporaryDirectory(dir=here, prefix='synthetic-') as td:
        d = Path(td)
        d.chmod(448)
        pkg = d / 'package'
        pkg.mkdir(mode=448)
        for f in ('guide_pipeline.py', 'happywan.py'):
            shutil.copyfile(out / f, pkg / f)
        (pkg / 'stage_pre_release.py').write_bytes((out / 'stage_pre_release.py').read_bytes())
        if (out / 'interview.r2.json').is_file():
            shutil.copyfile(out / 'interview.r2.json', pkg / 'interview.r2.json')
        else:
            # A self-contained synthetic script fixture for this throwaway check
            # only. It never replaces or stands in for the approved private
            # interview.r2.json when the real staging check is run.
            ids = ('offer', 'audience', 'goal', 'line', 'draft', 'reply', 'voice',
                   'objection', 'destination', 'style', 'review', 'qualify', 'sale')
            clips = [{'id': ident, 'title': ident.title(), 'seconds': 1,
                      'script': 'Synthetic staging check text for the ' + ident + ' guide only.'}
                     for ident in ids]
            write(pkg / 'interview.r2.json', {'contract': 'ad-to-text.v1',
                                              'steps': clips[:11], 'alternateDestination': clips[11:]})
        sys.path.insert(0, str(pkg))
        import guide_pipeline as gp
        clips = gp.scripts()
        media = d / 'media'
        prod = media / 'pass-1'
        masters = media / 'guides-480p'
        draft = media / 'caption-drafts'
        tmp = d / 'tmp'
        for p in (prod, masters, draft, tmp, media / 'ghl', media / 'timed'):
            p.mkdir(parents=True, exist_ok=True)
        (prod / 'production.lock').touch()
        ledger = sqlite3.connect(prod / 'guide-tasks.sqlite')
        ledger.execute('CREATE TABLE guide_tasks(job_key,library,authorization,credits,task_id,status)')
        reviews = {}
        timeline = {}
        files = {}
        grant = {'version': 'synthetic-v1', 'authorizationRef': 'test-auth', 'presenterRevision': 'test-presenter'}
        write(prod / 'directions.json', {'grant': grant})
        for ident, clip in clips.items():
            script_hash = sha(clip['script'].encode())
            key = 'job-' + ident
            task = 'task-' + ident
            duration = 1
            cues = [{'startMs': 0, 'endMs': 1000, 'text': clip['script']}]
            binary = ('synthetic bytes ' + ident).encode()
            photo = ('synthetic image ' + ident).encode()
            hashes = {'mp4': sha(binary), 'jpg': sha(photo)}
            (masters / (ident + '.mp4')).write_bytes(binary)
            (masters / (ident + '.jpg')).write_bytes(photo)
            (draft / (ident + '.vtt')).write_text(gp.captions(clip, cues, 1000))
            write(masters / (ident + '.json'), {'clip': ident, 'scriptSha256': script_hash, 'seconds': duration, 'mediaSha256': hashes, 'presenterSeconds': 1})
            reviews[ident] = {'state': 'pending', 'model': gp.MODEL, 'scriptSha256': script_hash, 'durationMs': 1000, 'mediaSha256': hashes, 'cues': cues, 'checks': dict.fromkeys(('identity', 'spokenMeaning', 'timing', 'framing', 'captions', 'rights'), False)}
            timeline[ident] = {'scriptSha256': script_hash, 'duration': 1}
            files[ident + '.mp4'] = {'sha256': hashes['mp4'], 'bytes': len(binary), 'url': 'https://synthetic.invalid/opaque.txt'}
            approval = {'presenterRevision': 'test-presenter', 'clipId': ident, 'scriptSha256': script_hash, 'model': gp.MODEL, 'authorizationRef': 'test-auth', 'plannedSeconds': 1, 'maxCredits': 1, 'sourceApprovalRef': 'synthetic', 'voiceAuthorizationRef': 'synthetic'}
            write(prod / (ident + '.bind.json'), {'jobKey': key, 'row': {'approval': approval}})
            ledger.execute('INSERT INTO guide_tasks VALUES(?,?,?,?,?,?)', (key, 'synthetic-v1', 'test-auth', 1, task, 'success'))
            write(prod / key / 'recovered.json', {'jobKey': key, 'clipId': ident, 'taskId': task, 'authorizationRef': 'test-auth', 'scriptSha256': script_hash, 'model': gp.MODEL, 'creditsConsumed': 1})
            write(prod / key / 'submission.json', {'task_id': task, 'model_id': gp.MODEL, 'adapter': '74-kie-live-adapter', 'adapter_mode': 'active'})
        ledger.commit()
        ledger.close()
        write(draft / 'review.json', {'state': 'pending', 'authorizationRef': '', 'version': 'synthetic-v1', 'language': 'en', 'clips': reviews})
        write(media / 'timed/timeline.json', timeline)
        receipt = {'locationId': 'synthetic-location', 'mode': 'protected', 'inventoryMatched': 13, 'pending': False, 'files': files}
        write(media / 'ghl/protected.json', receipt)
        account = d / 'account.json'
        pin = d / 'expected.json'
        identity = {'locationId': 'synthetic-location', 'locationName': 'Synthetic Company'}
        write(account, identity)
        write(pin, identity)
        env = {'PATH': os.environ['PATH'], 'ROOT': str(root), 'TMPDIR': str(tmp), 'PYTHONDONTWRITEBYTECODE': '1', 'ATS_GUIDE_EXPECTED_ACCOUNT_FILE': str(pin)}

        def run(name, e=None):
            args = [sys.executable, '-B', str(pkg / 'stage_pre_release.py'), str(media), str(account), str(d / name)]
            return subprocess.run(args, env=env if e is None else e, capture_output=True, text=True)
        valid = run('valid')
        assert valid.returncode == 0, (valid.stdout, valid.stderr)
        outdir = d / 'valid'
        manifest = json.loads((outdir / 'pre-release.json').read_text())
        assert len(manifest['clips']) == 13 and manifest['mediaOwner'] == identity['locationName']
        assert len(list(outdir.iterdir())) == 54
        for name, mut in [('wrong-id', {'locationId': 'other', 'locationName': 'Synthetic Company'}), ('wrong-name', {'locationId': 'synthetic-location', 'locationName': 'Other'}), ('missing-id', {'locationName': 'Synthetic Company'})]:
            write(pin, mut)
            result = run(name)
            assert result.returncode != 0 and (not (d / name).exists()), name
        write(pin, identity)
        receipt['locationId'] = 'other'
        write(media / 'ghl/protected.json', receipt)
        assert run('wrong-receipt').returncode != 0 and (not (d / 'wrong-receipt').exists())
        receipt['locationId'] = 'synthetic-location'
        write(media / 'ghl/protected.json', receipt)
        env_same = dict(env)
        env_same['ATS_GUIDE_EXPECTED_ACCOUNT_FILE'] = str(account)
        assert run('same-file', env_same).returncode != 0
        pin.chmod(420)
        assert run('insecure').returncode != 0
        pin.chmod(384)
        env2 = dict(env)
        env2.pop('ATS_GUIDE_EXPECTED_ACCOUNT_FILE')
        assert run('missing-pin', env2).returncode != 0
        pin.unlink()
        pin.symlink_to(account)
        assert run('symlink').returncode != 0
        print('PASS real CLI 13-clip synthetic assembly (54 outputs), wrong ID/name/receipt, malformed pin, insecure pin, missing pin, same-file pin and symlink refused')
