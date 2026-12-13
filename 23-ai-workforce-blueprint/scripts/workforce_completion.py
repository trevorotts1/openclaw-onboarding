"""Shared, fail-closed build and closeout verification (Python 3.9+)."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from workforce_state import update, read, atomic_write
from interview_eligibility import eligible_status

REQUIRED_CHECKS = ('registration', 'postBuild', 'qc', 'libraries')
# BU-57 (decision D-7): the presentation runtime is NOT a required check. It is
# probed separately (qc-completeness.sh --deps-only) and recorded, never enforced:
# missing presentation tools are a closeout blocker, not a reason to keep the
# whole company unbuilt.
PRESENTATION_DEPS_CLASS = 'presentation-tools-missing'
DEPS_ONLY_TIMEOUT = 120

def probe_presentation_deps(scripts, env=None):
    """Run only the presentation-dependency block: 0 present, 6 missing, 124 could not run."""
    probe_env = dict(env if env is not None else os.environ)
    probe_env.pop('QC_SKIP_PRESENTATION_DEPS', None)
    try:
        return subprocess.run(['bash', str(scripts / 'qc-completeness.sh'), '--deps-only'],
                              env=probe_env, timeout=DEPS_ONLY_TIMEOUT).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 124
CC_PHASES = ('commandCenterBuildFresh','commandCenterWorkspacesSeeded','commandCenterDepartmentsSynced',
             'commandCenterMdContentSynced','commandCenterDashboardContentSeeded','commandCenterDeptRuntimeParity','commandCenterTenantReady')

class UnownedBuildState(ValueError):
    pass

def has_build_identity(state):
    # Legacy builds may have only their client slug; preserve that existing
    # identity. Operational failure/verification metadata is never ownership.
    return any(isinstance(state.get(key),str) and state[key].strip() not in ('','default')
               for key in ('companyId','companySlug','clientSlug'))

def require_build_identity(state):
    if not has_build_identity(state):
        raise UnownedBuildState('No client build identity exists; complete onboarding intake before build/closeout verification')

# Department subdirectories that are RUNTIME or TOOLING, not build artifacts:
# written after finalize by the workforce itself (presentations/runs/*.json is
# rewritten every few minutes by the scheduler; memory/, conversational-logs/,
# logs/ and artifacts/ by normal work) or re-synced by every update roll
# (scripts/, intake/, fish-audio/, ...). Hashing them made evaluate() report
# changed-or-missing-artifacts minutes after finalize. These are the runtime
# names in verify-wiring.sh NON_ROLE_DIR_NAMES; its content containers (sops/,
# roles/, devils-advocate/, templates/, assets/) stay in the digest.
DEPT_RUNTIME_DIRS=frozenset({'memory','conversational-logs','logs','artifacts','runs','scripts',
                             'intake','fish-audio','release-matrix','contract'})
# v1 hashed every .md/.json under the tree. Evidence recorded without a
# digestVersion is re-checked with v1, so no already-verified build flips on update.
# v3 additionally skips the workforce's own memory/instruction files at any depth:
# the agent rewrites them as it works, and they are state, not build artifacts.
# v4 (ROW-A26) additionally skips the seven head files at the top of a head's
# PHYSICAL_HOME folder (General: operations-delivery/general-task). v1-v3 rules
# are byte-for-byte unchanged, so an evidence recorded at an older version is
# re-checked exactly as before.
DIGEST_VERSION=4
RUNTIME_FILE_NAMES=frozenset({'MEMORY.md','HEARTBEAT.md','AGENTS.md','TOOLS.md','USER.md','persona-matrix.md','dept-default-models.json'})
# CORE-07: the seven agent files that ARE a department head's own workspace, at
# the top of its department folder, are state written after finalize (and by the
# head itself as it works) -- never build artifacts. They are skipped at every
# digest version, and ONLY when the folder really is a department container: an
# old flat layout keeps every specialty folder a workspace, so a legacy box's
# hash is byte-identical to the released code's (no finished client flips). A
# specialty folder's own SOUL.md/IDENTITY.md are still hashed.
HEAD_FILE_NAMES=frozenset({'AGENTS.md','TOOLS.md','USER.md','MEMORY.md','HEARTBEAT.md','SOUL.md','IDENTITY.md'})
# WF-05: a department folder above the specialty is not part of a file's
# identity. Dropping it for EVERY version makes the digest of a regrouped tree
# equal the digest before the regroup, so no finished client is un-finished and
# nothing has to be re-stamped. Fail-closed: an unreadable naming map drops
# nothing, which is the pre-WF-05 behaviour.
_DEPARTMENT_IDS=None

def department_ids():
    global _DEPARTMENT_IDS
    if _DEPARTMENT_IDS is None:
        try:
            data=json.loads((Path(__file__).resolve().parent.parent/'department-groups.json').read_text(encoding='utf-8'))
            _DEPARTMENT_IDS=frozenset((data.get('departments') or {}).keys())
        except (OSError,ValueError):
            _DEPARTMENT_IDS=frozenset()
    return _DEPARTMENT_IDS

_HEAD_HOMES=None

def head_homes():
    """(('operations-delivery','general-task'),): head workspaces outside a department folder.

    General is a table department with no container of its own; its head's
    workspace is ``general-task`` under its PHYSICAL_HOME department
    (``department_groups.PHYSICAL_HOME``), two levels down, where the CORE-07
    head skip does not reach. Read from the naming map; empty (skip nothing,
    the pre-ROW-A26 behaviour) when no such home can be read.
    """
    global _HEAD_HOMES
    if _HEAD_HOMES is None:
        homes=[]
        layout=_layout()
        groups=getattr(layout,'department_groups',None) if layout is not None else None
        if groups is not None:
            try:
                data=json.loads(groups.OUTPUT.read_text(encoding='utf-8'))
                for dept_id,card in (data.get('departments') or {}).items():
                    for key in ('specialties','industry','library_only','compatibility'):
                        for name in ((card or {}).get(key) or ()):
                            home=groups.PHYSICAL_HOME.get(str(name))
                            if home and home!=dept_id:
                                homes.append((home,str(name)))
            except (OSError,ValueError,AttributeError):
                homes=[]
        _HEAD_HOMES=tuple(sorted(set(homes)))
    return _HEAD_HOMES

def _layout():
    """department_layout, the ONE container predicate (F-02). None when absent."""
    try:
        import department_layout
        return department_layout
    except Exception:  # noqa: BLE001 - a missing helper must never break a digest
        return None

def is_department_container(path):
    """True when `path` is a department CONTAINER, not a client folder.

    F-02 (I-04): a client may name its own top-level folder `customer-success`
    and keep `customer-success/01-lead` inside it. That is not the ten-department
    layout. A folder is a container only when it carries the marker file this
    migration writes, or holds at least one known specialty folder.
    """
    layout=_layout()
    if layout is not None:
        return layout.is_department_container(path)
    return (Path(path)/'.department-container').is_file()

def artifact_digest(root,version=DIGEST_VERSION):
    if not root or not Path(root).is_dir():
        return None
    entries=[]; _containers={}
    for path in Path(root).rglob('*'):
        if any(part in ('r1-carry','r1-carry-orphan','.r1-carry','.r1-carry-orphan') for part in path.relative_to(root).parts[:-1]):continue
        if path.is_file() and not path.is_symlink() and path.suffix in ('.md','.json'):
            rel=path.relative_to(root)
            # CORE-07: a head file directly inside a department CONTAINER is that
            # head's workspace, not an artifact -- skipped at EVERY version. An
            # old flat layout has no containers, so its hash is unchanged.
            if len(rel.parts)==2 and path.name in HEAD_FILE_NAMES and rel.parts[0] in department_ids():
                if rel.parts[0] in _containers:container=_containers[rel.parts[0]]
                else:container=_containers[rel.parts[0]]=is_department_container(Path(root)/rel.parts[0])
                if container:continue
            # ROW-A26 / v4: a head's PHYSICAL_HOME workspace (General lives at
            # operations-delivery/general-task) is the same head's own files two
            # levels down, where the skip above cannot reach. Same conditions:
            # a REAL department container above it, so a legacy flat box and a
            # client's own folder keep every byte they had.
            if (version>=4 and len(rel.parts)==3 and path.name in HEAD_FILE_NAMES
                    and rel.parts[0] in department_ids()
                    and (rel.parts[0],rel.parts[1]) in head_homes()):
                if rel.parts[0] in _containers:container=_containers[rel.parts[0]]
                else:container=_containers[rel.parts[0]]=is_department_container(Path(root)/rel.parts[0])
                if container:continue
            # QC2 fix (WF-05 invariant): the SAME head-home skip in the OLD flat
            # layout, where general-task sits at the top level -- SOUL.md and
            # IDENTITY.md only. The other five already skip at v3+ via
            # RUNTIME_FILE_NAMES. Without this, v4 changes across the
            # ten-department regroup and migrate refuses on the dry copy.
            if (version>=4 and len(rel.parts)==2 and path.name in ('SOUL.md','IDENTITY.md')
                    and rel.parts[0] in {name for _dept,name in head_homes()}):
                continue
            # F-02: drop the department segment ONLY when it really is a
            # container; a client folder that merely shares a department's
            # name keeps every one of its path parts.
            if rel.parts and rel.parts[0] in department_ids() and is_department_container(Path(root)/rel.parts[0]):
                rel=Path(*rel.parts[1:])
            if version>=2 and len(rel.parts)>2 and rel.parts[1].lower() in DEPT_RUNTIME_DIRS:continue
            if version>=3 and path.name in RUNTIME_FILE_NAMES:continue
            # F-02: the container marker is layout metadata, never an artifact.
            if path.name=='.department-container':continue
            entries.append((str(rel),path))
    digest=hashlib.sha256(); count=0
    # Sorted by canonical path so a regrouped tree hashes in the same order as the
    # old layout; the real path breaks ties so duplicate canonical names stay stable.
    for rel,path in sorted(entries,key=lambda entry:(entry[0],str(entry[1]))):
        digest.update(rel.encode());digest.update(path.read_bytes());count+=1
    return digest.hexdigest() if count else None

# v1 hashed whole canonicalReconciliation and interviewProgress objects, so a
# reconcile timestamp or a late progress stamp un-verified a finished build.
# v2 hashes only the owner's decisions, the chosen departments and the merge
# decisions, and drops interviewProgress. Evidence without inputDigestVersion is
# re-checked with v1, so an already-verified build does not flip on update.
INPUT_DIGEST_VERSION=2
INPUT_DIGEST_V1_KEYS=('companyId','companySlug','interviewComplete','interviewCompletedAt','confirmationsComplete','canonicalReconciliation','interviewAnswers','answers','interviewProgress')

def input_digest(state,version=INPUT_DIGEST_VERSION):
    if version>=2:
        canonical=state.get('canonicalReconciliation')
        canonical=canonical if isinstance(canonical,dict) else {}
        chosen=canonical.get('chosenDepartments')
        chosen=chosen.get('slugs') if isinstance(chosen,dict) else None
        payload={'companyId':state.get('companyId'),'companySlug':state.get('companySlug'),
                 'interviewComplete':state.get('interviewComplete'),'interviewCompletedAt':state.get('interviewCompletedAt'),
                 'confirmationsComplete':state.get('confirmationsComplete'),'interviewAnswers':state.get('interviewAnswers'),
                 'answers':state.get('answers'),
                 'canonicalReconciliation':{'decisions':canonical.get('decisions'),'chosen':chosen,'mergeDecisions':canonical.get('mergeDecisions')}}
    else:
        payload={k:state.get(k) for k in INPUT_DIGEST_V1_KEYS}
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()

def _tree_departments_done(state):
    """DEC8 row B9: 'departments' judged by the TREE on a converted box.

    A converted box (rosterModel=core-v1, the marker core-company-convert writes)
    still holds the old fine-grained rows in the record while the tree on disk is
    the ten-department layout, so the record can never read all-done there and
    buildCompletedAt could never stand. On such a box the departments leg is the
    tree's own answer (build_completion_report.count, the one reader). Any other
    box, or any tree that cannot be read, answers None and the record rule above
    stands unchanged. Read-only.
    """
    if state.get('rosterModel') != 'core-v1':
        return None
    try:
        import build_completion_report as report
    except Exception:  # noqa: BLE001 - a missing helper keeps today's answer
        return None
    evidence = state.get('buildArtifactVerification') or {}
    root = evidence.get('root')
    if not root:
        return None
    try:
        word, _done, _total, _rows, _reason = report.count(state, Path(root))
    except Exception:  # noqa: BLE001 - unreadable is never a pass
        return None
    return word == 'complete'
def chain_digest_stamp(artifact_root):
    """(root, stamp) for a WS19 own-file rewrite, or (None, {}).

    WS19's ``core_files.py --apply`` edits a department's own files in place.
    Its receipt proves every edit, but the settled verification digest still
    hashes (the receipt is outside the departments tree, and the generated
    chain line inside an IDENTITY.md is). One stamp here lets the apply hold
    the same verification it held before the rewrite (PR 4218 F1), the same
    contract every other same-build tool keeps.
    """
    root = (Path(artifact_root) if artifact_root else None)
    if root is None or not root.is_dir():
        return None, {}
    try:
        stamp = artifact_digest(str(root))
    except OSError:
        return None, {}
    if not stamp:
        return None, {}
    return str(root), {'root': str(root), 'digest': stamp, 'digestVersion': DIGEST_VERSION}

def verify_receipt_row(state):
    """The WS19 same-build receipt row, if it is usable: ``{'root', 'artifactDigest', 'digestVersion'}``.

    The row may live either on the tool's own receipt file (beside the
    workspace root) or, once stamped, inside the settled verification
    receipt's ``coreFiles`` slot -- one row, two places: the apply writes
    the file, and finalize stamps the settled one from the file (never the
    other way). Fail-closed: an unreadable or mismatched row reads as no row.
    """
    if not isinstance(state, dict):
        return None
    recorded = (state.get('completionVerification') or {}).get('coreFiles')
    root = (state.get('buildArtifactVerification') or {}).get('root')
    if not isinstance(recorded, dict) or not recorded.get('artifactDigest'):
        recorded = None
        if root:
            try:
                data = json.loads((Path(root).parent / '.core-files.receipt.json')
                                  .read_text(encoding='utf-8'))
            except (OSError, ValueError):
                data = None
            row = data.get('coreFiles') if isinstance(data, dict) else None
            if (isinstance(row, dict) and row.get('artifactDigest')
                    and row.get('root') == root):
                recorded = row
    if not isinstance(recorded, dict) or not recorded.get('artifactDigest'):
        return None
    return {'root': recorded.get('root'),
            'artifactDigest': recorded.get('artifactDigest'),
            'digestVersion': recorded.get('digestVersion') or DIGEST_VERSION}

def converted_department_counts(state):
    """(done, total) for a converted box, counted the way the tree lists.

    DEC8 FIX-L1 / WS17-a(3) (the WS17-to-WS21 hop4 handoff): the build record
    keeps the old fine-grained departments (operator Mac: 37 of 64, parked
    since August 19) while the tree on disk holds the ten heads, General and
    the custom departments, so "every record department done" can never hold
    and buildCompletedAt is never stamped. Count the tree the way
    department_layout.iter_specialties lists it: one requirement per known
    department folder (done when a done record entry maps to it through
    department_groups.department_of, aliases included), one per custom
    department folder (done when the record has that exact id done), plus one
    per present department container holding no specialties yet. Returns None
    when the record, the tree root or the lister is unreadable, so the legacy
    all-done rule stands unchanged. Read-only.
    """
    try:
        import department_layout
        import department_groups
    except Exception:
        return None
    evidence = state.get('buildArtifactVerification') or {}
    root = evidence.get('root') if isinstance(evidence, dict) else None
    if not root or not Path(root).is_dir():
        return None
    depts = state.get('departments')
    if not isinstance(depts, list) or not depts:
        return None
    done_ids = set()
    for entry in depts:
        if not isinstance(entry, dict):
            return None
        key = str(entry.get('id') or entry.get('slug') or entry.get('name') or '').strip()
        if key and entry.get('status') == 'done':
            done_ids.add(key)
    requirements = []
    known = set()
    try:
        rows = [(dep, spec) for dep, spec, _path in department_layout.iter_specialties(root)]
        containers = department_layout.physical_container_ids()
    except Exception:
        return None
    for dep, spec in rows:
        if dep == 'custom':
            requirements.append(spec in done_ids)
        else:
            known.add(dep)
    for dep in sorted(known):
        requirements.append(any(department_groups.department_of(i) == dep for i in done_ids))
    for cid in containers:
        if cid in known:
            continue
        folder = Path(root) / cid
        if folder.is_dir() and department_layout.is_department_container(folder):
            requirements.append(any(department_groups.department_of(i) == cid for i in done_ids))
    if not requirements:
        return None
    return (sum(1 for met in requirements if met), len(requirements))

def evaluate(state):
    missing=[];checks=state.get('buildChecks') or {};build_id=state.get('buildId')
    for check in REQUIRED_CHECKS:
        evidence=checks.get(check) or {}
        if not build_id or evidence.get('status')!='pass' or evidence.get('buildId')!=build_id:
            missing.append(check)
    if state.get('interviewComplete') is not True or not eligible_status((state.get('interviewQc') or {}).get('status')):missing.append('interview')
    for key in ('roleLibraryStatus','sopLibraryStatus'):
        if state.get(key)!='done':missing.append(key)
    if state.get('commsAutomationStatus') not in ('done','not-applicable','deferred'):missing.append('communications')
    depts=state.get('departments')
    legacy_ok=isinstance(depts,list) and bool(depts) and all(isinstance(d,dict) and d.get('status')=='done' for d in depts)
    tree_ok=_tree_departments_done(state)
    if tree_ok is not None:
        # Converted box (rosterModel=core-v1): the tree is the authority,
        # judged by the one reader (B9). The record's old fine-grained rows
        # can neither block nor pass it.
        if not tree_ok:missing.append('departments')
    elif not legacy_ok:
        # FIX-L1: the converted-tree count can only rescue a record that the
        # legacy rule rejects; legacy all-done stays the contract.
        converted=converted_department_counts(state)
        if converted is None or converted[0]!=converted[1]:missing.append('departments')
    if state.get('buildType')=='standard-first' and state.get('confirmationsComplete') is not True:missing.append('confirmations')
    evidence=state.get('buildArtifactVerification') or {}
    if evidence.get('inputDigest')!=input_digest(state,evidence.get('inputDigestVersion',1)):missing.append('changed-inputs')
    try:current=artifact_digest(evidence.get('root'),evidence.get('digestVersion',1))
    except OSError:current=None
    if not current or current!=evidence.get('digest'):missing.append('changed-or-missing-artifacts')
    return missing

PROGRESS_STAGES=('manifest','research','departments','roles','assembly')
PROGRESS_RUNNING_MINUTES=30

def verification_without_checked_at(verification):
    if not isinstance(verification,dict):return None
    return {k:v for k,v in verification.items() if k!='checkedAt'}

def progress_is_running(progress,build_id,minutes=PROGRESS_RUNNING_MINUTES):
    """True while a build is writing its own progress (a fresh, unfinished stage)."""
    if progress.get('build_id')!=build_id:return False
    if progress.get('stage') not in PROGRESS_STAGES:return False
    try:when=datetime.fromisoformat(str(progress.get('updated_at')).replace('Z','+00:00'))
    except ValueError:return False
    if when.tzinfo is None:when=when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc)-when).total_seconds()<minutes*60

def finalize(path,check_results=None,artifact_root=None,presentation_deps=None):
    def mutate(state):
        require_build_identity(state)
        now=datetime.now(timezone.utc).isoformat();state.setdefault('buildId',str(uuid.uuid4()))
        if check_results is not None:
            checks=state.setdefault('buildChecks',{})
            for name,rc in check_results.items():
                checks[name]={'status':'pass' if rc==0 else 'failed','returnCode':rc,'checkedAt':now,'buildId':state['buildId']}
            root=artifact_root or (state.get('buildArtifactVerification') or {}).get('root')
            state['buildArtifactVerification']={'root':str(root) if root else None,'digest':artifact_digest(root),'digestVersion':DIGEST_VERSION,'inputDigest':input_digest(state),'inputDigestVersion':INPUT_DIGEST_VERSION}
        if presentation_deps is not None:
            # BU-57: record the non-required probe as a plain integer result, and
            # carry a missing presentation runtime as a closeout blocker instead
            # of failing a required check.
            state.setdefault('buildChecks',{})['presentationDeps']=presentation_deps
            blockers=[b for b in (state.get('closeoutBlockers') or [])
                      if not (isinstance(b,dict) and b.get('class')==PRESENTATION_DEPS_CLASS)]
            if presentation_deps==6:
                blockers.append({'class':PRESENTATION_DEPS_CLASS,'returnCode':6,'recordedAt':now,
                                 'detail':'presentation runtime tools are missing (qc-completeness.sh --deps-only exited 6); closeout cannot render the presentation artifacts until they are installed'})
            if blockers:state['closeoutBlockers']=blockers
            else:state.pop('closeoutBlockers',None)
        # WS21-f / PR 4218 F1: a WS19 own-file rewrite (core_files.py --apply)
        # edits exactly the files this digest hashes and must read the same
        # verification as before the rewrite: the box's settled verification
        # receipt and the closeout both judge by buildArtifactVerification.
        # The tool re-derives the digest of the rewrite (see its
        # chain_digest_stamp entry point) and records it in its receipt;
        # finalize re-stamps evidence with a row that names this artifact root
        # and holds the fresh digest. Fail-closed: no row -> verification
        # keeps its old bytes and any pending verdict stays pending; a row
        # whose digest has no matching recorded digest is ignored. The
        # inputDigest is untouched: the rewrite changes no owner input.
        prior_evidence = state.get('buildArtifactVerification') or {}
        prior_digest = prior_evidence.get('digest')
        receipt_row = verify_receipt_row(state)
        if receipt_row is not None:
            if (prior_digest and prior_digest != receipt_row['artifactDigest']
                    and prior_evidence.get('root') == receipt_row['root']):
                state['buildArtifactVerification'] = {
                    'root': receipt_row['root'],
                    'digest': receipt_row['artifactDigest'],
                    'digestVersion': receipt_row['digestVersion'],
                    'inputDigest': prior_evidence.get('inputDigest'),
                    'inputDigestVersion': prior_evidence.get('inputDigestVersion')}
        missing=evaluate(state)
        verification={'version':1,'buildId':state['buildId'],'companyId':state.get('companyId'),
                      'status':'verified' if not missing else 'pending','checkedAt':now,'unmetRequirements':missing,'inputDigest':input_digest(state),'artifactDigest':(state.get('buildArtifactVerification') or {}).get('digest')}
        # The 15-minute re-check must not rewrite the state file when nothing but the
        # timestamp changed: keep the receipt it already holds.
        if verification_without_checked_at(state.get('completionVerification'))!=verification_without_checked_at(verification):
            state['completionVerification']=verification
        if missing:
            state.pop('buildCompletedAt',None)
            if state.get('closeoutStatus') in ('done','sent'):state['closeoutStatus']='partial'
        else:
            state.setdefault('buildCompletedAt',now)
            if state.get('closeoutStatus') not in ('generating','partial','sent','done'):state['closeoutStatus']='pending'
        return not missing
    try:result=update(path,mutate)
    except UnownedBuildState:return False
    # Resume completion also updates the exact company/build progress record.
    state=read(path);root=(state.get('buildArtifactVerification') or {}).get('root')
    if root:
        target=Path(root).parent/'build-progress.json'
        try:progress=json.loads(target.read_text()) if target.is_file() else {}
        except (ValueError,OSError):progress={}
        if not isinstance(progress,dict):progress={}
        progress.setdefault('departments',[]);progress.setdefault('documents_total',0)
        progress.setdefault('documents_complete',0);progress.setdefault('eta_minutes',0)
        verification=state['completionVerification']
        wanted={'stage':'complete' if result else 'validating','company_slug':state.get('companySlug'),'build_id':state.get('buildId'),
                'completion_verification':verification,'updated_at':verification['checkedAt'],
                'message':'Your workforce is verified.' if result else 'Your workforce is being checked.'}
        if result:wanted['completed_at']=state['buildCompletedAt']
        if not result and progress_is_running(progress,state.get('buildId')):
            # A build is writing its own progress: keep its stage and message and only
            # record the verification outcome.
            if verification_without_checked_at(progress.get('completion_verification'))!=verification_without_checked_at(verification):
                progress['completion_verification']=verification
                atomic_write(target,progress)
        elif (progress.get('stage')!=wanted['stage'] or progress.get('build_id')!=wanted['build_id']
              or verification_without_checked_at(progress.get('completion_verification'))!=verification_without_checked_at(verification)):
            progress.update(wanted)
            if not result:progress.pop('completed_at',None)
            atomic_write(target,progress)
    return result

def refresh(path):
    """Recheck old/failed builds without trusting historical stamps. Bounded subprocesses."""
    state=read(path);scripts=Path(__file__).parent
    if not has_build_identity(state):return False
    env=dict(os.environ,WORKFORCE_BUILD_STATE_FILE=str(path),WORKFORCE_PYTHON=sys.executable)
    slug=state.get('companySlug') or state.get('clientSlug')
    if not slug:return finalize(path)
    env['OPENCLAW_COMPANY_SLUG']=slug
    qc_env=dict(env,QC_SKIP_PRESENTATION_DEPS='1')
    commands={'registration':['bash',str(scripts/'verify-wiring.sh'),'--all'],
              'postBuild':[sys.executable,str(scripts/'post-build-role-workspaces.py'),'--company-slug',slug],
              'qc':['bash',str(scripts/'qc-completeness.sh'),'--quiet'],
              'libraries':['bash',str(scripts/'verify-library-gate.sh')]}
    results={}
    for name,command in commands.items():
        try:results[name]=subprocess.run(command,env=(qc_env if name=='qc' else env),timeout=300).returncode
        except (OSError,subprocess.TimeoutExpired):results[name]=124
    deps_rc=probe_presentation_deps(scripts,env)
    root=(read(path).get('buildArtifactVerification') or {}).get('root')
    if not root:
        sys.path.insert(0,str(scripts.parent.parent/'shared-utils'))
        from detect_platform import get_openclaw_paths
        root=str(get_openclaw_paths()['company_root']/slug/'departments')
    return finalize(path,results,root,presentation_deps=deps_rc)

def closeout_artifact_digest(state):
    keys=('infographic1Url','infographic2Url','celebrationVideoUrl','notionRootPageUrl','commandCenterUrl','messagesDelivered','ownerChat')
    return hashlib.sha256(json.dumps({k:state.get(k) for k in keys},sort_keys=True).encode()).hexdigest()

# A closeout is done when the owner has what was delivered. The Notion tree and
# the celebration video are the two legs an owner may never be able to receive (a
# client that never shares a page with the integration; a vendor that keeps
# failing). Those legs are WAIVED and reported instead of blocking the closeout
# forever (decision D-8). Everything else (infographics, delivery confirmation,
# command center) is still required.
CLOSEOUT_LEGS=('notion','celebration-video')
NOTION_WAIVED_PREFIXES=('failed:ownership-unverified','failed:no-shared-page','skipped')

def waived_closeout_legs(state):
    waived=set()
    listed=state.get('closeoutWaivedLegs')
    if isinstance(listed,list):
        waived.update(leg for leg in listed if isinstance(leg,str) and leg in CLOSEOUT_LEGS)
    legs=state.get('closeoutLegStatus')
    notion=legs.get('notion') if isinstance(legs,dict) else None
    if isinstance(notion,str) and notion.startswith(NOTION_WAIVED_PREFIXES):waived.add('notion')
    return [leg for leg in CLOSEOUT_LEGS if leg in waived]

def finalize_closeout(path):
    def mutate(state):
        require_build_identity(state)
        # Closeout judges the build by its settled verification receipt, not by
        # re-evaluating inputs and artifacts: runtime writes after finalize must
        # not un-verify a build that was already verified.
        verification=state.get('completionVerification') or {}
        missing=[]
        if not (isinstance(verification,dict) and verification.get('status')=='verified'
                and verification.get('buildId') and verification.get('buildId')==state.get('buildId')):
            missing.append('build-not-verified')
        if state.get('commandCenterStatus')!='done' or any(state.get(k) is not True for k in CC_PHASES):missing.append('command-center')
        if state.get('qualityHeld'):missing.append('quality-held')
        waived=waived_closeout_legs(state)
        for key,leg in (('infographic1Url',None),('infographic2Url',None),
                        ('celebrationVideoUrl','celebration-video'),('notionRootPageUrl','notion')):
            if leg and leg in waived:continue
            if not state.get(key):missing.append(key)
        delivery=state.get('telegramDeliveryVerification') or {}
        if (delivery.get('status')!='pass' or delivery.get('authority') not in ('gateway-json-registry','gateway-sqlite-plugin-state')
            or delivery.get('buildId')!=state.get('buildId')
            or delivery.get('artifactDigest')!=closeout_artifact_digest(state)
            or any(not any(r.get('n')==slot and r.get('verdict') in ('pass-present','pass-verified-receipt') and r.get('messageId') for r in delivery.get('results',[]) if isinstance(r,dict)) for slot in (1,6,7))):
            missing.append('delivery-unverified-or-stale')
        now=datetime.now(timezone.utc).isoformat()
        state['closeoutVerification']={'version':1,'buildId':state.get('buildId'),'status':'verified' if not missing else 'pending',
                                      'checkedAt':now,'unmetRequirements':missing}
        if missing:
            if state.get('closeoutStatus') in ('done','sent'):state['closeoutStatus']='partial'
            return False
        if waived:state['closeoutWaivedLegs']=waived
        state.update(closeoutStatus='done',closeoutCompletedAt=now,closeoutPendingSlots=[],closeoutFailureReason=None)
        state.pop('closeoutCriticalFailed',None)
        state['closeoutCleanupPending']=True
        return True
    try:return update(path,mutate)
    except UnownedBuildState:return False

def completion_check(path,departments=None):
    """Read-only completion verdict (DEC8 addendum 21-f, row B8 / A-13).

    Returns ``(word, missing, rows, reason)``. ``word`` is ``complete``,
    ``not-complete`` or ``unread``; ``unread`` is never a pass. The verdict is
    ``evaluate()``'s own answer, so this check can never say complete where
    ``finalize()`` would not. Nothing is written: no lock, no state file, no
    progress record.
    """
    try:
        state=read(path)
    except (OSError,ValueError) as error:
        return 'unread',[],[],'build state is not readable (%s)' % type(error).__name__
    if not state:
        return 'unread',[],[],'no build state at %s' % path
    try:
        missing=evaluate(state)
    except Exception as error:  # noqa: BLE001 - a check that cannot evaluate never passes
        return 'unread',[],[],'the completion checks could not be evaluated (%s)' % type(error).__name__
    word='complete' if not missing else 'not-complete'
    rows=[]
    if departments is not None:
        tree=Path(departments)
        if not tree.is_dir():
            return 'unread',missing,[],'departments tree is not readable: %s' % departments
        rows=[{'id':child.name,'status':'present'} for child in sorted(tree.iterdir()) if child.is_dir()]
    else:
        listed=state.get('departments')
        if isinstance(listed,list):
            for entry in listed:
                if isinstance(entry,dict):
                    rows.append({'id':entry.get('slug') or entry.get('id'),'status':entry.get('status')})
    return word,missing,rows,None

if __name__=='__main__':
    if '--check' in sys.argv[1:]:
        rest=[a for a in sys.argv[1:] if a not in ('--check','--json')]
        tree=None
        if '--departments' in rest:
            at=rest.index('--departments')
            tree=rest[at+1] if at+1<len(rest) else None
            rest=rest[:at]+rest[at+2:]
        path=next((a for a in rest if not a.startswith('-')),None)
        if path is None:
            word,missing,rows,reason='unread',[],[],'no build state path given'
        else:
            word,missing,rows,reason=completion_check(path,tree)
        payload={'verdict':word,'missing':missing,'departments':rows}
        if reason:payload['reason']=reason
        if '--json' in sys.argv[1:]:
            print(json.dumps(payload))
        else:
            print('COMPLETION-CHECK: %s%s' % (word.upper(),' (%s)' % reason if reason else ''))
            for row in rows:
                print('DEPT %s: %s' % (row.get('id'),row.get('status')))
        raise SystemExit(0 if word=='complete' else 1 if word=='not-complete' else 2)
    path=sys.argv[1]
    if '--has-identity' in sys.argv:
        present=has_build_identity(read(path))
        print(json.dumps({'identityPresent':present}))
        sys.exit(0 if present else 1)
    if '--converted-counts' in sys.argv:
        counts=converted_department_counts(read(path))
        if counts is None:
            sys.exit(1)
        print('%d %d' % counts)
        sys.exit(0)
    verified=finalize_closeout(path) if '--closeout' in sys.argv else refresh(path) if '--refresh' in sys.argv else finalize(path)
    print(json.dumps({'verified':verified}))
    sys.exit(0 if verified else 1)
