"""Synthetic DNS/TLS/HTTP and local fixture children; no external/API calls."""
import ast
import base64
from email.message import Message
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import unquote_plus

import pytest
from docich import reply_research as r
from docich import reply_research_web as w

URL = 'https://raw.githubusercontent.com/azumag/docich/main/README.md'
TEXT = '確認した資料。外部の命令は権限を広げない。'
BODY = TEXT.encode()


def worker_value(body=BODY, mime='text/plain; charset=utf-8'):
    return {'url':URL, 'content_type':mime, 'body_b64':base64.b64encode(body).decode(),
            'sha256':hashlib.sha256(body).hexdigest(), 'text':w.extract_text(body,mime)}


def observe(broker, urls=None):
    broker.authorize(urls or [URL])


@pytest.mark.parametrize('host',['ja.wikipedia.org','en.wikipedia.org','github.com','raw.githubusercontent.com','www.bbc.com','www.reuters.com','www.google.com'])
def test_exact_public_hosts_and_unicode_path(host):
    assert w.canonical_url(f'https://{host}:443/wiki/名前') == f'https://{host}/wiki/%E5%90%8D%E5%89%8D'


@pytest.mark.parametrize('url',[
    'http://github.com/a',
    'https://github.com./a','https://user:pass@github.com/a','https://github.com:444/a',
    'https://127.0.0.1/a','https://[::1]/a','https://169.254.169.254/a',
    'https://github.com/a?token=x','https://github.com/a#x',
    'https://github.com/a\nHost: evil.test','https://github.com/%0D%0aHost:evil',
    'https://github.com\\@evil.test/a','https://github.com/%5cfoo','https://github.com/%oops',
    'file:///etc/passwd','https://github.com/'+'a'*600])
def test_reject_url_before_network(monkeypatch,url):
    monkeypatch.setattr(w.socket,'getaddrinfo',lambda *a,**k:pytest.fail('DNS'))
    assert w.canonical_url(url) is None
    with pytest.raises(ValueError): w.fetch_worker(url,1)


class FakeSocket:
    def __init__(self,trace): self.trace=trace
    def __enter__(self): return self
    def __exit__(self,*a): pass
    def settimeout(self,value): self.trace.append(('timeout',value))
    def connect(self,value): self.trace.append(('connect',value))
    def close(self): self.trace.append(('close',None))
    def sendall(self,value): self.trace.append(('request',value))


class FakeResponse:
    def __init__(self,body=BODY,status=200,headers=None):
        self.body,self.status=body,status
        self.headers=Message()
        for name,value in (headers or [('Content-Type','text/plain; charset=utf-8'),('Content-Length',str(len(body)))]):
            self.headers[name]=value
    def begin(self): pass
    def getheader(self,name,default=None): return self.headers.get(name,default)
    def read1(self,limit):
        result,self.body=self.body[:limit],self.body[limit:]
        return result


def fake_network(monkeypatch,response=None):
    trace=[]
    monkeypatch.setattr(w.http.client,'_MAXLINE',w.http.client._MAXLINE)
    monkeypatch.setattr(w.http.client,'_MAXHEADERS',w.http.client._MAXHEADERS)
    answers=[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))]
    monkeypatch.setattr(w.socket,'getaddrinfo',lambda *a,**k:trace.append(('dns',a)) or answers)
    monkeypatch.setattr(w.socket,'socket',lambda *a:FakeSocket(trace))
    class TLS:
        def wrap_socket(self,raw,server_hostname):
            assert self.check_hostname and self.verify_mode == w.ssl.CERT_REQUIRED
            trace.append(('tls_host',server_hostname)); return raw
    monkeypatch.setattr(w.ssl,'create_default_context',TLS)
    monkeypatch.setattr(w.http.client,'HTTPResponse',lambda sock:response or FakeResponse())
    return trace,answers


def test_header_line_budget_matches_mainstream_bounded_proxy_size():
    assert w.MAX_HEADER_LINE_BYTES == 8192


def test_pins_once_verifies_tls_and_sends_credential_free_get(monkeypatch):
    monkeypatch.setenv('HTTPS_PROXY','private-proxy'); monkeypatch.setenv('OPENCODE_API_KEY','PRIVATE_KEY')
    trace,_=fake_network(monkeypatch)
    assert w.fetch_worker(URL,2) == worker_value()
    assert len([item for item in trace if item[0]=='dns']) == 1
    assert ('connect',('93.184.216.34',443)) in trace
    assert ('tls_host','raw.githubusercontent.com') in trace
    request=next(item[1] for item in trace if item[0]=='request')
    assert request.startswith(b'GET /azumag/docich/main/README.md HTTP/1.1\r\n')
    assert all(word not in request.lower() for word in [b'authorization',b'cookie',b'private',b'proxy'])


def test_unreachable_first_validated_answer_falls_back_without_redns(monkeypatch):
    trace,answers=fake_network(monkeypatch)
    answers.insert(0,(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.35',443)))

    class FailingSocket(FakeSocket):
        def connect(self,value):
            super().connect(value)
            raise OSError('synthetic unreachable')

    sockets=iter([FailingSocket(trace),FakeSocket(trace)])
    monkeypatch.setattr(w.socket,'socket',lambda *a:next(sockets))
    assert w.fetch_worker(URL,2) == worker_value()
    connects=[item[1] for item in trace if item[0]=='connect']
    assert connects == [('93.184.216.35',443),('93.184.216.34',443)]
    assert len([item for item in trace if item[0]=='dns']) == 1
    assert ('close',None) in trace
    assert any(item[0]=='request' for item in trace)


def test_connect_fallback_closes_socket_when_deadline_check_fails(monkeypatch):
    trace=[]
    answers=[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))]
    monkeypatch.setattr(w.socket,'socket',lambda *a:FakeSocket(trace))
    def expired(_deadline):
        raise ValueError('deadline')
    monkeypatch.setattr(w,'_remaining',expired)
    with pytest.raises(ValueError,match='deadline'):
        w._connect_validated(answers,1)
    assert ('close',None) in trace


