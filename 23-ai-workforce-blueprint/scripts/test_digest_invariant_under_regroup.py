"""Regrouping a specialty into a department folder must not rewrite any recorded digest.

Fable plan WF-05 / R5-DIGEST (SUP-1796408333): the ten-department layout moves
``departments/<specialty>`` to ``departments/<department>/<specialty>``. The
artifact digest is bound into build evidence and the closeout receipt, so every
digest version must hash the same path before and after that move.
"""
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from workforce_completion import artifact_digest, finalize, REQUIRED_CHECKS
from workforce_state import atomic_write, update

# A sample of the ten groups the regroup moves specialties under.
GROUPS={'leadership-planning':('presentations',),'technology-automation':('engineering',)}

class DigestInvariantUnderRegroup(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.state=self.root/'state.json'
        self.art=self.root/'company'/'departments';self.art.mkdir(parents=True)
        # Old (flat) layout: the specialty sits directly under departments/.
        (self.art/'role.md').write_text('root role')
        pres=self.art/'presentations';pres.mkdir()
        (pres/'role.md').write_text('presentations role')
        (pres/'templates').mkdir();(pres/'templates'/'deck.md').write_text('deck')
        (pres/'runs').mkdir();(pres/'runs'/'watchdog.json').write_text('{"t":1}')
        (pres/'MEMORY.md').write_text('day 1')
        eng=self.art/'engineering';eng.mkdir();(eng/'role.md').write_text('engineering role')
        atomic_write(self.state,{'companyId':'fixture','companySlug':'fixture','buildId':'build-1',
                                 'interviewComplete':True,'interviewQc':{'status':'pass'},
                                 'interviewCompletedAt':'now','roleLibraryStatus':'done','sopLibraryStatus':'done',
                                 'commsAutomationStatus':'not-applicable',
                                 'departments':[{'slug':'engineering','status':'done'}]})
    def tearDown(self):
        self.temp.cleanup()
    def digests(self):
        return {version:artifact_digest(self.art,version) for version in (1,2,3)}
    def regroup(self):
        for department,specialties in GROUPS.items():
            folder=self.art/department;folder.mkdir()
            for specialty in specialties:(self.art/specialty).rename(folder/specialty)
    def checks(self):
        return {name:0 for name in REQUIRED_CHECKS}
    def state_digest(self):
        import json
        return json.loads(self.state.read_text())['buildArtifactVerification']['digest']
    def test_every_digest_version_is_invariant_under_regroup(self):
        before=self.digests()
        self.assertTrue(all(before.values()),before)
        self.regroup()
        self.assertEqual(before,self.digests())
    def test_regroup_keeps_build_verified_and_still_catches_edits(self):
        self.assertTrue(finalize(self.state,self.checks(),self.art))
        recorded=self.state_digest()
        self.regroup()
        # Re-check the evidence recorded BEFORE the move: no new digest may be written.
        self.assertTrue(finalize(self.state),self.state_digest())
        self.assertEqual(recorded,self.state_digest())
        # The contract is kept: an edit after the move still invalidates the build.
        (self.art/'technology-automation'/'engineering'/'role.md').write_text('edited after move')
        self.assertFalse(finalize(self.state))
    def test_legacy_v1_evidence_survives_regroup(self):
        self.assertTrue(finalize(self.state,self.checks(),self.art))
        def legacy(state):
            evidence=state['buildArtifactVerification'];evidence.pop('digestVersion')
            evidence['digest']=artifact_digest(self.art,1)   # v1 digest of the OLD layout
        update(self.state,legacy)
        self.regroup()
        self.assertTrue(finalize(self.state))   # evidence recorded before the move still verifies
    def test_runtime_dirs_stay_excluded_after_regroup(self):
        before=self.digests()
        (self.art/'presentations'/'runs'/'watchdog.json').write_text('{"t":2}')
        self.regroup()
        after=self.digests()
        self.assertEqual(before[2],after[2]);self.assertEqual(before[3],after[3])
        self.assertNotEqual(before[1],after[1])

if __name__=='__main__':
    unittest.main(verbosity=2)
