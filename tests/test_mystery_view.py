"""Offline view tests for the mystery case board (#684)."""
from __future__ import annotations

from pathlib import Path
import sys
import threading
import urllib.error
import urllib.request
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import mystery_view
from docich.mystery_case import generate, reveal
from docich.mystery_view import (
    DEFAULT_PORT,
    MAX_PAYLOAD_BYTES,
    MysteryViewError,
    PAYLOAD_FILENAME,
    handler_for,
    payload_path,
    read_payload,
    write_payload,
)


def _payload(tmp_path, *, revealed=False):
    case = generate(31)
    return {
        "schema": "mystery-view",
        "version": 1,
        "runtime_id": "g4-a1b2c3d4",
        "generation": 4,
        "phase": "reveal" if revealed else "intro",
        "case": mystery_view_public_board(case, revealed),
        "poll": {"question": "次に調べる場所は？", "status": "solo", "choices": [
            {"label": "書斎", "value": "study", "votes": 3, "winner": True}]},
        "prediction": {"status": "resolved", "resolved": True, "hit": True},
        "reveal_step": 2,
        "updated_at": 12345,
    }


def mystery_view_public_board(case, revealed):
    from docich.mystery_case import public_board

    return public_board(case, revealed=reveal(case) if revealed else None)


def test_payload_roundtrip_and_fail_soft_reads(tmp_path):
    path = payload_path(tmp_path)
    assert read_payload(path) is None  # absent → preparing board, not an error
    payload = _payload(tmp_path)
    write_payload(path, payload)
    assert read_payload(path) == payload

    path.write_text('{"schema": "other"}', encoding="utf-8")
    assert read_payload(path) is None
    path.write_text("not json", encoding="utf-8")
    assert read_payload(path) is None
    path.write_text('{"schema": "mystery-view", "phase": "weird", "case": {}}',
                    encoding="utf-8")
    assert read_payload(path) is None
    path.write_text('x' * (MAX_PAYLOAD_BYTES + 1), encoding="utf-8")
    assert read_payload(path) is None

    big = dict(payload)
    big["case"] = {"commitment": "x" * 64, "filler": "y" * (MAX_PAYLOAD_BYTES + 1)}
    with pytest.raises(MysteryViewError):
        write_payload(path, big)
    # The failed write left the previous payload untouched (atomic replace).
    assert read_payload(path) is None or read_payload(path) == payload


def test_handler_serves_html_and_the_generation_bound_payload(tmp_path):
    path = payload_path(tmp_path)
    write_payload(path, _payload(tmp_path))
    Handler = handler_for(path, "g4-a1b2c3d4", generation=4, lease_id=str(uuid.uuid4()))

    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05},
                              daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
            html = response.read().decode("utf-8")
        assert 'lang="ja"' in html and 'translate="no"' in html
        assert 'content="notranslate"' in html

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/mystery", timeout=5) as response:
            import json
            data = json.loads(response.read().decode("utf-8"))
        assert data["ok"] is True
        assert data["runtime_id"] == "g4-a1b2c3d4"
        assert data["generation"] == 4
        assert data["case"]["commitment"]
        assert "reveal" not in data["case"]

        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/mystery")
        req.add_header("Host", "evil.example:1")
        try:
            urllib.request.urlopen(req, timeout=5)
            raised = False
        except urllib.error.HTTPError as exc:
            raised = exc.code == 403
        assert raised

        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/nope", timeout=5)
            raised = False
        except urllib.error.HTTPError as exc:
            raised = exc.code == 404
        assert raised
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_payload_absent_reports_preparing_not_an_error(tmp_path):
    """The readiness contract: the server answers with its identity even when
    the corner has not published the first case yet (the production first
    fire failed exactly here — 503/ok:false timed out the GameSwitch gate)."""
    Handler = handler_for(payload_path(tmp_path), "g4-x")
    import json
    import socket
    from http.server import ThreadingHTTPServer

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05},
                              daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/mystery", timeout=5) as response:
            assert response.status == 200
            data = json.loads(response.read().decode("utf-8"))
        assert data["ok"] is True
        assert data["case"] is None and data["reason"] == "case-unavailable"
        assert data["runtime_id"] == "g4-x"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_handler_identity_arguments_are_validated(tmp_path):
    with pytest.raises(MysteryViewError):
        handler_for(payload_path(tmp_path), "bad id!")
    with pytest.raises(MysteryViewError):
        handler_for(payload_path(tmp_path), "g4-x", generation=0)
    with pytest.raises(MysteryViewError):
        handler_for(payload_path(tmp_path), "g4-x", lease_id="not-a-uuid")


def test_default_port_is_the_reserved_mystery_port():
    # 8803-8806 are taken by weather/tsuitate/yoso/doushi.
    assert DEFAULT_PORT == 8807


def test_board_has_the_deduction_and_reveal_panels():
    """#2757: the board grew a cross-reference panel and an explained reveal."""
    html = mystery_view.HTML
    for marker in ('id="matrix"', 'id="revealboard"', 'id="mrooms"', 'id="msusp"',
                   'id="rv-verdict"', 'id="rv-story"', 'id="rv-motive"',
                   'id="rv-reason"', "reveal_step", "deductionHint",
                   "time_shift", "slip_of_tongue", "frame_swap", "two_factor"):
        assert marker in html
    # The view still speaks only Japanese-localised, non-translating markup.
    assert 'lang="ja"' in html and 'translate="no"' in html