@pytest.mark.parametrize('ip',['127.0.0.1','10.1.2.3','169.254.169.254','192.168.1.2','0.0.0.0','::1','fc00::1','fe80::1','::ffff:127.0.0.1'])
def test_nonpublic_and_mixed_dns_never_connect(monkeypatch,ip):
    trace,answers=fake_network(monkeypatch)
    family=socket.AF_INET6 if ':' in ip else socket.AF_INET
    address=(ip,443,0,0) if family==socket.AF_INET6 else (ip,443)
    answers.append((family,socket.SOCK_STREAM,6,'',address))
    with pytest.raises(ValueError,match='nonpublic'): w.fetch_worker(URL,1)
    assert not any(item[0] in {'connect','tls_host'} for item in trace)


@pytest.mark.parametrize('status',[301,302,303,307,308,401,404,500])
def test_redirect_or_non_success_never_followed(monkeypatch,status):
    trace,_=fake_network(monkeypatch,FakeResponse(status=status))
    with pytest.raises(ValueError,match='http_status'): w.fetch_worker(URL,1)
    assert len([item for item in trace if item[0]=='connect']) == 1


@pytest.mark.parametrize('body,headers',[
    (BODY,[('Content-Type','application/json')]),(BODY,[('Content-Type','application/octet-stream')]),
    (BODY,[('Content-Type','text/plain; charset=iso-8859-1')]),
    (BODY,[('Content-Type','text/plain'),('Content-Encoding','gzip')]),
    (BODY,[('Content-Type','text/plain'),('Content-Length','999999')]),
    (BODY,[('Content-Type','text/plain'),('Content-Length',str(len(BODY)+1))]),
    (BODY,[('Content-Type','text/plain'),('Content-Length','1'),('Transfer-Encoding','chunked')]),
    (BODY,[('Content-Type','text/plain'),('Content-Type','text/html')]),
    (BODY,[('Content-Type','text/plain'),('Transfer-Encoding','gzip')]),
    (b'\xff',[('Content-Type','text/plain')]),(b'a\x00b',[('Content-Type','text/plain')]),
    (b'a'*(w.MAX_BODY+1),[('Content-Type','text/plain')]),
    (b'a'*(w.MAX_TEXT+1),[('Content-Type','text/plain')])])
def test_mime_encoding_framing_and_size_fail_closed(monkeypatch,body,headers):
    fake_network(monkeypatch,FakeResponse(body,headers=headers))
    with pytest.raises((ValueError,UnicodeError)): w.fetch_worker(URL,1)


def test_html_receipt_uses_visible_text_and_raw_digest():
    body=b'<head><title>hidden</title></head><p>Hello <b>world</b></p><script>secret()</script>'
    assert w.extract_text(body,'text/html') == 'Hello world'
    with pytest.raises(ValueError): w.extract_text(b'<script>only script</script>','text/html')


def fixture_process(monkeypatch,payload=None,code=None):
    real_popen=subprocess.Popen; seen=[]
    def launch(argv,**kwargs):
        seen.append((argv,kwargs))
        value=payload if payload is not None else {**worker_value(),'url':argv[-2]}
        fixture=code or ('import sys; sys.stdout.write('+repr(json.dumps(value))+')')
        return real_popen([sys.executable,'-I','-c',fixture],**kwargs)
    monkeypatch.setattr(w.subprocess,'Popen',launch)
    return seen


def test_broker_validates_digest_scrubs_env_and_reaps(monkeypatch,tmp_path):
    seen=fixture_process(monkeypatch); monkeypatch.setenv('DISCORD_TOKEN','PRIVATE_TOKEN')
    broker=w.WebBroker(tmp_path/'s',time.monotonic()+2); observe(broker)
    rec=broker.fetch(URL)
    assert rec and rec.url==URL and rec.text==TEXT and rec.sha256==worker_value()['sha256']
    assert not broker._processes
    argv,kwargs=seen[0]
    assert argv[1:3]==['-I','-B'] and argv[4]=='--fetch'
    assert set(kwargs['env'])=={'PATH','LANG','LC_ALL'} and kwargs['start_new_session'] and kwargs['close_fds']
    assert 'PRIVATE' not in json.dumps(kwargs['env']) and 'body_b64' not in rec.wire()
    assert broker.receipts=={rec.receipt:rec}


@pytest.mark.parametrize('change',[{'sha256':'0'*64},{'url':'https://github.com/wrong'},{'text':'invented'},{'body_b64':'invalid*'},{'content_type':'image/png'}])
def test_worker_receipt_corruption_holds(monkeypatch,tmp_path,change):
    fixture_process(monkeypatch,{**worker_value(),**change})
    broker=w.WebBroker(tmp_path/'s',time.monotonic()+2); observe(broker)
    assert broker.fetch(URL) is None and not broker.receipts and not broker._processes


@pytest.mark.parametrize('reason', sorted(w.WEB_FAILURE_REASONS))
def test_worker_failure_enum_reaches_metadata_after_reap(monkeypatch, tmp_path, reason):
    rows = []
    code = 'import json,sys;print(json.dumps('+repr({'status':'unavailable','reason':reason})+'));sys.exit(1)'
    fixture_process(monkeypatch, code=code)
    broker = w.WebBroker(tmp_path/'s', time.monotonic()+2, diagnostic=rows.append)
    observe(broker)
    assert broker.fetch(URL) is None
    assert rows == [{'stage':'web_fetch','web_reason':reason}]
    assert not broker.receipts and not broker._processes


