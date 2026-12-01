"""Stable hot-load trampoline and generation publication for Hanjuku (#1469).

The Hanjuku bot runs as a fresh subprocess on every observation
(``CommandBrain`` -> ``brains/hanjuku/bot.py``), so a canonical deploy is read
by the very next decision.  The agent loop and the retro corner are long-lived
Python processes instead: they imported ``hanjuku_run``/``hanjuku_bot`` once and
keep executing that module object until they are restarted, and neither
``importlib.reload`` nor a plain file distribution updates an already running
``RetroCornerManager._wait_hanjuku`` frame.  A deploy that changes the terminal
logic (the assessment-required suppression of the 300 s ``screen_stalled``
terminal) can therefore leave the *bot* on the new code and the two *observers*
on the old one inside the same live run.

This module is the stable trampoline both observers pass through on every
observation.  It

* resolves the deployed Hanjuku logic generation from the logic sources,
* re-uses the process' canonical modules while they are still that generation,
* otherwise fresh-loads a *versioned copy* of the whole logic set into a
  generation-scoped module namespace, so an already running frame never sees a
  half-reloaded module and no process restart is required,
* publishes, durably and per runtime, the logic generation each observer
  adopted (:func:`publish`), and
* exposes the fail-closed gate :func:`generation_gate`: a MIXED generation must
  not take the new-policy-dependent stall teardown.

Nothing here changes runtime identity, the input gate, RetroArch, save state or
the distribution/audio processes: the trampoline only decides which copy of the
per-observation Hanjuku logic runs, and records that decision.

The generation is a SHA-256 over the source bytes of :data:`LOGIC_MODULES` plus
:data:`VERSION_MODULE`, so it changes when the terminal/policy boundary changes
-- and also when the corner's in-process prediction logic
(``hanjuku_predictions``) is deployed (#3838).  A predictions-only deploy
therefore briefly leaves the two observers on mixed generations until both
re-adopt, which the gate treats as it does any other unproven boundary: it
holds the ``screen_stalled`` teardown (fail closed) until they converge.  The
Hanjuku policy itself (``hanjuku_policy``) is *not* part of the set: it is
executed in the per-observation bot subprocess, which is always fresh.

``BOT_VERSION`` lives in ``docich.hanjuku.version`` and reaches the observers
only through the ``hanjuku_bot`` facade.  It is not a logic module, but it is
part of the generation: without it a long-lived observer kept the canonical
import-time ``BOT_VERSION`` and wrote a stale ``bot_version`` label into run
records and generation publications (#6054).
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import os
import sys
import time
import types
from pathlib import Path
from typing import Mapping

#: The modules whose source defines the Hanjuku terminal/policy boundary that a
#: long-lived observer executes.  Dependency order: later entries import the
#: earlier ones.  ``hanjuku_predictions`` is part of the set because the corner
#: runs its durable prediction tick in-process (#3838): without the trampoline a
#: predictions deploy never reached the already running corner worker.
LOGIC_MODULES = ('hanjuku_bot', 'hanjuku_run', 'hanjuku_predictions')

#: ``BOT_VERSION`` lives in ``docich.hanjuku.version`` and reaches observers
#: only through the ``hanjuku_bot`` facade.  Unless it is fresh-loaded too, a
#: long-lived process keeps the canonical import-time ``BOT_VERSION`` and
#: writes a stale ``bot_version`` label into run records and generation
#: publications (#6054).  It is not an executable logic module, so it stays
#: out of :data:`LOGIC_MODULES` and joins the sources/digest and the versioned
#: load only.  The key is the dotted name under ``docich.``.
VERSION_MODULE = 'hanjuku.version'

#: Runtime identity a publication and its reader must agree on.
IDENTITY_KEYS = ('game', 'runtime_id', 'generation', 'lease_id')

#: The two observers that must agree before the run is torn down.
ROLES = ('agent', 'corner')

RUN_GAME = 'hanjuku-hero'
RECORD_SCHEMA = 1
RECORD_NAME = 'hanjuku_generation_{role}.json'
RECORD_LIMIT = 4096

#: ``screen_stalled`` is the terminal the new Hanjuku policy suppresses while a
#: discharge assessment is pending, so it is the terminal whose teardown must
#: not be taken on an unproven (mixed) code generation.  ``game_over`` and the
#: existing ``input_stalled`` bound are policy-independent and stay ungated.
NEW_POLICY_TERMINAL_REASONS = frozenset({'screen_stalled'})

#: Re-publish the same generation at most this often.  The gate compares
#: generations, so a process that keeps running the same code stays valid.
REFRESH_SECONDS = 30.0

_MISSING = object()


def logic_path(name: str) -> Path:
    """Source path of one logic module (same package directory as this module)."""
    return Path(__file__).resolve().with_name(f'{name}.py')


def version_path() -> Path:
    """Source path of ``docich.hanjuku.version`` (the ``BOT_VERSION`` module)."""
    return Path(__file__).resolve().parent / 'hanjuku' / 'version.py'


def logic_sources() -> dict:
    sources = {name: logic_path(name) for name in LOGIC_MODULES}
    sources[VERSION_MODULE] = version_path()
    return sources


def read_sources(sources: Mapping) -> dict:
    """Snapshot every logic module's bytes exactly once.

    The snapshot is the only thing the digest and the compile are allowed to
    read: a canonical deploy may replace a source file between any two reads,
    and a generation that hashed one byte set while executing another would
    attest code the process never ran.
    """
    names = LOGIC_MODULES + ((VERSION_MODULE,) if VERSION_MODULE in sources else ())
    return {name: Path(sources[name]).read_bytes() for name in names}


def digest_snapshot(snapshot: Mapping) -> str:
    """Stable digest over ``{name: bytes}``; order-independent, path-independent."""
    digest = hashlib.sha256()
    for name in sorted(snapshot):
        digest.update(str(name).encode('utf-8'))
        digest.update(b'\0')
        digest.update(bytes(snapshot[name]))
        digest.update(b'\0')
    return digest.hexdigest()


def digest_sources(sources: Mapping) -> str:
    """Digest of ``{name: path}`` from one snapshot of the current bytes."""
    return digest_snapshot(read_sources(sources))


def deployed_generation() -> str:
    """Generation of the Hanjuku logic currently deployed on disk."""
    return digest_sources(logic_sources())


def logic_generation() -> str:
    """Public alias used by the logic modules to record their own generation."""
    return deployed_generation()


class LogicHandle:
    """One generation of the Hanjuku logic, as loaded in this process."""

    __slots__ = ('generation', 'modules')

    def __init__(self, generation: str, modules: Mapping):
        self.generation = generation
        self.modules = dict(modules)


_HANDLE: LogicHandle | None = None


def _canonical(generation: str) -> LogicHandle | None:
    """The process' own modules, when they really are ``generation``.

    Each logic module records the generation it loaded as ``LOGIC_GENERATION``,
    so this comparison is independent of when this module was imported.
    """
    modules = {}
    for name in LOGIC_MODULES:
        try:
            module = importlib.import_module(f'docich.{name}')
        except ImportError:
            return None
        if getattr(module, 'LOGIC_GENERATION', None) != generation:
            return None
        modules[name] = module
    return LogicHandle(generation, modules)


def _blank_module(full: str, path: Path):
    module = types.ModuleType(full)
    module.__file__ = str(path)
    module.__package__ = full.rpartition('.')[0]
    module.__loader__ = None
    module.__spec__ = importlib.util.spec_from_file_location(full, path)
    return module


def _fresh(sources: Mapping | None = None) -> LogicHandle:
    """Load a versioned, private copy of the whole logic set.

    Each module is installed into ``sys.modules`` under its real dotted name
    *while* it executes so its cross-imports bind to the fresh copies, and the
    previous entries are restored afterwards.  The parent package's attributes
    are swapped along with it: ``from . import hanjuku_run`` binds through the
    ``docich`` package object first, so without that swap a fresh
    ``hanjuku_predictions`` would silently bind the *canonical* ``hanjuku_run``
    and pair new prediction code with an old terminal boundary (#3838).
    Callers keep using the returned handle, never ``sys.modules``, so the swap
    is invisible outside this call.
    The sources are compiled here instead of through the standard loader: a
    redeployed file with the same size in the same second must not be served
    from a stale ``__pycache__`` entry.

    All bytes come from one snapshot: the handle's ``generation`` is the digest
    of exactly the code compiled into it.  The caller's expected generation is
    deliberately *not* an argument -- a deploy that lands between the trampoline
    measuring ``deployed_generation()`` and this load would otherwise hand out a
    handle that claims the old generation while running the new bytes (or the
    reverse).

    ``docich.hanjuku.version`` is loaded the same way and bound into
    ``sys.modules`` and the ``docich.hanjuku`` package for the duration of the
    load, so a fresh ``hanjuku_bot`` facade re-exports *this* generation's
    ``BOT_VERSION`` instead of the canonical import-time one (#6054).
    """
    sources = logic_sources() if sources is None else dict(sources)
    snapshot = read_sources(sources)
    generation = digest_snapshot(snapshot)
    modules: dict = {}
    saved: dict = {}
    package = sys.modules['docich']
    saved_attrs: dict = {}
    version_full = f'{package.__name__}.{VERSION_MODULE}'
    version_attr = VERSION_MODULE.rpartition('.')[2]
    version_package = sys.modules.get(version_full.rpartition('.')[0])
    saved_version = sys.modules.get(version_full, _MISSING)
    saved_version_attr = (getattr(version_package, version_attr, _MISSING)
                          if version_package is not None else _MISSING)
    try:
        if VERSION_MODULE in sources:
            path = Path(sources[VERSION_MODULE])
            module = _blank_module(version_full, path)
            sys.modules[version_full] = module
            if version_package is not None:
                setattr(version_package, version_attr, module)
            exec(compile(snapshot[VERSION_MODULE], str(path), 'exec'), module.__dict__)
        for name in LOGIC_MODULES:
            full = f'docich.{name}'
            path = Path(sources[name])
            code = compile(snapshot[name], str(path), 'exec')
            module = _blank_module(full, path)
            if full not in saved:
                saved[full] = sys.modules.get(full, _MISSING)
            sys.modules[full] = module
            if name not in saved_attrs:
                saved_attrs[name] = getattr(package, name, _MISSING)
            setattr(package, name, module)
            try:
                exec(code, module.__dict__)
            except BaseException:
                previous = saved[full]
                if previous is _MISSING:
                    sys.modules.pop(full, None)
                else:
                    sys.modules[full] = previous
                raise
            modules[name] = module
    finally:
        if VERSION_MODULE in sources:
            if saved_version is _MISSING:
                sys.modules.pop(version_full, None)
            else:
                sys.modules[version_full] = saved_version
        if VERSION_MODULE in sources and version_package is not None:
            if saved_version_attr is _MISSING:
                try:
                    delattr(version_package, version_attr)
                except AttributeError:
                    pass
            else:
                setattr(version_package, version_attr, saved_version_attr)
        for full, previous in saved.items():
            if previous is _MISSING:
                sys.modules.pop(full, None)
            else:
                sys.modules[full] = previous
        for name, previous in saved_attrs.items():
            if previous is _MISSING:
                try:
                    delattr(package, name)
                except AttributeError:
                    pass
            else:
                setattr(package, name, previous)
    return LogicHandle(generation, modules)


def handle() -> LogicHandle:
    """The logic this process will execute for the next observation.

    ``deployed`` is only a hint that the cached handle may be stale.  The fresh
    load re-reads and re-digests one snapshot itself, so a deploy racing this
    call can never make the handle's generation disagree with its code.
    """
    global _HANDLE
    deployed = deployed_generation()
    current = _HANDLE
    if current is not None and current.generation == deployed:
        return current
    canonical = _canonical(deployed)
    _HANDLE = canonical if canonical is not None else _fresh()
    return _HANDLE


def adopted_generation() -> str:
    """Generation of the logic this process actually loaded."""
    return handle().generation


def module(name: str):
    """The current-generation module object (one of :data:`LOGIC_MODULES`)."""
    return handle().modules[name]


def _logic(attribute: str, *args, **kwargs):
    return getattr(module('hanjuku_run'), attribute)(*args, **kwargs)


# --- trampoline entry points ------------------------------------------------

def enabled(game):
    return _logic('enabled', game)


def runtime_identity(spec):
    return _logic('runtime_identity', spec)


def observe(*args, **kwargs):
    return _logic('observe', *args, **kwargs)


def terminal(*args, **kwargs):
    return _logic('terminal', *args, **kwargs)


def load(*args, **kwargs):
    return _logic('load', *args, **kwargs)


def action_sent(*args, **kwargs):
    return _logic('action_sent', *args, **kwargs)


def event(*args, **kwargs):
    return _logic('event', *args, **kwargs)


# --- durable publication ----------------------------------------------------

def _adapter_error():
    from .adapters.base import AdapterError

    return AdapterError


def _is_digest(value) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(character in '0123456789abcdef' for character in value))


def clean_identity(identity) -> dict:
    AdapterError = _adapter_error()
    keys = set(identity) if isinstance(identity, Mapping) else set()
    if not isinstance(identity, Mapping) or keys - set(IDENTITY_KEYS):
        raise AdapterError('Hanjuku logic generation identity is malformed')
    clean = {key: identity.get(key) for key in IDENTITY_KEYS}
    if (clean['game'] != RUN_GAME
            or not isinstance(clean['runtime_id'], str) or not clean['runtime_id']
            or type(clean['generation']) is not int or clean['generation'] < 1
            or not isinstance(clean['lease_id'], str) or not clean['lease_id']):
        raise AdapterError('Hanjuku logic generation identity is malformed')
    return clean


def record_path(runtime_dir, role: str) -> Path:
    return Path(runtime_dir) / RECORD_NAME.format(role=role)


_REFRESH: dict = {}


def publish(runtime_dir, identity, role: str, *, now=None, refresh: bool = False):
    """Durably record the logic generation this observer adopted.

    Returns the written record, or ``None`` when an identical, still fresh
    record was already published by this process.
    """
    AdapterError = _adapter_error()
    if role not in ROLES:
        raise AdapterError(f'unknown Hanjuku observer role: {role!r}')
    identity = clean_identity(identity)
    path = record_path(runtime_dir, role)
    generation = adopted_generation()
    at = time.time() if now is None else now
    key = (str(path), role, identity['generation'])
    cache = _REFRESH
    if not refresh:
        previous = cache.get(key)
        if previous is not None and previous[0] == generation and at - previous[1] < REFRESH_SECONDS:
            return None
    if path.is_symlink():
        raise AdapterError('Hanjuku logic generation record may not be a symlink')
    from .game_switch import atomic_write_json

    record = {'schema': RECORD_SCHEMA, **identity, 'role': role,
              'logic_generation': generation,
              'bot_version': getattr(module('hanjuku_bot'), 'BOT_VERSION', None),
              'at': at, 'pid': os.getpid()}
    atomic_write_json(path, record)
    cache[key] = (generation, at)
    return record


def publish_observation(obs, role: str, *, now=None):
    """Publish the observer's generation from a trampolined observation."""
    meta = getattr(obs, 'meta', None)
    if not isinstance(meta, dict):
        return None
    runtime_dir = meta.get('runtime_dir')
    state = meta.get('hanjuku')
    if not isinstance(runtime_dir, str) or not runtime_dir or not isinstance(state, dict):
        return None
    identity = {key: state.get(key) for key in IDENTITY_KEYS}
    return publish(Path(runtime_dir), identity, role, now=now)


def adoption(runtime_dir, identity, role: str):
    """The published record for ``role``, bound to this runtime identity."""
    AdapterError = _adapter_error()
    if role not in ROLES:
        raise AdapterError(f'unknown Hanjuku observer role: {role!r}')
    identity = clean_identity(identity)
    from .retroarch_boundary import read_record

    record = read_record(record_path(runtime_dir, role), limit=RECORD_LIMIT)
    if not record:
        return None
    if (record.get('schema') != RECORD_SCHEMA or record.get('role') != role
            or not _is_digest(record.get('logic_generation'))):
        raise AdapterError('Hanjuku logic generation record is unreadable')
    if any(record.get(key) != value for key, value in identity.items()):
        raise AdapterError('Hanjuku logic generation record identity mismatch')
    return record


def consistency(runtime_dir, identity) -> dict:
    """Whether the two observers of this runtime share one logic generation.

    ``consistent`` - both published the same generation (the boundary holds).
    ``mixed``      - both published, but different generations (fail closed).
    ``partial``    - exactly one side published.  The boundary *is* in use for
    this runtime (one observer already runs that code), so the missing side is
    missing evidence, not a legacy runtime: fail closed like ``mixed``.
    ``unestablished`` - neither side ever published: the hot-load boundary is
    not in use for this runtime, so the pre-existing semantics stand unchanged.
    """
    values = {role: (adoption(runtime_dir, identity, role) or {}).get('logic_generation')
              for role in ROLES}
    published = [role for role in ROLES if values[role] is not None]
    if not published:
        state = 'unestablished'
    elif len(published) == 1:
        state = 'partial'
    elif values['agent'] == values['corner']:
        state = 'consistent'
    else:
        state = 'mixed'
    return {'schema': RECORD_SCHEMA, 'state': state, 'agent': values['agent'],
            'corner': values['corner'], 'published': sorted(published),
            'deployed': deployed_generation()}


def generation_gate(runtime_dir, identity, reason):
    """Return ``(teardown_allowed, status)`` for a Hanjuku terminal reason.

    A mixed or partial generation must not take the new-policy-dependent stall
    teardown: the observers do not agree on the code that decided it (or one
    side's evidence never landed), and tearing the run down is irreversible
    while holding it is not.  Only a runtime where *neither* observer ever
    published keeps the pre-existing behaviour untouched.
    """
    status = consistency(runtime_dir, identity)
    if reason in NEW_POLICY_TERMINAL_REASONS and status['state'] in ('mixed', 'partial'):
        return False, status
    return True, status