def test_long_suspect_and_alibi_fields_scroll_instead_of_hiding_the_ui():
    # owner 2026-11-23: 容疑者・アリバイが長いと欄からはみ出してUIが隠れる。
    # 各列は縦スクロールし、長い名前・証言は折り返して読めるようにする。
    html = mystery_view.HTML
    assert "#suspects,#mrooms,#msusp{flex:1;min-height:0;overflow-y:auto" in html
    assert "overflow-wrap:anywhere" in html and "word-break:break-word" in html
    assert "#msusp::-webkit-scrollbar" in html


def test_matrix_uses_neutral_v6_summary_instead_of_trace_room_matching():
    """v6: the matrix must not reinterpret clues through the retired one-step
    room matcher. It re-states the opening anomaly and labels any additional
    interrogation text neutrally."""
    html = mystery_view.HTML
    assert "traceRooms" not in html
    assert "名前の出る手がかり" not in html
    assert "時刻つきの手がかり・証言" not in html
    assert "matrix-intro" in html
    assert "冒頭の異変と状況" in html
    assert "追加証言：" in html
    assert "目撃証言：" not in html
    for marker in ("time_shift", "slip_of_tongue", "frame_swap", "two_factor",
                   "公開前の細部", "権限や道具", "持ち物がいつ誰の手に渡ったか"):
        assert marker in html


def test_matrix_intro_has_a_bounded_summary_row_before_the_columns():
    html = mystery_view.HTML
    assert "grid-template-rows:auto minmax(0,1fr)" in html
    assert "#matrix-intro{grid-column:1/-1;" in html
    assert "max-height:62px" in html and "overflow:hidden" in html
    assert "#matrix .mrooms,#matrix .msusp{min-height:0}" in html


def test_boards_use_the_full_stage_height_instead_of_a_fixed_330px():
    # 視聴者は手動スクロールできないため、#stage 下部の余白を盤面へ回す。
    html = mystery_view.HTML
    assert "display:flex;flex-direction:column" in html
    for marker in ("#board{display:flex;gap:10px;flex:1;min-height:0}",
                   "#matrix{display:grid;grid-template-columns:minmax(0,38%)",
                   "#revealboard{display:flex;gap:9px;flex:1;min-height:0}"):
        assert marker in html
    assert "height:330px" not in html
    # フッターは absolute ではなく flex アイテムとして盤面の下に残る。
    assert "#footer{flex:none;" in html
    assert "#board[hidden],#matrix[hidden],#revealboard[hidden]{display:none}" in html


def test_msusp_uses_a_two_column_grid_for_many_suspects():
    html = mystery_view.HTML
    assert "#msusp{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))" in html
    assert "align-content:start" in html
    # グリッド内の .mrow は gap に任せて二重の余白を作らない。
    assert "#msusp .mrow{margin-bottom:0}" in html


def test_density_classes_compact_cards_and_rows_by_suspect_count():
    html = mystery_view.HTML
    for marker in (".dense .card{", ".dense .mrow{", ".ultra-dense .card{",
                   ".ultra-dense .mrow{", "suspectCount>=7?'ultra-dense'",
                   "suspectCount>=5?'dense'"):
        assert marker in html


def test_overflowing_columns_auto_scroll_and_unchanged_polls_skip_render():
    html = mystery_view.HTML
    # はみ出した列だけを対象に、端で一時停止して折り返す自動スクロール。
    for marker in ("autoScroll", "scrollHeight>n.clientHeight",
                   "pauseUntil", "scrollTop+=st.dir*2"):
        assert marker in html
    # poll は内容シグネチャが同じなら DOM を再構築しない（スクロール保持）。
    assert "JSON.stringify(data)" in html and "lastSignature" in html


def test_transient_poll_failure_is_bounded_by_the_last_verified_payload():
    html = mystery_view.HTML
    assert "let lastSignature='';let lastGoodAt=0;" in html
    assert "if(signature===lastSignature){\n   lastGoodAt=performance.now();\n   el('unavailable').hidden=true;" in html
    assert "render(data);\n  lastSignature=signature;\n  lastGoodAt=performance.now();" in html
    assert "if(!lastGoodAt||performance.now()-lastGoodAt>5000)el('unavailable').hidden=false;" in html


def test_revealed_payload_carries_the_explanation_sections(tmp_path):
    path = payload_path(tmp_path)
    payload = _payload(tmp_path, revealed=True)
    write_payload(path, payload)
    data = read_payload(path)
    assert data is not None
    published = data["case"]["reveal"]
    for key in ("timeline", "method_how", "method_evidence", "motive_reason",
                "motive_evidence", "motive_room", "contradiction", "exclusions"):
        assert published.get(key)
    assert len(published["exclusions"]) == len(data["case"]["suspects"]) - 1
    # The pre-reveal board is unchanged: no reveal block before the end.
    assert "reveal" not in _payload(tmp_path)["case"]
