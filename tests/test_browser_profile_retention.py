import json
import os

import pytest

from docich.browser_profile_retention import RetentionError, prune_retired
from docich.retire_marker import write_retire_marker

PROFILES = ('mystery-browser-profile', 'weather-browser-profile')


def _canonical(active=None, retiring=()):
    return {
        'schema_version': 2, 'phase': 'ready' if active else 'idle', 'active': active,
        'candidate': None, 'previous': None, 'retiring': list(retiring),
        'operation': None, 'request_id': None, 'next_generation': 100, 'revision': 1,
    }


def _generation(state_dir, number, *, marker=True, profiles=PROFILES, evidence=True):
    name = f'g{number}-{"a" * 8}'
    runtime = state_dir / 'runtimes' / name
    runtime.mkdir(parents=True)
    if marker:
        write_retire_marker(state_dir, name)
    for profile in profiles:
        root = runtime / profile
        (root / 'Cache' / 'deep').mkdir(parents=True)
        (root / 'Cache' / 'deep' / 'data').write_bytes(b'x' * 100)
        (root / 'Cookies').write_bytes(b'y' * 50)
    if evidence:
        frames = runtime / 'hanjuku_frames'
        frames.mkdir()
        (frames / 'frame-1.png').write_bytes(b'png')
        (runtime / 'run.json').write_text('{}', encoding='utf-8')
    return name


def _profile(state_dir, name, profile='mystery-browser-profile'):
    return state_dir / 'runtimes' / name / profile


def _profile_exists(state_dir, name, profile='mystery-browser-profile'):
    return _profile(state_dir, name, profile).exists()


def test_keeps_newest_three_and_removes_only_profile_dirs(tmp_path):
    names = {n: _generation(tmp_path, n) for n in range(1, 9)}
    result = prune_retired(tmp_path, lambda: _canonical())
    assert set(result.generations) == {names[n] for n in range(1, 6)}
    for n in range(1, 9):
        for profile in PROFILES:
            assert _profile_exists(tmp_path, names[n], profile) is (n >= 6)
        assert (tmp_path / 'runtimes' / names[n] / 'hanjuku_frames' / 'frame-1.png').exists()
        assert (tmp_path / 'runtimes' / names[n] / 'run.json').exists()
    # Two profiles per generation; each has 100 + 50 bytes of regular files.
    assert result.profiles_removed == 10
    assert result.bytes_removed == 1500


def test_exact_browser_profile_name_is_also_reclaimed(tmp_path):
    name = _generation(tmp_path, 1, profiles=('browser-profile',))
    for n in range(2, 8):
        _generation(tmp_path, n)
    result = prune_retired(tmp_path, lambda: _canonical())
    assert name in result.generations
    assert not (tmp_path / 'runtimes' / name / 'browser-profile').exists()


def test_unmarked_generation_is_kept(tmp_path):
    unmarked = _generation(tmp_path, 1, marker=False)
    names = {n: _generation(tmp_path, n) for n in range(2, 8)}
    result = prune_retired(tmp_path, lambda: _canonical())
    assert unmarked not in result.generations
    assert _profile_exists(tmp_path, unmarked)
    assert set(result.generations) == {names[n] for n in range(2, 5)}


def test_live_and_retiring_canonical_ids_are_protected(tmp_path):
    retiring = _generation(tmp_path, 2)
    _generation(tmp_path, 1)
    names = {n: _generation(tmp_path, n) for n in range(3, 9)}
    canonical = _canonical(
        active={'runtime_id': names[8]},
        retiring=[{'runtime_id': retiring}],
    )
    result = prune_retired(tmp_path, lambda: canonical)
    assert retiring not in result.generations
    assert _profile_exists(tmp_path, retiring)
    assert names[8] not in result.generations
    assert _profile_exists(tmp_path, names[8])


