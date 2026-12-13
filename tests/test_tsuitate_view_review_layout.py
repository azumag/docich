"""Regression coverage for the Tsuitate post-game review layout."""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import tsuitate_view as view  # noqa: E402


def test_review_mode_replaces_live_view_with_visible_board_layout():
    html = view.HTML

    # The review payload must not sit in an uncaptured second grid row.  It is
    # hidden during the live match and promoted into the fixed 960x540 canvas
    # only after applyReview marks the page as reviewing.
    assert ".kifu{display:none}" in html
    assert "body.reviewing main>section{display:none}" in html
    assert "body.reviewing .kifu{height:500px;display:grid" in html
    assert "grid-template-columns:351px minmax(0,1fr)" in html

    # The published kifu is rendered as an actual 9x9 board beside the move
    # list/commentary, rather than as unstyled block elements below the canvas.
    assert ".board{grid-column:1;grid-row:3;width:351px;height:351px" in html
    assert "grid-template-columns:repeat(9,1fr)" in html
    assert ".sq{" in html and ".sq.gote{transform:rotate(180deg)}" in html
    assert ".side{grid-column:2;grid-row:2/5" in html
    assert 'document.body.classList.add("reviewing")' in html
    assert '<div id="kifu" class="kifu"></div>' in html


def test_broadcast_canvas_scales_to_the_full_window():
    html = view.HTML

    assert '<main id="stage">' in html
    assert 'html,body{margin:0;width:100%;height:100%;overflow:hidden' in html
    assert 'position:absolute;width:960px;height:540px;transform-origin:top left;overflow:hidden' in html
    assert 'function fit(){const s=Math.min(innerWidth/960,innerHeight/540)' in html
    assert 'stage.style.transform="scale("+s+")"' in html
    assert 'addEventListener("resize",fit)' in html


def test_review_screen_shows_a_status_strip_of_verified_facts():
    html = view.HTML

    # The live view's status panel disappears in review mode; the kifu show
    # keeps an at-a-glance status instead (docich#2737): a bounded strip of
    # the already-published facts beside the move list, before the commentary.
    assert ".stat{display:flex;flex-wrap:wrap" in html
    assert ".stat i{font-style:normal" in html
    assert "statLabel={rating:\"レート\",clock:\"考慮時間\",fouls:\"反則\",shapes:\"成打\"}" in html
    assert "'<div class=\"side\">'+(stat?'<div class=\"stat\">'+stat+'</div>':'')+" in html
    # Only the payload's own values are rendered, never invented ones.
    assert "show.status||null" in html and "st[k]" in html


def test_live_view_explains_that_only_postgame_public_kifu_is_shown():
    html = view.HTML

    assert "対局中の駒配置・持ち駒は公開しません" in html
    assert "終局後の感想戦" in html
    assert "検証済みの公開棋譜" in html


def test_review_screen_keeps_square_highlights_without_board_overlay_cards():
    html = view.HTML

    assert ".sq.hl-foul-to" in html and ".sq.end-king" in html
    assert ".sq.hl-foul-from" in html and ".sq.end-attacker" in html
    assert "show.active_foul" in html and "show.ending" in html
    assert "index===0&&kifu.initial_board" in html

    # Foul/end information no longer occupies the board grid cell or floats
    # above it; the old overlay card implementation is removed outright.
    assert ".foulcard" not in html
    assert ".endcard" not in html
    assert "grid-column:1;grid-row:3;z-index:2" not in html
    assert "overlayCards" not in html


def test_foul_and_end_notices_render_inside_the_side_panel():
    html = view.HTML

    assert ".notice.foul" in html and ".notice.end" in html
    assert '<div class="notice foul"><b>反則</b>' in html
    assert '<div class="notice end"><b>' in html
    assert "foul.note||" in html
    assert 'foul.reason_label+" — "' in html

    side = html.index('\'<div class="side">\'')
    notices = html.index(")+notices+", side)
    moves = html.index('\'<div class="moves">\'', notices)
    assert side < notices < moves
    assert ".side{grid-column:2;grid-row:2/5" in html


def test_review_move_rows_cannot_shrink_and_comment_clamps_whole_lines():
    html = view.HTML

    # Rows must keep their own line height inside the fixed-height side rail:
    # flex-shrink compression is what flattened the move log to ~10px rows.
    assert ".moves{flex:1 1 auto;min-height:0;overflow:hidden;display:flex;flex-direction:column;justify-content:flex-start" in html
    assert ".mv{flex:0 0 auto;font-size:14px;line-height:1.35;padding:3px 8px" in html

    # Five 14px/1.45 lines plus vertical padding fit inside the bounded box;
    # longer commentary clamps at a line boundary instead of cutting a line horizontally.
    assert ".cmt{min-height:76px;max-height:118px" in html
    assert "padding:8px 12px" in html
    assert ".cmt-text{max-height:100px;overflow:hidden;font-size:14px;line-height:20px" in html
    assert "-webkit-line-clamp:5" in html
    assert '<div class="cmt"><div class="cmt-text">' in html


def test_review_move_window_source_is_bounded_to_nine_rows():
    html = view.HTML

    assert "const MAX_VISIBLE_MOVES=9;" in html
    assert "const WINDOW=12" not in html
    assert "index-Math.floor(MAX_VISIBLE_MOVES/2)" in html
    assert "from+MAX_VISIBLE_MOVES-1" in html
    assert "const moveWindow=visibleMoveWindow(index,moves.length)" in html


def test_review_move_window_returns_at_most_nine_rows_when_node_is_available():
    import shutil
    import subprocess
    import json

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node is required to execute the shipped window function")

    script = view.HTML.split("<script>", 1)[1].split("</script>", 1)[0]
    start = script.index("const MAX_VISIBLE_MOVES")
    end = script.index("function renderKifu")
    driver = r"""
const cases=[[0,48],[1,48],[8,48],[24,48],[48,48],[0,5],[3,5]];
process.stdout.write(JSON.stringify(cases.map(([index,total])=>visibleMoveWindow(index,total))));
"""
    completed = subprocess.run(
        [node, "-"], input=script[start:end] + driver,
        capture_output=True, text=True, timeout=10,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == [
        [1, 9], [1, 9], [4, 12], [20, 28], [40, 48], [1, 5], [1, 5],
    ]
