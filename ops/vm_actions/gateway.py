#!/usr/bin/env python3
from __future__ import annotations
import configparser, fcntl, fnmatch, hashlib, importlib.util, json, os, pwd, re, selectors, shutil, signal, socket, stat, subprocess, sys, tempfile, time, urllib.error, urllib.request, uuid
from pathlib import Path, PurePosixPath

# Load only the sibling installed with this trusted gateway, never candidate code.
_brief_spec=importlib.util.spec_from_file_location('vmops_brief',Path(__file__).with_name('ops_brief.py'))
ops_brief=importlib.util.module_from_spec(_brief_spec)
_brief_spec.loader.exec_module(ops_brief)
_projection_spec=importlib.util.spec_from_file_location('vmops_projection_io',Path(__file__).with_name('projection_io.py'))
projection_io=importlib.util.module_from_spec(_projection_spec)
_projection_spec.loader.exec_module(projection_io)
_ab_gate_spec=importlib.util.spec_from_file_location('vmops_ab_gate',Path(__file__).with_name('ab_gate_preflight.py'))
ab_gate=importlib.util.module_from_spec(_ab_gate_spec)
_ab_gate_spec.loader.exec_module(ab_gate)

SHA_RE=re.compile(r'[0-9a-f]{40}\Z')
MAX_PAYLOAD=128*1024*1024
OPS={'upload','deploy','bootstrap','status','exec','configure_jev','disable_jev','configure_jev_route_direct',
     'configure_jev_route_vercel','configure_jev_route_clef','configure_jev_route_clef_reuse','disable_jev_route',
     'diagnostics','github_auth_diagnostics','rebaseline','reconcile'}
TARGETS={'preview','production'}
DIAGNOSTICS_FILES=('ops/vm_actions/collect_diagnostics.py','ops/vm_actions/recover_soren_game.py','ops/vm_actions/runtime_registry.py','ops/vm_actions/scan_sys_tmp_test_artifacts.py','src/docich/runtime_backend.py',
                   'src/docich/pulse_volume.py','src/docich/corner_rotation.py','src/docich/stream_identity.py',
                   'src/docich/shared_overlay_owner.py','src/docich/bgm_owner.py',
                   'src/docich/game_switch.py','src/docich/hanjuku_manual_cancel.py',
                   'src/docich/hanjuku_manual_evidence.py',
                   'src/docich/naming.py','src/docich/tmux.py','src/docich/procs.py',
                   'src/docich/hanjuku_screen.py','src/docich/hanjuku_policy.py',
                   'src/docich/hanjuku_egg_reference.py',
                    'src/docich/hanjuku/state/regions.py',
                   'src/docich/semantic_decision/diagnostics.py','src/docich/semantic_decision/routes.py',
                   'ops/audio_priority/priority.py')
DIAGNOSTICS_TIMEOUT=60
DIAGNOSTICS_STDOUT_MAX=65536
DIAGNOSTICS_JSON_MAX=65536
DIAGNOSTICS_STR_MAX=500
DIAGNOSTICS_LIST_MAX=100
DIAGNOSTICS_KEY_MAX=128
DIAGNOSTICS_REDACT_KEYS=('API_KEY','TOKEN','SECRET','STREAM_KEY','PASSWORD','AUTHORIZATION','COOKIE','PRIVATE_KEY')
CONFIGURE_ERROR_RE=re.compile(rb'configuration failed: ([a-z][a-z0-9_]{0,80})')
# Fixed per-stage storage maintenance enums are safe to return from production
# exec: the grammar carries only reviewed stage/result/reason tokens, never
# paths, command text, counts or log fragments. Everything else remains in the
# private VM-side operation log.
EXEC_PUBLIC_STAGE_RE=re.compile(rb'stage=(?:journal_vacuum|apt_clean|snap_disabled|snapd_cache|docker_prune|logrotate_install|logrotate_run|sys_tmp_test_artifacts) result=(?:ok|failed) reason=(?:none|sudo_denied|command_failed|not_present|skipped)\Z')
EXEC_PUBLIC_STAGE_MAX=32
EXEC_PUBLIC_LOG_TAIL=65536
# The one-time Clef provisioning pair (#2301) and the fixed shape its account
# ID must have. Only configure_jev_route's clef route accepts two stdin values.
CLEF_ACCOUNT_ENV='DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID'
CLEF_TOKEN_ENV='DOCICH_JEV_CLOUDFLARE_API_TOKEN'
CLEF_ACCOUNT_RE=re.compile(r'[0-9a-f]{32}\Z')
CLEF_CREDENTIAL_MAX=8192
PROJECTION_REVIEW_PATH_MAX=25
BUNDLE_DIAGNOSTICS_MAX_ENTRIES=4096
BUNDLE_AGE_7D_SEC=7*24*60*60
BUNDLE_AGE_30D_SEC=30*24*60*60
GH_DIAGNOSTIC_PATH='/usr/local/bin:/usr/bin:/bin'
GH_DIAGNOSTIC_TIMEOUT=6
GH_DIAGNOSTIC_OUTPUT_MAX=16384
GH_DIAGNOSTIC_PREFLIGHT_TIMEOUT=8
OWNED_SUBMODULES={
    'games/soviet_now':'https://github.com/azumag/soviet_now.git',
    'games/hanjuku-sfc-speedrun':'https://github.com/azumag/hanjuku-sfc-speedrun.git',
}

def die(msg='VM operation rejected'):
    print(msg,file=sys.stderr); raise SystemExit(1)


UNEXPECTED_TRACEBACK_MAX = 32768

# The installed root-owned copy and the requested checkout use an explicit
# contract, not byte equality, to decide whether this process can serve a
# request. Compatible source cleanups therefore do not force an owner reinstall;
# only a newer required contract does. Version acquisition is fail-closed.
GATEWAY_CONTRACT_VERSION = 1
MIN_GATEWAY_CONTRACT_VERSION = 1
GATEWAY_INSTALL_DIR = Path('/usr/local/libexec/azumag-vm-ops')
GATEWAY_TRUSTED_UID = 0
GATEWAY_SOURCE_MAX = 256 * 1024
DRIFT_RECOVERY = 'rerun ops/vm_actions/install_vm_gateway.sh through the administrator path'
CONTRACT_VERSION_MAX = 999999

# Operations that only read VM state or export already-recorded evidence may
# expose source-compatibility metadata in their JSON result. Everything else is
# treated as mutating by default; newly added operations must explicitly opt in
# here only after review.
READ_ONLY_DRIFT_ACTIONS = frozenset({
    'status', 'diagnostics', 'github_auth_diagnostics',
    'hanjuku_evidence', 'hanjuku_evidence_query',
})


def drift_action_is_read_only(action):
    return action in READ_ONLY_DRIFT_ACTIONS


def _source_version(source, key):
    """Return one bounded integer assignment from fixed Python source bytes."""
    if not isinstance(key, bytes) or not re.fullmatch(rb'[A-Z][A-Z0-9_]*', key):
        raise ValueError('gateway_contract_version_invalid')
    pattern = rb'(?m)^' + re.escape(key) + rb'\s*=\s*([0-9]{1,6})\s*(?:#.*)?$'
    matches = re.findall(pattern, source)
    if len(matches) != 1:
        raise ValueError('gateway_contract_version_invalid')
    version = int(matches[0])
    if not 1 <= version <= CONTRACT_VERSION_MAX:
        raise ValueError('gateway_contract_version_invalid')
    return version


def source_contract_metadata(installed, checkout, *, source='gateway.py'):
    """Fixed public compatibility metadata for installed/checkout source bytes."""
    installed_version = _source_version(installed, b'GATEWAY_CONTRACT_VERSION')
    required_version = _source_version(checkout, b'MIN_GATEWAY_CONTRACT_VERSION')
    return {
        'gateway_contract_version': installed_version,
        'required_gateway_contract_version': required_version,
        'gateway_contract_compatible': installed_version >= required_version,
        'gateway_sha_differs': installed != checkout,
        'contract_source': source,
        'installed_sha': hashlib.sha256(installed).hexdigest(),
        'checkout_sha': hashlib.sha256(checkout).hexdigest(),
    }


def public_contract_metadata(contract):
    """Expose only informational SHA-difference metadata, never a recovery demand."""
    if contract is None or not contract.get('gateway_sha_differs'):
        return None
    return {
        'gateway_sha_differs': True,
        'gateway_contract_version': contract['gateway_contract_version'],
        'required_gateway_contract_version': contract['required_gateway_contract_version'],
        'contract_source': contract['contract_source'],
        'installed_sha': contract['installed_sha'],
        'checkout_sha': contract['checkout_sha'],
    }


class ContractIncompatible(ValueError):
    """Installed gateway is older than the reviewed checkout's required contract."""

    def __init__(self, contract):
        super().__init__('gateway_contract_incompatible')
        self.contract = contract


# Upload, deploy/rebaseline, and the pre-deploy status probe are bootstrap or
# recovery primitives: the requested commit is often not present in the
# production object database until the bundle is uploaded and staged. They may
# defer the checkout comparison, but only after the installed source itself has
# been trusted and parsed. Deploy and rebaseline re-check the full contract
# immediately after staging the reviewed objects and before any live mutation.
CHECKOUT_DEFERRED_ACTIONS = frozenset({'status', 'upload', 'deploy', 'rebaseline'})


def contract_status_for_operation(cfg, repo, sha, op, **kwargs):
    try:
        return installed_contract_status(cfg, repo, sha, **kwargs)
    except ValueError as exc:
        if op in CHECKOUT_DEFERRED_ACTIONS and str(exc) == 'checkout_source_unavailable':
            return None
        raise


def require_gateway_contract(cfg, repo, sha, **kwargs):
    contract = installed_contract_status(cfg, repo, sha, **kwargs)
    if contract is not None and not contract['gateway_contract_compatible']:
        raise ContractIncompatible(contract)
    return contract


