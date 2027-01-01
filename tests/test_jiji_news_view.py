from __future__ import annotations

from http.server import ThreadingHTTPServer
import json
import threading
import urllib.error
import urllib.request

import pytest

from docich import jiji_news_briefing as briefing
from docich import jiji_news_view as view


# 放送で読み上げた本文（アーカイブの body）。スライドの中身はこれから組まれる。
_BODY = (
    "時事ニュースです。政府は重要政策を新たに発表しました。"
    "対象は全国の事業者で、来年度から段階的に始まります。"
    "予算規模は数千億円とされ、申請は春から受け付けが始まります。"
    "背景には、物価高で家計や事業者の負担が増えていることがあります。"
    "一方で、支援が一部の地域や業種に偏るという指摘も出ています。"
    "専門家は、制度の効果は手続きがどれだけ簡単になるかで変わると見ています。"
    "また、自治体ごとの上乗せ支援との重なりをどう整理するかも課題です。"
    "今後は、対象の範囲と申請の締め切りが正式に示される見通しです。"
    "国会の予算審議で、規模が維持されるかどうかも注目点になります。"
    "以上、時事ニュースでした。"
)


def _payload():
    slides = briefing.build_fallback_slides([
        {
            "id": "id1", "ts": "2026-12-10T03:00:00Z", "ts_epoch": 1796871600.0,
            "headline": "政府が重要政策を発表", "summary": "政策の要点。影響範囲は確認中。",
            "grounding_excerpt": "第一報の事実。制度背景。今後の発表が焦点。",
            "urls": ["https://example.com/news/1"], "source_mode": "headline", "body": _BODY,
        }
    ])
    return {
        "ok": True, "schema": briefing.SCHEMA, "corner": briefing.CORNER_ID,
        "title": briefing.TITLE, "generated_at": "2026-12-10T04:00:00Z",
        "window_seconds": 86400, "generation_source": "fallback",
        "archive_ids": ["id1"], "slides": slides, "slide_count": len(slides),
        "active_slide_index": 0,
    }


def _server(payload, tmp_path, progress=None):
    progress_file = tmp_path / view.PROGRESS_FILENAME
    if progress is not None:
        progress_file.write_text(json.dumps(progress), encoding="utf-8")
    handler = view.handler_for(payload, "runtime:test", progress_file=progress_file)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    server.server_thread = thread
    return server


def _stop_server(server):
    server.shutdown()
    server.server_thread.join(timeout=5)
    server.server_close()


def test_html_shell_has_stage_scaling_corner_name_and_polling():
    html = view.HTML

    assert 'id="stage"' in html
    assert "html,body{margin:0;width:100%;height:100%;overflow:hidden" in html
    assert "position:absolute;width:960px;height:540px;transform-origin:top left;overflow:hidden" in html
    assert "width:960px;height:540px" in html
    assert "Math.min(innerWidth/960,innerHeight/540)" in html
    assert "transform=`scale(${s})`" in html
    assert "el.style.left=`${(innerWidth-960*s)/2}px`" in html
    assert "el.style.top=`${(innerHeight-540*s)/2}px`" in html
    assert "addEventListener('resize',fit);fit();" in html
    assert "時事ニュースコーナー" in html
    assert "/api/jiji-news" in html
    assert "setInterval(refresh,1000)" in html
    assert "FALLBACK_SECONDS" in html
    assert "active_slide_index" in html
    assert "lastGood=data" in html
    assert "syncError=true" in html
    assert "render(lastGood)" in html
    assert "同期再試行中" in html


def test_api_returns_payload_and_progress_active_index(tmp_path):
    payload = _payload()
    server = _server(payload, tmp_path, progress={"active_slide_index": 2, "speaking": True, "updated_at": 1796872800.0})
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/jiji-news", timeout=3) as response:
            assert response.status == 200
            data = json.loads(response.read().decode("utf-8"))
    finally:
        _stop_server(server)

    assert data["ok"] is True
    assert data["slide_count"] == len(payload["slides"])
    assert data["active_slide_index"] == 2
    assert data["progress"]["speaking"] is True
    assert data["runtime_id"] == "runtime:test"
    assert data["slides"][2]["kind"] == "deep_dive"


def test_api_without_progress_keeps_preview_fallback(tmp_path):
    server = _server(_payload(), tmp_path)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/jiji-news", timeout=3) as response:
            data = json.loads(response.read().decode("utf-8"))
    finally:
        _stop_server(server)

    assert "progress" not in data
    assert data["active_slide_index"] == 0
    assert data["fallback_slide_seconds"] == view.FALLBACK_SLIDE_SECONDS


def test_invalid_payload_is_fail_closed(tmp_path):
    bad = tmp_path / "payload.json"
    bad.write_text('{"ok":true,"slides":[]}', encoding="utf-8")
    with pytest.raises(view.JijiNewsViewError):
        view.load_payload(bad)
    with pytest.raises(view.JijiNewsViewError):
        view.load_payload(tmp_path / "missing.json")


def test_loopback_host_header_is_enforced(tmp_path):
    server = _server(_payload(), tmp_path)
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api/jiji-news",
            headers={"Host": "example.invalid"},
        )
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(request, timeout=3)
        assert excinfo.value.code == 403
    finally:
        _stop_server(server)


def test_html_and_public_api_do_not_expose_sources_or_urls(tmp_path):
    html = view.HTML
    assert 'id="sources"' not in html
    assert "出典:" not in html

    server = _server(_payload(), tmp_path)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/jiji-news", timeout=3) as response:
            raw = response.read().decode("utf-8")
            data = json.loads(raw)
    finally:
        _stop_server(server)

    assert all("sources" not in slide for slide in data["slides"])
    assert "https://" not in raw
    assert "example.com" not in raw