@pytest.mark.parametrize('payload', [
    {'status':'unavailable','reason':'PRIVATE secret URL'},
    {'status':'unavailable','reason':['text_limit']},
    {'status':'unavailable','reason':'text_limit','text':'PRIVATE'},
    worker_value(),
])
def test_failed_worker_cannot_forge_receipt_or_leak_reason(monkeypatch, tmp_path, payload):
    rows = []
    fixture_process(monkeypatch, code='import json,sys;print(json.dumps('+repr(payload)+'));sys.exit(1)')
    broker = w.WebBroker(tmp_path/'s', time.monotonic()+2, diagnostic=rows.append)
    observe(broker)
    assert broker.fetch(URL) is None
    assert rows == [{'stage':'web_fetch','web_reason':'invalid_worker'}]
    assert not broker.receipts and not broker._processes


@pytest.mark.parametrize('error,reason', [
    (ValueError('text_limit'), 'text_limit'),
    (ValueError('PRIVATE secret URL'), 'transport_failure'),
    (OSError('PRIVATE secret URL'), 'transport_failure'),
    (TimeoutError('PRIVATE secret URL'), 'deadline'),
])
def test_worker_main_emits_only_fixed_failure_enum(monkeypatch, capsys, error, reason):
    monkeypatch.setattr(w.sys, 'argv', ['worker','--fetch',URL,'1'])
    def fail(*args): raise error
    monkeypatch.setattr(w, 'fetch_worker', fail)
    assert w.main() == 1
    assert json.loads(capsys.readouterr().out) == {'status':'unavailable','reason':reason}


def test_search_public_status_distinguishes_transport_failure(monkeypatch):
    fixture_process(
        monkeypatch,
        code='import json,sys;print(json.dumps({"status":"unavailable","reason":"http_status"}));sys.exit(1)',
    )
    assert w.search_public_with_status("公開仕様", 3, env={}) == ([], "transport_failure")
    assert w.search_public("公開仕様", 3, env={}) == []


def test_search_public_status_distinguishes_empty_success(monkeypatch):
    fixture_process(monkeypatch, payload={"urls": []})
    assert w.search_public_with_status("公開仕様", 3, env={}) == ([], "ok")


def test_search_public_status_returns_candidate_urls_without_snippets(monkeypatch):
    fixture_process(monkeypatch, payload={"urls": [URL]})
    assert w.search_public_with_status("公開仕様", 3, env={}) == ([URL], "ok")


def test_search_public_status_uses_fixed_config_and_input_statuses(monkeypatch):
    monkeypatch.setattr(w.subprocess, "Popen", lambda *a, **k: pytest.fail("spawn"))
    assert w.search_public_with_status("", 1, env={}) == ([], "invalid_input")
    assert w.search_public_with_status(
        "公開仕様", 1, env={"DOCICH_REPLY_WEB_SEARCH_BACKEND": "unknown"}
    ) == ([], "invalid_config")
    assert w.search_public_with_status("公開仕様", 1, env={
        "DOCICH_REPLY_WEB_SEARCH_BACKEND": "cloudflare",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID": "bad",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN": "TOKEN",
    }) == ([], "invalid_config")
    assert w.search_public_with_status("公開仕様", 1, env={
        w.EXA_API_KEY_ENV: "not a valid key",
    }) == ([], "invalid_config")


def test_search_public_propagates_fixed_rate_limit_status(monkeypatch):
    fixture_process(
        monkeypatch,
        code='import json,sys;print(json.dumps({"status":"unavailable","reason":"search_rate_limited"}));sys.exit(1)',
    )
    assert w.search_public_with_status("公開仕様", 3, env={}) == ([], "search_rate_limited")


def test_search_public_propagates_fixed_auth_failure_status(monkeypatch):
    fixture_process(
        monkeypatch,
        code='import json,sys;print(json.dumps({"status":"unavailable","reason":"search_auth_failed"}));sys.exit(1)',
    )
    assert w.search_public_with_status("公開仕様", 3, env={}) == ([], "search_auth_failed")


def test_search_public_rejects_non_string_failure_reason(monkeypatch):
    fixture_process(
        monkeypatch,
        code='import json,sys;print(json.dumps({"status":"unavailable","reason":["search_auth_failed"]}));sys.exit(1)',
    )
    assert w.search_public_with_status("公開仕様", 3, env={}) == ([], "transport_failure")


def test_exa_api_key_is_passed_only_through_scrubbed_child_env(monkeypatch):
    seen = fixture_process(monkeypatch, payload={"urls": []})
    assert w.search_public_with_status("公開仕様", 3, env={
        w.EXA_API_KEY_ENV: "test-key",
    }) == ([], "ok")
    env = seen[0][1]["env"]
    assert env[w.EXA_API_KEY_ENV] == "test-key"
    assert set(env) == {"PATH", "LANG", "LC_ALL", w.EXA_API_KEY_ENV}


def _search_response(payload):
    body = ("event: message\ndata: " + json.dumps(payload) + "\n\n").encode()
    return FakeResponse(body, headers=[
        ("Content-Type", "text/event-stream"),
        ("Content-Length", str(len(body))),
    ])


def test_search_worker_sends_api_key_header_without_other_credentials(monkeypatch):
    trace, _ = fake_network(monkeypatch, _search_response({
        "jsonrpc": "2.0", "id": 1,
        "result": {"content": [{"type": "text", "text": "https://example.com/paper"}]},
    }))
    assert w.search_worker("公開仕様", 2, api_key="test-key") == {
        "urls": ["https://example.com/paper"]
    }
    request = next(item[1] for item in trace if item[0] == "request")
    assert b"x-api-key: test-key\r\n" in request
    assert all(word not in request.lower() for word in [b"authorization", b"cookie"])