def _trusted_source_read(path, *, trusted_uid=GATEWAY_TRUSTED_UID, limit=GATEWAY_SOURCE_MAX):
    flags = os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
    dir_flags = (os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_DIRECTORY', 0)
                 | getattr(os, 'O_NOFOLLOW', 0))
    directory = os.open(path.parent, dir_flags)
    try:
        directory_meta = os.fstat(directory)
        meta = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if (directory_meta.st_uid != trusted_uid or directory_meta.st_mode & 0o022
                or not stat.S_ISREG(meta.st_mode) or meta.st_uid != trusted_uid
                or meta.st_mode & 0o022 or meta.st_size > limit):
            raise ValueError('untrusted_installation')
        fd = os.open(path.name, flags, dir_fd=directory)
        try:
            chunks = []
            total = 0
            while True:
                chunk = os.read(fd, min(65536, limit + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > limit:
                    raise ValueError('installed_source_too_large')
            return b''.join(chunks)
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def _checkout_source(production, sha, name):
    result = subprocess.run(
        ['/usr/bin/git', '-C', str(production), '-c', 'core.hooksPath=/dev/null',
         'show', f'{sha}:ops/vm_actions/{name}'],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=10, check=False,
        env={'PATH': '/usr/bin:/bin', 'LANG': 'C', 'GIT_OPTIONAL_LOCKS': '0'},
    )
    if result.returncode != 0 or len(result.stdout) > GATEWAY_SOURCE_MAX:
        raise ValueError('checkout_source_unavailable')
    return result.stdout


def installed_contract_status(cfg, repo, sha, *, name='gateway.py', install_dir=GATEWAY_INSTALL_DIR, trusted_uid=GATEWAY_TRUSTED_UID):
    """Return installed/checkout contract metadata, raising fixed codes when unknown."""
    # Legacy gateway integration tests execute the repository copy directly in
    # synthetic roots and already use VMOPS_TESTING for their config boundary.
    # Production evidence gateways do not honor this bypass; the forced SSH
    # command path does not provide a way for callers to set it.
    if os.environ.get('VMOPS_TESTING') == '1':
        return None
    production = Path(cfg['repos'][repo]['production'])
    installed = _trusted_source_read(install_dir / name, trusted_uid=trusted_uid)
    checkout = _checkout_source(production, sha, name)
    return source_contract_metadata(installed, checkout, source=name)


def merge_contract_notice(result, contract):
    notice = public_contract_metadata(contract)
    if notice is not None and isinstance(result, dict):
        merged = dict(result)
        merged.update(notice)
        return merged
    return result

def _log_unexpected_traceback(cfg):
    """Best-effort owner-only record of an unexpected failure (docich#410).

    Never raises: logging must not change the fixed-code rejection contract.
    Without a loaded config there is no state dir to write to; the fixed
    response below still applies.
    """
    if cfg is None:
        return
    try:
        import traceback
        logs = state_root(cfg)/'logs'; logs.mkdir(parents=True,exist_ok=True)
        opid = uuid.uuid4().hex; log = logs/f'unknown-{opid}.log'
        fd = os.open(log,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w',encoding='utf-8',errors='replace') as out:
            out.write(traceback.format_exc()[-UNEXPECTED_TRACEBACK_MAX:])
    except Exception:
        pass


# Fixed, secret-free reason codes for deploy/bootstrap/rebaseline rejections (#377).
# Raw exception strings are never exposed to callers; unknown reasons collapse to
# a single generic code.
REASON_CODES={
 'bootstrap required':'bootstrap_required',
 'baseline already recorded':'baseline_already_recorded',
 'invalid current HEAD':'invalid_current_head',
 'invalid production root/mode':'invalid_production_root',
 'git production root required':'git_root_required',
 'tracked VM drift detected':'tracked_vm_drift',
 'deployment recovery required':'deployment_recovery_required',
 'bundle missing':'bundle_missing',
 'bundle does not advertise requested SHA':'bundle_sha_mismatch',
 'requested object is not commit':'bundle_object_invalid',
 'managed projection drift':'managed_projection_drift',
 'managed projection missing':'managed_projection_missing',
 'projection not converged':'projection_not_converged',
 'requested commit must descend from projection baseline':'baseline_regression_refused',
 'ops brief projection drift':'ops_brief_projection_drift',
 'ops brief artifact removal refused':'ops_brief_artifact_removal_refused',
 'ops brief repair conflict':'ops_brief_repair_conflict',
 'git deployment verification failed':'deployment_verification_failed',
 'submodule deployment verification failed':'submodule_verification_failed',
 'missing .gitmodules':'missing_gitmodules',
 'owned submodule URL mismatch':'owned_submodule_url_mismatch',
 'owned submodule is missing from .gitmodules':'owned_submodule_not_in_gitmodules',
 'owned submodule path is not a gitlink':'owned_submodule_not_gitlink',
 'incomplete pending repair; operator recovery required':'incomplete_pending_repair',
 'concurrent drift preserved; operator recovery required':'concurrent_drift',
 'concurrent projection drift':'concurrent_projection_drift',
 'rollback incomplete; unknown drift preserved; recovery required':'rollback_incomplete',
 'pending repair drift before state commit':'pending_repair_drift',
 'pending repair health failed':'pending_repair_health_failed',
 'pending repair overlap':'pending_repair_overlap',
 'pending repair policy mismatch':'pending_repair_policy_mismatch',
 'pending repair policy missing':'pending_repair_policy_missing',
 'pending repair projection missing':'pending_repair_projection_missing',
 'projected submodule is not at new gitlink':'projected_submodule_not_at_new_gitlink',
 'projected submodule must exist in both parent commits':'projected_submodule_missing_in_parent',
 'rebaseline production only':'rebaseline_production_only',
 'rebaseline requires an ancestor of the requested commit':'rebaseline_not_ancestor',
 'configure_jev is production-only':'configure_jev_production_only',
 'disable_jev is production-only':'disable_jev_production_only',
 'configured Jev script missing':'configure_jev_script_missing',
 'invalid Jev API key payload':'configure_jev_key_invalid',
 'production checkout is not the requested commit':'configure_jev_stale_checkout',
 'configure_jev_route_direct is production-only':'configure_jev_route_production_only',
 'configure_jev_route_vercel is production-only':'configure_jev_route_production_only',
 'configure_jev_route_clef is production-only':'configure_jev_route_production_only',
 'configure_jev_route_clef_reuse is production-only':'configure_jev_route_production_only',
 'disable_jev_route is production-only':'disable_jev_route_production_only',
 'github auth diagnostics preflight timeout':'github_auth_preflight_timeout',
 'github auth diagnostics checkout unavailable':'github_auth_checkout_unavailable',
 'github auth diagnostics SHA mismatch':'github_auth_sha_mismatch',
 'configured Jev route script missing':'configure_jev_route_script_missing',
 'invalid Jev route key payload':'configure_jev_route_key_invalid',
 'invalid Clef credential payload':'configure_jev_route_clef_credential_invalid',
 'reconcile production only':'reconcile_production_only',
 'diagnostics output too large':'diagnostics_output_too_large',
 'diagnostics collector failed':'diagnostics_collector_failed',
 'invalid reconcile payload':'reconcile_invalid_request',
 'reviewed reconcile helper missing':'reconcile_helper_missing',
 'reviewed candidate object missing':'reconcile_object_missing',
 'presynced reconcile fetch failed':'reconcile_fetch_failed',
 'presynced reconcile refused':'reconcile_refused',
 'ab gate refused':'ab_gate_refused',
 'projection state invalid':'projection_state_invalid',
 'projection deferred; deploy required':'projection_deferred',
 'untrusted_installation':'untrusted_installation',
 'installed_source_too_large':'installed_source_too_large',
 'checkout_source_unavailable':'checkout_source_unavailable',
 'gateway_contract_version_invalid':'gateway_contract_version_invalid',
 'gateway_contract_incompatible':'gateway_contract_incompatible',
}


def reason_code(exc):
    return REASON_CODES.get(str(exc),'operation_rejected')


def config_ok(path:Path):
    if os.environ.get('VMOPS_TESTING')=='1': return
    st=path.stat()
    if st.st_uid!=0 or st.st_mode & 0o022: raise ValueError('config must be root-owned and not writable')

def git(root:Path,*args:str, capture=True):
    command=['git','-C',str(root),'-c','core.hooksPath=/dev/null',*args]
    if capture:
        return subprocess.check_output(command,stderr=subprocess.DEVNULL,text=True).strip()
    subprocess.run(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=120)
    return ''

def submodule_gitlink_at(root:Path,commit:str,path:str):
    line=git(root,'ls-tree',commit,'--',path)
    if not line: return None
    fields=line.split()
    if len(fields)<3 or fields[0]!='160000' or fields[1]!='commit' or not SHA_RE.fullmatch(fields[2]):
        raise ValueError('owned submodule path is not a gitlink')
    return fields[2]

def submodule_gitlink(root:Path,path:str):
    return submodule_gitlink_at(root,'HEAD',path)

def submodule_url(root:Path,path:str):
    modules=root/'.gitmodules'
    if not modules.is_file(): raise ValueError('missing .gitmodules')
    parser=configparser.ConfigParser(interpolation=None)
    parser.read(modules)
    for section in parser.sections():
        if parser.get(section,'path',fallback='')==path:
            return parser.get(section,'url',fallback='')
    raise ValueError('owned submodule is missing from .gitmodules')

def owned_submodules_match(root:Path)->bool:
    for path,expected_url in OWNED_SUBMODULES.items():
        expected=submodule_gitlink(root,path)
        if expected is None: continue
        if submodule_url(root,path)!=expected_url: return False
        work=root/path
        if not work.is_dir(): return False
        try:
            if git(work,'rev-parse','HEAD')!=expected: return False
            if git(work,'status','--porcelain','--untracked-files=no')!='': return False
        except (subprocess.CalledProcessError,FileNotFoundError):
            return False
    return True

def sync_owned_submodules(root:Path):
    paths=[]
    for path,expected_url in OWNED_SUBMODULES.items():
        if submodule_gitlink(root,path) is None: continue
        if submodule_url(root,path)!=expected_url:
            raise ValueError('owned submodule URL mismatch')
        paths.append(path)
    if not paths: return
    prefix=['git','-C',str(root),'-c','core.hooksPath=/dev/null']
    if os.environ.get('VMOPS_TESTING')=='1':
        prefix += ['-c','protocol.file.allow=always']
    subprocess.run(prefix+['submodule','sync','--',*paths],stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=120)
    subprocess.run(prefix+['submodule','update','--init','--checkout','--',*paths],stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=180)
    if not owned_submodules_match(root): raise ValueError('submodule deployment verification failed')

def git_clean(root:Path)->bool:
    status=git(root,'status','--porcelain','--untracked-files=no','--ignore-submodules=all')
    return status=='' and owned_submodules_match(root)

def load_config(path:Path):
    config_ok(path)
    cfg=json.loads(path.read_text())
    _validate_reconcile_timeout(cfg)
    state=Path(cfg['state'])
    if not state.is_absolute(): raise ValueError('state must be absolute')
    state.mkdir(parents=True,exist_ok=True,mode=0o700)
    repos=cfg.get('repos',{})
    if set(repos)!={'docich'}: raise ValueError('unexpected repos')
    value=repos['docich']
    root=Path(value['production'])
    if not root.is_absolute() or not root.is_dir() or value.get('mode')!='git':
        raise ValueError('invalid production root/mode')
    if git(root,'rev-parse','--is-inside-work-tree')!='true': raise ValueError('git production root required')
    projections=value.get('projections', {})
    if not isinstance(projections, dict): raise ValueError('projections must be an object')
    for sub_path,destination in projections.items():
        if sub_path not in OWNED_SUBMODULES or not isinstance(destination, str):
            raise ValueError('invalid projection mapping')
        dest=Path(destination)
        if not dest.is_absolute() or not dest.is_dir() or dest.is_symlink():
            raise ValueError('projection destination must be an existing absolute directory')
        if dest.resolve()==root.resolve() or root.resolve() in dest.resolve().parents or dest.resolve() in root.resolve().parents:
            raise ValueError('projection destination must be disjoint from docich worktree')
    return cfg

def parse_command(cfg):
    raw=os.environ.get('SSH_ORIGINAL_COMMAND','')
    parts=raw.split()
    if len(parts)!=4: raise ValueError('invalid forced command')
    op,repo,target,sha=parts
    if op not in OPS or repo not in cfg['repos'] or target not in TARGETS or not SHA_RE.fullmatch(sha):
        raise ValueError('invalid forced command')
    if op=='bootstrap' and target!='production': raise ValueError('bootstrap production only')
    if op=='rebaseline' and target!='production': raise ValueError('rebaseline production only')
    return op,repo,target,sha

def state_root(cfg): return Path(cfg['state'])
def release_dir(cfg,repo,sha): return state_root(cfg)/'releases'/repo/sha
def bundle_file(cfg,repo,sha): return state_root(cfg)/'bundles'/repo/f'{sha}.bundle'
def current_file(cfg,repo): return state_root(cfg)/'current'/f'{repo}.json'

def atomic_write(path:Path,data:bytes,mode=0o600):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.vmops-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data); f.flush(); os.fchmod(f.fileno(),mode); os.fsync(f.fileno())
        os.replace(tmp,path)
        directory_fd=os.open(path.parent,os.O_RDONLY | getattr(os,'O_DIRECTORY',0))
        try: os.fsync(directory_fd)
        finally: os.close(directory_fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def write_json(path,obj): atomic_write(path,(json.dumps(obj,sort_keys=True)+'\n').encode())
def read_json(path): return json.loads(path.read_text()) if path.exists() else None


def last_reject_file(cfg): return state_root(cfg)/'last_deploy_reject.json'

def _record_deploy_reject(cfg, sha, code):
    # docich#3666: the workflow's reconcile step can only observe a failed
    # deploy through the status op, and the catch-all below collapses every
    # unknown exception to `operation_rejected` -- the upstream reject cause
    # was invisible. Persist the fixed reason code under the state root so
    # `status` can report it; recording is best-effort and must never turn a
    # rejection report into a new failure mode.
    try:
        write_json(last_reject_file(cfg),{'reason':code,'sha':sha,'recorded_at':int(time.time())})
    except Exception:
        pass

def _clear_deploy_reject(cfg):
    # A successful deploy supersedes any earlier rejection: the blocker is
    # gone and a stale reason must not be reported by `status` forever.
    try: last_reject_file(cfg).unlink(missing_ok=True)
    except OSError: pass

def _last_deploy_reject(cfg, sha):
    # Only the allowlisted fixed-code shape is surfaced; a corrupt or
    # unexpected record reads as absent rather than leaking raw content.
    # The record is bound to the rejected sha: a status query for a different
    # sha must not inherit an older rejection's reason (PR #3667 review) --
    # otherwise a stale code would be misread as the current push's cause.
    try:
        rec=read_json(last_reject_file(cfg)) or {}
        if rec.get('sha') != sha:
            return None
        reason=rec.get('reason')
        return reason if isinstance(reason,str) and re.fullmatch(r'[a-z0-9_]+',reason) else None
    except Exception:
        return None


def _filesystem_status(path:Path):
    info=os.statvfs(path)
    block_size=info.f_frsize or info.f_bsize
    total=info.f_blocks*block_size
    used=(info.f_blocks-info.f_bfree)*block_size
    available=info.f_bavail*block_size
    denominator=used+available
    used_percent=0 if denominator<=0 else (used*100+denominator-1)//denominator
    # Inode counts answer whether an ENOSPC-like failure is really inode exhaustion (#2666).
    # Some filesystems report f_files=0; that is unknown, not zero inodes.
    files_total=info.f_files or None
    return {'total_bytes':total,'available_bytes':available,'used_percent':used_percent,
            'files_total':files_total,'files_available':(info.f_favail if files_total else None)}

PROJECTION_GUARD_EVENT_MAX_BYTES=4096
PROJECTION_GUARD_EVENTS=('would_refuse','refused','gate_degraded')
PROJECTION_GUARD_POLICIES=('dry_run','enforce_reviewed','off')

def _projection_guard_event(soren_root):
    """Whitelisted last live-apply gate event for the observation gate (#2487).

    Reads only ``tmp/state/projection_guard_last_event.json`` under the soren
    checkout. Symlinks and non-regular files are refused (O_NOFOLLOW + fstat).
    ``reason`` and ``quarantine_dir`` are withheld: they can carry paths.
    The ``policy`` field is the policy the worker actually applied, so it is an
    observed value rather than the file default.
    """
    entry={'present':False,'readable':False,'event':None,'policy':None,'recorded_at':None}
    if not isinstance(soren_root,str) or not soren_root: return entry
    path=Path(soren_root)/'tmp'/'state'/'projection_guard_last_event.json'
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError: return entry
    except OSError:
        entry['present']=True
        return entry
    entry['present']=True
    with os.fdopen(fd,'rb') as handle:
        info=os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>PROJECTION_GUARD_EVENT_MAX_BYTES: return entry
        try: data=json.loads(handle.read(PROJECTION_GUARD_EVENT_MAX_BYTES+1).decode('utf-8'))
        except (ValueError,UnicodeDecodeError): return entry
    if not isinstance(data,dict) or data.get('schema_version')!=1: return entry
    event=data.get('event'); policy=data.get('policy'); recorded=data.get('recorded_at')
    entry.update(readable=True,
                 event=event if event in PROJECTION_GUARD_EVENTS else None,
                 policy=policy if policy in PROJECTION_GUARD_POLICIES else None,
                 recorded_at=recorded if type(recorded) is int else None)
    return entry


# #4412: the deploy/reconcile plane must not overwrite live soviet_now bytes
# while an A/B experiment is running. The gate lives in the runtime projection,
# not in docich state, so it sees the same signals the runtime does.
AB_GATE_PROJECTION = 'games/soviet_now'
AB_GATE_MARKER_DIR = 'ab-gate'
AB_GATE_HELPER_RC = 66  # REASON_AB_GATE_REFUSED in reconcile_presynced_submodule.py


def _ab_gate_projection_root(cfg, repo):
    value = cfg['repos'][repo].get('projections', {}).get(AB_GATE_PROJECTION)
    return Path(value) if isinstance(value, str) and value else None


def _enforce_ab_gate(cfg, repo, operation, log=None):
    """Fail-closed A/B check before the first live projection byte write."""
    root = _ab_gate_projection_root(cfg, repo)
    if root is None:
        return 'skipped'
    marker = state_root(cfg)/AB_GATE_MARKER_DIR/f'{operation}.json'
    try:
        return ab_gate.check(root, marker=marker, log=log, operation=operation)
    except ab_gate.GateRefused as exc:
        raise ValueError('ab gate refused') from exc


def _ab_gate_deferral(cfg, repo, operation):
    """Deploy-side A/B check: None when live projection writes may proceed.

    Unlike reconcile, a production deploy does not fail on a refusal. The
    docich checkout still advances and only the live projection write is
    deferred (#4412 protects the projection bytes, not docich itself). Every
    non-clear verdict -- active, unknown, unreadable -- defers.
    """
    root = _ab_gate_projection_root(cfg, repo)
    if root is None:
        return None
    marker = state_root(cfg)/AB_GATE_MARKER_DIR/f'{operation}.json'
    try:
        ab_gate.check(root, marker=marker, operation=operation)
    except ab_gate.GateRefused as exc:
        return f'{exc.outcome}:{exc.reason}'
    return None


# #4412 / partial projection: which soviet_now paths the A/B gate protects.
# Evaluation order (``_is_ab_protected_path``): malformed -> protected, then
# only explicit AB_PROTECTED_* matches -> protected.  Every other well-formed
# path is independent and may be projected ahead of the game core.
# test_ab_protected_closure.py keeps the declarations closed over game-loop
# dependencies.
AB_PROTECTED_EXACT_PATHS = frozenset({
    # Judgement path and the A/B decide hash (analyze_board is shared by both arms).
    'strategy_runner.py', 'analyze_board.py', 'extract_decide_hash.py',
    # Browser side of the game and its (transitive) relative imports.
    'soviet_local.mjs', 'external_game_audio.mjs', 'browser_frame_limiter.mjs',
    'lib/unity_canvas_size.mjs', 'lib/docich_broadcast_state_loader.mjs',
    'lib/direct_broadcast_overlay.mjs', 'lib/direct_overlay.mjs',
    'lib/twica_overlay_proxy.mjs', 'lib/twica_legacy_owner.mjs',
    'lib/static_file_server.mjs', 'lib/jev_guarded_drop.mjs',
    'lib/mute_flag_reader.mjs', 'lib/mute_flag.py', 'lib/jev_game_nonce.mjs', 'lib/jev_drop_piece.mjs',
    'lib/chrome_launch_lock.mjs', 'lib/game_observation.mjs',
    'lib/bridge_recovery.sh',
    # Game and improvement loops.
    'eloop.sh', 'eloop_lib.sh', 'eloop_improve.sh', 'soren_loop.sh',
    'improve_daemon.sh', 'explore.sh', 'set_toggle.sh',
    'game_lifecycle_control.sh', 'soviet_watchdog.sh', 'recover_main_loop.sh',
    # Executed by the game and improve loops (see the closure test's
    # executable-reference check).
    'batch_commentary.sh', 'batch_summary.py', 'generate_dashboard.sh',
    'dashboard_data.py', 'generate_improve_overlay.sh',
    'generate_phyrogenetic_tree.py', 'lib/corner_boundary.py',
    'lib/prediction_round.py', 'lib/reclaim_improve_temps.sh',
    'manual_improve_off.sh', 'monitor_improve_runtime.sh',
    'repair_current_run_from_history.sh', 'tag_best_changelog.py',
    'tools/prediction_resolved.py', 'tools/strategy_semantic_lint.py',
    'wildcard_progress_report.sh',
    # infra/cleanup.sh is sourced by eloop_lib.sh; it executes
    # infra/history_retention.py while deciding history retention.
    'infra/cleanup.sh', 'infra/history_retention.py',
    # Strategy generation, distribution and evaluation.
    'wildcard_parallel.py', 'wildcard_perturb.py',
    'strategy_reactive_pair_migration.py', 'tools/policy_bundle.py',
    'tools/selfplay_ab.py', 'tools/replay_shadow.py', 'tools/board_capacity.py',
    'tools/build_simulation.py',
    # strategy_runner.py imports and game handover.
    'lib/reason_tags.py', 'lib/country_names.py', 'lib/game_terminal.py',
    'lib/game_founding_boundary.py', 'lib/founding_marker.py', 'lib/jev_runner.py',
    'lib/eval_stats.py', 'lib/objective.py', 'lib/soren_stage_ledger.py',
    'lib/behavior_signature.py', 'lib/strategy_accumulate.py',
    'lib/strategy_run_journal.py', 'lib/run_journal.sh', 'lib/game_lifecycle.sh',
    'lib/game_lifecycle.py', 'lib/game_lifecycle.mjs', 'lib/instadeath_monitor.py',
    # Executed by strategy/improve.sh, core/version.sh, twitch_predictions.sh
    # and workers/prediction_worker.sh.
    'lib/corner_notice_state.py', 'screenshot_bridge.mjs',
    # Shared AI dispatch and output guard used by the improve loop.
    'lib/ai_generate.sh', 'lib/ai_generate_policy.sh',
    'lib/ai_prepass_budget.sh', 'lib/ai_queue_observability.sh',
    'lib/model_output_guard.py',
    # OpenCode helpers that lib/ai_generate.sh (shared with the improve loop)
    # sources or executes.
    'lib/opencode_db_retention.sh', 'lib/opencode_db_retention.py',
    'lib/opencode_rate_limit_guard.py', 'lib/opencode_rotation_gate_exec.sh',
    # Improve loop and JEV inputs.
    'prompts/analyze_strategy.md', 'prompts/improve_strategy.md',
    'prompts/implement_strategy.md', 'prompts/review_strategy.md',
    'prompts/fix_validation.md', 'prompts/game_theory.md',
    'prompts/rollback_postmortem.md', 'prompts/jev_sorengame_choice_v1.json',
    # Read by strategy.py / eloop_improve.sh.
    'advice.md', 'advice91.md', 'advice_comment.md',
    # Shares prediction_boundary.lock with strategy/ab_gate.sh to coordinate A/B start.
    'twitch_predictions.sh',
    # Imports lib/outbound_queue_state.py at import time, so it must never be
    # projected ahead of state.py.
    'lib/weather_audio_consumer.py',
})
AB_PROTECTED_PATH_PREFIXES = (
    'core/', 'strategy/', 'strategy_helpers/', 'strategy_versions/',
    'strategy_versions_archive/', 'strategy_backups/', 'sorengame/', 'candidates/',
    'experiments/', 'tools/ab_', 'tools/simulation/', 'lib/strategy_archive',
    'lib/jev_', 'native/', 'data/', 'memory/',
)
# Globs apply to top-level file names only; they never cross a directory.
AB_PROTECTED_GLOBS = ('strategy*.py', 'strategy*.sh', 'eloop*.sh', 'analyze_*.py')
# Broadcast files eloop_lib.sh sources into the game loop that carry no game
# judgement, strategy or improvement logic.  Protection is declared only by
# AB_PROTECTED_*; this set now only carries the co-change exemption below.
# test_ab_protected_closure.py keeps this list exact and asserts no entry is
# protected.
# The A/B experiment judges sorengame strategy arms only (owner decision,
# 2026-12-15), so these eval-sourced broadcast files are also exempt from
# the co-change hold in partial projection: co-committing one with a
# protected path (e.g. core/config.sh) must not defer it behind the gate.
# A deletion is not exempt (see _co_changed_holds).
AB_INDEPENDENT_EVAL_SOURCED = frozenset({
    'broadcast/radio_state.sh', 'broadcast/radio_engine.sh',
    'broadcast/comment_quality.sh', 'broadcast/radio_persona.sh',
    'broadcast/docich_soren91_host_mode.sh', 'broadcast/radio_themes.sh',
    'broadcast/radio_news.sh', 'broadcast/radio_news_context.sh',
    'broadcast/radio_news_priority.sh', 'broadcast/radio_quality.sh',
    'broadcast/radio_factcheck.sh', 'broadcast/radio_corners.sh',
    'broadcast/radio_celebration.sh', 'broadcast/comment.sh',
    'broadcast/comment_runtime_policy.sh', 'broadcast/comment_lib.sh',
    'broadcast/scheduler.sh', 'broadcast/comment_screen_context.sh',
    'lib/outbound_queue.sh', 'lib/chat_clip_queue.sh',
    'soren91_control.sh',
    # Generic sleep helper.  Since soviet_now#1067 it only delegates to
    # docich's lib/poll_wait.sh, which is byte-identical to the local copy.
    'lib/poll_wait.sh',
})


def _is_well_formed_projection_rel(rel) -> bool:
    return not (not isinstance(rel, str) or not rel or rel.startswith('/')
                or rel.startswith('./') or '\\' in rel or '\0' in rel
                or any(part in ('', '.', '..') for part in rel.split('/')))


def _matches_top_level(rel: str, globs) -> bool:
    return '/' not in rel and any(fnmatch.fnmatchcase(rel, pattern) for pattern in globs)


def _is_ab_protected_path(rel: str) -> bool:
    """Fail-closed for malformed paths; otherwise protect only declared paths.

    ``rel`` is used verbatim (git emits no ``./`` prefix), so ``.github/`` is
    not mangled and any odd spelling stays protected.  A well-formed path that
    matches no AB_PROTECTED_* declaration is A/B-independent and may be
    projected ahead of the game core.
    """
    if not _is_well_formed_projection_rel(rel):
        return True
    return (rel in AB_PROTECTED_EXACT_PATHS
            or rel.startswith(AB_PROTECTED_PATH_PREFIXES)
            or _matches_top_level(rel, AB_PROTECTED_GLOBS))


# State ledger of independent files projected ahead of projection_base while the
# A/B gate holds the game core back. It is written only into the final state.
PROJECTION_ADVANCED_SCHEMA = 1
PROJECTION_ADVANCED_MAX = 4096
_META_SHA256_RE = re.compile(r'[0-9a-f]{64}\Z')


def _valid_advanced_meta(meta) -> bool:
    if meta is None:
        return True
    return (isinstance(meta, dict) and set(meta) == {'sha256', 'mode'}
            and isinstance(meta['sha256'], str) and bool(_META_SHA256_RE.fullmatch(meta['sha256']))
            and type(meta['mode']) is int and 0 <= meta['mode'] <= 0o7777)


def _advanced_files(state, projection) -> dict:
    """Validated {rel: live meta or None} for ``projection``; {} without a ledger.

    A ledger is meaningless (and dangerous) without the deferred markers it
    refines, so any inconsistency fails closed with ``projection state invalid``.
    """
    raw = state.get('projection_advanced')
    if raw is None:
        return {}
    files = raw.get('files') if isinstance(raw, dict) else None
    if (not isinstance(files, dict)
            or raw.get('schema') != PROJECTION_ADVANCED_SCHEMA
            or not SHA_RE.fullmatch(str(raw.get('to') or ''))
            or not isinstance(state.get('projection_deferred'), dict)
            or not SHA_RE.fullmatch(str(state.get('projection_base') or ''))
            or set(files) - {projection}):
        raise ValueError('projection state invalid')
    entries = files.get(projection, {})
    if (not isinstance(entries, dict) or len(entries) > PROJECTION_ADVANCED_MAX
            or not all(_is_well_formed_projection_rel(rel) and _valid_advanced_meta(meta)
                       for rel, meta in entries.items())):
        raise ValueError('projection state invalid')
    return dict(entries)


def _preimage_meta(subrepo, base_sub, advanced, rel):
    """Expected live meta: the ledger if ``rel`` was advanced, else the base blob."""
    if rel in advanced:
        return advanced[rel]
    return _expected_meta(subrepo, _tree_entry(subrepo, base_sub, rel))


def _projection_work_set(subrepo, base_sub, new_sub, advanced) -> list[str]:
    """Changed paths plus ledger paths (picks up reverts and gitlink rewinds)."""
    paths = set(_changed_paths(subrepo, base_sub, new_sub)) if base_sub != new_sub else set()
    return sorted(paths | set(advanced or {}))


def _projection_touches_ab_protected_paths(cfg, repo, root, old_parent, new_parent, pending,
                                           advanced=None) -> bool:
    """Fail-closed check: True if Soren projection may touch A/B-protected paths."""
    advanced = advanced or {}
    projections = cfg['repos'][repo].get('projections', {})
    if AB_GATE_PROJECTION not in projections:
        return False
    if any(r.get('projection') == AB_GATE_PROJECTION for r in (pending or ())):
        return True
    old_sub = submodule_gitlink_at(root, old_parent, AB_GATE_PROJECTION)
    new_sub = submodule_gitlink_at(root, new_parent, AB_GATE_PROJECTION)
    if old_sub == new_sub:
        return any(_is_ab_protected_path(rel) for rel in advanced)
    if not old_sub or not new_sub:
        return True
    subrepo = root / AB_GATE_PROJECTION
    try:
        changed = _changed_paths(subrepo, old_sub, new_sub)
    except Exception:
        return True
    return any(_is_ab_protected_path(rel) for rel in set(changed) | set(advanced))


def _projection_work_pending(cfg, repo, root, old_parent, new_parent, pending, advanced=None):
    """Whether old_parent->new_parent can write any live projection byte."""
    if pending or advanced:
        return True
    for sub_path in cfg['repos'][repo].get('projections', {}):
        if submodule_gitlink_at(root, old_parent, sub_path) != submodule_gitlink_at(root, new_parent, sub_path):
            return True
    return _ops_brief_at(root, old_parent) != _ops_brief_at(root, new_parent)


def _projection_deferred_status(state):
    """Bounded, fixed-vocabulary view of a deferred live projection."""
    deferred = state.get('projection_deferred')
    if not isinstance(deferred, dict):
        return None
    reason = deferred.get('reason')
    return {'reason': reason[:64] if isinstance(reason, str) else None,
            'from': deferred.get('from') if SHA_RE.fullmatch(str(deferred.get('from') or '')) else None,
            'to': deferred.get('to') if SHA_RE.fullmatch(str(deferred.get('to') or '')) else None}


def _projection_advanced_status(state):
    """Bounded view of the partial-projection ledger: no path names."""
    raw = state.get('projection_advanced')
    if raw is None:
        return None
    try:
        files = _advanced_files(state, AB_GATE_PROJECTION)
    except ValueError:
        return {'to': None, 'ledger': None}
    return {'to': raw['to'], 'ledger': len(files)}


def _projection_live_commit(state, fallback):
    """Commit whose projection bytes are live (the deferred base, if any)."""
    if state.get('projection_deferred') and state.get('projection_base'):
        return state['projection_base']
    return fallback


def _bundle_storage_review(cfg,repo,now=None,max_entries=BUNDLE_DIAGNOSTICS_MAX_ENTRIES):
    """Return bounded, identity-free bundle storage metrics for #365.

    This is evidence collection only. It never deletes bundles. Any unexpected
    directory entry, malformed reference, stat/read failure, or scan bound is
    reflected in the completion flags, so missing evidence is never treated as
    proof that a bundle is unreferenced.
    """
    now=time.time() if now is None else float(now)
    bundles={}
    scan_complete=True
    root=state_root(cfg)/'bundles'/repo
    entries_seen=0
    if root.is_symlink():
        scan_complete=False
    elif root.exists():
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    entries_seen+=1
                    if entries_seen>max_entries:
                        scan_complete=False; break
                    try: st=entry.stat(follow_symlinks=False)
                    except FileNotFoundError: continue
                    except OSError:
                        scan_complete=False; continue
                    name=entry.name
                    if entry.is_symlink() or not stat.S_ISREG(st.st_mode) or not name.endswith('.bundle') or not SHA_RE.fullmatch(name[:-7]):
                        scan_complete=False; continue
                    bundles[name[:-7]]={'bytes':max(0,int(st.st_size)),'age':max(0,int(now-st.st_mtime))}
        except OSError:
            scan_complete=False

    reference_scan_complete=True
    source_refs={'current':set(),'previous':set(),'preview':set(),'intent':set(),'pending_repair':set()}
    def add_ref(source,value,required=False):
        nonlocal reference_scan_complete
        if value is None and not required: return
        if not isinstance(value,str) or not SHA_RE.fullmatch(value):
            reference_scan_complete=False; return
        source_refs[source].add(value)

    try:
        current=read_json(current_file(cfg,repo))
    except (OSError,ValueError,TypeError,json.JSONDecodeError):
        current=None; reference_scan_complete=False
    if not isinstance(current,dict):
        reference_scan_complete=False
    else:
        add_ref('current',current.get('sha'),required=True)
        add_ref('previous',current.get('previous_head'))
        intent=current.get('deployment_intent')
        if intent is not None:
            if not isinstance(intent,dict):
                reference_scan_complete=False
            else:
                add_ref('intent',intent.get('from'),required=True)
                add_ref('intent',intent.get('to'),required=True)
        repairs=current.get('pending_repairs',[])
        if not isinstance(repairs,list):
            reference_scan_complete=False
        else:
            for repair in repairs:
                if not isinstance(repair,dict):
                    reference_scan_complete=False; continue
                add_ref('pending_repair',repair.get('candidate_sha'),required=True)

    releases=state_root(cfg)/'releases'/repo
    release_entries=0
    if releases.is_symlink():
        reference_scan_complete=False
    elif releases.exists():
        try:
            with os.scandir(releases) as entries:
                for entry in entries:
                    release_entries+=1
                    if release_entries>max_entries:
                        reference_scan_complete=False; break
                    try: st=entry.stat(follow_symlinks=False)
                    except FileNotFoundError: continue
                    except OSError:
                        reference_scan_complete=False; continue
                    if entry.is_symlink() or not stat.S_ISDIR(st.st_mode) or not SHA_RE.fullmatch(entry.name):
                        reference_scan_complete=False; continue
                    source_refs['preview'].add(entry.name)
        except OSError:
            reference_scan_complete=False

    referenced=set().union(*source_refs.values())
    bundle_count=len(bundles)
    bundle_bytes=sum(item['bytes'] for item in bundles.values())
    older_7d={sha for sha,item in bundles.items() if item['age']>=BUNDLE_AGE_7D_SEC}
    older_30d={sha for sha,item in bundles.items() if item['age']>=BUNDLE_AGE_30D_SEC}
    present_refs=referenced.intersection(bundles)
    complete=scan_complete and reference_scan_complete
    unreferenced=set(bundles)-referenced if complete else None
    result={
        'scan_complete':bool(scan_complete),
        'reference_scan_complete':bool(reference_scan_complete),
        'bundle_count':bundle_count,
        'bundle_bytes':bundle_bytes,
        'older_7d_count':len(older_7d),
        'older_7d_bytes':sum(bundles[sha]['bytes'] for sha in older_7d),
        'older_30d_count':len(older_30d),
        'older_30d_bytes':sum(bundles[sha]['bytes'] for sha in older_30d),
        'referenced_count':len(present_refs),
        'referenced_bytes':sum(bundles[sha]['bytes'] for sha in present_refs),
        'current_ref_count':len(source_refs['current'].intersection(bundles)),
        'previous_ref_count':len(source_refs['previous'].intersection(bundles)),
        'preview_ref_count':len(source_refs['preview'].intersection(bundles)),
        'intent_ref_count':len(source_refs['intent'].intersection(bundles)),
        'pending_repair_ref_count':len(source_refs['pending_repair'].intersection(bundles)),
        'unreferenced_count':len(unreferenced) if unreferenced is not None else None,
        'unreferenced_bytes':sum(bundles[sha]['bytes'] for sha in unreferenced) if unreferenced is not None else None,
    }
    return result


# Preview checkouts retained per repo, including the protected sha. Changing
# this to 1 is owner-gated (docs/operations/gateway-state-retention-design.md):
# it removes the one-generation rollback target that preview exec relies on.
PREVIEW_RELEASE_KEEP=2

def _prune_preview_releases(cfg,repo,protected_sha,keep=PREVIEW_RELEASE_KEEP):
    if not SHA_RE.fullmatch(protected_sha) or keep < 1:
        raise ValueError('invalid preview retention request')
    root=state_root(cfg)/'releases'/repo
    if not root.is_dir(): return []
    candidates=[]
    for path in root.iterdir():
        try: st=path.lstat()
        except FileNotFoundError: continue
        if path.is_symlink() or not stat.S_ISDIR(st.st_mode) or not SHA_RE.fullmatch(path.name):
            continue
        candidates.append((st.st_mtime_ns,path.name,path))
    candidates.sort(reverse=True)
    retained=[]
    if any(name==protected_sha for _,name,_ in candidates): retained.append(protected_sha)
    for _,name,_ in candidates:
        if len(retained)>=keep: break
        if name not in retained: retained.append(name)
    removed=[]
    for _,name,path in candidates:
        if name in retained: continue
        try:
            if git(path,'rev-parse','HEAD')!=name or not git_clean(path): continue
        except (ValueError,subprocess.CalledProcessError,FileNotFoundError):
            continue
        shutil.rmtree(path)
        removed.append(name)
    return removed


def _safe_projection_path(root:Path, rel:str)->Path:
    p=PurePosixPath(rel)
    if p.is_absolute() or not p.parts or any(part in {'','.','..'} for part in p.parts):
        raise ValueError('unsafe projection path')
    current=root
    if root.is_symlink(): raise ValueError('projection root is a symlink')
    for part in p.parts:
        current=current/part
        if current.is_symlink(): raise ValueError('symlink in projection path')
    return current


def _tree_entry(root:Path, commit:str, rel:str):
    raw=subprocess.check_output(
        ['git','-C',str(root),'-c','core.hooksPath=/dev/null','ls-tree','-z',commit,'--',rel],
        stderr=subprocess.DEVNULL,
    )
    if not raw: return None
    entries=[item for item in raw.split(b'\0') if item]
    if len(entries)!=1: raise ValueError('ambiguous projection tree entry')
    meta,raw_path=entries[0].split(b'\t',1)
    mode,kind,obj=meta.decode('ascii').split()
    path=raw_path.decode('utf-8','strict')
    if path!=rel or kind!='blob' or mode not in {'100644','100755'}:
        raise ValueError('projection supports regular tracked files only')
    return {'mode':0o755 if mode=='100755' else 0o644,'object':obj}


def _blob_bytes(root:Path, obj:str)->bytes:
    data=subprocess.check_output(
        ['git','-C',str(root),'-c','core.hooksPath=/dev/null','cat-file','blob',obj],
        stderr=subprocess.DEVNULL,
    )
    if len(data)>32*1024*1024: raise ValueError('projection file too large')
    return data


def _live_meta(path:Path):
    if path.is_symlink(): raise ValueError('projection path is not a regular file')
    if not path.exists(): return None
    if not path.is_file(): raise ValueError('projection path is not a regular file')
    data=path.read_bytes()
    return {'sha256':hashlib.sha256(data).hexdigest(),'mode':stat.S_IMODE(path.stat().st_mode)}


def _expected_meta(root:Path, entry):
    if entry is None: return None
    data=_blob_bytes(root,entry['object'])
    return {'sha256':hashlib.sha256(data).hexdigest(),'mode':entry['mode']}


def _changed_paths(root:Path, old_sha:str, new_sha:str)->list[str]:
    raw=subprocess.check_output(
        ['git','-C',str(root),'-c','core.hooksPath=/dev/null','diff','--name-only','-z','--no-renames',old_sha,new_sha,'--'],
        stderr=subprocess.DEVNULL,
    )
    return [item.decode('utf-8','strict') for item in raw.split(b'\0') if item]


def _plan_projection(subrepo:Path, destination:Path, old_sha:str, new_sha:str):
    changes=[]
    for rel in _changed_paths(subrepo,old_sha,new_sha):
        live=_safe_projection_path(destination,rel)
        old_entry=_tree_entry(subrepo,old_sha,rel)
        new_entry=_tree_entry(subrepo,new_sha,rel)
        old_meta=_expected_meta(subrepo,old_entry)
        if _live_meta(live)!=old_meta:
            raise ValueError(f'projection drift detected: {rel}')
        old_data=_blob_bytes(subrepo,old_entry['object']) if old_entry else None
        new_data=_blob_bytes(subrepo,new_entry['object']) if new_entry else None
        changes.append({'path':live,'_binding':projection_io.ProjectionPath(destination,rel),
                        'old_data':old_data,'old_mode':old_entry['mode'] if old_entry else None,
                        'new_data':new_data,'new_mode':new_entry['mode'] if new_entry else None})
    return changes


def _read_verified_live(path: Path, meta):
    """Rollback bytes for a ledger path: the live file, re-verified against meta."""
    if meta is None:
        return None
    data=path.read_bytes()
    if {'sha256':hashlib.sha256(data).hexdigest(),'mode':stat.S_IMODE(path.stat().st_mode)}!=meta:
        raise ValueError(f'projection drift detected: {path.name}')
    return data


def _plan_projection_partition(subrepo, destination, old_sha, new_sha, pending, excluded=(),
                               advanced=None, select=None):
    """Plan main against recorded live patches; no writes and no silent overwrite.

    Returns (changes, remaining pending repairs, {adopted rel: target meta}).
    ``select`` filters paths before the live tree is read at all, so a held
    path's drift can never fail a partial projection.
    """
    advanced = advanced or {}
    by_path = {}
    remaining = []
    for repair in pending:
        if repair.get('status') != 'active':
            raise ValueError('incomplete pending repair; operator recovery required')
        keep = {}
        for rel, meta in repair['files'].items():
            if rel in excluded:
                raise ValueError('ops brief repair conflict')
            if rel in by_path or rel in advanced:
                raise ValueError('pending repair overlap')
            by_path[rel] = meta
            if _live_meta(_safe_projection_path(destination, rel)) != meta['after']:
                raise ValueError(f'pending repair drift: {rel}')
            old_meta = _expected_meta(subrepo, _tree_entry(subrepo, old_sha, rel))
            if old_meta != meta['before']:
                raise ValueError(f'pending repair baseline drift: {rel}')
            new_meta = _expected_meta(subrepo, _tree_entry(subrepo, new_sha, rel))
            if new_meta == meta['after']:
                continue  # identical bytes AND mode: adopt without rewriting live
            if new_meta != meta['before']:
                raise ValueError(f'pending repair conflict: {rel}')
            keep[rel] = meta
        if keep:
            remaining.append({**repair, 'files': keep})
    changes = []
    adopted = {}
    for rel in _projection_work_set(subrepo, old_sha, new_sha, advanced):
        if rel in by_path or rel in excluded:
            continue
        if select is not None and not select(rel):
            continue
        live = _safe_projection_path(destination, rel)
        before_meta = _preimage_meta(subrepo, old_sha, advanced, rel)
        after = _tree_entry(subrepo, new_sha, rel)
        after_meta = _expected_meta(subrepo, after)
        live_meta = _live_meta(live)
        if live_meta == after_meta:
            # A reviewed target may already have been projected by an owner-only
            # bounded repair or an earlier partial projection. Exact bytes + mode
            # are safe to adopt without a rewrite; any third state remains
            # fail-closed below.
            adopted[rel] = after_meta
            continue
        if live_meta != before_meta:
            raise ValueError(f'projection drift detected: {rel}')
        if rel in advanced:
            old_data = _read_verified_live(live, before_meta)
        else:
            before = _tree_entry(subrepo, old_sha, rel)
            old_data = _blob_bytes(subrepo, before['object']) if before else None
        changes.append({'path': live,'rel': rel,
                        '_binding':projection_io.ProjectionPath(destination,rel),
                        'old_data': old_data,
                        'old_mode': before_meta['mode'] if before_meta else None,
                        'new_data': _blob_bytes(subrepo, after['object']) if after else None,
                        'new_mode': after['mode'] if after else None})
    return changes, remaining, adopted


def _plan_repaired_projection(subrepo, destination, old_sha, new_sha, pending, excluded=(),
                              advanced=None):
    changes, remaining, _adopted = _plan_projection_partition(
        subrepo, destination, old_sha, new_sha, pending, excluded, advanced)
    return changes, remaining


# Partial projection: while the A/B gate refuses the game core, advance only the
# A/B-independent paths. Every failure here falls back to deferring everything.
CO_CHANGE_LOG_OUTPUT_MAX = 1024*1024
CO_CHANGE_LOG_TIMEOUT = 60


def _co_changed_holds(subrepo: Path, base_sub: str, new_sub: str) -> set:
    """Independent paths committed together with a protected path since base.

    Projecting them alone could run against config or library code that is not
    live yet. Coupling across separate commits is not detected.
    Eval-sourced broadcast files are exempt, except when the range removes one:
    the held eloop_lib.sh would go on sourcing the missing file.
    """
    if base_sub == new_sub:
        return set()
    # A diverged base would hide the base-only commits from the log below.
    ancestor=subprocess.run(['git','-C',str(subrepo),'-c','core.hooksPath=/dev/null','merge-base','--is-ancestor',base_sub,new_sub],
                            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=CO_CHANGE_LOG_TIMEOUT)
    if ancestor.returncode!=0: raise ValueError('co-change range is not an ancestor')
    log=_bounded_process(['git','-C',str(subrepo),'-c','core.hooksPath=/dev/null','log','--no-renames',
                          '--format=%x00%x01%H','-z','--name-only',
                          # One entry per merge regardless of the VM's git defaults.
                          '--diff-merges=first-parent',f'{base_sub}..{new_sub}','--'],
                         timeout=CO_CHANGE_LOG_TIMEOUT,output_max=CO_CHANGE_LOG_OUTPUT_MAX)
    if log['state']!='ok' or log['returncode']!=0: raise ValueError('co-change log failed')
    commits=[]
    first=False
    for token in log['stdout'].split(b'\0'):
        if re.fullmatch(rb'\x01[0-9a-f]{40}',token):
            commits.append([]); first=True; continue
        if not token: continue
        if not commits: raise ValueError('co-change log unparsable')
        if first:
            token=token.removeprefix(b'\n'); first=False
        commits[-1].append(token.decode('utf-8','strict'))
    holds=set()
    for paths in commits:
        if any(_is_ab_protected_path(rel) for rel in paths):
            holds.update(rel for rel in paths if not _is_ab_protected_path(rel))
    return {rel for rel in holds
            if rel not in AB_INDEPENDENT_EVAL_SOURCED or _tree_entry(subrepo, new_sub, rel) is None}


def _partial_preconditions(cfg, repo, root, old_parent, new_parent, pending):
    """(refusal code or None, held paths) before any partial planning."""
    if any(r.get('projection') == AB_GATE_PROJECTION for r in pending):
        return 'pending_repair', set()
    try:
        old_sub = submodule_gitlink_at(root, old_parent, AB_GATE_PROJECTION)
        new_sub = submodule_gitlink_at(root, new_parent, AB_GATE_PROJECTION)
        if not old_sub or not new_sub:
            raise ValueError('projected submodule must exist in both parent commits')
        holds = _co_changed_holds(root / AB_GATE_PROJECTION, old_sub, new_sub)
    except Exception:
        return 'unpartitionable', set()
    return None, holds


def _plan_partial(cfg, repo, root, old_parent, new_parent, advanced, holds):
    """Plan only the independent, un-held soviet_now paths.

    Returns (changes, adopted, projection_base meta per selected rel, held count).
    The ops brief stays bound to projection_base and other projections are left
    alone, exactly like a full deferral.
    """
    destination = Path(cfg['repos'][repo]['projections'][AB_GATE_PROJECTION])
    old_sub = submodule_gitlink_at(root, old_parent, AB_GATE_PROJECTION)
    new_sub = submodule_gitlink_at(root, new_parent, AB_GATE_PROJECTION)
    subrepo = root / AB_GATE_PROJECTION
    if git(subrepo, 'rev-parse', 'HEAD') != new_sub:
        raise ValueError('projected submodule is not at new gitlink')
    held = sum(1 for rel in _projection_work_set(subrepo, old_sub, new_sub, advanced)
               if rel in holds and not _is_ab_protected_path(rel))
    changes, _remaining, adopted = _plan_projection_partition(
        subrepo, destination, old_sub, new_sub, [], (ops_brief.DESTINATION,), advanced,
        lambda rel: not _is_ab_protected_path(rel) and rel not in holds)
    base_meta = {rel: _expected_meta(subrepo, _tree_entry(subrepo, old_sub, rel))
                 for rel in [change['rel'] for change in changes] + list(adopted)}
    return changes, adopted, base_meta, held


def _verify_partial_convergence(destination: Path, selected: dict):
    """Only the selected paths must match their target; the core stays at base."""
    for rel, meta in selected.items():
        if _live_meta(_safe_projection_path(destination, rel)) != meta:
            raise ValueError('projection not converged')


def _change_meta(change, prefix):
    data=change[prefix+'_data']
    return None if data is None else {'sha256':hashlib.sha256(data).hexdigest(),'mode':change[prefix+'_mode']}


def _assert_projection_current(changes, prefix):
    for change in changes:
        binding=change['_binding']
        binding.verify_escrows()
        if binding.current()!=_change_meta(change,prefix):
            raise ValueError('concurrent projection drift')


def _apply_projection(changes):
    for change in changes:
        _assert_projection_current([change],'old')
        change['_binding'].replace(_change_meta(change,'old'),change['new_data'],change['new_mode'])


def _rollback_projection(changes):
    drift=False
    for change in reversed(changes):
        binding=change['_binding']
        try:
            binding.verify_escrows()
            current=binding.current()
            if current==_change_meta(change,'old'): continue
            if not binding.mutated or current!=_change_meta(change,'new'):
                raise ValueError('concurrent projection drift')
            binding.replace(_change_meta(change,'new'),change['old_data'],change['old_mode'])
        except (OSError,ValueError):
            drift=True
    if drift: raise ValueError('concurrent drift preserved; operator recovery required')


def _close_projection_plans(plans):
    for changes in plans:
        for change in changes:
            change['_binding'].close()


def _verify_pending_live(cfg,repo,pending):
    mappings=cfg['repos'][repo].get('projections',{})
    for repair in pending:
        destination=Path(mappings[repair['projection']])
        for rel,meta in repair['files'].items():
            if _live_meta(_safe_projection_path(destination,rel))!=meta['after']:
                raise ValueError('pending repair drift before state commit')


def _brief_capabilities():
    return [ops_brief.CAPABILITY, ops_brief.CAPABILITY_TRACKED_SOURCE, projection_io.CAPABILITY]


def _verify_managed_projections(cfg,repo,state):
    mappings=cfg['repos'][repo].get('projections',{})
    pending={(r['projection'],p) for r in state.get('pending_repairs',[]) for p in r['files']}
    for projection,files in state.get('managed_projection_files',{}).items():
        if projection not in mappings: raise ValueError('managed projection missing')
        for rel,meta in files.items():
            if (projection,rel) in pending: continue
            if _live_meta(_safe_projection_path(Path(mappings[projection]),rel))!=meta:
                raise ValueError('managed projection drift')
    # Managed metadata and the generated ops brief belong to the baseline from
    # which live projections were last converged. After a rebaseline, state['sha']
    # may already be the newer checkout while projection_base preserves the live
    # baseline needed for verification and retry planning.
    _verify_ops_brief(cfg,repo,state.get('projection_base') or state['sha'])


def _verify_projection_convergence(cfg,repo,root:Path,old_parent:str,new_parent:str,advanced=None):
    """Require every gitlink-advanced projection path to match its postimage.

    The apply plan alone is not the deploy postcondition: if a checkout was
    already advanced before planning, an empty plan could otherwise be mistaken
    for a converged live projection. For every changed path, the live file must
    match the requested blob exactly, or be absent for a source-side deletion.
    _tree_entry/_live_meta keep symlinks and non-regular files fail-closed.
    """
    for sub_path,destination in cfg['repos'][repo].get('projections',{}).items():
        old_sub=submodule_gitlink_at(root,old_parent,sub_path)
        new_sub=submodule_gitlink_at(root,new_parent,sub_path)
        ledger=advanced if advanced and sub_path==AB_GATE_PROJECTION else {}
        if old_sub==new_sub and not ledger: continue
        if old_sub is None or new_sub is None: raise ValueError('projected submodule must exist in both parent commits')
        subrepo=root/sub_path
        if git(subrepo,'rev-parse','HEAD')!=new_sub: raise ValueError('projected submodule is not at new gitlink')
        for rel in _projection_work_set(subrepo,old_sub,new_sub,ledger):
            if sub_path==ops_brief.PROJECTION and rel==ops_brief.DESTINATION:
                # The ops brief is rendered from the parent-owned artifact, not
                # projected byte-for-byte from the submodule blob.
                continue
            expected=_expected_meta(subrepo,_tree_entry(subrepo,new_sub,rel))
            if _live_meta(_safe_projection_path(Path(destination),rel))!=expected:
                raise ValueError('projection not converged')


def _ops_brief_at(root, commit):
    entry=_tree_entry(root,commit,ops_brief.ARTIFACT)
    if entry is None: return None
    data=_blob_bytes(root,entry['object'])
    ops_brief.validate(data)
    return data


def _ops_brief_destination(cfg,repo):
    destination=cfg['repos'][repo].get('projections',{}).get(ops_brief.PROJECTION)
    if destination is None: raise ValueError('managed projection missing')
    return _safe_projection_path(Path(destination),ops_brief.DESTINATION)


def _verify_ops_brief(cfg,repo,commit):
    root=Path(cfg['repos'][repo]['production'])
    data=_ops_brief_at(root,commit)
    if data is None: return
    expected={'sha256':ops_brief.digest(ops_brief.render(data)),'mode':0o644}
    if _live_meta(_ops_brief_destination(cfg,repo))!=expected:
        raise ValueError('ops brief projection drift')


def _ops_brief_health(cfg,repo,commit):
    """Fixed vocabulary only; no prompt text, paths or source hashes in logs."""
    try:
        if not SHA_RE.fullmatch(commit or ''): return 'unknown'
        root=Path(cfg['repos'][repo]['production'])
        if _ops_brief_at(root,commit) is None: return 'unmanaged'
        _verify_ops_brief(cfg,repo,commit)
        return 'matched'
    except ValueError as exc:
        return 'drift' if str(exc)=='ops brief projection drift' else 'unknown'
    except Exception:
        return 'unknown'


def _plan_ops_brief(cfg,repo,root,old_parent,new_parent):
    old_data=_ops_brief_at(root,old_parent)
    new_data=_ops_brief_at(root,new_parent)
    if old_data is not None and new_data is None:
        raise ValueError('ops brief artifact removal refused')
    if new_data is None: return None
    live=_ops_brief_destination(cfg,repo)
    if old_data is None:
        # One-time migration: accept only the exact old reviewed submodule blob,
        # never an arbitrary/stale live memo. Preserve unknown drift for review.
        old_sub=submodule_gitlink_at(root,old_parent,ops_brief.PROJECTION)
        if old_sub is None: raise ValueError('projected submodule must exist in both parent commits')
        subrepo=root/ops_brief.PROJECTION
        entry=_tree_entry(subrepo,old_sub,ops_brief.DESTINATION)
        before=_blob_bytes(subrepo,entry['object']) if entry else None
        old_mode=entry['mode'] if entry else None
    else:
        before=ops_brief.render(old_data)
        old_mode=0o644
    destination=cfg['repos'][repo]['projections'][ops_brief.PROJECTION]
    change={'path':live,'_binding':projection_io.ProjectionPath(destination,ops_brief.DESTINATION),
            'old_data':before,'old_mode':old_mode,
            'new_data':ops_brief.render(new_data),'new_mode':0o644}
    _assert_projection_current([change],'old')
    return change


def _verify_pending_health(cfg,pending):
    for policy_id in {r.get('policy_id') for r in pending}:
        configured=cfg.get('repair_policies',{}).get(policy_id)
        if not configured: raise ValueError('pending repair policy missing')
        path=Path(configured);config_ok(path)
        policy=read_json(path)
        relevant=[r for r in pending if r.get('policy_id')==policy_id]
        if policy.get('repair_kind')!=policy_id or any(r['projection']!=policy.get('projection') for r in relevant):
            raise ValueError('pending repair policy mismatch')
        command=policy.get('health_command')
        if not isinstance(command,list) or not command or not all(isinstance(v,str) and v and '\0' not in v for v in command) or not Path(command[0]).is_absolute():
            raise ValueError('invalid repair health command')
        config_ok(Path(command[0]).resolve())
        projection=policy.get('projection')
        live=Path(cfg['repos']['docich']['projections'][projection])
        result=subprocess.run(command,cwd=live,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              env={'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8'},timeout=min(60,int(policy.get('health_timeout',30))))
        if result.returncode: raise ValueError('pending repair health failed')


def _plan_projections(cfg,repo,root:Path,old_parent:str,new_parent:str, pending=None, advanced=None):
    plans=[]
    remaining=[]
    pending=pending or []
    brief_change=_plan_ops_brief(cfg,repo,root,old_parent,new_parent)
    mappings=cfg['repos'][repo].get('projections', {})
    if any(r.get('projection') not in mappings for r in pending):
        raise ValueError('pending repair projection missing')
    for sub_path,destination in mappings.items():
        old_sub=submodule_gitlink_at(root,old_parent,sub_path)
        new_sub=submodule_gitlink_at(root,new_parent,sub_path)
        repairs=[r for r in pending if r['projection']==sub_path]
        ledger=advanced if advanced and sub_path==AB_GATE_PROJECTION else {}
        if old_sub==new_sub and not repairs and not ledger: continue
        if old_sub is None or new_sub is None: raise ValueError('projected submodule must exist in both parent commits')
        subrepo=root/sub_path
        if git(subrepo,'rev-parse','HEAD')!=new_sub: raise ValueError('projected submodule is not at new gitlink')
        excluded=(ops_brief.DESTINATION,) if brief_change and sub_path==ops_brief.PROJECTION else ()
        changes,keep=_plan_repaired_projection(subrepo,Path(destination),old_sub,new_sub,repairs,excluded,ledger)
        plans.append(changes)
        remaining.extend(keep)
    if brief_change is not None:
        plans.append([brief_change])
    return plans, remaining


def read_payload():
    data=sys.stdin.buffer.read(MAX_PAYLOAD+1)
    if not data or len(data)>MAX_PAYLOAD: raise ValueError('payload size invalid')
    return data


def upload_bundle(cfg,repo,sha,data:bytes):
    root=Path(cfg['repos'][repo]['production'])
    dest=bundle_file(cfg,repo,sha)
    dest.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp_name=tempfile.mkstemp(prefix='.incoming-bundle-',dir=dest.parent)
    tmp=Path(tmp_name)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data); f.flush(); os.fchmod(f.fileno(),0o600); os.fsync(f.fileno())
        heads=subprocess.check_output(['git','bundle','list-heads',str(tmp)],stderr=subprocess.DEVNULL,text=True,timeout=30)
        advertised={line.split()[0] for line in heads.splitlines() if line.split()}
        if sha not in advertised: raise ValueError('bundle does not advertise requested SHA')
        subprocess.run(['git','-C',str(root),'bundle','verify',str(tmp)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=60)
        os.replace(tmp,dest)
    finally:
        if tmp.exists(): tmp.unlink()
    return {'status':'uploaded','sha':sha,'kind':'bundle'}

def upload(cfg,repo,target,sha):
    data=read_payload()
    return upload_bundle(cfg,repo,sha,data)


def bootstrap_git(cfg,repo,sha):
    root=Path(cfg['repos'][repo]['production']); state=current_file(cfg,repo)
    if state.exists(): raise ValueError('baseline already recorded')
    if not bundle_file(cfg,repo,sha).is_file(): raise ValueError('bundle missing')
    if not git_clean(root): raise ValueError('tracked VM drift detected')
    head=git(root,'rev-parse','HEAD')
    if not SHA_RE.fullmatch(head): raise ValueError('invalid current HEAD')
    _verify_ops_brief(cfg,repo,head)
    write_json(state,{'mode':'git','sha':head,'previous_head':None})
    return {'status':'bootstrapped','sha':head}

def bootstrap(cfg,repo,sha):
    return bootstrap_git(cfg,repo,sha)



def deploy_preview(cfg,repo,sha):
    bundle=bundle_file(cfg,repo,sha); dest=release_dir(cfg,repo,sha)
    if not bundle.is_file(): raise ValueError('bundle missing')
    if dest.exists():
        if git(dest,'rev-parse','HEAD')!=sha or not git_clean(dest):
            raise ValueError('preview drift detected')
        removed=_prune_preview_releases(cfg,repo,sha,keep=PREVIEW_RELEASE_KEEP)
        return {'status':'staged','sha':sha,'pruned_releases':removed}
    dest.parent.mkdir(parents=True,exist_ok=True)
    temp=Path(tempfile.mkdtemp(prefix='.incoming-preview-',dir=dest.parent))
    checkout=temp/'repo'
    try:
        subprocess.run(['git','clone','--quiet','--no-checkout',str(bundle),str(checkout)],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       check=True,timeout=120)
        subprocess.run(['git','-C',str(checkout),'-c','core.hooksPath=/dev/null','checkout','--detach','--quiet',sha],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       check=True,timeout=120)
        sync_owned_submodules(checkout)
        if git(checkout,'rev-parse','HEAD')!=sha or not git_clean(checkout):
            raise ValueError('preview deployment verification failed')
        os.rename(checkout,dest)
    finally:
        if temp.exists(): shutil.rmtree(temp,ignore_errors=True)
    removed=_prune_preview_releases(cfg,repo,sha,keep=PREVIEW_RELEASE_KEEP)
    return {'status':'staged','sha':sha,'pruned_releases':removed}

def deploy_git(cfg,repo,sha, *, verify_contract=False):
    root=Path(cfg['repos'][repo]['production']); state_path=current_file(cfg,repo); state=read_json(state_path)
    bundle=bundle_file(cfg,repo,sha)
    if state is None or state.get('mode')!='git': raise ValueError('bootstrap required')
    if state.get('deployment_intent'): raise ValueError('deployment recovery required')
    _verify_managed_projections(cfg,repo,state)
    # Partial-projection ledger; an inconsistent one fails before any write.
    advanced=_advanced_files(state,AB_GATE_PROJECTION)
    if advanced and AB_GATE_PROJECTION not in cfg['repos'][repo].get('projections',{}):
        raise ValueError('projection state invalid')
    old=state.get('sha')
    projection_base=state.get('projection_base') or old
    # #2681: a checkout that is not tracked-clean is unknown drift and stays
    # fail-closed. A clean checkout whose HEAD moved away from the recorded
    # baseline is resolved inside the transaction below: the deploy
    # auto-rebaselines when that HEAD is an ancestor of the requested reviewed
    # commit (rebaseline_git's reviewed conditions) and refuses otherwise.
    if (not SHA_RE.fullmatch(old or '') or
            not SHA_RE.fullmatch(projection_base or '') or
            not git_clean(root)):
        raise ValueError('tracked VM drift detected')
    head=git(root,'rev-parse','HEAD')
    if not SHA_RE.fullmatch(head): raise ValueError('tracked VM drift detected')
    if not bundle.is_file(): raise ValueError('bundle missing')
    # #4412 / docich#6588: the A/B gate guards live projection bytes
    # (/home/ubuntu/soren), not the docich checkout. A refusal no longer fails
    # the deploy: docich advances to ``sha``, only the A/B-independent Soren
    # paths are projected (ledgered in ``projection_advanced``), and
    # ``projection_base`` keeps the baseline of everything else, so the next
    # deploy after the A/B ends converges the whole range to ``sha``.
    projection_plans=[]
    applied=[]
    intent_written=False
    rebaselined_from=None
    deferred=None
    intent=None
    partial_error=None
    selected={}
    base_meta={}
    held=0
    try:
        # #3344 Phase 4: the bundle verify gate moved into
        # _stage_bundle_objects (staging-side verify doubles as the gate and
        # the (alpha) fallback trigger); the upload-time verify in
        # upload_bundle still stands. A direct bundle fetch would re-store
        # the whole ~26MB non-thin pack on every deploy, so only the delta
        # objects are imported via a disposable staging repo.
        bundle_mode=_stage_bundle_objects(cfg,root,bundle,sha,head)
        if git(root,'cat-file','-t',sha)!='commit': raise ValueError('requested object is not commit')
        if verify_contract: require_gateway_contract(cfg,repo,sha)
        if projection_base!=sha:
            # Policy: production deploys move the recorded projection baseline
            # forward only. A request older than, or unrelated to, that baseline
            # is rejected rather than silently rolling live projections back.
            descendant=subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null','merge-base','--is-ancestor',projection_base,sha],
                                      stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if descendant.returncode!=0: raise ValueError('requested commit must descend from projection baseline')
        if head!=old:
            # Safe auto-rebaseline (#2681): the baseline advanced out-of-band
            # (#377 class) but the checkout is tracked-clean and its HEAD is an
            # ancestor of the requested reviewed commit, i.e. exactly the
            # conditions of the reviewed manual rebaseline_git recovery. An
            # out-of-band commit that never reached main (the 2026-10-23
            # docich#2681 incident) is not an ancestor and still fails closed.
            # #3709: auto-rebaseline is forward-only. A branch switch or reset
            # racing this deploy can transiently leave the production checkout
            # on an *older* main commit that is still an ancestor of the
            # requested sha; adopting it would rewind the recorded baseline
            # (2026-11-07 docich#3709 incident: a mid-deploy checkout to an
            # older main was recorded as state['sha'] and the deploy ended
            # rollback_incomplete). Require head to descend from the recorded
            # baseline, i.e. old < head <= sha, before adopting anything.
            forward=subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null','merge-base','--is-ancestor',old,head],
                                   stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if forward.returncode!=0: raise ValueError('tracked VM drift detected')
            _verify_ops_brief(cfg,repo,_projection_live_commit(state,head))
            ancestor=subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null','merge-base','--is-ancestor',head,sha],
                                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if ancestor.returncode!=0: raise ValueError('tracked VM drift detected')
            history=(state.get('rebaseline_history') or [])[-9:]
            history.append({'from':old,'to':head,'target':sha,'auto':True})
            # Keep the existing #2681 contract: state['sha'] adopts the clean
            # ancestor checkout even if this deploy later fails. projection_base
            # is separate and remains the last baseline whose live projections
            # are expected to be converged, so retries cannot plan head->sha.
            state={**state,'sha':head,'previous_head':old,'projection_base':projection_base,
                   'rebaseline_history':history}
            write_json(state_path,state)
            rebaselined_from=old
            old=head
        # An interrupted deploy leaves live as a mix of preimage and target;
        # the snapshot lets the operator recover the preimage of ledger paths.
        intent={'from':projection_base,'to':sha,'predeploy_head':head}
        if state.get('projection_advanced') is not None:
            intent['advanced_snapshot']=state['projection_advanced']
        write_json(state_path,{**state,'deployment_intent':intent})
        intent_written=True
        subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null','reset','--hard',sha],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=120)
        sync_owned_submodules(root)
        pending_repairs=state.get('pending_repairs',[])
        # Check before planning: a deferred deploy must not even inspect the
        # live preimage of protected paths, so unrelated live drift cannot fail
        # the docich update.
        ab_gate_needed=_projection_touches_ab_protected_paths(
            cfg,repo,root,projection_base,sha,pending_repairs,advanced)
        if _projection_work_pending(cfg,repo,root,projection_base,sha,pending_repairs,advanced) and ab_gate_needed:
            deferred=_ab_gate_deferral(cfg,repo,'deploy-'+sha[:12])
        remaining=pending_repairs
        if deferred is None:
            projection_plans,remaining=_plan_projections(
                cfg,repo,root,projection_base,sha,pending_repairs,advanced)
            # #4412: re-check right before the first live byte write. An A/B may
            # have started while the bundle import/checkout/plan was in progress.
            if projection_plans and ab_gate_needed:
                deferred=_ab_gate_deferral(cfg,repo,'deploy-'+sha[:12]+'-apply')
            if deferred is not None:
                _close_projection_plans(projection_plans)
                projection_plans=[]
                remaining=pending_repairs
        if deferred is not None:
            # One path for both the first refusal and the apply-time refusal:
            # project the A/B-independent paths only, or nothing at all.
            partial_error,holds=_partial_preconditions(cfg,repo,root,projection_base,sha,pending_repairs)
            if partial_error is None:
                try:
                    changes,adopted,base_meta,held=_plan_partial(
                        cfg,repo,root,projection_base,sha,advanced,holds)
                    projection_plans=[changes]
                    selected={**adopted,**{c['rel']:_change_meta(c,'new') for c in changes}}
                    if len(set(advanced)|set(selected))>PROJECTION_ADVANCED_MAX:
                        raise ValueError('projection ledger too large')
                except Exception as error:
                    partial_error='drift' if 'drift' in str(error) else 'plan_failed'
                    _close_projection_plans(projection_plans)
                    projection_plans=[]
                    selected={}; base_meta={}; held=0
        if any(projection_plans) and (deferred is not None or 'advanced_snapshot' in intent):
            # Recorded before the first live write of a partial or ledger-based
            # projection (#4412 partial projection).
            intent={**intent,'projection_mode':'full' if deferred is None else 'partial',
                    'advanced_snapshot':state.get('projection_advanced')}
            write_json(state_path,{**state,'deployment_intent':intent})
        for changes in projection_plans:
            applied.append(changes)
            _apply_projection(changes)
        if git(root,'rev-parse','HEAD')!=sha or not git_clean(root): raise ValueError('git deployment verification failed')
        managed=json.loads(json.dumps(state.get('managed_projection_files',{})))
        if deferred is None:
            # Preserve the existing pending-repair reason before the broader
            # convergence check sees the same intentionally preserved drift.
            _verify_pending_live(cfg,repo,pending_repairs)
            _verify_projection_convergence(cfg,repo,root,projection_base,sha,advanced)
            _verify_pending_health(cfg,pending_repairs)
            for changes in applied: _assert_projection_current(changes,'new')
            _verify_pending_live(cfg,repo,pending_repairs)
        elif selected:
            _verify_partial_convergence(
                Path(cfg['repos'][repo]['projections'][AB_GATE_PROJECTION]),selected)
            for changes in applied: _assert_projection_current(changes,'new')
        remaining_paths={(repair['projection'],rel) for repair in remaining for rel in repair['files']}
        for projection,destination in (cfg['repos'][repo].get('projections',{}).items() if deferred is None else ()):
            entries=managed.setdefault(projection,{})
            for changes in applied:
                for change in changes:
                    if Path(destination) in change['path'].parents:
                        rel=str(change['path'].relative_to(destination))
                        if rel in entries:
                            entries[rel]=_change_meta(change,'new')
            for repair in state.get('pending_repairs',[]):
                # Only a reviewed repair adopted by this main deployment needs
                # persistent drift monitoring. Normal projection files may be
                # updated by the live game/improvement runtime between deploys.
                if repair['projection']==projection:
                    entries.update({rel:meta['after'] for rel,meta in repair['files'].items()
                                    if (projection,rel) not in remaining_paths})
        if deferred is not None:
            # Partially projected paths that are already monitored must move
            # with the live bytes, or the next deploy refuses them as drift.
            entries=managed.get(AB_GATE_PROJECTION,{})
            for changes in applied:
                for change in changes:
                    if change['rel'] in entries:
                        entries[change['rel']]=_change_meta(change,'new')
        final_state={k:v for k,v in state.items()
                     if k not in ('projection_base','projection_deferred','projection_advanced')}
        final_state.update({'mode':'git','sha':sha,'previous_head':old,
                            'pending_repairs':remaining,'managed_projection_files':managed})
        advanced_report=None
        if deferred is not None:
            # The core (and the rendered ops brief) stay at projection_base.
            final_state['projection_base']=projection_base
            final_state['projection_deferred']={'reason':deferred,'from':projection_base,'to':sha}
            previous_to=(state.get('projection_advanced') or {}).get('to') or projection_base
            # Adopting a path the ledger already records is not a new change.
            unrecorded=object()
            changed_now={c['rel'] for changes in applied for c in changes}
            changed_now|={rel for rel,meta in selected.items() if advanced.get(rel,unrecorded)!=meta}
            advanced_to=sha if changed_now else previous_to
            ledger={**advanced,**selected}
            # Back at the baseline blob means there is nothing left to remember.
            ledger={rel:meta for rel,meta in ledger.items()
                    if rel not in base_meta or meta!=base_meta[rel]}
            if ledger:
                final_state['projection_advanced']={'schema':PROJECTION_ADVANCED_SCHEMA,'to':advanced_to,
                                                    'files':{AB_GATE_PROJECTION:ledger}}
            advanced_report={
                'status':'refused' if partial_error else ('applied' if changed_now else 'none'),
                'from':previous_to,'to':advanced_to,'files':len(changed_now),'held':held,
                'ledger':len(ledger),'error':partial_error}
        brief=_ops_brief_at(root,sha) if deferred is None else None
        if brief is not None:
            entries=managed.setdefault(ops_brief.PROJECTION,{})
            entries[ops_brief.DESTINATION]={'sha256':ops_brief.digest(ops_brief.render(brief)),'mode':0o644}
            final_state['ops_brief_source_sha256']=ops_brief.validate(brief)['source_sha256']
        write_json(state_path,final_state)
        _verify_managed_projections(cfg,repo,final_state)
        _verify_pending_live(cfg,repo,remaining)
        for changes in applied: _assert_projection_current(changes,'new')
    except Exception as failure:
        rollback_errors=[]
        for changes in reversed(applied):
            try: _rollback_projection(changes)
            except Exception as error: rollback_errors.append(error)
        try:
            # #2681: roll back to the pre-deploy production HEAD, not the
            # recorded baseline. When the deploy refused an out-of-band HEAD,
            # ``old`` may differ from ``head`` and resetting to ``old`` would
            # overwrite unknown drift instead of preserving it for diagnosis.
            subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null','reset','--hard',head],
                           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=120)
            sync_owned_submodules(root)
        except Exception as error: rollback_errors.append(error)
        if rollback_errors:
            # A finalized state may already exist if post-commit verification failed.
            write_json(state_path,{**state,'deployment_intent':{
                **(intent if intent_written else
                   {'from':projection_base,'to':sha,'predeploy_head':head}),
                'recovery_required':True}})
            raise ValueError('rollback incomplete; unknown drift preserved; recovery required') from failure
        if intent_written: write_json(state_path,state)
        raise
    finally:
        _close_projection_plans(projection_plans)
    result={'status':'deployed','sha':sha}
    # docich#6588: the projection range this deploy actually applied. When
    # deferred, from==to==projection_base so runner-side Soren restarts that
    # diff this range see nothing; the later applying deploy reports the full
    # deferred range so those restarts happen after the bytes change.
    if deferred is None:
        result['projection']={'status':'applied','from':projection_base,'to':sha}
    else:
        result['projection']={'status':'deferred','reason':deferred,
                              'from':projection_base,'to':projection_base,'pending_to':sha,
                              'advanced':advanced_report}
    if rebaselined_from is not None: result['rebaselined_from']=rebaselined_from
    # #3344 Phase 4: which payload shape was imported (thin/full, or the
    # (alpha) full_fallback when the bundle failed verification).
    result['bundle_mode']=bundle_mode['bundle_mode']
    if 'fallback_reason' in bundle_mode: result['bundle_fallback_reason']=bundle_mode['fallback_reason']
    # #3344: bound pack growth after the successful transaction. post_deploy
    # is the only --prune=now call site; every object still needed is now
    # reachable from the verified HEAD. Best-effort, never raises.
    result['git_gc']=_post_op_git_gc(cfg,repo,root,sha,'post_deploy')
    return result

def deploy_prod(cfg,repo,sha, *, verify_contract=False):
    return deploy_git(cfg,repo,sha, verify_contract=verify_contract)

def rebaseline_git(cfg,repo,sha, *, verify_contract=False):
    """Adopt the current production HEAD as the deploy baseline.

    This is the reviewed recovery for a baseline that advanced out-of-band
    (#377). It refuses unless the checkout is tracked-clean and its HEAD is an
    ancestor of the requested reviewed commit, so an unknown commit can never
    become the baseline.
    """
    root=Path(cfg['repos'][repo]['production']); state_path=current_file(cfg,repo); state=read_json(state_path)
    if state is None or state.get('mode')!='git': raise ValueError('bootstrap required')
    if state.get('deployment_intent'): raise ValueError('deployment recovery required')
    if state.get('pending_repairs'): raise ValueError('incomplete pending repair; operator recovery required')
    _verify_managed_projections(cfg,repo,state)
    if not git_clean(root): raise ValueError('tracked VM drift detected')
    head=git(root,'rev-parse','HEAD')
    if not SHA_RE.fullmatch(head): raise ValueError('invalid current HEAD')
    _verify_ops_brief(cfg,repo,_projection_live_commit(state,head))
    bundle=bundle_file(cfg,repo,sha)
    if not bundle.is_file(): raise ValueError('bundle missing')
    # #3344 Phase 4: same delta-only import as deploy_git (verify gate moved
    # into _stage_bundle_objects; upload-time verify in upload_bundle stands).
    bundle_mode=_stage_bundle_objects(cfg,root,bundle,sha,head)
    if git(root,'cat-file','-t',sha)!='commit': raise ValueError('requested object is not commit')
    if verify_contract: require_gateway_contract(cfg,repo,sha)
    ancestor=subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null','merge-base','--is-ancestor',head,sha],
                            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if ancestor.returncode!=0: raise ValueError('rebaseline requires an ancestor of the requested commit')
    old=state.get('sha')
    projection_base=state.get('projection_base') or old
    history=(state.get('rebaseline_history') or [])[-9:]
    history.append({'from':old,'to':head,'target':sha})
    # Manual rebaseline adopts the checkout as the next deploy baseline while
    # retaining the older live-projection baseline for the following deploy.
    # Without this split, rebaseline + deploy could skip a gitlink-advanced
    # projection exactly like the #3377 auto-rebaseline path.
    write_json(state_path,{**state,'sha':head,'previous_head':old,
                           'projection_base':projection_base,
                           'rebaseline_history':history})
    result={'status':'rebased','sha':head,'from':old}
    # #3344 Phase 4: same bundle_mode recording as deploy_git.
    result['bundle_mode']=bundle_mode['bundle_mode']
    if 'fallback_reason' in bundle_mode: result['bundle_fallback_reason']=bundle_mode['fallback_reason']
    # #3344: grace prune only; --prune=now stays exclusive to post-deploy.
    result['git_gc']=_post_op_git_gc(cfg,repo,root,sha,'grace')
    return result

def rebaseline(cfg,repo,sha, *, verify_contract=False):
    return rebaseline_git(cfg,repo,sha, verify_contract=verify_contract)

def sandbox_argv(work:Path):
    if os.environ.get('VMOPS_TESTING')=='1':
        return ['/bin/bash','--noprofile','--norc','-euo','pipefail','-s'], work
    if shutil.which('bwrap') is None: raise ValueError('bubblewrap is required for preview exec')
    args=['bwrap','--unshare-all','--die-with-parent','--new-session','--clearenv']
    for directory in ('/usr','/bin','/lib','/lib64','/sbin'):
        if Path(directory).exists(): args += ['--ro-bind',directory,directory]
    args += ['--proc','/proc','--dev','/dev','--tmpfs','/tmp','--dir','/work','--bind',str(work),'/work','--chdir','/work',
             '--setenv','PATH','/usr/local/bin:/usr/bin:/bin','--setenv','HOME','/tmp','--setenv','LANG','C.UTF-8','--',
             '/bin/bash','--noprofile','--norc','-euo','pipefail','-s']
    return args, Path('/')

def _public_exec_stage_lines(log):
    try:
        size=log.stat().st_size
        with log.open('rb') as fh:
            if size>EXEC_PUBLIC_LOG_TAIL:
                fh.seek(size-EXEC_PUBLIC_LOG_TAIL)
            data=fh.read(EXEC_PUBLIC_LOG_TAIL)
    except OSError:
        return []
    lines=[]
    for raw in data.splitlines():
        if not EXEC_PUBLIC_STAGE_RE.fullmatch(raw):
            continue
        lines.append(raw.decode('ascii'))
        if len(lines)>=EXEC_PUBLIC_STAGE_MAX:
            break
    return lines


def execute(cfg,repo,target,sha):
    command=sys.stdin.buffer.read(16385)
    if not command or len(command)>16384 or b'\0' in command: raise ValueError('invalid command')
    if target=='preview':
        release=release_dir(cfg,repo,sha)
        if not release.is_dir(): raise ValueError('preview not uploaded')
        work=Path(tempfile.mkdtemp(prefix='exec-',dir=state_root(cfg)))
        try:
            shutil.copytree(release,work/'repo',dirs_exist_ok=True,symlinks=True)
            argv,cwd=sandbox_argv(work/'repo')
            p=subprocess.run(argv,input=command,cwd=cwd,env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':'/tmp','LANG':'C.UTF-8'},timeout=900)
            return {'status':'executed','sha':sha,'exit_code':p.returncode}
        finally:
            shutil.rmtree(work,ignore_errors=True)
    cwd=Path(cfg['repos'][repo]['production'])
    logs=state_root(cfg)/'logs'; logs.mkdir(parents=True,exist_ok=True)
    opid=uuid.uuid4().hex; log=logs/f'{opid}.log'; fd=os.open(log,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as out:
        p=subprocess.run(['/bin/bash','--noprofile','--norc','-euo','pipefail','-s'],input=command,cwd=cwd,stdout=out,stderr=subprocess.STDOUT,
                         env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':str(cwd.parent),'LANG':'C.UTF-8'},timeout=900)
    return {'status':'executed','sha':sha,'exit_code':p.returncode,'output':'withheld','output_enums':_public_exec_stage_lines(log),'operation_id':opid}


RECONCILE_SUBMODULE = 'games/soviet_now'
RECONCILE_FETCH_URL = 'https://github.com/azumag/docich.git'
RECONCILE_FETCH_REF = 'refs/heads/main'
RECONCILE_PAYLOAD_MAX = 8192
RECONCILE_HELPER_MAX = 128*1024
RECONCILE_ATTEST_MAX = 16
RECONCILE_ATTEST_SHA_RE = re.compile(r'[a-f0-9]{64}\Z')
RECONCILE_ATTEST_PATH_RE = re.compile(r'[A-Za-z0-9._/-]+\Z')
RECONCILE_ATTEST_MODES = {'100644','100755'}
RECONCILE_ROOT_HELPER = 'ops/vm_actions/reconcile_presynced_root.py'
RECONCILE_SUBMODULE_HELPER = 'ops/vm_actions/reconcile_presynced_submodule.py'
RECONCILE_ENV = {'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':'/tmp','LANG':'C.UTF-8'}
RECONCILE_TIMEOUT = 600
# docich#6175: the helper budget is a validated config knob so the owner can
# raise it with evidence on a slow/loaded VM instead of editing the installed
# gateway. Values outside the bound are rejected at config load (fail-closed);
# the constant remains the default when the key is absent.
RECONCILE_TIMEOUT_MIN = 60
RECONCILE_TIMEOUT_MAX = 3600


def _validate_reconcile_timeout(cfg) -> None:
    if 'reconcile_timeout_seconds' not in cfg:
        return
    value = cfg['reconcile_timeout_seconds']
    if (isinstance(value, bool) or not isinstance(value, int)
            or not RECONCILE_TIMEOUT_MIN <= value <= RECONCILE_TIMEOUT_MAX):
        raise ValueError('invalid reconcile timeout')


def _reconcile_timeout(cfg) -> int:
    # Validated in load_config; the defensive fallback keeps manually built
    # configs (tests) on the documented default.
    value = cfg.get('reconcile_timeout_seconds')
    if isinstance(value, bool) or not isinstance(value, int):
        return RECONCILE_TIMEOUT
    if not RECONCILE_TIMEOUT_MIN <= value <= RECONCILE_TIMEOUT_MAX:
        return RECONCILE_TIMEOUT
    return value

def _reconcile_payload():
    raw = sys.stdin.buffer.read(RECONCILE_PAYLOAD_MAX + 1)
    if not raw or len(raw) > RECONCILE_PAYLOAD_MAX or b'\0' in raw:
        raise ValueError('invalid reconcile payload')
    try:
        tokens = raw.decode('ascii').split()
    except UnicodeDecodeError:
        raise ValueError('invalid reconcile payload')
    if len(tokens) < 3:
        raise ValueError('invalid reconcile payload')
    old_root, old_sub, new_sub = tokens[0:3]
    for token in (old_root, old_sub, new_sub):
        if not SHA_RE.fullmatch(token):
            raise ValueError('invalid reconcile payload')
    if old_sub == new_sub:
        raise ValueError('invalid reconcile payload')
    rest = tokens[3:]
    attest: list[str] = []
    if rest:
        if rest[0] != 'lineage':
            raise ValueError('invalid reconcile payload')
        triples = rest[1:]
        if len(triples) % 3 != 0 or len(triples) // 3 > RECONCILE_ATTEST_MAX:
            raise ValueError('invalid reconcile payload')
        for path, digest, mode in zip(triples[0::3], triples[1::3], triples[2::3]):
            if not RECONCILE_ATTEST_PATH_RE.fullmatch(path):
                raise ValueError('invalid reconcile payload')
            if not RECONCILE_ATTEST_SHA_RE.fullmatch(digest):
                raise ValueError('invalid reconcile payload')
            if mode not in RECONCILE_ATTEST_MODES:
                raise ValueError('invalid reconcile payload')
        attest = ['lineage', *triples]
    return old_root, old_sub, new_sub, attest

def _reconcile_git(root: Path, *args: str):
    try:
        return subprocess.check_output(
            ['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null', *args],
            stderr=subprocess.DEVNULL, text=True, timeout=300,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ValueError('presynced reconcile fetch failed') from exc

def _reviewed_helper(root: Path, sha: str, relpath: str) -> bytes:
    try:
        script = subprocess.check_output(
            ['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
             'show', f'{sha}:{relpath}'],
            stderr=subprocess.DEVNULL, timeout=120,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        raise ValueError('reviewed reconcile helper missing')
    if not script or len(script) > RECONCILE_HELPER_MAX:
        raise ValueError('reviewed reconcile helper missing')
    return script

def _run_reviewed_helper(script: bytes, argv: list[str], log, timeout: int = RECONCILE_TIMEOUT) -> int:
    try:
        p = subprocess.run(
            [sys.executable, '-', *argv], input=script,
            stdout=subprocess.DEVNULL, stderr=log,
            env=RECONCILE_ENV, timeout=timeout,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        raise ValueError('presynced reconcile refused')
    return p.returncode

GIT_GC_HELPER = 'ops/vm_actions/production_git_gc.py'
GIT_GC_INTERVAL_SECONDS = 24*60*60
GIT_GC_WARN_SIZE_KIB = 3*1024*1024
GIT_GC_MAX_OUTPUT = 8192

def git_gc_state_file(cfg,repo): return state_root(cfg)/'git-gc'/f'{repo}.json'

def _post_op_git_gc(cfg, repo, root: Path, sha: str, prune_mode: str, log=None, timeout: int = RECONCILE_TIMEOUT):
    """Best-effort post-fetch gc through the reviewed helper (#3344).

    The helper is read from the exact reviewed ``sha`` like the reconcile
    helpers, so a candidate that predates it simply reports ``unavailable``.
    gc is throttled to once per GIT_GC_INTERVAL_SECONDS inside the helper and
    its verdict (including the .git size monitor) is merged into the
    operation result.  ``prune_mode`` is the helper's knob: 'grace' for the
    2-week default everywhere, 'post_deploy' (--prune=now) only on the
    verified post-deploy call site.  Never raises: maintenance must not wedge
    the deploy/rebaseline/reconcile that triggered it.
    """
    try:
        script = _reviewed_helper(root, sha, GIT_GC_HELPER)
    except ValueError:
        return {'status': 'unavailable'}
    try:
        state_file = git_gc_state_file(cfg, repo)
        state_file.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [sys.executable, '-', str(root), str(state_file),
             str(GIT_GC_INTERVAL_SECONDS), str(GIT_GC_WARN_SIZE_KIB), prune_mode],
            input=script, stdout=subprocess.PIPE,
            stderr=log if log is not None else subprocess.DEVNULL,
            env=RECONCILE_ENV, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return {'status': 'error', 'reason': 'helper_failed'}
    lines = (proc.stdout or b'')[-GIT_GC_MAX_OUTPUT:].decode('utf-8', 'replace').splitlines()
    try:
        verdict = json.loads(lines[-1]) if lines else None
    except ValueError:
        verdict = None
    if not isinstance(verdict, dict) or 'gc' not in verdict:
        return {'status': 'error', 'reason': 'bad_verdict'}
    return verdict

def _bundle_verify(root: Path, bundle: Path) -> tuple[bool, list[str]]:
    """Verify a bundle against the production repo (#3344 Phase 4).

    Returns (ok, prerequisites): ``ok`` is the verify exit status and
    ``prerequisites`` are the 40-hex SHAs from "The bundle requires this
    ref:" lines. A thin bundle's prerequisites must already be present in
    the production repo; ``git bundle verify`` fails otherwise, which is
    the (alpha) fallback trigger. A full bundle reports no prerequisites.
    """
    proc = subprocess.run(
        ['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
         'bundle', 'verify', str(bundle)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, timeout=120)
    # git words one boundary commit as "requires this ref:" and several as
    # "requires these N refs:" (any range over a merge commit), each sha on its
    # own following line. Matching only the singular form read a multi-commit
    # thin bundle as having no prerequisites, so staging was never seeded and
    # the fetch failed (2026-11-07 deploy outage, issue #3700).
    prerequisites = []
    for block in re.findall(
            r'The bundle requires (?:this ref|these [0-9]+ refs):\s*((?:[0-9a-f]{40}[^\n]*\n?)+)',
            proc.stdout or ''):
        prerequisites.extend(re.findall(r'[0-9a-f]{40}', block))
    return proc.returncode == 0, prerequisites


def _stage_bundle_objects(cfg, root: Path, bundle: Path, sha: str, base_sha=None) -> dict:
    """Import bundle objects through a disposable staging repo (#3344 Phase 4).

    Fetching a bundle writes its entire non-thin pack into the receiving repo
    regardless of refspec (WP2 dry-run), so the full-history payload is first
    unbundled into a scratch bare repo under the state root, then the
    production repo fetches the candidate sha from it.  The second fetch uses
    normal want/have negotiation and imports only the delta objects, which
    keeps .git pack growth bounded per deploy.  The staging repo is deleted
    in ``finally`` -- periodic recreation is its bounding mechanism, so no
    retention state can accumulate.

    The bundle is verified inside staging, not by the caller: a failed
    verify falls back to a negotiated fetch of the reviewed sha from the
    canonical remote ((alpha), same URL as RECONCILE_FETCH_URL) and the
    deploy continues as ``full_fallback``.  A failed fallback fetch still
    raises, so the deploy fails closed exactly as before.  ``base_sha`` is
    the production HEAD at deploy start; when the bundle has prerequisites
    it is seeded into staging by ref (``+HEAD:refs/vmops/base`` -- a raw
    sha want is refused over the file transport), so the thin unbundle has
    its prerequisite locally.  Returns the ``bundle_mode`` verdict
    (``thin``/``full``/``full_fallback``) for the operation result.
    """
    # Recover scratch repos left by hard kills (finally cannot run on SIGKILL).
    # Never touch recent directories: another operation may still be using one.
    staging_root = state_root(cfg)
    stale_before = time.time() - 24 * 60 * 60
    for candidate in staging_root.glob('staging-*'):
        try:
            if candidate.is_symlink() or not candidate.is_dir():
                continue
            if candidate.stat().st_mtime < stale_before:
                shutil.rmtree(candidate, ignore_errors=True)
        except OSError:
            # Scratch cleanup is best-effort and must not block deployment.
            continue
    staging = Path(tempfile.mkdtemp(prefix='staging-', dir=staging_root))
    try:
        subprocess.run(['git','init','--bare','--quiet',str(staging)],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=60)
        verify_ok, prerequisites = _bundle_verify(root, bundle)
        if not verify_ok:
            # (alpha) fallback: negotiated fetch of the reviewed sha from the
            # canonical remote (same URL as RECONCILE_FETCH_URL).
            subprocess.run(['git','-C',str(staging),'-c','core.hooksPath=/dev/null','fetch','--no-recurse-submodules','--no-tags','--force',RECONCILE_FETCH_URL,sha],
                           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=RECONCILE_TIMEOUT)
            subprocess.run(['git','-C',str(staging),'update-ref','refs/vmops/incoming','FETCH_HEAD'],
                           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=60)
            mode = {'bundle_mode': 'full_fallback',
                    'fallback_reason': 'bundle_verify_failed'}
        else:
            if prerequisites and base_sha:
                # Seed production HEAD into staging (ref, not raw sha) so the
                # thin bundle's prerequisites exist locally.
                subprocess.run(['git','-C',str(staging),'-c','core.hooksPath=/dev/null','fetch','--no-recurse-submodules','--no-tags','--force',str(root),'+HEAD:refs/vmops/base'],
                               stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=120)
            # The staging fetch must not recurse: a bare repo has no worktree
            # to recurse into, but keep the flag explicit so the unbundle is
            # strict and identical to the pre-#3344 authoritative fetch.
            # git's default on-demand recursion resolves every gitlink
            # reachable in the incoming history against the submodule remote;
            # one gitlink whose commit was garbage collected upstream (a
            # merged-and-deleted PR branch) makes the remote answer
            # "upload-pack: not our ref" and fails the whole fetch, aborting
            # every deploy before the baseline can move (2026-09-10 outage).
            # The second historical fetch (--recurse-submodules=on-demand)
            # was a measured no-op (WP2 dry-run: a bundle never carries
            # submodule objects) and is removed; submodule objects still
            # arrive through sync_owned_submodules() in the caller.
            subprocess.run(['git','-C',str(staging),'-c','core.hooksPath=/dev/null','fetch','--no-recurse-submodules','--no-tags','--force',str(bundle),'+HEAD:refs/vmops/incoming'],
                           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=300)
            mode = {'bundle_mode': 'thin' if prerequisites else 'full'}
        # Negotiated local fetch: only objects the production repo lacks are
        # sent. FETCH_HEAD destination matches the previous fetch semantics.
        subprocess.run(['git','-C',str(root),'-c','core.hooksPath=/dev/null','fetch','--no-recurse-submodules','--no-tags','--force',str(staging),'refs/vmops/incoming'],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=120)
        return mode
    finally:
        shutil.rmtree(staging,ignore_errors=True)

def reconcile_presynced(cfg, repo, target, sha):
    """Converge a reviewed pre-synced checkout without the exec channel (#225).

    Unlike ``exec``, this operation never runs caller-supplied shell.  The
    stdin payload carries only strict tokens (three 40-hex SHAs, the fixed
    ``lineage`` marker, and bounded attestation triples); both helper
    programs are loaded from the exact reviewed ``sha`` and executed with a
    fixed argv over argv-lists only.  Helper diagnostics stay in the VM-side
    operation log and are withheld from the output, matching ``execute``.
    """
    if target != 'production':
        raise ValueError('reconcile production only')
    old_root, old_sub, new_sub, attest = _reconcile_payload()
    root = Path(cfg['repos'][repo]['production'])
    # The helpers reason from status.sha and know nothing about the deferred
    # baseline or its ledger, so they could overwrite live bytes wrongly.
    current = read_json(current_file(cfg, repo)) or {}
    if current.get('projection_advanced') is not None or current.get('projection_deferred'):
        raise ValueError('projection deferred; deploy required')
    logs = state_root(cfg)/'logs'; logs.mkdir(parents=True, exist_ok=True)
    opid = uuid.uuid4().hex; log = logs/f'{opid}.log'
    fd = os.open(log, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
    # Initialize so the function-level return can never reference an unbound
    # name; the real verdict overwrites it on the success path (DSH #3344).
    gc_verdict = {'status': 'unavailable'}
    with os.fdopen(fd, 'wb') as out:
        # #4412: gate the live projection before the reviewed helpers can
        # write its bytes. The helper repeats the check just before its first
        # write (defense in depth); the durable marker is owned here.
        _enforce_ab_gate(cfg, repo, f'reconcile-{opid}', log=out)
        # Candidate objects already uploaded with the deploy bundle are
        # authoritative once hash-verified; the protected-main refresh is
        # best-effort so a transient fetch failure cannot wedge recovery.
        # Every mutation below re-verifies reviewed ancestry/bytes anyway.
        try:
            _reconcile_git(root, 'fetch', '--no-recurse-submodules', '--no-tags',
                           '--force', RECONCILE_FETCH_URL, RECONCILE_FETCH_REF)
        except ValueError:
            out.write(b'reconcile: protected-main refresh failed; continuing with verified local objects\n')
        try:
            subprocess.check_output(
                ['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
                 'cat-file', '-e', f'{sha}^{{commit}}'],
                stderr=subprocess.DEVNULL, timeout=120,
            )
        except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
            raise ValueError('reviewed candidate object missing')
        root_helper = _reviewed_helper(root, sha, RECONCILE_ROOT_HELPER)
        sub_helper = _reviewed_helper(root, sha, RECONCILE_SUBMODULE_HELPER)
        helper_timeout = _reconcile_timeout(cfg)
        rc = _run_reviewed_helper(root_helper, [str(root), old_root, sha], out, timeout=helper_timeout)
        if rc != 0:
            raise ValueError('presynced reconcile refused')
        rc = _run_reviewed_helper(
            sub_helper,
            [str(root), old_root, old_sub, new_sub, RECONCILE_SUBMODULE, *attest],
            out,
            timeout=helper_timeout,
        )
        if rc == AB_GATE_HELPER_RC:
            # The helper re-checks the gate immediately before its first live
            # write. Record an A/B that started after our pre-check as a
            # durable refusal too; the operation log already has its verdict.
            # A refused re-check is the fixed ab_gate_refused reason, while a
            # clear re-check falls through to the generic helper failure below
            # (the helper may have raced a gate that cleared in between).
            _enforce_ab_gate(cfg, repo, f'reconcile-{opid}-helper', log=out)
        if rc != 0:
            raise ValueError('presynced reconcile refused')
        # #3344: the protected-main fetch above also grows production .git;
        # same bounded gc hook, grace mode, diagnostics to the op log.
        gc_verdict = _post_op_git_gc(cfg,repo,root,sha,'grace',out,timeout=helper_timeout)
    return {'status':'reconciled','sha':sha,'output':'withheld','operation_id':opid,'git_gc':gc_verdict}


def configure_jev(cfg,repo,target,sha,*,disable=False):
    """Run the fixed Jev configurator with a key supplied only on stdin.

    Unlike ``exec``, this operation never executes caller-supplied shell.  The
    payload is only the API key; the script is loaded from the exact reviewed
    production commit and its output is kept in the VM operation log.
    """
    if target != 'production':
        raise ValueError('disable_jev is production-only' if disable else 'configure_jev is production-only')
    root=Path(cfg['repos'][repo]['production'])
    if git(root,'rev-parse','HEAD') != sha or not git_clean(root):
        raise ValueError('production checkout is not the requested commit')
    raw=sys.stdin.buffer.read(4097)
    if disable:
        if raw:
            raise ValueError('invalid Jev API key payload')
        key=''
    else:
        if not raw or len(raw)>4096 or b'\0' in raw or b'\r' in raw or b'\n' in raw:
            raise ValueError('invalid Jev API key payload')
        try:
            key=raw.decode('ascii')
        except UnicodeDecodeError as exc:
            raise ValueError('invalid Jev API key payload') from exc
        if not key or any(ord(char)<33 or ord(char)>126 for char in key):
            raise ValueError('invalid Jev API key payload')
    script_path='ops/vm_actions/configure_comment_classifier_jev.py'
    try:
        script=subprocess.check_output(
            ['git','-C',str(root),'-c','core.hooksPath=/dev/null','show',f'{sha}:{script_path}'],
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.CalledProcessError, OSError) as exc:
        raise ValueError('configured Jev script missing') from exc
    if len(script)>128*1024:
        raise ValueError('configured Jev script missing')
    soren_root=cfg['repos'][repo].get('projections',{}).get('games/soviet_now')
    if not isinstance(soren_root,str) or not Path(soren_root).is_dir():
        raise ValueError('configured Jev script missing')
    logs=state_root(cfg)/'logs'; logs.mkdir(parents=True,exist_ok=True)
    opid=uuid.uuid4().hex; log=logs/f'{opid}.log'
    fd=os.open(log,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':str(root.parent),'LANG':'C.UTF-8',
         'SOREN_ROOT':soren_root,'TYPESAFE_API_KEY':key}
    argv=[sys.executable,'-','--soren-root',soren_root]
    if disable:
        argv.append('--disable')
    with os.fdopen(fd,'wb') as out:
        p=subprocess.run(
            argv,
            input=script,cwd=root,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=180,
        )
    result={'status':('disabled' if disable else 'configured') if p.returncode==0 else 'failed','sha':sha,
            'exit_code':p.returncode,'output':'withheld','operation_id':opid}
    if p.returncode:
        # The configurator emits only fixed, secret-free ConfigureError names.
        # Expose that bounded code to the owner without exposing its log or key.
        try:
            match=CONFIGURE_ERROR_RE.search(log.read_bytes()[-4096:])
        except OSError:
            match=None
        result['error_code']=match.group(1).decode('ascii') if match else 'unexpected_failure'
    return result

def _clef_credential_payload(raw):
    """Split the one-time Clef account/token pair, logging neither half.

    The account ID is fixed-shape (32 lowercase hex), so the first newline is
    the only separator a correct pair can have; a malformed or partial pair is
    rejected here rather than combined with the live worker's other half.
    """
    if len(raw)>CLEF_CREDENTIAL_MAX or b'\0' in raw or b'\r' in raw:
        raise ValueError('invalid Clef credential payload')
    try:
        account,separator,token=raw.decode('ascii').partition('\n')
    except UnicodeDecodeError as exc:
        raise ValueError('invalid Clef credential payload') from exc
    if not separator or not CLEF_ACCOUNT_RE.fullmatch(account):
        raise ValueError('invalid Clef credential payload')
    if not 1<=len(token)<=4096 or any(not 33<=ord(char)<127 for char in token):
        raise ValueError('invalid Clef credential payload')
    return account,token

def configure_jev_route(cfg,repo,target,sha,*,route=None,disable=False,reuse_existing=False):
    """Run the fixed docich semantic-decision route configurator (#882), owner-only.

    Mirrors configure_jev's own contract exactly, for the disjoint
    DOCICH_JEV_ROUTE/DOCICH_JEV_VERCEL_API_KEY/DOCICH_JEV_CLOUDFLARE_* keys
    instead of configure_jev's COMMENT_CLASSIFIER_*/TYPESAFE_API_KEY keys.
    Never executes caller-supplied shell. Stdin carries the Vercel API key
    only when route='vercel', and the Clef account/token pair only when
    route='clef' is explicitly provisioning it for the first time; route='clef'
    with empty stdin is the normal reversible switch that reuses the running
    worker's retained pair, and route='direct'/disable require empty stdin,
    since neither writes a new secret -- route='direct' only requires
    TYPESAFE_API_KEY (#678's own key) to already be live on the running worker,
    which the script itself verifies, not this gateway.

    ``reuse_existing`` selects the first-time provisioning variant that takes
    the pair from the VM's own reviewed Cloudflare pair: it also requires empty
    stdin, because no secret is accepted, transferred or logged on that path.
    """
    if reuse_existing and (disable or route != 'clef'):
        raise ValueError('invalid forced command')
    label=('configure_jev_route_clef_reuse' if reuse_existing
           else 'disable_jev_route' if disable else f'configure_jev_route_{route}')
    if target != 'production':
        raise ValueError(f'{label} is production-only')
    root=Path(cfg['repos'][repo]['production'])
    if git(root,'rev-parse','HEAD') != sha or not git_clean(root):
        raise ValueError('production checkout is not the requested commit')
    raw=sys.stdin.buffer.read(CLEF_CREDENTIAL_MAX+1 if route=='clef' and not reuse_existing else 4097)
    key=''
    clef_account=''; clef_token=''
    if reuse_existing:
        # The reuse path never carries a secret: empty stdin is not optional.
        if raw:
            raise ValueError('invalid Jev route key payload')
    elif route=='clef':
        # Empty stdin means "switch with the pair the chat worker already
        # retains" (the rollback contract: no re-entry, no code change). A
        # non-empty payload is the one-time provisioning pair and must be
        # complete; a new token is never mixed with the worker's old account.
        if raw:
            clef_account,clef_token=_clef_credential_payload(raw)
    elif disable or route=='direct':
        if raw:
            raise ValueError('invalid Jev route key payload')
    else:
        if not raw or len(raw)>4096 or b'\0' in raw or b'\r' in raw or b'\n' in raw:
            raise ValueError('invalid Jev route key payload')
        try:
            key=raw.decode('ascii')
        except UnicodeDecodeError as exc:
            raise ValueError('invalid Jev route key payload') from exc
        if not key or any(ord(char)<33 or ord(char)>126 for char in key):
            raise ValueError('invalid Jev route key payload')
    script_path='ops/vm_actions/configure_jev_route.py'
    try:
        script=subprocess.check_output(
            ['git','-C',str(root),'-c','core.hooksPath=/dev/null','show',f'{sha}:{script_path}'],
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.CalledProcessError, OSError) as exc:
        raise ValueError('configured Jev route script missing') from exc
    if len(script)>128*1024:
        raise ValueError('configured Jev route script missing')
    soren_root=cfg['repos'][repo].get('projections',{}).get('games/soviet_now')
    if not isinstance(soren_root,str) or not Path(soren_root).is_dir():
        raise ValueError('configured Jev route script missing')
    logs=state_root(cfg)/'logs'; logs.mkdir(parents=True,exist_ok=True)
    opid=uuid.uuid4().hex; log=logs/f'{opid}.log'
    fd=os.open(log,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':str(root.parent),'LANG':'C.UTF-8',
         'SOREN_ROOT':soren_root}
    if route=='vercel':
        env['DOCICH_JEV_VERCEL_API_KEY']=key
    elif route=='clef' and clef_token:
        # Pass exactly the selected provider's pair. Leaving both out is what
        # makes the ordinary switch reuse the worker's retained credentials.
        env[CLEF_ACCOUNT_ENV]=clef_account
        env[CLEF_TOKEN_ENV]=clef_token
    argv=[sys.executable,'-','--soren-root',soren_root]
    argv += ['--disable'] if disable else ['--route',route]
    if reuse_existing:
        argv.append('--reuse-existing-cloudflare-credentials')
    with os.fdopen(fd,'wb') as out:
        p=subprocess.run(
            argv,
            input=script,cwd=root,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=180,
        )
    result={'status':('disabled' if disable else 'configured') if p.returncode==0 else 'failed','sha':sha,
            'exit_code':p.returncode,'output':'withheld','operation_id':opid}
    if p.returncode:
        try:
            match=CONFIGURE_ERROR_RE.search(log.read_bytes()[-4096:])
        except OSError:
            match=None
        result['error_code']=match.group(1).decode('ascii') if match else 'unexpected_failure'
    return result

def _sanitize_diagnostics(value, depth=0):
    if depth>8: raise ValueError('diagnostics output too deep')
    if value is None or isinstance(value,(bool,int,float)): return value
    if isinstance(value,str):
        if len(value)>DIAGNOSTICS_STR_MAX: value=value[:DIAGNOSTICS_STR_MAX]
        return value
    if isinstance(value,list):
        if len(value)>DIAGNOSTICS_LIST_MAX: value=value[:DIAGNOSTICS_LIST_MAX]
        return [_sanitize_diagnostics(item,depth+1) for item in value]
    if isinstance(value,dict):
        clean={}
        for key,item in value.items():
            if not isinstance(key,str) or len(key)>DIAGNOSTICS_KEY_MAX: continue
            upper=key.upper()
            if any(mark in upper for mark in DIAGNOSTICS_REDACT_KEYS):
                clean[key]='***'
            else:
                clean[key]=_sanitize_diagnostics(item,depth+1)
        return clean
    raise ValueError('diagnostics output has unsupported type')

def _projection_review(cfg,repo,root:Path,sha:str):
    """Read-only (#279): for each projected submodule, list changed paths
    (recorded old gitlink -> candidate sha's gitlink) whose live projected
    file does not match the recorded old content -- exactly the condition
    that makes deploy_git()/reconcile refuse. Reports path names and two
    booleans only; never bytes, hashes, or diffs. Path names of a public
    submodule are not secret. Never mutates anything.

    When nothing is reported for a submodule, '_notes' carries a short,
    fixed-vocabulary reason (never raw exception text) so an empty result
    is itself diagnosable through this same safe channel, rather than
    silently indistinguishable from "nothing to see". Any unexpected
    failure is swallowed at the top so a bug here can never break the
    rest of diagnostics."""
    review={}
    notes={}
    try:
        cur=read_json(current_file(cfg,repo))
        if cur is None or not SHA_RE.fullmatch(cur.get('sha') or ''):
            return {'_notes':{'*':'no_current_state'}}
        # docich#6588: while a projection is deferred the live bytes belong to
        # projection_base, not the advanced docich checkout.
        live_base=_projection_live_commit(cur,cur['sha'])
        parent_brief=_ops_brief_at(root,live_base) is not None or _ops_brief_at(root,sha) is not None
        mappings=cfg['repos'][repo].get('projections',{})
        if not mappings:
            return {'_notes':{'*':'no_projections_configured'}}
        try:
            advanced=_advanced_files(cur,AB_GATE_PROJECTION)
        except ValueError:
            advanced={}; notes['*']='projection_state_invalid'
        for sub_path,destination in mappings.items():
            try:
                old_sub=submodule_gitlink_at(root,live_base,sub_path)
                new_sub=submodule_gitlink_at(root,sha,sub_path)
            except Exception:
                notes[sub_path]='gitlink_lookup_failed'; continue
            if not old_sub or not new_sub:
                notes[sub_path]='gitlink_missing'; continue
            ledger=advanced if sub_path==AB_GATE_PROJECTION else {}
            if old_sub==new_sub and not ledger: continue  # nothing to check; not notable
            subrepo=root/sub_path
            if not subrepo.is_dir():
                notes[sub_path]='checkout_missing'; continue
            try:
                changed=_projection_work_set(subrepo,old_sub,new_sub,ledger)
            except Exception:
                notes[sub_path]='diff_failed'; continue
            if not changed:
                notes[sub_path]='no_changed_paths'; continue
            mismatched=[]
            for rel in changed:
                if parent_brief and sub_path==ops_brief.PROJECTION and rel==ops_brief.DESTINATION:
                    continue  # reported separately against the parent artifact
                if len(mismatched)>=PROJECTION_REVIEW_PATH_MAX:
                    mismatched.append({'path':'...truncated...','live_present':None,'matches_new':None})
                    break
                try:
                    live=_safe_projection_path(Path(destination),rel)
                    old_meta=_preimage_meta(subrepo,old_sub,ledger,rel)
                    new_meta=_expected_meta(subrepo,_tree_entry(subrepo,new_sub,rel))
                    live_meta=_live_meta(live)
                except Exception:
                    mismatched.append({'path':rel,'live_present':None,'matches_new':None})
                    continue
                matches_old=(live_meta is None and old_meta is None) or (
                    live_meta is not None and old_meta is not None and live_meta['sha256']==old_meta['sha256']
                    and live_meta['mode']==old_meta['mode'])
                if matches_old: continue
                matches_new=(live_meta is None and new_meta is None) or (
                    live_meta is not None and new_meta is not None and live_meta['sha256']==new_meta['sha256']
                    and live_meta['mode']==new_meta['mode'])
                mismatched.append({'path':rel,'live_present':live_meta is not None,'matches_new':matches_new})
            if mismatched: review[sub_path]=mismatched
            else: notes[sub_path]='no_mismatch_found'
        if notes: review['_notes']=notes
    except Exception:
        return {'_notes':{'*':'internal_error'}}
    return review


def _apply_ops_brief_health(clean, brief_health):
    if not isinstance(clean, dict) or brief_health not in {'drift','unknown'}:
        return clean
    triggers = clean.get('severity_triggers')
    if not isinstance(triggers, dict):
        triggers = {}
        clean['severity_triggers'] = triggers
    if brief_health == 'drift':
        triggers['ops_brief_projection_drift'] = True
    else:
        triggers['ops_brief_projection_unknown'] = True
    if clean.get('status') == 'ok':
        clean['status'] = 'warn'
    return clean


def diagnostics_result(cfg,repo,target,sha):
    if target!='production': raise ValueError('diagnostics is production-only')
    root=Path(cfg['repos'][repo]['production'])
    collector=root/'ops/vm_actions/collect_diagnostics.py'
    if not collector.is_file(): raise ValueError('diagnostics collector missing')
    try:
        drift=subprocess.check_output(['git','-C',str(root),'-c','core.hooksPath=/dev/null',
            'status','--porcelain','--untracked-files=no','--',*DIAGNOSTICS_FILES],
            stderr=subprocess.DEVNULL,text=True,timeout=30).strip()
    except (subprocess.CalledProcessError,FileNotFoundError,subprocess.TimeoutExpired):
        raise ValueError('diagnostics collector verification failed')
    if drift: raise ValueError('diagnostics collector drift')
    mappings=cfg['repos'][repo].get('projections',{})
    destination=mappings.get('games/soviet_now')
    if not destination:
        # No collector can run without its configured runtime root. Report
        # missing evidence, never invent healthy workers or silently use a VM
        # path inferred from another checkout.
        return {'status':'diagnosed','sha':sha,'diagnostics':{
            'status':'warn','ops_brief_projection':{'status':'unknown'},
            'collection':{'status':'unavailable','reason':'projection_missing'}}}
    env={'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8','HOME':'/tmp',
         'PYTHONPATH':str(root/'src')}
    try:
        p=subprocess.run([sys.executable,str(collector),destination],input=b'',
            capture_output=True,env=env,cwd='/tmp',timeout=DIAGNOSTICS_TIMEOUT)
    except (OSError,subprocess.TimeoutExpired):
        raise ValueError('diagnostics collector failed')
    raw=(p.stdout or b'')[:DIAGNOSTICS_STDOUT_MAX]
    if p.returncode!=0 or not raw: raise ValueError('diagnostics collector failed')
    try: data=json.loads(raw.decode('utf-8'))
    except (ValueError,UnicodeError): raise ValueError('diagnostics output invalid')
    if not isinstance(data,dict) or data.get('status') not in {'ok','warn','critical'}:
        raise ValueError('diagnostics output invalid')
    clean=_sanitize_diagnostics(data)
    review=_sanitize_diagnostics(_projection_review(cfg,repo,root,sha))
    bundle_storage=_sanitize_diagnostics(_bundle_storage_review(cfg,repo))
    if review: clean={**clean,'projection_paths_needing_review':review}
    clean={**clean,'bundle_storage':bundle_storage}
    current=read_json(current_file(cfg,repo)) or {}
    brief_health=_ops_brief_health(cfg,repo,_projection_live_commit(current,current.get('sha')))
    clean['ops_brief_projection']={'status':brief_health}
    deferred_status=_projection_deferred_status(current)
    if deferred_status is not None: clean['projection_deferred']=deferred_status
    advanced_status=_projection_advanced_status(current)
    if advanced_status is not None: clean['projection_advanced']=advanced_status
    clean=_apply_ops_brief_health(clean,brief_health)
    if len(json.dumps(clean,separators=(',',':')).encode())>DIAGNOSTICS_JSON_MAX:
        raise ValueError('diagnostics output too large')
    return {'status':'diagnosed','sha':sha,'diagnostics':clean}


def _bounded_process(argv, *, timeout=GH_DIAGNOSTIC_TIMEOUT, output_max=GH_DIAGNOSTIC_OUTPUT_MAX, env=None):
    """Run a fixed local command with bounded time and combined captured output."""
    proc=None; selector=selectors.DefaultSelector(); buffers={}; total=0
    try:
        proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              env=env,cwd='/tmp',close_fds=True,start_new_session=True,shell=False)
        for stream in (proc.stdout,proc.stderr):
            selector.register(stream,selectors.EVENT_READ); buffers[stream]=bytearray()
        deadline=time.monotonic()+timeout
        while selector.get_map():
            remaining=deadline-time.monotonic()
            if remaining<=0:
                _kill_bounded_process(proc); return {'state':'timeout','returncode':None,'stdout':b'','stderr':b''}
            events=selector.select(min(remaining,0.25))
            for key,_ in events:
                chunk=os.read(key.fd,min(4096,output_max-total+1))
                if not chunk:
                    selector.unregister(key.fileobj); key.fileobj.close(); continue
                total+=len(chunk)
                if total>output_max:
                    _kill_bounded_process(proc)
                    return {'state':'output_limit','returncode':None,'stdout':b'','stderr':b''}
                buffers[key.fileobj].extend(chunk)
        remaining=max(0.0,deadline-time.monotonic())
        try: returncode=proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            _kill_bounded_process(proc)
            return {'state':'timeout','returncode':None,'stdout':b'','stderr':b''}
        return {'state':'ok','returncode':returncode,'stdout':bytes(buffers[proc.stdout]),'stderr':bytes(buffers[proc.stderr])}
    except (OSError,ValueError,subprocess.SubprocessError):
        if proc is not None and proc.poll() is None:
            _kill_bounded_process(proc)
        return {'state':'error','returncode':None,'stdout':b'','stderr':b''}
    finally:
        selector.close()
        if proc is not None:
            for stream in (proc.stdout,proc.stderr):
                if stream is not None and not stream.closed: stream.close()


def _kill_bounded_process(proc):
    try: os.killpg(proc.pid,signal.SIGKILL)
    except (OSError,ProcessLookupError):
        try: proc.kill()
        except OSError: pass
    try: proc.wait(timeout=1)
    except subprocess.TimeoutExpired: pass


def _github_diagnostics_git_preflight(root):
    """Bound this diagnostic's production checkout and owned-submodule checks."""
    executable=shutil.which('git',path=GH_DIAGNOSTIC_PATH)
    if not executable: return {'state':'unavailable','sha':None,'clean':False}
    env={'PATH':GH_DIAGNOSTIC_PATH,'GIT_TERMINAL_PROMPT':'0','GIT_CONFIG_NOSYSTEM':'1',
         'GIT_CONFIG_GLOBAL':os.devnull,'GIT_OPTIONAL_LOCKS':'0'}
    deadline=time.monotonic()+GH_DIAGNOSTIC_PREFLIGHT_TIMEOUT

    def run(args):
        remaining=deadline-time.monotonic()
        if remaining<=0: return {'state':'timeout','returncode':None,'stdout':b'','stderr':b''}
        return _bounded_process([executable,'-C',str(root),'-c','core.hooksPath=/dev/null',
                                 '-c','core.fsmonitor=false',*args],
                                timeout=remaining,output_max=GH_DIAGNOSTIC_OUTPUT_MAX,env=env)

    def checked(args):
        result=run(args)
        if result.get('state')!='ok': return result.get('state','error'),b''
        if result.get('returncode')!=0: return 'error',b''
        return 'ok',result.get('stdout',b'')

    state,head=checked(['rev-parse','--verify','HEAD'])
    if state!='ok': return {'state':state,'sha':None,'clean':False}
    head=head.strip().decode('ascii','ignore')
    if not SHA_RE.fullmatch(head): return {'state':'error','sha':None,'clean':False}
    state,status=checked(['status','--porcelain','--untracked-files=no','--ignore-submodules=all'])
    if state!='ok': return {'state':state,'sha':head,'clean':False}
    if status.strip(): return {'state':'dirty','sha':head,'clean':False}
    for path,expected_url in OWNED_SUBMODULES.items():
        state,line=checked(['ls-tree','HEAD','--',path])
        if state!='ok': return {'state':state,'sha':head,'clean':False}
        fields=line.strip().split()
        if not fields: continue
        if len(fields)<3 or fields[0]!=b'160000' or fields[1]!=b'commit' or not SHA_RE.fullmatch(fields[2].decode('ascii','ignore')):
            return {'state':'dirty','sha':head,'clean':False}
        expected=fields[2].decode('ascii')
        try: actual_url=submodule_url(root,path)
        except Exception: return {'state':'error','sha':head,'clean':False}
        if actual_url!=expected_url: return {'state':'dirty','sha':head,'clean':False}
        work=Path(root)/path
        if not work.is_dir(): return {'state':'dirty','sha':head,'clean':False}
        state,subhead=checked(['-C',str(work),'-c','core.hooksPath=/dev/null','rev-parse','--verify','HEAD'])
        if state!='ok': return {'state':state,'sha':head,'clean':False}
        if subhead.strip().decode('ascii','ignore')!=expected: return {'state':'dirty','sha':head,'clean':False}
        state,substatus=checked(['-C',str(work),'-c','core.hooksPath=/dev/null','status','--porcelain','--untracked-files=no'])
        if state!='ok': return {'state':state,'sha':head,'clean':False}
        if substatus.strip(): return {'state':'dirty','sha':head,'clean':False}
    return {'state':'ok','sha':head,'clean':True}


def _github_api_reachable():
    request=urllib.request.Request('https://api.github.com/rate_limit',headers={'Accept':'application/vnd.github+json','User-Agent':'docich-vm-auth-diagnostics'})
    try:
        with urllib.request.urlopen(request,timeout=GH_DIAGNOSTIC_TIMEOUT) as response:
            return {'state':'reachable','http_status':int(response.status)}
    except urllib.error.HTTPError as exc:
        # An HTTP response, including a rate limit response, proves network/TLS reachability.
        return {'state':'reachable','http_status':int(exc.code)}
    except (urllib.error.URLError,TimeoutError,OSError,ValueError):
        return {'state':'unavailable','http_status':None}


def _github_login(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}',value):
        return None
    return value


def _github_user_response(raw):
    """Return only an allowlisted status, login, and OAuth scopes from gh api -i output."""
    if not isinstance(raw,bytes) or len(raw)>GH_DIAGNOSTIC_OUTPUT_MAX:
        return {'http_status':None,'account':None,'scopes_status':'unavailable','scopes':[]}
    header,sep,body=raw.partition(b'\r\n\r\n')
    if not sep: header,sep,body=raw.partition(b'\n\n')
    if not sep: return {'http_status':None,'account':None,'scopes_status':'unavailable','scopes':[]}
    status_match=re.search(rb'^HTTP/\d(?:\.\d)?\s+([0-9]{3})(?:\s|$)',header,re.MULTILINE)
    status=int(status_match.group(1)) if status_match else None
    scope_value=None
    for line in header.splitlines():
        name,colon,value=line.partition(b':')
        if colon and name.strip().lower()==b'x-oauth-scopes':
            scope_value=value.decode('ascii','ignore').strip(); break
    account=None
    if status==200:
        try:
            payload=json.loads(body.decode('utf-8'))
            account=_github_login(payload.get('login') if isinstance(payload,dict) else None)
        except (ValueError,UnicodeError):
            account=None
    if scope_value is None:
        scopes_status='not_reported'
        scopes=[]
    else:
        items=[x.strip() for x in scope_value.split(',') if x.strip()]
        valid=[x for x in items if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9:_-]{0,63}',x)
               and not re.search(r'gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|'
                                 r'xox[baprs]-[A-Za-z0-9-]{12,}|Bearer\s+',x,re.IGNORECASE)]
        scopes_status='reported' if len(valid)==len(items) else 'partially_filtered'
        scopes=sorted(set(valid))
    return {'http_status':status,'account':account,'scopes_status':scopes_status,'scopes':scopes}


def _gh_auth_state(result,network_state):
    if result.get('state')=='timeout': return 'check_timeout'
    if result.get('state')=='output_limit': return 'output_limit_exceeded'
    if result.get('state')!='ok': return 'check_unavailable'
    if result.get('returncode')==0: return 'authenticated'
    text=(result.get('stdout',b'')+b'\n'+result.get('stderr',b''))[:GH_DIAGNOSTIC_OUTPUT_MAX].decode('utf-8','ignore').lower()
    if re.search(r'not logged into any github hosts|not logged in to github\.com|no authentication token',text):
        return 'not_authenticated'
    if re.search(r'authentication token.{0,40}(invalid|expired)|token is (invalid|expired)',text):
        return 'credential_rejected'
    if network_state=='unavailable': return 'unknown_network_failure'
    return 'check_failed'


def github_auth_diagnostics(cfg,repo,target,sha):
    """Owner-only fixed read-only GitHub CLI probe; never returns command output."""
    if repo!='docich' or target!='production': raise ValueError('github auth diagnostics is production-only')
    root=Path(cfg['repos'][repo]['production'])
    preflight=_github_diagnostics_git_preflight(root)
    if preflight['state']=='timeout': raise ValueError('github auth diagnostics preflight timeout')
    if preflight['state'] not in {'ok','dirty'}: raise ValueError('github auth diagnostics checkout unavailable')
    current=preflight.get('sha')
    if current!=sha or not preflight['clean']: raise ValueError('github auth diagnostics SHA mismatch')
    try:
        hostname=socket.gethostname()
        if not isinstance(hostname,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,127}',hostname): hostname='unknown'
    except Exception: hostname='unknown'
    try:
        user=pwd.getpwuid(os.geteuid()).pw_name
        if not isinstance(user,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}',user): user='unknown'
    except Exception: user='unknown'
    network=_github_api_reachable()
    executable=shutil.which('gh',path=GH_DIAGNOSTIC_PATH)
    out={'status':'diagnosed','sha':current,'target':'docich-production','host':hostname,'execution_user':user,
         'gh_available':bool(executable),'network':network['state'],'github_api_http_status':network['http_status'],
         'gh_auth':'unavailable','api_read':'not_attempted','api_http_status':None,'account':None,
         'scopes_status':'unavailable','scopes':[]}
    if not executable:
        out['gh_auth']='gh_not_installed'; out['api_read']='not_attempted_gh_missing'; return out
    env=os.environ.copy()
    env.update({'PATH':GH_DIAGNOSTIC_PATH,'GH_PROMPT_DISABLED':'1','GH_NO_UPDATE_NOTIFIER':'1','GH_PAGER':'cat','PAGER':'cat'})
    auth=_bounded_process([executable,'auth','status','--hostname','github.com'],env=env)
    auth_state=_gh_auth_state(auth,network['state']); out['gh_auth']=auth_state
    if auth_state in {'check_timeout','output_limit_exceeded','check_unavailable','check_failed'}:
        out['api_read']='not_attempted_auth_check_failed'; return out
    if auth_state in {'unknown_network_failure'}:
        out['api_read']='not_attempted_network_unavailable'; return out
    if auth_state=='credential_rejected':
        out['api_read']='not_attempted_credential_rejected'; return out
    if auth_state=='not_authenticated':
        out['api_read']='not_attempted_no_auth'; return out
    api=_bounded_process([executable,'api','--include','--hostname','github.com','user'],env=env)
    if api['state']=='timeout': out['api_read']='timeout'; return out
    if api['state']=='output_limit': out['api_read']='output_limit_exceeded'; return out
    if api['state']!='ok': out['api_read']='unavailable'; return out
    parsed=_github_user_response(api['stdout'])
    out['api_http_status']=parsed['http_status']; out['account']=parsed['account']
    out['scopes_status']=parsed['scopes_status']; out['scopes']=parsed['scopes']
    if api['returncode']==0 and parsed['http_status']==200 and parsed['account']:
        out['api_read']='verified'
    elif parsed['http_status']==401:
        out['api_read']='unauthorized'; out['gh_auth']='credential_rejected'
    elif network['state']=='unavailable': out['api_read']='network_unavailable'
    else: out['api_read']='failed'
    return out

def status_result(cfg,repo,target,sha):
    if target=='preview':
        release=release_dir(cfg,repo,sha)
        if not release.is_dir(): return {'status':'missing','sha':sha}
        try: ready=git(release,'rev-parse','HEAD')==sha and git_clean(release)
        except (ValueError,subprocess.CalledProcessError,FileNotFoundError): ready=False
        return {'status':'ready' if ready else 'drift','sha':sha}
    cur=read_json(current_file(cfg,repo))
    if cur is None: return {'status':'bootstrap_required','sha':None,'capabilities':_brief_capabilities()}
    root=Path(cfg['repos'][repo]['production']); head=git(root,'rev-parse','HEAD')
    clean=git_clean(root); expected=cur.get('sha')
    # docich#6014: the runner-side deploy preflight names the checkout's
    # current ref when it refuses an out-of-band HEAD. ``--abbrev-ref``
    # prints ``HEAD`` for a detached checkout; bound the value so a
    # pathological ref name cannot bloat the status payload.
    head_ref=git(root,'rev-parse','--abbrev-ref','HEAD')
    if head_ref=='HEAD': head_ref='(detached)'
    head_ref=head_ref[:200]
    health_status='configured' if clean and head==expected else 'drift'
    if cur.get('deployment_intent') or any(r.get('status')!='active' for r in cur.get('pending_repairs',[])):
        health_status='recovery_required'
    elif health_status=='configured':
        try:
            _verify_pending_live(cfg,repo,cur.get('pending_repairs',[]))
            _verify_managed_projections(cfg,repo,cur)
        except Exception: health_status='drift'
    soren_root=cfg['repos'][repo].get('projections',{}).get('games/soviet_now')
    return {'status':health_status,'sha':head,'head_ref':head_ref,'storage':_filesystem_status(root),'capabilities':_brief_capabilities(),
            # docich#3666: the fixed reason code of the deploy rejection
            # recorded for THIS requested sha (or null), so the workflow's
            # reconcile step can tell a terminal-state reject apart from the
            # gitlink-drift mode it exists to heal without misattributing an
            # older push's reason.
            'last_deploy_reject':_last_deploy_reject(cfg,sha),
            'ops_brief_projection':{'status':_ops_brief_health(cfg,repo,_projection_live_commit(cur,expected))},
            # docich#6588: live projection writes held back by the A/B gate.
            'projection_deferred':_projection_deferred_status(cur),
            'projection_advanced':_projection_advanced_status(cur),
            'projection_guard_last_event':_projection_guard_event(soren_root),
            'pending_repairs':[{k:r.get(k) for k in ('id','status','candidate_sha','pr_url')} for r in cur.get('pending_repairs',[])]}

def main():
    if len(sys.argv)!=2: die()
    cfg = None; op = None; sha = None
    try:
        cfg=load_config(Path(sys.argv[1])); op,repo,target,sha=parse_command(cfg)
        contract=contract_status_for_operation(cfg,repo,sha,op)
        if contract is not None and not contract['gateway_contract_compatible']:
            raise ContractIncompatible(contract)
        lock=state_root(cfg)/'vm-operations.lock'; lock.parent.mkdir(parents=True,exist_ok=True)
        with open(lock,'a+') as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            if op=='upload': result=upload(cfg,repo,target,sha)
            elif op=='bootstrap': result=bootstrap(cfg,repo,sha)
            elif op=='deploy':
                result=deploy_preview(cfg,repo,sha) if target=='preview' else deploy_prod(cfg,repo,sha,verify_contract=True)
            elif op=='rebaseline': result=rebaseline(cfg,repo,sha,verify_contract=True)
            elif op=='exec': result=execute(cfg,repo,target,sha)
            elif op=='reconcile': result=reconcile_presynced(cfg,repo,target,sha)
            elif op=='configure_jev': result=configure_jev(cfg,repo,target,sha)
            elif op=='disable_jev': result=configure_jev(cfg,repo,target,sha,disable=True)
            elif op=='configure_jev_route_direct': result=configure_jev_route(cfg,repo,target,sha,route='direct')
            elif op=='configure_jev_route_vercel': result=configure_jev_route(cfg,repo,target,sha,route='vercel')
            elif op=='configure_jev_route_clef': result=configure_jev_route(cfg,repo,target,sha,route='clef')
            elif op=='configure_jev_route_clef_reuse':
                result=configure_jev_route(cfg,repo,target,sha,route='clef',reuse_existing=True)
            elif op=='disable_jev_route': result=configure_jev_route(cfg,repo,target,sha,disable=True)
            elif op=='diagnostics': result=diagnostics_result(cfg,repo,target,sha)
            elif op=='github_auth_diagnostics': result=github_auth_diagnostics(cfg,repo,target,sha)
            else: result=status_result(cfg,repo,target,sha)
            if drift_action_is_read_only(op): result=merge_contract_notice(result,contract)
    except ContractIncompatible as exc:
        if op=='deploy': _record_deploy_reject(cfg,sha,reason_code(exc))
        contract=exc.contract
        die('VM operation rejected: gateway_contract_incompatible '
            f"installed_version={contract['gateway_contract_version']} "
            f"required_version={contract['required_gateway_contract_version']}; "
            + DRIFT_RECOVERY)
    except ValueError as exc:
        if op=='deploy': _record_deploy_reject(cfg,sha,reason_code(exc))
        die('VM operation rejected: %s' % reason_code(exc))
    except Exception:
        if op=='deploy': _record_deploy_reject(cfg,sha,'operation_rejected')
        # Issue #410: deploy経路の non-ValueError (CalledProcessError /
        # TimeoutExpired / OSError 等) が bare raise で素通しし、traceback
        # 越しに command argv や filesystem path を Actions へ出す経路を塞ぐ。
        # 応答は固定 code のみ。raw traceback は owner 診断用に VM 側の
        # 0600 ログへ best-effort で残し、stdout/stderr には出さない。
        # KeyboardInterrupt / SystemExit (BaseException) は対象外。
        _log_unexpected_traceback(cfg)
        die('VM operation rejected: operation_rejected')
    print(json.dumps(result,separators=(',',':')))
    if op=='deploy' and not result.get('exit_code',0): _clear_deploy_reject(cfg)
    if result.get('exit_code',0): raise SystemExit(result['exit_code'])

if __name__=='__main__':
    try: main()
    except SystemExit: raise
    except Exception: die()