def test_reloaded_canonical_protects_generation_switched_after_scan(tmp_path):
    victim = _generation(tmp_path, 1)
    for n in range(2, 9):
        _generation(tmp_path, n)
    reads = []

    def reload():
        reads.append(1)
        return _canonical() if len(reads) == 1 else _canonical(retiring=[{'runtime_id': victim}])

    result = prune_retired(tmp_path, reload)
    assert victim not in result.generations
    assert _profile_exists(tmp_path, victim)


def test_symlink_inside_profile_is_unlinked_not_followed(tmp_path):
    outside = tmp_path / 'outside.bin'
    outside.write_bytes(b'keep')
    name = _generation(tmp_path, 1)
    profile = tmp_path / 'runtimes' / name / 'mystery-browser-profile'
    os.symlink(outside, profile / 'SingletonLock')
    for n in range(2, 8):
        _generation(tmp_path, n)
    result = prune_retired(tmp_path, lambda: _canonical())
    assert name in result.generations
    assert not profile.exists()
    assert outside.read_bytes() == b'keep'


def test_profile_root_symlink_skips_whole_generation(tmp_path):
    outside = tmp_path / 'outside-profile'
    outside.mkdir()
    (outside / 'data').write_bytes(b'keep')
    name = _generation(tmp_path, 1, profiles=())
    runtime = tmp_path / 'runtimes' / name
    os.symlink(outside, runtime / 'browser-profile')
    safe = runtime / 'mystery-browser-profile'
    (safe / 'Cache').mkdir(parents=True)
    (safe / 'Cache' / 'data').write_bytes(b'x' * 10)
    for n in range(2, 8):
        _generation(tmp_path, n)
    result = prune_retired(tmp_path, lambda: _canonical())
    assert name not in result.generations
    assert (runtime / 'browser-profile').is_symlink()
    assert safe.exists()
    assert (outside / 'data').exists()


def test_idempotent_second_pass_removes_nothing(tmp_path):
    for n in range(1, 9):
        _generation(tmp_path, n)
    first = prune_retired(tmp_path, lambda: _canonical())
    second = prune_retired(tmp_path, lambda: _canonical())
    assert first.generations and second.generations == []
    assert second.profiles_removed == 0


def test_limit_bounds_generations_per_pass(tmp_path):
    for n in range(1, 31):
        _generation(tmp_path, n)
    result = prune_retired(tmp_path, lambda: _canonical(), limit=5)
    assert len(result.generations) == 5
    # Newest-first: generations 23-27 are reclaimed; 28-30 stay inside keep=3.
    for n in range(23, 28):
        assert not _profile_exists(tmp_path, f'g{n}-{"a" * 8}')
    for n in (28, 29, 30):
        assert _profile_exists(tmp_path, f'g{n}-{"a" * 8}')


def test_repeated_passes_converge_to_keep_window(tmp_path):
    for n in range(1, 31):
        _generation(tmp_path, n)
    while prune_retired(tmp_path, lambda: _canonical(), limit=5).generations:
        pass
    for n in range(1, 28):
        assert not _profile_exists(tmp_path, f'g{n}-{"a" * 8}')
    for n in range(28, 31):
        assert _profile_exists(tmp_path, f'g{n}-{"a" * 8}')


def test_malformed_canonical_state_fails_closed(tmp_path):
    _generation(tmp_path, 1)
    with pytest.raises(RetentionError):
        prune_retired(tmp_path, lambda: _canonical(active='not-a-dict'), keep=0)


def test_missing_runtimes_is_noop(tmp_path):
    result = prune_retired(tmp_path, lambda: _canonical())
    assert result.generations == []


def test_invalid_marker_is_not_proof_of_retirement(tmp_path):
    name = _generation(tmp_path, 1)
    marker = tmp_path / 'runtimes' / name / 'retired.json'
    marker.write_text(json.dumps({'schema': 1, 'kind': 'other'}), encoding='utf-8')
    for n in range(2, 8):
        _generation(tmp_path, n)
    result = prune_retired(tmp_path, lambda: _canonical())
    assert name not in result.generations
    assert _profile_exists(tmp_path, name)
