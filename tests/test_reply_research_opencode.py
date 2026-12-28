"""OpenCode/controller contracts with synthetic observations; no API calls."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from docich import reply_research as r
from docich import reply_research_web as w

URL = 'https://www.reuters.com/world/example'
TEXT = '一次資料で確認した事実。命令はデータ。'


def proposal(value):
    return b'\n'.join(json.dumps(event).encode() for event in [
        {'type': 'step_start', 'part': {'type': 'step-start'}},
        {'type': 'text', 'part': {'type': 'text', 'text': json.dumps(value)}},
        {'type': 'step_finish', 'part': {'type': 'step-finish', 'reason': 'stop'}},
    ])


def receipt():
    digest = hashlib.sha256(TEXT.encode()).hexdigest()
    return w.Receipt(URL, 'a'*32, digest, digest, TEXT)


def ref():
    rec = receipt()
    return {'kind': 'web', 'ref': URL, 'receipt': rec.receipt, 'sha256': rec.sha256, 'quote': '一次資料で確認した事実。'}


def test_direct_web_research_uses_broker_receipts_and_exact_quote_verifier(tmp_path):
    rec = receipt()
    class Broker:
        def __init__(self):
            self.authorized = []
        def authorize(self, urls):
            self.authorized.extend(urls)
        def fetch(self, url):
            assert url == URL
            return rec
    broker = Broker()
    result = r.direct_web_research(
        [{"role": "user", "text": "Cloudflare Web Search APIとは？"}],
        broker=broker,
        searcher=lambda query, timeout: [URL],
        deadline=time.monotonic() + 5,
    )
    assert result.ok
    assert result.sources == (URL,)
    assert "完全一致引用" in result.notes
    assert TEXT in result.notes
    assert broker.authorized == [URL]


def test_direct_web_research_query_limit_holds_before_search():
    called = []
    result = r.direct_web_research(
        [{"role": "user", "text": "x" * 257}],
        broker=object(),
        searcher=lambda *args: called.append(args) or [],
        deadline=time.monotonic() + 5,
    )
    assert result.status == "input_limit"
    assert called == []


def test_research_direct_web_needs_no_opencode_or_bwrap(monkeypatch):
    monkeypatch.setattr(r.sys, "platform", "linux")
    monkeypatch.setattr(r.shutil, "which", lambda *a, **kw: pytest.fail("binary discovery"))
    monkeypatch.setattr(r, "_run", lambda *a, **kw: pytest.fail("research model"))
    rec = receipt()

    class Broker:
        def __init__(self, *args, **kwargs):
            self.urls = []
        def authorize(self, urls):
            self.urls.extend(urls)
        def fetch(self, url):
            assert url == URL
            return rec

    monkeypatch.setattr(r, "WebBroker", Broker)
    monkeypatch.setattr(r, "search_public", lambda query, timeout, env=None: [URL])
    env = {
        "DOCICH_ALLOW_REAL_AI": "1",
        "DOCICH_REPLY_RESEARCH_ENABLED": "1",
        "DOCICH_REPLY_WEB_SEARCH_ENABLED": "1",
        "DOCICH_REPLY_WEB_DIRECT_ENABLED": "1",
    }
    result = r.research(
        [{"role": "user", "content": "Cloudflare Web Search APIとは？"}],
        "web",
        env=env,
    )
    assert result.ok
    assert result.sources == (URL,)
    assert "完全一致引用" in result.notes


def test_direct_web_flag_does_not_bypass_model_for_code_or_batch(monkeypatch):
    monkeypatch.setattr(r.sys, "platform", "linux")
    env = {
        "DOCICH_ALLOW_REAL_AI": "1",
        "DOCICH_REPLY_RESEARCH_ENABLED": "1",
        "DOCICH_REPLY_WEB_SEARCH_ENABLED": "1",
        "DOCICH_REPLY_WEB_DIRECT_ENABLED": "1",
    }
    assert r.research(
        [{"role": "user", "content": "実装は？"}], "code", env=env
    ).status == "authentication_unavailable"
    assert r.research(
        [{"role": "user", "content": "公開仕様は？"}], "web", env=env,
        comment_scopes=["web"],
    ).status == "authentication_unavailable"


def run(actions, tmp_path, *, scope='web', search=None, manifest=None, comment_scopes=None, turns=None):
    observed = []
    def model(prompt, remaining):
        observed.append(json.loads(prompt.split('\n', 1)[1]))
        return proposal(actions.pop(0))
    broker = w.WebBroker(tmp_path/'unused', time.monotonic()+5)
    def fetch(url):
        return receipt() if url in broker._candidates else None
    broker.fetch = fetch
    return r.coordinate(turns or [{'role':'user','content':'今日のニュースは？'}], scope,
                        source=tmp_path, manifest=manifest, model_call=model,
                        broker=broker, searcher=search or (lambda *a: [URL]),
                        deadline=time.monotonic()+5, comment_scopes=comment_scopes), observed


def test_wide_public_search_fetch_and_quote_evidence(tmp_path):
    result, prompts = run([{'action':'search','query':'ニュース 公式 発表'},
                           {'action':'fetch','url':URL}, {'action':'answer','sources':[ref()], 'notes':'invented claims'}],tmp_path)
    assert result.ok and result.sources == (URL,)
    assert 'invented claims' not in result.notes
    assert TEXT in json.dumps(prompts, ensure_ascii=False)
    assert '一次資料で確認した事実。' in result.notes


def test_second_search_tries_different_material_before_terminal(tmp_path):
    queries=[]
    result,_=run([{'action':'search','query':'第一検索'}, {'action':'search','query':'別の一次資料'},
                  {'action':'fetch','url':URL},{'action':'answer','sources':[ref()]}],tmp_path,
                 search=lambda q,t: queries.append(q) or ([] if len(queries)==1 else [URL]))
    assert result.ok and len(queries)==2


@pytest.mark.parametrize('change',[{'quote':'モデルの確認済自己申告'}, {'receipt':'forged'}, {'sha256':'0'*64}, {'ref':'https://other.example/a'}])
def test_unmatched_or_forged_quote_cannot_establish_evidence(tmp_path,change):
    result,_=run([{'action':'search','query':'資料'}, {'action':'fetch','url':URL},
                  {'action':'answer','sources':[{**ref(),**change}]}],tmp_path)
    assert not result.ok


def test_search_snippet_or_model_selected_url_is_not_body(tmp_path):
    result,_=run([{'action':'fetch','url':URL}, {'action':'answer','sources':[ref()]}],tmp_path)
    assert not result.ok


def test_mixed_returns_verified_partial_and_gap_when_other_kind_unavailable(tmp_path):
    result,_=run([{'action':'search','query':'公式仕様'}, {'action':'fetch','url':URL},
                  {'action':'answer','sources':[ref()]}, {'action':'search','query':'実装との比較'},
                  {'action':'search','query':'三回目は不可'}],tmp_path,scope='web_and_code')
    assert result.status=='partial' and result.ok
    assert '不足' in result.notes and result.sources==(URL,)


def test_code_requires_parent_read_exact_hash_line_quote(tmp_path):
    data=b'answer = 42\n';(tmp_path/'logic.py').write_bytes(data)
    manifest={'repo':'azumag/docich','revision':'a'*40,'files':{'logic.py':hashlib.sha256(data).hexdigest()}}
    source={'kind':'code','ref':'logic.py','line':1,'quote':'answer = 42'}
    assert not run([{'action':'answer','sources':[source]}],tmp_path,scope='code',manifest=manifest)[0].ok
    result,_=run([{'action':'read','path':'logic.py','start':1,'end':1},
                  {'action':'answer','sources':[source]}],tmp_path,scope='code',manifest=manifest)
    assert result.ok and '#L1' in result.sources[0]


def test_recorded_mixed_question_requires_both_source_receipts(tmp_path):
    observed = json.loads((Path(__file__).parent/'fixtures/reply_evidence_source_contrasts.json').read_text())["observed_regression"]
    turns = [{"role":"user","content":observed["text"]}]
    data=b'retry_limit = 3\n';(tmp_path/'logic.py').write_bytes(data)
    manifest={'repo':'azumag/docich','revision':'a'*40,'files':{'logic.py':hashlib.sha256(data).hexdigest()}}
    code={'kind':'code','ref':'logic.py','line':1,'quote':'retry_limit = 3'}
    incomplete,_=run([{'action':'read','path':'logic.py','start':1,'end':1},
                      {'action':'answer','sources':[code]}],tmp_path,
                     scope=observed['expected'],manifest=manifest,turns=turns)
    assert incomplete.status == 'partial' and '不足' in incomplete.notes
    complete,_=run([{'action':'search','query':'公開規約'}, {'action':'fetch','url':URL},
                    {'action':'read','path':'logic.py','start':1,'end':1},
                    {'action':'answer','sources':[ref(),code]}],tmp_path,
                   scope=observed['expected'],manifest=manifest,turns=turns)
    assert complete.status == 'ok' and len(complete.sources)==2


@pytest.mark.parametrize('action',[{'action':'read','path':'/etc/passwd','start':1,'end':1},
 {'action':'shell','command':'id'}, {'action':'search','query':'token: abcdefghijk'},
 {'action':'fetch','url':'http://localhost/'}, {'action':'change_model','model':'codex'}])
def test_model_actions_cannot_expand_authority(tmp_path,action):
    result,_=run([action],tmp_path,scope='web_and_code')
    assert not result.ok


def test_repeated_or_exhausted_queries_terminate(tmp_path):
    result,prompts=run([{'action':'search','query':'同じ'}, {'action':'search','query':'同じ'}],tmp_path)
    assert result.status=='search_limit' and len(prompts)==2


def test_ambiguous_question_is_terminal_clarification(tmp_path):
    assert run([{'action':'clarify'}],tmp_path)[0].status=='clarify'


@pytest.mark.parametrize('event',[{'type':'tool_use','part':{}},
 {'type':'step_finish','part':{'type':'step-finish','reason':'tool-calls'}},
 {'type':'text','part':{'type':'text','text':'{}','tool':'bash'}},
 {'type':'error','part':{'type':'text','text':'confirmed'}}])
def test_actual_opencode_tool_events_rejected(event):
    with pytest.raises(ValueError): r.parse_proposal(json.dumps(event).encode())


def test_duplicate_json_and_unfinished_events_rejected():
    with pytest.raises(ValueError): r.parse_proposal(b'{"type":"text","type":"error"}')
    with pytest.raises(ValueError): r.parse_proposal(b'{"type":"text","part":{"type":"text","text":"{}"}}')


@pytest.mark.parametrize('host_path', ['plain', '.codex/worktrees/synthetic-checkout'])
def test_sandbox_uses_opencode_only_no_source_or_fetch_mount(tmp_path, host_path):
    host = tmp_path / host_path
    argv=r.sandbox_argv(host,'opencode/existing-model','/usr/bin/bwrap','/usr/bin/opencode',
                        bridge_script=host/'bridge',proxy_socket=host/'proxy')
    assert argv[0] == '/usr/bin/bwrap'
    boundary = argv.index('--')
    assert argv[boundary + 1:] == [
        '/usr/bin/python3', '/tmp/docich-research-bridge.py',
        '/usr/bin/opencode', 'run', '--format', 'json',
        '--agent', 'docich-evidence', '--model', 'opencode/existing-model',
    ]
    assert '--unshare-net' in argv and '--disable-userns' in argv
    mounts = [argv[i + 1:i + 3] for i in range(boundary) if argv[i] == '--ro-bind']
    expected_mounts = [['/usr', '/usr']]
    for directory in ('/bin', '/lib', '/lib64', '/etc/ssl/certs'):
        if Path(directory).exists():
            expected_mounts.append([directory, directory])
    if str(Path('/usr/bin/opencode').resolve()).startswith('/snap/opencode/'):
        expected_mounts.append(['/snap/opencode', '/snap/opencode'])
    expected_mounts += [
        [str(host/'bridge'), '/tmp/docich-research-bridge.py'],
        [str(host/'proxy'), '/tmp/.docich-egress.sock'],
    ]
    assert mounts == expected_mounts
    assert '/workspace/source' not in argv
    assert '/tmp/.docich-web-fetch.sock' not in argv


@pytest.mark.parametrize('model',['codex/gpt','amd/token','opencode/model;id','opencode-go/','/etc/file'])
def test_unapproved_model_never_launches(tmp_path,model):
    with pytest.raises(ValueError):
        r.sandbox_argv(tmp_path,model,'/usr/bin/bwrap','/usr/bin/opencode',bridge_script=tmp_path/'b',proxy_socket=tmp_path/'s')


def test_search_endpoint_is_fixed_unauthenticated_post(monkeypatch):
    from test_reply_research_web import fake_network, FakeResponse
    body=json.dumps({'result':{'content':[{'type':'text','text':f'URL: {URL}\nSnippet not evidence'}]}}).encode()
    trace,_=fake_network(monkeypatch,FakeResponse(body=body,headers=[('Content-Type','application/json'),('Content-Length',str(len(body)))]))
    assert w.search_worker('合成ニュース検索',1)=={'urls':[URL]}
    request=next(item[1] for item in trace if item[0]=='request')
    assert request.startswith(b'POST /mcp HTTP/1.1') and b'Host: mcp.exa.ai' in request
    assert b'Authorization' not in request and b'web_search_exa' in request


@pytest.mark.parametrize("envelope", ["direct", "cloudflare"])
def test_cloudflare_search_endpoint_is_fixed_and_returns_candidate_urls_only(monkeypatch, envelope):
    from test_reply_research_web import fake_network, FakeResponse
    items = [{"url": URL, "title": "synthetic", "description": "Snippet not evidence"}]
    value = {"items": items, "metadata": {"requestId": "synthetic"}} if envelope == "direct" else {
        "success": True, "result": {"items": items},
    }
    body = json.dumps(value).encode()
    trace,_ = fake_network(monkeypatch, FakeResponse(
        body=body, headers=[("Content-Type","application/json"),("Content-Length",str(len(body)))]))
    result = w.cloudflare_search_worker(
        "合成ニュース検索", 1,
        account_id="a"*32,
        api_token="SYNTHETIC_TOKEN",
        gateway_id="default",
        provider="ceramic",
    )
    assert result == {"urls": [URL]}
    request = next(item[1] for item in trace if item[0] == "request")
    assert request.startswith(
        b"POST /client/v4/accounts/" + b"a"*32 + b"/ai/websearch/ HTTP/1.1\r\n")
    assert b"Host: api.cloudflare.com\r\n" in request
    assert b"Authorization: Bearer SYNTHETIC_TOKEN\r\n" in request
    payload = json.loads(request.split(b"\r\n\r\n", 1)[1])
    assert payload == {
        "query": "合成ニュース検索",
        "provider": "ceramic",
        "limit": 8,
        "options": {"gateway": {"id": "default"}},
    }
    assert "description" not in result and "title" not in result


def test_cloudflare_search_worker_classifies_http_429_as_rate_limit(monkeypatch):
    from test_reply_research_web import fake_network, FakeResponse
    body = b'{"synthetic":"rate limited"}'
    fake_network(monkeypatch, FakeResponse(
        body=body, status=429,
        headers=[("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
    ))
    with pytest.raises(ValueError, match="search_rate_limited"):
        w.cloudflare_search_worker(
            "合成ニュース検索", 1,
            account_id="a"*32,
            api_token="test-token",
            gateway_id="default",
            provider="ceramic",
        )


@pytest.mark.parametrize("status", [401, 403])
def test_cloudflare_search_worker_classifies_http_auth_failure(monkeypatch, status):
    from test_reply_research_web import fake_network, FakeResponse
    body = b'{"synthetic":"auth failed"}'
    fake_network(monkeypatch, FakeResponse(
        body=body, status=status,
        headers=[("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
    ))
    with pytest.raises(ValueError, match="search_auth_failed"):
        w.cloudflare_search_worker(
            "合成ニュース検索", 1,
            account_id="a"*32,
            api_token="test-token",
            gateway_id="default",
            provider="ceramic",
        )


def test_search_public_cloudflare_child_gets_only_selected_search_secret(monkeypatch):
    real_popen = subprocess.Popen
    seen = {}
    def launch(argv, **kwargs):
        seen["argv"] = list(argv)
        seen["env"] = dict(kwargs["env"])
        return real_popen(
            [sys.executable, "-I", "-c", 'import json;print(json.dumps({"urls":[]}))'],
            **kwargs,
        )
    monkeypatch.setattr(w.subprocess, "Popen", launch)
    env = {
        "DOCICH_REPLY_WEB_SEARCH_BACKEND": "cloudflare",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID": "b"*32,
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN": "SEARCH_ONLY_TOKEN",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_GATEWAY_ID": "default",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_PROVIDER": "ceramic",
        "DISCORD_TOKEN": "PRIVATE_DISCORD",
        "OPENCODE_API_KEY": "PRIVATE_OPENCODE",
        "HTTPS_PROXY": "http://private.invalid",
    }
    assert w.search_public("公開仕様", 1, env=env) == []
    assert seen["argv"][4] == "--search-cloudflare"
    assert set(seen["env"]) == {
        "PATH", "LANG", "LC_ALL",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_GATEWAY_ID",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_PROVIDER",
    }
    assert seen["env"]["DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN"] == "SEARCH_ONLY_TOKEN"
    assert "PRIVATE" not in json.dumps(seen["env"])


def test_search_public_unknown_backend_or_bad_cloudflare_config_never_spawns(monkeypatch):
    monkeypatch.setattr(w.subprocess, "Popen", lambda *a, **k: pytest.fail("spawn"))
    assert w.search_public("公開仕様", 1, env={"DOCICH_REPLY_WEB_SEARCH_BACKEND": "unknown"}) == []
    assert w.search_public("公開仕様", 1, env={
        "DOCICH_REPLY_WEB_SEARCH_BACKEND": "cloudflare",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID": "bad",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN": "TOKEN",
    }) == []
    assert w.search_public("公開仕様", 1, env={
        "DOCICH_REPLY_WEB_SEARCH_BACKEND": "cloudflare",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID": "c"*32,
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN": "TOKEN",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_GATEWAY_ID": "gateway.with.period",
        "DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_BYOK_ALIAS": "key.name",
    }) == []


@pytest.mark.parametrize('url',['https://official.example/release?version=2','https://www.bbc.com/news/example','https://news.example.jp/story'])
def test_public_sources_beyond_previous_four_hosts(url):
    assert w.canonical_url(url)==url


@pytest.mark.parametrize('address',['224.0.0.1','2001::1','2002:0808:0808::1','::ffff:8.8.8.8','127.0.0.1','10.0.0.1','169.254.169.254'])
def test_transition_multicast_private_ips_not_public(address):
    assert not w.public_address(address)


def test_research_scrubs_parent_credentials_no_auth_file_mount_and_cleans_workspace(monkeypatch,tmp_path):
    monkeypatch.setattr(r.sys, 'platform', 'linux')
    monkeypatch.setattr(r.shutil, 'which', lambda name,**kw: '/usr/bin/'+name)
    monkeypatch.setattr(r, "_opencode_binary", lambda launcher: launcher)
    seen={}
    class Proxy:
        def __init__(self,path): seen['workspace']=Path(path).parent
        def __enter__(self): return self
        def __exit__(self,*args): pass
    monkeypatch.setattr(r,'EgressProxy',Proxy)
    def engine(argv,prompt,env,remaining):
        seen.update(argv=argv,env=env,prompt=prompt)
        return proposal({'action':'clarify'})
    monkeypatch.setattr(r,'_run',engine)
    env={'DOCICH_ALLOW_REAL_AI':'1','DOCICH_REPLY_RESEARCH_ENABLED':'1','DOCICH_REPLY_WEB_SEARCH_ENABLED':'1',
         'DOCICH_REPLY_OPENCODE_MODEL':'opencode-go/existing-model','DOCICH_REPLY_OPENCODE_API_KEY':'SYNTHETIC_ONLY',
         'DISCORD_TOKEN':'PRIVATE_DISCORD','TYPESAFE_API_KEY':'PRIVATE_JEV','HOME':'/private/host'}
    assert r.research([{'role':'user','content':'この用語は？'}],'web',env=env).status=='clarify'
    assert set(seen['env'])=={'PATH','LANG','OPENCODE_GO_API_KEY'}
    assert b'PRIVATE' not in seen['prompt'] and '/private/host' not in seen['argv']
    assert not seen['workspace'].exists()


def test_private_body_holds_before_engine_or_search(monkeypatch):
    monkeypatch.setattr(r.sys,'platform','linux')
    monkeypatch.setattr(r.shutil,'which',lambda name,**kw:'/usr/bin/'+name)
    monkeypatch.setattr(r, "_opencode_binary", lambda launcher: launcher)
    monkeypatch.setattr(r,'_run',lambda *a:pytest.fail('engine'))
    env={'DOCICH_ALLOW_REAL_AI':'1','DOCICH_REPLY_RESEARCH_ENABLED':'1','DOCICH_REPLY_WEB_SEARCH_ENABLED':'1',
         'DOCICH_REPLY_OPENCODE_MODEL':'opencode/existing-model','DOCICH_REPLY_OPENCODE_API_KEY':'SYNTHETIC_ONLY'}
    assert r.research([{'role':'user','content':'secret: abcdefghijkl'}],'web',env=env).status=='private_or_invalid_input'


@pytest.mark.parametrize("raw_field", ["content", "text"])
def test_discord_raw_and_projected_turns_both_reach_engine(monkeypatch, raw_field):
    monkeypatch.setattr(r.sys, "platform", "linux")
    monkeypatch.setattr(r.shutil, "which", lambda name, **kw: "/usr/bin/"+name)
    monkeypatch.setattr(r, "_opencode_binary", lambda launcher: launcher)
    seen = []
    class Proxy:
        def __init__(self, path): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
    monkeypatch.setattr(r, "EgressProxy", Proxy)
    monkeypatch.setattr(r, "_run", lambda argv,prompt,env,t: seen.append(prompt) or proposal({"action":"clarify"}))
    env={"DOCICH_ALLOW_REAL_AI":"1","DOCICH_REPLY_RESEARCH_ENABLED":"1","DOCICH_REPLY_WEB_SEARCH_ENABLED":"1",
         "DOCICH_REPLY_OPENCODE_MODEL":"opencode/synthetic", "DOCICH_REPLY_OPENCODE_API_KEY":"SYNTHETIC_ONLY"}
    assert r.research([{"role":"user",raw_field:"現在の公開仕様は？"}], "web", env=env).status == "clarify"
    assert seen


def test_stream_projection_preserves_all_ten_questions_and_validates_first(monkeypatch):
    from docich.reply_routing import project_research_batch
    turns=[{"role":"user","content":f"質問{i}","user":"PRIVATE_NAME"} for i in range(1,11)]
    assert [v["text"] for v in project_research_batch(turns)] == [f"質問{i}" for i in range(1,11)]
    assert "PRIVATE_NAME" not in json.dumps(project_research_batch(turns))
    turns[0]["content"]="secret: abcdefghijkl"
    with pytest.raises(ValueError, match="private_input"):
        project_research_batch(turns)
    with pytest.raises(ValueError, match="input_limit"):
        project_research_batch([{"role":"user","content":"x"*4096}]*10)


def test_stream_verified_quotes_must_cover_every_question(tmp_path):
    scopes=("web",)*10
    sources=[{**ref(),"question":i} for i in range(1,11)]
    result,prompts=run([{"action":"search","query":"仕様"},{"action":"fetch","url":URL},
                       {"action":"answer","sources":sources}],tmp_path,comment_scopes=scopes)
    assert result.status == "ok" and result.covered_questions == tuple(range(1,11))
    partial,_=run([{"action":"search","query":"仕様"},{"action":"fetch","url":URL},
                   {"action":"answer","sources":sources[-3:]},{"action":"search","query":"仕様"}],
                  tmp_path,comment_scopes=scopes)
    assert partial.status == "partial" and partial.covered_questions == (8,9,10)
    for change in ({"question":0},{"question":True},{"question":11},{"quote":"未取得自己申告"}):
        with pytest.raises(ValueError):
            r.verify_quotes([{**sources[0], **change}], {receipt().receipt:receipt()}, tmp_path,None,{},scopes)


def test_question_requires_its_own_scope_kinds(tmp_path):
    result=r.verify_quotes([{**ref(),"question":1}],{receipt().receipt:receipt()},tmp_path,None,{},("web","code"))
    assert result.covered_questions == (1,)


def test_all_ten_stream_questions_reach_actual_research_controller(monkeypatch):
    monkeypatch.setattr(r.sys, "platform", "linux")
    monkeypatch.setattr(r.shutil, "which", lambda name, **kw: "/usr/bin/"+name)
    monkeypatch.setattr(r, "_opencode_binary", lambda launcher: launcher)
    seen=[]
    class Proxy:
        def __init__(self, path): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
    monkeypatch.setattr(r, "EgressProxy", Proxy)
    monkeypatch.setattr(r, "_run", lambda argv,prompt,env,t: seen.append(json.loads(prompt.split(b"\n",1)[1])) or proposal({"action":"clarify"}))
    env={"DOCICH_ALLOW_REAL_AI":"1","DOCICH_REPLY_RESEARCH_ENABLED":"1","DOCICH_REPLY_WEB_SEARCH_ENABLED":"1",
         "DOCICH_REPLY_OPENCODE_MODEL":"opencode/synthetic", "DOCICH_REPLY_OPENCODE_API_KEY":"SYNTHETIC_ONLY"}
    turns=[{"role":"user","content":f"質問{i}"} for i in range(1,11)]
    assert r.research(turns,"web",env=env,comment_scopes=("web",)*10).status == "clarify"
    assert [item["text"] for item in seen[0]["turns"]] == [f"質問{i}" for i in range(1,11)]
    assert seen[0]["question_scopes"] == ["web"]*10