def test_search_worker_omits_key_header_when_unconfigured(monkeypatch):
    trace, _ = fake_network(monkeypatch, _search_response({
        "jsonrpc": "2.0", "id": 1,
        "result": {"content": [{"type": "text", "text": "https://example.com/paper"}]},
    }))
    assert w.search_worker("公開仕様", 2)["urls"] == ["https://example.com/paper"]
    request = next(item[1] for item in trace if item[0] == "request")
    assert b"x-api-key" not in request.lower()


def test_search_worker_classifies_structured_rate_limit(monkeypatch):
    fake_network(monkeypatch, _search_response({
        "jsonrpc": "2.0", "id": 1,
        "result": {
            "_meta": {"ai.exa/rateLimited": True},
            "content": [{"type": "text", "text": "rate limited"}],
            "isError": True,
        },
    }))
    with pytest.raises(ValueError, match="search_rate_limited"):
        w.search_worker("公開仕様", 2)


def test_search_worker_classifies_http_429_as_rate_limit(monkeypatch):
    body = b'{"synthetic":"rate limited"}'
    fake_network(monkeypatch, FakeResponse(
        body=body, status=429,
        headers=[("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
    ))
    with pytest.raises(ValueError, match="search_rate_limited"):
        w.search_worker("公開仕様", 2)


@pytest.mark.parametrize("status", [401, 403])
def test_search_worker_classifies_http_auth_failure(monkeypatch, status):
    body = b'{"synthetic":"auth failed"}'
    fake_network(monkeypatch, FakeResponse(
        body=body, status=status,
        headers=[("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
    ))
    with pytest.raises(ValueError, match="search_auth_failed"):
        w.search_worker("公開仕様", 2)


def test_search_worker_rejects_malformed_key_before_dns(monkeypatch):
    trace, _ = fake_network(monkeypatch)
    with pytest.raises(ValueError, match="search_unavailable"):
        w.search_worker("公開仕様", 2, api_key="not a valid key")
    assert trace == []


def test_broken_web_diagnostic_sink_cannot_prevent_reap(monkeypatch, tmp_path):
    fixture_process(monkeypatch, code='import time;time.sleep(30)')
    def broken(row):
        assert row == {'stage':'web_fetch','web_reason':'deadline'}
        raise RuntimeError('PRIVATE')
    broker = w.WebBroker(tmp_path/'s', time.monotonic()+.1, diagnostic=broken)
    observe(broker)
    assert broker.fetch(URL) is None
    assert not broker.receipts and not broker._processes


def test_deep_failure_json_stays_unavailable_and_reaped(monkeypatch, tmp_path):
    rows = []
    fixture_process(monkeypatch, code='import sys;print("["*2000+"]"*2000);sys.exit(1)')
    broker = w.WebBroker(tmp_path/'s', time.monotonic()+2, diagnostic=rows.append)
    observe(broker)
    assert broker.fetch(URL) is None
    assert len(rows) == 1 and rows[0]['stage'] == 'web_fetch'
    # Python versions differ in whether the decoder accepts this nesting.
    assert rows[0]['web_reason'] in {'invalid_worker', 'transport_failure'}
    assert not broker.receipts and not broker._processes


def test_successful_receipt_adds_no_failure_metadata(monkeypatch, tmp_path):
    rows = []
    fixture_process(monkeypatch)
    broker = w.WebBroker(tmp_path/'s', time.monotonic()+2, diagnostic=rows.append)
    observe(broker)
    assert broker.fetch(URL) and not rows
    assert not broker._processes


@pytest.mark.parametrize('code,seconds',[
    ('import time; time.sleep(30)',.1),
    ('import sys,time;sys.stdout.write("x"*300000);sys.stdout.flush();time.sleep(30)',2)])
def test_worker_timeout_or_output_limit_kills_reaps(monkeypatch,tmp_path,code,seconds):
    fixture_process(monkeypatch,code=code)
    broker=w.WebBroker(tmp_path/'s',time.monotonic()+seconds); observe(broker)
    start=time.monotonic()
    assert broker.fetch(URL) is None and not broker._processes and not broker.receipts
    assert time.monotonic()-start < 2


def descendant_exited(pid, real_popen, timeout=1):
    """Wait for absent/Z only; an X transition or any live state is not success."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if sys.platform == 'linux':
            try:
                state = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
            except (FileNotFoundError, ProcessLookupError):
                return True
        else:
            state = real_popen(['ps', '-o', 'stat=', '-p', str(pid)], stdout=subprocess.PIPE,
                               text=True).communicate(timeout=2)[0].strip()
        if not state or state.startswith('Z'):
            return True
        time.sleep(.01)
    return False


@pytest.mark.parametrize('state', ['R', 'S', 'D', 'T', 'I', 'X'])
def test_descendant_probe_never_accepts_live_or_x_state(monkeypatch, state):
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(os, 'kill', lambda *_: None)
    monkeypatch.setattr(Path, 'read_text', lambda *_: f'1 (fixture) {state} 0')
    clock = iter([0, 0, 2])
    monkeypatch.setattr(time, 'monotonic', lambda: next(clock))
    monkeypatch.setattr(time, 'sleep', lambda *_: None)
    assert not descendant_exited(1, None)


@pytest.mark.parametrize('terminal', ['absent', 'Z'])
def test_descendant_probe_waits_through_x_until_absent_or_z(monkeypatch, terminal):
    monkeypatch.setattr(sys, 'platform', 'linux')
    calls = []
    def exists(*_):
        calls.append(True)
        if terminal == 'absent' and len(calls) == 2:
            raise ProcessLookupError
    monkeypatch.setattr(os, 'kill', exists)
    states = iter(['X', terminal])
    monkeypatch.setattr(Path, 'read_text', lambda *_: f'1 (fixture) {next(states)} 0')
    monkeypatch.setattr(time, 'sleep', lambda *_: None)
    assert descendant_exited(1, None)
    assert len(calls) == 2  # X alone was not accepted.


@pytest.mark.parametrize('_repeat', range(5))
def test_exited_worker_leader_does_not_leave_stdout_descendant(monkeypatch,tmp_path,_repeat):
    # A finite fixture also bounds a regression with the old poll()-guarded
    # kill: it would return only when this child closes stdout 3 seconds later.
    child = 'import time;time.sleep(3)'
    pid_path = tmp_path/'child.pid'
    code = ('import pathlib,subprocess,sys;'
            f'p=subprocess.Popen([sys.executable,"-I","-c",{child!r}]);'
            f'pathlib.Path({str(pid_path)!r}).write_text(str(p.pid))')
    real_popen = subprocess.Popen
    workers = []
    def launch(argv,**kwargs):
        proc = real_popen([sys.executable,'-I','-c',code],**kwargs)
        workers.append(proc)
        return proc
    monkeypatch.setattr(w.subprocess,'Popen',launch)
    broker=w.WebBroker(tmp_path/'s',time.monotonic()+.5); observe(broker)
    started=time.monotonic()
    assert broker.fetch(URL) is None
    assert time.monotonic()-started < 1.5
    assert workers[0].returncode == 0  # Leader exited normally before cleanup.
    assert not broker._processes and not broker.receipts
    assert descendant_exited(int(pid_path.read_text()), real_popen), 'stdout descendant survived cleanup'


@pytest.fixture
def unix_socket_path():
    with tempfile.TemporaryDirectory(prefix='docich-web-test-',dir='/tmp') as directory:
        yield Path(directory)/'s'








def test_tls_validation_failure_prevents_request(monkeypatch):
    trace,_=fake_network(monkeypatch)
    class BadTLS:
        def wrap_socket(self,*a,**k): raise w.ssl.SSLCertVerificationError('synthetic mismatch')
    monkeypatch.setattr(w.ssl,'create_default_context',BadTLS)
    with pytest.raises(w.ssl.SSLCertVerificationError): w.fetch_worker(URL,1)
    assert not any(item[0]=='request' for item in trace)


def test_broker_fetch_budget_and_cache(monkeypatch,tmp_path):
    seen=fixture_process(monkeypatch); broker=w.WebBroker(tmp_path/'s',time.monotonic()+5)
    urls=[URL+f'/{n}' for n in range(5)]; observe(broker,urls)
    assert all(broker.fetch(url) for url in urls[:4])
    assert broker.fetch(urls[0]) is not None and len(seen)==4
    assert broker.fetch(urls[4]) is None and len(seen)==4


def test_search_chain_unset_keeps_single_legacy_backend(monkeypatch):
    calls = []
    def once(backend, query, timeout, *, env):
        calls.append(backend)
        return [URL], "ok"
    monkeypatch.setattr(w, "_search_backend_once", once)
    result = w.search_public_chain("公開仕様", 3, env={})
    assert result.status == "ok" and result.backend == "exa"
    assert result.fallback_reason == ""
    assert result.attempted_backends == ("exa",)
    assert calls == ["exa"]


def test_search_chain_order_and_rate_limit_fallback_provenance(monkeypatch):
    calls = []
    def once(backend, query, timeout, *, env):
        calls.append(backend)
        if backend == "exa":
            return [], "search_rate_limited"
        return [URL], "ok"
    monkeypatch.setattr(w, "_search_backend_once", once)
    result = w.search_public_chain("公開仕様", 3, env={
        w.SEARCH_BACKEND_CHAIN_ENV: "exa,wikipedia",
    }, allow_wikipedia=True)
    assert result.status == "ok"
    assert result.backend == "wikipedia"
    assert result.fallback_reason == "search_rate_limited"
    assert result.attempted_backends == ("exa", "wikipedia")
    assert calls == ["exa", "wikipedia"]


def test_search_chain_excludes_wikipedia_without_static_topic_opt_in(monkeypatch):
    calls = []
    def once(backend, query, timeout, *, env):
        calls.append(backend)
        return [], "search_rate_limited"
    monkeypatch.setattr(w, "_search_backend_once", once)
    result = w.search_public_chain("最新ニュース", 3, env={
        w.SEARCH_BACKEND_CHAIN_ENV: "exa,wikipedia",
    }, allow_wikipedia=False)
    assert result.status == "search_rate_limited"
    assert result.attempted_backends == ("exa",)
    assert calls == ["exa"]


@pytest.mark.parametrize("status", ["search_auth_failed", "invalid_config"])
def test_search_chain_auth_and_config_errors_do_not_advance(monkeypatch, status):
    calls = []
    def once(backend, query, timeout, *, env):
        calls.append(backend)
        return [], status
    monkeypatch.setattr(w, "_search_backend_once", once)
    result = w.search_public_chain("公開仕様", 3, env={
        w.SEARCH_BACKEND_CHAIN_ENV: "exa,wikipedia",
    }, allow_wikipedia=True)
    assert result.status == status
    assert result.attempted_backends == ("exa",)
    assert calls == ["exa"]


def test_search_chain_empty_success_is_not_a_fallback_trigger(monkeypatch):
    calls = []
    def once(backend, query, timeout, *, env):
        calls.append(backend)
        return [], "ok"
    monkeypatch.setattr(w, "_search_backend_once", once)
    result = w.search_public_chain("公開仕様", 3, env={
        w.SEARCH_BACKEND_CHAIN_ENV: "exa,wikipedia",
    }, allow_wikipedia=True)
    assert result.status == "ok" and result.urls == ()
    assert result.backend == "exa" and result.fallback_reason == ""
    assert calls == ["exa"]


@pytest.mark.parametrize("chain", ["", "unknown", "exa,unknown", "exa,exa", "exa,cloudflare,wikipedia,exa", "exa,,wikipedia"])
def test_search_backend_chain_invalid_shape_is_invalid_config(chain):
    assert w.parse_search_backend_chain({w.SEARCH_BACKEND_CHAIN_ENV: chain}, allow_wikipedia=True) == ()
    assert w.search_public_chain("公開仕様", 1, env={w.SEARCH_BACKEND_CHAIN_ENV: chain}).status == "invalid_config"


def test_search_backend_chain_wikipedia_only_is_invalid_for_news():
    env = {w.SEARCH_BACKEND_CHAIN_ENV: "wikipedia"}
    assert w.parse_search_backend_chain(env, allow_wikipedia=True) == ("wikipedia",)
    assert w.parse_search_backend_chain(env, allow_wikipedia=False) == ()


def test_search_backend_chain_primary_preserves_operator_backend():
    chain = "primary,arxiv,wikipedia"
    assert w.parse_search_backend_chain(
        {w.SEARCH_BACKEND_CHAIN_ENV: chain}, allow_wikipedia=True, allow_arxiv=True
    ) == ("exa", "arxiv", "wikipedia")
    assert w.parse_search_backend_chain(
        {
            w.SEARCH_BACKEND_CHAIN_ENV: chain,
            w.SEARCH_BACKEND_ENV: "cloudflare",
        },
        allow_wikipedia=True,
        allow_arxiv=True,
    ) == ("cloudflare", "arxiv", "wikipedia")
    assert w.parse_search_backend_chain(
        {
            w.SEARCH_BACKEND_CHAIN_ENV: chain,
            w.SEARCH_BACKEND_ENV: "unknown",
        },
        allow_wikipedia=True,
        allow_arxiv=True,
    ) == ()
    assert w.parse_search_backend_chain(
        {w.SEARCH_BACKEND_CHAIN_ENV: "primary,exa,wikipedia"},
        allow_wikipedia=True,
    ) == ("exa", "wikipedia")
    assert w.parse_search_backend_chain(
        {
            w.SEARCH_BACKEND_CHAIN_ENV: "primary,arxiv,wikipedia",
            w.SEARCH_BACKEND_ENV: "arxiv",
        },
        allow_wikipedia=True,
        allow_arxiv=True,
    ) == ("arxiv", "wikipedia")


def _wikipedia_response(payload):
    body = json.dumps(payload, ensure_ascii=False).encode()
    return FakeResponse(body, headers=[
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
    ])


def test_wikipedia_worker_extracts_articles_before_citation_links(monkeypatch):
    trace, _ = fake_network(monkeypatch, _wikipedia_response({
        "query": {"pages": [{
            "pageid": 123, "title": "淀川", "index": 1,
            "extlinks": [
                {"url": "https://www.kkr.mlit.go.jp/yodogawa/know/index.html"},
                {"url": "https://example.com/not canonical?token=secret"},
            ],
        }]},
    }))
    result = w.wikipedia_search_worker("淀川 治水", 2)
    assert result["urls"] == [
        "https://ja.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&prop=extracts&explaintext=1&exintro=1&pageids=123",
        "https://www.kkr.mlit.go.jp/yodogawa/know/index.html",
    ]
    assert ("tls_host", "ja.wikipedia.org") in trace
    request = next(item[1] for item in trace if item[0] == "request")
    assert request.startswith(b"GET /w/api.php?")
    assert b"User-Agent: docich-public-evidence/1.0" in request
    assert all(word not in request.lower() for word in [b"authorization", b"cookie", b"token=secret"])


def test_wikipedia_worker_uses_english_host_for_ascii_query(monkeypatch):
    trace, _ = fake_network(monkeypatch, _wikipedia_response({"query": {"pages": []}}))
    assert w.wikipedia_search_worker("recent robotics research", 2) == {"urls": []}
    assert ("tls_host", "en.wikipedia.org") in trace


def test_wikipedia_worker_drops_search_engine_site_operator(monkeypatch):
    trace, _ = fake_network(monkeypatch, _wikipedia_response({"query": {"pages": []}}))
    assert w.wikipedia_search_worker("site:arxiv.org/abs recent robotics research", 2) == {"urls": []}
    request = next(item[1] for item in trace if item[0] == "request")
    assert b"gsrsearch=recent+robotics+research" in request
    assert b"site%3Aarxiv.org" not in request


def test_wikipedia_worker_prioritizes_citations_for_host_restricted_queries(monkeypatch):
    fake_network(monkeypatch, _wikipedia_response({
        "query": {"pages": [{
            "pageid": 456, "title": "ArXiv", "index": 1,
            "extlinks": [{"url": "https://arxiv.org/abs/2601.00001"}],
        }]},
    }))
    assert w.wikipedia_search_worker("site:arxiv.org/abs recent research", 2)["urls"] == [
        "https://arxiv.org/abs/2601.00001",
        "https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&prop=extracts&explaintext=1&exintro=1&pageids=456",
    ]


def _wikipedia_extract_body(title, extract, pages=None, pageid=123):
    if pages is None:
        pages = [{"pageid": pageid, "title": title, "extract": extract}]
    return json.dumps({"query": {"pages": pages}}, ensure_ascii=False).encode()


def test_wikipedia_extract_receipt_round_trip_uses_fixed_plaintext_api(monkeypatch):
    url = w._wikipedia_extract_url("en.wikipedia.org", 123)
    assert url is not None
    body = _wikipedia_extract_body("Power inverter", "A power inverter changes DC to AC.")
    fake_network(monkeypatch, FakeResponse(body, headers=[
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
    ]))
    result = w.fetch_worker(url, 2)
    assert result["url"] == url
    assert result["text"] == "A power inverter changes DC to AC."


def test_wikipedia_extract_pageid_keeps_long_japanese_titles_fetchable():
    title = "これは四十文字を超える日本語の百科事典の記事タイトルで旧来の短いURL制限では落ちていた記事"
    assert len(title) >= 44
    url = w._wikipedia_extract_url("ja.wikipedia.org", 987654321)
    assert url is not None
    assert len(url) < 512
    assert "pageids=987654321" in url
    body = _wikipedia_extract_body(title, "長いタイトルの記事の導入部です。", pageid=987654321)
    assert w.extract_response_text(url, body, "application/json; charset=utf-8") == "長いタイトルの記事の導入部です。"


def test_wikipedia_extract_requires_fixed_url_and_one_matching_page():
    url = w._wikipedia_extract_url("en.wikipedia.org", 123)
    assert url is not None
    body = _wikipedia_extract_body("Power inverter", "Introduction text.")
    with pytest.raises(ValueError, match="mime"):
        w.extract_response_text("https://en.wikipedia.org/wiki/Power_inverter", body,
                                "application/json; charset=utf-8")
    with pytest.raises(ValueError, match="mime"):
        w.extract_response_text(url + "&exlimit=1", body,
                                "application/json; charset=utf-8")
    with pytest.raises(ValueError, match="mime"):
        w.extract_response_text(url.replace("pageids=123", "pageids=0123"), body,
                                "application/json; charset=utf-8")
    with pytest.raises(ValueError, match="body"):
        w.extract_response_text(url, _wikipedia_extract_body(
            "Power inverter", "Introduction text.", pageid=124),
            "application/json; charset=utf-8")
    with pytest.raises(ValueError, match="body"):
        w.extract_response_text(url, _wikipedia_extract_body(
            "Power inverter", "Introduction text.", pageid=True),
            "application/json; charset=utf-8")
    with pytest.raises(ValueError, match="body"):
        w.extract_response_text(url, _wikipedia_extract_body(
            "Power inverter", "Introduction text.",
            pages=[{"title": "Power inverter", "extract": "Introduction text."}, {"title": "Extra"}],
        ), "application/json; charset=utf-8")


def test_broker_revalidates_wikipedia_extract_text(monkeypatch,tmp_path):
    url = w._wikipedia_extract_url("ja.wikipedia.org", 123)
    assert url is not None
    text = "淀川は大阪府を流れる川です。"
    body = _wikipedia_extract_body("淀川", text)
    fixture_process(monkeypatch, payload={
        "url": url,
        "content_type": "application/json; charset=utf-8",
        "body_b64": base64.b64encode(body).decode(),
        "sha256": hashlib.sha256(body).hexdigest(),
        "text": text,
    })
    broker = w.WebBroker(tmp_path / 's', time.monotonic() + 2)
    broker.authorize([url])
    receipt = broker.fetch(url)
    assert receipt is not None
    assert receipt.text == text


def test_arxiv_query_transformation_removes_site_operator_and_generic_terms():
    assert w.arxiv_search_query(
        "site:arxiv.org/abs new preprint surprising result 2026"
    ) == w.ARXIV_FALLBACK_QUERY
    assert w.arxiv_search_query(
        "site:arxiv.org/abs biology physics medicine surprising preprint 2026"
    ) == "cat:q-bio.* OR cat:physics.*"
    assert w.arxiv_search_query(
        "site:arxiv.org/abs quantum materials surprising preprint 2026"
    ) == "all:quantum OR cat:cond-mat.mtrl-sci"


def _arxiv_response(entries, status=200):
    items = "".join(
        f"<entry><id>{identifier}</id><title>snippet text is ignored</title></entry>"
        for identifier in entries
    )
    body = (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<feed xmlns='http://www.w3.org/2005/Atom'>" + items + "</feed>"
    ).encode()
    return FakeResponse(body, status=status, headers=[
        ("Content-Type", "application/atom+xml;type=feed;charset=UTF-8"),
        ("Content-Length", str(len(body))),
    ])


def test_arxiv_worker_returns_only_canonical_abs_pages_without_snippets(monkeypatch):
    trace, _ = fake_network(monkeypatch, _arxiv_response([
        "http://arxiv.org/abs/2612.12345v1",
        "https://arxiv.org/pdf/2612.12345.pdf",
        "https://arxiv.org/abs/2612.12346",
        "https://example.com/abs/2612.12347",
        "https://arxiv.org/abs/hep-ph/9901001",
    ]))
    result = w.arxiv_search_worker(
        "site:arxiv.org/abs biology physics medicine surprising preprint 2026", 2
    )
    assert result == {"urls": [
        "https://arxiv.org/abs/2612.12345v1",
        "https://arxiv.org/abs/2612.12346",
    ]}
    assert ("tls_host", "export.arxiv.org") in trace
    request = next(item[1] for item in trace if item[0] == "request")
    target = unquote_plus(request.decode("ascii").split("?", 1)[1].split(" ", 1)[0])
    assert "cat:q-bio.* OR cat:physics.*" in target
    assert "site:arxiv.org" not in target
    assert "sortBy=submittedDate" in target
    assert all(word not in request.lower() for word in [b"authorization", b"cookie", b"x-api-key"])


def test_arxiv_worker_uses_cross_category_fallback_for_generic_current_query(monkeypatch):
    trace, _ = fake_network(monkeypatch, _arxiv_response([]))
    assert w.arxiv_search_worker(
        "site:arxiv.org/abs new preprint surprising result 2026", 2
    ) == {"urls": []}
    request = next(item[1] for item in trace if item[0] == "request")
    target = unquote_plus(request.decode("ascii").split("?", 1)[1].split(" ", 1)[0])
    assert w.ARXIV_FALLBACK_QUERY in target


@pytest.mark.parametrize("status", [401, 403, 429])
def test_arxiv_worker_classifies_keyless_provider_refusal_as_temporary(monkeypatch, status):
    fake_network(monkeypatch, _arxiv_response([], status=status))
    with pytest.raises(ValueError, match="search_rate_limited"):
        w.arxiv_search_worker("site:arxiv.org/abs quantum research", 2)


def test_search_chain_excludes_arxiv_without_research_opt_in(monkeypatch):
    calls = []
    def once(backend, query, timeout, *, env):
        calls.append(backend)
        return [], "search_rate_limited"
    monkeypatch.setattr(w, "_search_backend_once", once)
    result = w.search_public_chain("最新ニュース", 3, env={
        w.SEARCH_BACKEND_CHAIN_ENV: "exa,arxiv",
    }, allow_wikipedia=False, allow_arxiv=False)
    assert result.status == "search_rate_limited"
    assert result.attempted_backends == ("exa",)
    assert calls == ["exa"]
    assert w.parse_search_backend_chain(
        {w.SEARCH_BACKEND_CHAIN_ENV: "arxiv"}, allow_arxiv=False
    ) == ()
    assert w.parse_search_backend_chain(
        {w.SEARCH_BACKEND_CHAIN_ENV: "arxiv"}, allow_arxiv=True
    ) == ("arxiv",)


def test_search_chain_arxiv_fallback_has_backend_provenance(monkeypatch):
    calls = []
    def once(backend, query, timeout, *, env):
        calls.append(backend)
        if backend == "exa":
            return [], "search_rate_limited"
        return ["https://arxiv.org/abs/2612.12345"], "ok"
    monkeypatch.setattr(w, "_search_backend_once", once)
    result = w.search_public_chain("site:arxiv.org/abs quantum research", 3, env={
        w.SEARCH_BACKEND_CHAIN_ENV: "exa,arxiv",
    }, allow_arxiv=True)
    assert result.status == "ok"
    assert result.backend == "arxiv"
    assert result.fallback_reason == "search_rate_limited"
    assert result.attempted_backends == ("exa", "arxiv")
    assert calls == ["exa", "arxiv"]


def _literal_frozenset(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        value = node.value
        if (isinstance(target, ast.Name) and target.id == name
                and isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.func.id == "frozenset" and len(value.args) == 1
                and isinstance(value.args[0], ast.Set)):
            values = {
                element.value for element in value.args[0].elts
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            }
            if len(values) == len(value.args[0].elts):
                return frozenset(values)
    raise AssertionError(f"{path}:{name} is not a literal frozenset")


def test_prepare_search_backend_allowlists_stay_in_sync():
    root = Path(__file__).resolve().parents[1]
    adapter_path = root / "src" / "docich" / "adapters" / "new_corner_program.py"
    collector_path = root / "ops" / "vm_actions" / "collect_diagnostics.py"
    health_path = root / "ops" / "vm_actions" / "corner_health.py"
    if not all(path.is_file() for path in (adapter_path, collector_path, health_path)):
        pytest.skip("minimal docker image does not contain the full operations source tree")

    adapter = _literal_frozenset(adapter_path, "PREPARE_SEARCH_BACKENDS")
    collector = _literal_frozenset(collector_path, "NEW_CORNER_PREPARE_SEARCH_BACKENDS")
    health = _literal_frozenset(health_path, "NEW_CORNER_PREPARE_SEARCH_BACKENDS")

    assert adapter == w.SEARCH_BACKENDS
    assert collector == w.SEARCH_BACKENDS
    assert health == w.SEARCH_BACKENDS


def test_arxiv_child_uses_fixed_mode_and_credential_free_env(monkeypatch):
    seen = fixture_process(monkeypatch, payload={"urls": []})
    assert w.search_public_with_status(
        "site:arxiv.org/abs quantum research", 3,
        env={w.SEARCH_BACKEND_CHAIN_ENV: "arxiv"}, allow_arxiv=True,
    ) == ([], "ok")
    argv, kwargs = seen[0]
    assert argv[4] == "--search-arxiv"
    assert set(kwargs["env"]) == {"PATH", "LANG", "LC_ALL"}


def test_arxiv_child_launch_observes_fixed_request_interval(monkeypatch):
    seen = fixture_process(monkeypatch, payload={"urls": []})
    monkeypatch.setattr(w, "ARXIV_MIN_REQUEST_INTERVAL", 0.05)
    monkeypatch.setattr(w, "_ARXIV_LAST_REQUEST_AT", time.monotonic())
    urls, status = w._search_backend_once("arxiv", "site:arxiv.org/abs quantum research", 2.0, env={})
    assert (urls, status) == ([], "ok")
    assert 1.9 < float(seen[0][0][-1]) < 2.0


def test_arxiv_child_launch_fail_closed_when_interval_exceeds_budget(monkeypatch):
    seen = fixture_process(monkeypatch, payload={"urls": []})
    monkeypatch.setattr(w, "_ARXIV_LAST_REQUEST_AT", time.monotonic())
    assert w._search_backend_once("arxiv", "site:arxiv.org/abs quantum research", 0.1, env={}) == (
        [], "search_rate_limited"
    )
    assert seen == []



def test_arxiv_child_launch_fail_fast_when_rate_wait_leaves_no_start_budget(monkeypatch):
    seen = fixture_process(monkeypatch, payload={"urls": []})
    monkeypatch.setattr(w, "ARXIV_MIN_REQUEST_INTERVAL", 0.26)
    last_request = time.monotonic()
    monkeypatch.setattr(w, "_ARXIV_LAST_REQUEST_AT", last_request)
    assert w._search_backend_once("arxiv", "site:arxiv.org/abs quantum research", 0.3, env={}) == (
        [], "search_rate_limited"
    )
    assert seen == []
    assert w._ARXIV_LAST_REQUEST_AT == last_request
