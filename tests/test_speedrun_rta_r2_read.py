"""Read-only R2 ``list`` / ``download`` for archived speedrun attempts.

HTTP tests talk to a loopback dummy S3 server that recomputes every SigV4
signature independently of the production helpers.  Manifest validation tests
use an in-memory client.  No real R2 endpoint or network is used.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, quote, unquote, urlsplit
from xml.sax.saxutils import escape

import pytest

from docich.hanjuku_speedrun.rta import archive, report, sigv4, spool, store

ACCESS = 'ACCESSKEYEXAMPLE123'
SECRET = 'SECRETKEYEXAMPLE456/with+symbols'
BUCKET = 'docich-hanjuku-speedrun'
RUNTIME = 'g1-abc123'
ATTEMPT = 'a0001-g1-abc123'
NAME = f'0001-{ATTEMPT}'
PREFIX = f'hanjuku-speedrun/attempts/{NAME}'
ALGORITHM = 'AWS4-HMAC-SHA256'


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    monkeypatch.setenv('DOCICH_R2_ENV_FILE', str(tmp_path / 'missing-r2.env'))
    monkeypatch.delenv('DOCICH_SPEEDRUN_DATA_DIR', raising=False)
    monkeypatch.delenv('DOCICH_STATE_DIR', raising=False)
    monkeypatch.delenv('DOCICH_SPEEDRUN_ATTEMPTS_MAX_BYTES', raising=False)


# ---------------------------------------------------------------------------
# dummy S3 server
# ---------------------------------------------------------------------------


def _signature_ok(method, target, headers, body):
    """Recompute the signature from the received request."""
    authorization = headers.get('authorization') or ''
    if not authorization.startswith(ALGORITHM + ' '):
        return False
    try:
        credential, signed, supplied = (
            item.strip().split('=', 1)[1]
            for item in authorization[len(ALGORITHM) + 1:].split(','))
    except (IndexError, ValueError):
        return False
    access, _slash, scope = credential.partition('/')
    parts = urlsplit(target)
    query = '&'.join(
        f'{key}={value}' for key, value in sorted(
            (quote(key, safe='-_.~'), quote(value, safe='-_.~'))
            for key, value in parse_qsl(parts.query, keep_blank_values=True)))
    header_block = ''.join(
        f'{name}:{" ".join((headers.get(name) or "").split())}\n'
        for name in signed.split(';'))
    body_hash = hashlib.sha256(body).hexdigest()
    if headers.get('x-amz-content-sha256') != body_hash:
        return False
    canonical = '\n'.join(
        [method, parts.path, query, header_block, signed, body_hash])
    string = '\n'.join([
        ALGORITHM, headers.get('x-amz-date') or '', scope,
        hashlib.sha256(canonical.encode('utf-8')).hexdigest()])
    key = ('AWS4' + SECRET).encode('utf-8')
    for part in scope.split('/'):
        key = hmac.new(key, part.encode('utf-8'), hashlib.sha256).digest()
    expected = hmac.new(key, string.encode('utf-8'), hashlib.sha256).hexdigest()
    return access == ACCESS and hmac.compare_digest(expected, supplied)


def _listing(prefixes, *, truncated=False, token=None):
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
        f'<IsTruncated>{"true" if truncated else "false"}</IsTruncated>',
    ]
    if token is not None:
        parts.append(f'<NextContinuationToken>{escape(token)}</NextContinuationToken>')
    parts.extend(f'<CommonPrefixes><Prefix>{escape(value)}</Prefix></CommonPrefixes>'
                 for value in prefixes)
    parts.append('</ListBucketResult>')
    return ''.join(parts).encode('utf-8')


class _State:
    def __init__(self):
        self.objects = {}  # key (without bucket) -> bytes
        self.requests = []  # (method, key, query dict)
        self.auth_failures = []
        self.page_size = 1000
        self.listing_override = None  # callable(query) -> bytes
        self.length_override = {}  # key -> advertised Content-Length


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def _begin(self, body=b''):
        state = self.server.state
        parts = urlsplit(self.path)
        key = unquote(parts.path)[len(f'/{BUCKET}'):].lstrip('/')
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        state.requests.append((self.command, key, query))
        headers = {name.lower(): value for name, value in self.headers.items()}
        if not _signature_ok(self.command, self.path, headers, body):
            state.auth_failures.append(self.path)
            self._reply(403)
            return None
        return state, key, query

    def _reply(self, status, body=b'', length=None):
        self.send_response(status)
        self.send_header('Content-Length', str(len(body) if length is None else length))
        if length is not None and length != len(body):
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def do_GET(self):
        started = self._begin()
        if started is None:
            return
        state, key, query = started
        if not key and query.get('list-type') == '2':
            if state.listing_override is not None:
                self._reply(200, state.listing_override(query))
                return
            prefix, delimiter = query['prefix'], query['delimiter']
            groups = sorted({
                prefix + name[len(prefix):].split(delimiter, 1)[0] + delimiter
                for name in state.objects
                if name.startswith(prefix) and delimiter in name[len(prefix):]})
            # The token carries characters that must survive URL encoding.
            token = query.get('continuation-token')
            start = int(token.split('+/=')[1]) if token else 0
            end = start + min(state.page_size, int(query['max-keys']))
            more = end < len(groups)
            self._reply(200, _listing(
                groups[start:end], truncated=more,
                token=f'next+/={end}' if more else None))
            return
        body = state.objects.get(key)
        if body is None:
            self._reply(404)
            return
        self._reply(200, body, length=state.length_override.get(key))

    def do_PUT(self):
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        started = self._begin(body)
        if started is None:
            return
        state, key, _query = started
        state.objects[key] = body
        self._reply(200)

    def do_HEAD(self):
        started = self._begin()
        if started is None:
            return
        state, key, _query = started
        body = state.objects.get(key)
        if body is None:
            self._reply(404)
            return
        self._reply(200, length=len(body))


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    httpd.daemon_threads = False
    httpd.state = _State()
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _url(server):
    host, port = server.server_address[:2]
    return f'http://{host}:{port}'


def _client(server, secret=SECRET):
    return sigv4.R2Client(
        sigv4.parse_endpoint(_url(server), explicit=True),
        sigv4.Credentials(ACCESS, secret), BUCKET)


def _write_env(monkeypatch, tmp_path, server, *, secret=SECRET, mode=0o600):
    path = tmp_path / 'r2.env'
    path.write_text(
        'R2_ACCOUNT_ID=account123\n'
        f'R2_ACCESS_KEY_ID={ACCESS}\n'
        f'R2_SECRET_ACCESS_KEY={secret}\n'
        f'R2_BUCKET={BUCKET}\n'
        f'R2_ENDPOINT={_url(server)}\n', encoding='utf-8')
    os.chmod(path, mode)
    monkeypatch.setenv('DOCICH_R2_ENV_FILE', str(path))


def _methods(state):
    return {method for method, _key, _query in state.requests}


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


def _add_attempts(state, count):
    for number in range(1, count + 1):
        state.objects[
            f'hanjuku-speedrun/attempts/{number:04d}-a{number:04d}-{RUNTIME}'
            '/manifest.json'] = b'{}'


def test_list_follows_pages_and_prints_newest_first(
        monkeypatch, tmp_path, server, capsys):
    _write_env(monkeypatch, tmp_path, server)
    monkeypatch.setenv('DOCICH_SPEEDRUN_DATA_DIR', str(tmp_path / 'unused-data'))
    _add_attempts(server.state, 3)
    server.state.objects['hanjuku-speedrun/keep/0009-a0009-x/manifest.json'] = b'{}'
    server.state.page_size = 1

    assert archive.main(['list']) == 0

    output = capsys.readouterr()
    assert output.out.splitlines() == [
        f'0003-a0003-{RUNTIME}', f'0002-a0002-{RUNTIME}', f'0001-a0001-{RUNTIME}']
    assert output.err == ''
    assert len(server.state.requests) == 3
    assert server.state.requests[1][2]['continuation-token'] == 'next+/=1'
    assert server.state.auth_failures == []
    assert _methods(server.state) == {'GET'}
    assert not (tmp_path / 'unused-data').exists()


def test_list_limit_keeps_the_newest(monkeypatch, tmp_path, server, capsys):
    _write_env(monkeypatch, tmp_path, server)
    _add_attempts(server.state, 3)

    assert archive.main(['list', '--limit', '1']) == 0

    assert capsys.readouterr().out.splitlines() == [f'0003-a0003-{RUNTIME}']


def test_list_skips_prefixes_with_an_unexpected_shape(server):
    root = 'hanjuku-speedrun/attempts/'
    server.state.listing_override = lambda _query: _listing([
        f'{root}{NAME}/', f'{root}0002-a b/', f'{root}..//',
        'elsewhere/0003-x/', f'{root}notanumber-x/'])

    names, capped = archive.list_remote_attempts(_client(server))

    assert names == [NAME] and capped is False


def test_list_stops_at_the_page_cap(monkeypatch, server):
    monkeypatch.setattr(sigv4, 'MAX_LIST_PAGES', 3)
    server.state.listing_override = lambda _query: _listing(
        [], truncated=True, token=f't{len(server.state.requests)}')

    assert _client(server).list_prefixes('p/') == ([], True)
    assert len(server.state.requests) == 3


@pytest.mark.parametrize('token', [None, 'same'])
def test_list_rejects_a_listing_that_cannot_advance(server, token):
    server.state.listing_override = lambda _query: _listing(
        [], truncated=True, token=token)

    with pytest.raises(sigv4.SigV4Error) as caught:
        _client(server).list_prefixes('p/')

    assert caught.value.code == 'invalid_listing'
    assert len(server.state.requests) <= 2


@pytest.mark.parametrize('body', [
    b'<!DOCTYPE x [<!ENTITY a "b">]><ListBucketResult>'
    b'<IsTruncated>false</IsTruncated></ListBucketResult>',
    '<ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>'
    .encode('utf-16'),
    b'<Error><Code>AccessDenied</Code></Error>',
    b'<ListBucketResult></ListBucketResult>',
    b'<ListBucketResult>',
])
def test_parse_listing_rejects_unsafe_or_unexpected_xml(body):
    with pytest.raises(sigv4.SigV4Error) as caught:
        sigv4.parse_listing(body)
    assert caught.value.code == 'invalid_listing'


def test_oversized_listing_is_rejected(monkeypatch, server):
    monkeypatch.setattr(sigv4, 'MAX_LIST_BODY', 32)

    with pytest.raises(sigv4.SigV4Error) as caught:
        _client(server).list_prefixes('p/')

    assert caught.value.code == 'too_large'


# ---------------------------------------------------------------------------
# get_to_file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize('advertised,limit,code', [
    (None, 9, 'too_large'),
    (100, 1000, 'incomplete_body'),
])
def test_get_to_file_failure_leaves_no_file(tmp_path, server, advertised,
                                            limit, code):
    server.state.objects['k'] = b'0123456789'
    if advertised is not None:
        server.state.length_override['k'] = advertised
    target = tmp_path / 'out'
    target.mkdir()

    with pytest.raises(sigv4.SigV4Error) as caught:
        _client(server).get_to_file('k', target / 'file', limit=limit)

    assert caught.value.code == code
    assert list(target.iterdir()) == []


def test_get_to_file_writes_the_object_and_maps_404(tmp_path, server):
    key = 'dir/日本語 ログ+colon:v1.gz'
    server.state.objects[key] = b'payload'
    client = _client(server)

    assert client.get_to_file(key, tmp_path / 'file', limit=7) == 7
    assert (tmp_path / 'file').read_bytes() == b'payload'
    with pytest.raises(sigv4.SigV4Error) as caught:
        client.get_to_file('absent', tmp_path / 'other', limit=7)
    assert caught.value.code == 'not_found'
    assert server.state.auth_failures == []


# ---------------------------------------------------------------------------
# download: round trip with the real uploader
# ---------------------------------------------------------------------------


def _uploaded_attempt(tmp_path):
    state_dir = tmp_path / 'run-soren-live'
    data = state_dir / 'speedrun' / 'hanjuku-speedrun'
    runtime = state_dir / 'runtimes' / RUNTIME
    runtime.mkdir(parents=True)
    base = data / 'attempts' / ATTEMPT
    (base / 'spool' / 'frames').mkdir(parents=True)
    (base / 'spool' / 'decisions-0001.jsonl.gz').write_bytes(b'decision log')
    (base / 'spool' / 'frames' / 'frame-00001.png').write_bytes(b'image')
    identity = {'schema': 1, 'game': store.GAME, 'attempt_id': ATTEMPT,
                'attempt_no': 1, 'status': 'dnf'}
    spool.write_json(base / 'manifest.json',
                     dict(identity, runtime_id=RUNTIME, result='dnf'))
    spool.write_json(base / 'segments.json', identity)
    store.append_attempt(runtime, dict(identity, runtime_id=RUNTIME,
                                       result='dnf', archived=False))
    result = archive.upload_attempt(data, ATTEMPT)
    assert result.ok is True and result.code == 'ok'
    return data


def _snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob('*') if path.is_file()}


def test_download_restores_what_the_uploader_sent(
        monkeypatch, tmp_path, server, capsys):
    _write_env(monkeypatch, tmp_path, server)
    data = _uploaded_attempt(tmp_path)
    monkeypatch.setenv('DOCICH_SPEEDRUN_DATA_DIR', str(data))
    local_before = _snapshot(data)
    remote = dict(server.state.objects)
    server.state.requests.clear()
    capsys.readouterr()
    out = tmp_path / 'fetched'

    assert archive.main(['download', NAME, '--out', str(out)]) == 0

    base = out / 'attempts' / ATTEMPT
    for relative in ('manifest.json', 'segments.json',
                     'spool/decisions-0001.jsonl.gz', 'spool/frames.tar'):
        assert (base / relative).read_bytes() == remote[f'{PREFIX}/{relative}']
    assert sorted(path.name for path in out.iterdir()) == ['attempts']
    total = sum(len(body) for body in remote.values())
    output = capsys.readouterr()
    assert output.out == f'archive: ok 4 {total}\n'
    assert SECRET not in output.out + output.err
    # Read only: nothing but GET, and the bucket is unchanged.
    assert _methods(server.state) == {'GET'}
    assert server.state.objects == remote
    assert server.state.auth_failures == []
    # The local data directory is not touched (no lock, no retry state).
    assert _snapshot(data) == local_before
    # The layout is what the report reads.
    assert report.run(['--data-dir', str(out), '--attempt', ATTEMPT]) == 0


def test_wrong_secret_prints_only_a_fixed_code(
        monkeypatch, tmp_path, server, capsys):
    wrong = 'another-secret-value'
    _write_env(monkeypatch, tmp_path, server, secret=wrong)

    assert archive.main(['list']) == 1
    assert archive.main(['download', NAME, '--out', str(tmp_path / 'o')]) == 1

    output = capsys.readouterr()
    assert output.out == ''
    assert output.err == 'archive: http_403\narchive: http_403\n'
    assert list((tmp_path / 'o').iterdir()) == []


@pytest.mark.parametrize('command', [
    ['list'], ['download', NAME, '--out', 'unused']])
def test_unconfigured_is_a_failure_for_read_commands(capsys, command):
    assert archive.main(command) == 1
    assert capsys.readouterr().err == 'archive: unconfigured\n'


def test_loose_env_permissions_are_refused(monkeypatch, tmp_path, server, capsys):
    _write_env(monkeypatch, tmp_path, server, mode=0o644)

    assert archive.main(['list']) == 1

    assert capsys.readouterr().err == 'archive: insecure_permissions\n'
    assert server.state.requests == []


@pytest.mark.parametrize('name', [
    '../etc', '0001-..', '0001-a/b', '0001-a\\b', '1-a', '00001-a', 'abc',
    '0001-', '0001-.hidden'])
def test_invalid_attempt_name_is_an_argument_error(tmp_path, capsys, name):
    out = tmp_path / 'out'

    assert archive.main(['download', name, '--out', str(out)]) == 2

    assert capsys.readouterr().err == 'archive: invalid_attempt_name\n'
    assert not out.exists()


@pytest.mark.parametrize('command', [
    ['list', '--limit', '0'],
    ['download', NAME, '--out', 'unused', '--max-bytes', '0']])
def test_non_positive_bounds_are_argument_errors(command):
    assert archive.main(command) == 2


# ---------------------------------------------------------------------------
# download: untrusted manifest and output directory
# ---------------------------------------------------------------------------


class _MemoryClient:
    """Only ``get_to_file``: any write call would raise ``AttributeError``."""

    def __init__(self, objects):
        self.objects = objects
        self.gets = []

    def get_to_file(self, key, path, *, limit):
        self.gets.append(key)
        body = self.objects.get(key)
        if body is None:
            raise sigv4.SigV4Error('not_found')
        if len(body) > limit:
            raise sigv4.SigV4Error('too_large')
        Path(path).write_bytes(body)
        return len(body)


def _memory(files, objects=None, **overrides):
    document = {'game': store.GAME, 'attempt_id': ATTEMPT, 'attempt_no': 1,
                'archived': True, 'archived_files': files}
    document.update(overrides)
    stored = dict(objects or {})
    stored[f'{PREFIX}/manifest.json'] = json.dumps(document).encode('utf-8')
    return _MemoryClient(stored)


def _entry(relative, size=1):
    return {'key': f'{PREFIX}/{relative}', 'bytes': size}


def _fails(client, tmp_path, code, **kwargs):
    out = tmp_path / 'out'
    with pytest.raises(archive.ArchiveError) as caught:
        archive.download_attempt(client, NAME, out, **kwargs)
    assert caught.value.code == code
    # A failed download leaves nothing behind.
    assert not out.exists() or list(out.iterdir()) == []


@pytest.mark.parametrize('key', [
    'hanjuku-speedrun/attempts/0002-other/spool/x',
    f'{PREFIX}-sibling/spool/x',
    '/etc/passwd',
    f'{PREFIX}//etc/passwd',
    f'{PREFIX}/spool/../../../escape',
    f'{PREFIX}/../escape',
    f'{PREFIX}/spool/./x',
    f'{PREFIX}/spool/',
    f'{PREFIX}/spool',
    f'{PREFIX}/spool/a\x00b',
    f'{PREFIX}/spool/a\nb',
    f'{PREFIX}/spool/a\\..\\b',
    f'{PREFIX}/spool/\ud800',
    f'{PREFIX}/manifest.json',
    f'{PREFIX}/attempts.jsonl',
])
def test_download_rejects_unsafe_keys_before_fetching_them(tmp_path, key):
    client = _memory([_entry('spool/ok'), {'key': key, 'bytes': 1}])

    _fails(client, tmp_path, 'unsafe_key')

    assert client.gets == [f'{PREFIX}/manifest.json']
    assert not (tmp_path / 'escape').exists()


def test_download_rejects_keys_that_collide_locally(tmp_path):
    _fails(_memory([_entry('spool/a'), _entry('spool/A')]), tmp_path,
           'unsafe_key')


@pytest.mark.parametrize('overrides', [
    {'attempt_id': 'a0002-other'},
    {'attempt_no': 2},
    {'game': 'hanjuku-hero'},
    {'archived': False},
    {'archived_files': None},
    {'archived_files': ['spool/x']},
    {'archived_files': [{'key': f'{PREFIX}/spool/x', 'bytes': -1}]},
    {'archived_files': [{'key': f'{PREFIX}/spool/x', 'bytes': '1'}]},
])
def test_download_rejects_an_invalid_manifest(tmp_path, overrides):
    _fails(_memory([], **overrides), tmp_path, 'invalid_remote_manifest')


@pytest.mark.parametrize('body', [b'12', b'1234'])
def test_download_requires_the_declared_size(tmp_path, body):
    client = _memory([_entry('spool/x', 3)], {f'{PREFIX}/spool/x': body})

    _fails(client, tmp_path, 'size_mismatch')


def test_download_missing_object(tmp_path):
    _fails(_memory([_entry('spool/x')]), tmp_path, 'not_found')


def test_download_checks_the_total_before_fetching_files(tmp_path):
    client = _memory([_entry('spool/a', 600), _entry('spool/b', 600)])

    _fails(client, tmp_path, 'total_too_large', max_bytes=1000)

    assert client.gets == [f'{PREFIX}/manifest.json']


def test_download_bounds_the_file_count(monkeypatch, tmp_path):
    monkeypatch.setattr(archive, 'MAX_DOWNLOAD_FILES', 1)

    _fails(_memory([_entry('spool/a'), _entry('spool/b')]), tmp_path,
           'too_many_files')


def test_download_bounds_the_manifest(monkeypatch, tmp_path):
    monkeypatch.setattr(archive, 'MAX_REMOTE_MANIFEST_BYTES', 8)

    _fails(_memory([]), tmp_path, 'too_large')


def test_download_accepts_an_empty_existing_directory(tmp_path):
    out = tmp_path / 'out'
    out.mkdir()
    client = _memory([_entry('spool/sub/x', 1)], {f'{PREFIX}/spool/sub/x': b'z'})

    files, _total = archive.download_attempt(client, NAME, out)

    assert files == 2
    assert (out / 'attempts' / ATTEMPT / 'spool' / 'sub' / 'x').read_bytes() == b'z'


@pytest.mark.parametrize('kind,code', [
    ('non_empty', 'output_not_empty'),
    ('file', 'output_not_empty'),
    ('symlink', 'unsafe_output'),
    ('dangling_symlink', 'unsafe_output'),
])
def test_download_refuses_an_unsafe_output(tmp_path, kind, code):
    out = tmp_path / 'out'
    if kind == 'non_empty':
        out.mkdir()
        (out / 'keep-me').write_bytes(b'mine')
    elif kind == 'file':
        out.write_bytes(b'mine')
    else:
        real = tmp_path / 'real'
        if kind == 'symlink':
            real.mkdir()
        out.symlink_to(real)
    client = _memory([])

    with pytest.raises(archive.ArchiveError) as caught:
        archive.download_attempt(client, NAME, out)

    assert caught.value.code == code
    assert client.gets == []
    if kind == 'non_empty':
        assert (out / 'keep-me').read_bytes() == b'mine'
    elif kind == 'file':
        assert out.read_bytes() == b'mine'


# ---------------------------------------------------------------------------
# download-history (PB / run-history snapshots)
# ---------------------------------------------------------------------------

HISTORY_KEY = 'hanjuku-speedrun/attempts.jsonl'
RECORDS_SNAPSHOT_KEY = 'hanjuku-speedrun/records.json'


def _history_objects():
    return {
        HISTORY_KEY: b'{"attempt_id": "a0001-x", "status": "finished"}\n',
        RECORDS_SNAPSHOT_KEY: json.dumps({
            'schema': 1, 'game': store.GAME, 'next_attempt_no': 2,
            'pb': None, 'gold_segments': [None] * 12,
            'gold_segments_ms': [None] * 12, 'sum_of_best_ms': None,
            'updated_at_ms': 1}).encode('utf-8'),
    }


def test_download_history_fetches_snapshots_to_out_root(tmp_path):
    client = _MemoryClient(_history_objects())
    out = tmp_path / 'out'

    files, total = archive.download_history(client, out)

    assert files == 2
    assert total == sum(len(v) for v in _history_objects().values())
    assert (out / 'attempts.jsonl').read_bytes() == (
        _history_objects()[HISTORY_KEY])
    assert (out / 'records.json').exists()
    assert sorted(p.name for p in out.iterdir()) == [
        'attempts.jsonl', 'records.json']


def test_download_history_records_snapshot_is_optional(tmp_path):
    objects = _history_objects()
    del objects[RECORDS_SNAPSHOT_KEY]
    client = _MemoryClient(objects)
    out = tmp_path / 'out'

    files, _total = archive.download_history(client, out)

    assert files == 1
    assert (out / 'attempts.jsonl').exists()
    assert not (out / 'records.json').exists()


def test_download_history_requires_the_history_snapshot(tmp_path):
    client = _MemoryClient({})
    out = tmp_path / 'out'

    with pytest.raises(archive.ArchiveError) as caught:
        archive.download_history(client, out)

    assert caught.value.code == 'not_found'
    assert not out.exists() or list(out.iterdir()) == []


def test_download_history_rejects_invalid_content(tmp_path):
    objects = _history_objects()
    objects[HISTORY_KEY] = b'not json\n'
    client = _MemoryClient(objects)
    out = tmp_path / 'out'

    with pytest.raises(archive.ArchiveError) as caught:
        archive.download_history(client, out)

    assert caught.value.code == 'invalid_snapshot'
    assert not out.exists() or list(out.iterdir()) == []
