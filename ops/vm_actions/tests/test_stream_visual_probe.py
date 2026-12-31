"""Stream visual probe: frozen game area detection from public thumbnails."""
import base64
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent / "src"))

import stream_visual_probe as probe  # noqa: E402


def jpeg(fill=80, size=(1280, 720), mark=None):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", size, (fill, fill, fill))
    if mark:
        ImageDraw.Draw(image).rectangle(mark[0], fill=mark[1])
    out = io.BytesIO()
    image.save(out, format="JPEG")
    return out.getvalue()


def sample_of(image_bytes):
    return probe.sample_bytes(probe.crop_sample(image_bytes))


def live_urlopen(payload=True):
    """A urlopen fake: GraphQL liveness plus thumbnail fetches."""
    class Response:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def open_(request, timeout=0):
        data = getattr(request, "data", None)
        if data and b"stream" in data:
            body = json.dumps({"data": {"user": {"stream": {"id": "1"} if payload else None}}}).encode()
            return Response(body)
        return Response(THUMBNAIL)
    return open_


THUMBNAIL = jpeg()


def test_a_frozen_pair_measures_far_below_the_threshold():
    sample = sample_of(jpeg())
    fraction = probe.changed_fraction(sample, sample)
    assert fraction == 0.0
    assert fraction < probe.FROZEN_FRACTION


def test_real_motion_measures_far_above_the_threshold():
    still = sample_of(jpeg())
    moved = sample_of(jpeg(mark=((100, 200, 400, 240), (255, 255, 255))))
    fraction = probe.changed_fraction(still, moved)
    assert fraction > probe.FROZEN_FRACTION


def test_small_noise_is_filtered_by_the_epsilon():
    from PIL import Image
    still = probe.crop_sample(jpeg())
    noisy = still.copy()
    pixels = noisy.load()
    for x in range(0, noisy.size[0], 3):
        for y in range(0, noisy.size[1], 3):
            pixels[x, y] = min(255, pixels[x, y] + 8)   # compression-level noise
    fraction = probe.changed_fraction(probe.sample_bytes(still), probe.sample_bytes(noisy))
    assert fraction < probe.FROZEN_FRACTION


def test_the_streak_needs_count_and_wall_time():
    import datetime as dt
    now = dt.datetime(2026, 12, 23, 18, 0, tzinfo=dt.timezone.utc)
    streak, first, alerting = probe.evaluate(0, None, True, now)
    assert (streak, alerting) == (1, False)                 # too short either way
    later = now + dt.timedelta(minutes=20)
    streak, first, alerting = probe.evaluate(streak, first, True, later)
    assert (streak, alerting) == (2, False)                 # count met, span not
    much_later = now + dt.timedelta(minutes=45)
    streak, first, alerting = probe.evaluate(streak, first, True, much_later)
    assert alerting is True                                 # both met
    streak, first, alerting = probe.evaluate(streak, first, False, much_later)
    assert (streak, first, alerting) == (0, None, False)    # motion resets


def waiting_jpeg(content_mark=False):
    """Synthetic black game video hidden behind the centred waiting panel."""
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (1280, 720), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((24, 335, 936, 390), fill=(18, 18, 18), outline=(28, 28, 28))
    if content_mark:
        draw.rectangle((390, 150, 410, 170), fill=(220, 220, 220))
    out = io.BytesIO()
    image.save(out, format="JPEG")
    return out.getvalue()


def test_waiting_panel_over_black_video_is_detected_without_ocr():
    sample = probe.crop_sample(waiting_jpeg())
    matched, band_rows, outside_bright = probe.waiting_black_frame(sample)
    assert matched is True
    assert band_rows >= 8
    assert outside_bright == 0


def test_visible_game_content_outside_the_panel_rejects_waiting_black():
    sample = probe.crop_sample(waiting_jpeg(content_mark=True))
    matched, _band_rows, outside_bright = probe.waiting_black_frame(sample)
    assert matched is False
    assert outside_bright > 20


def test_black_waiting_needs_two_independent_samples_and_ten_minutes(tmp_path):
    global THUMBNAIL
    original = THUMBNAIL
    THUMBNAIL = waiting_jpeg()
    try:
        runner = FakeRunner()
        state_file = tmp_path / "state.json"
        argv = ["--repo", "azumag/docich", "--state-file", str(state_file), "--run-id", "99"]
        assert probe.run([*argv, "--now", "2026-12-31T02:07:00+00:00"],
                         runner=runner, urlopen=live_urlopen(), log=lambda line: None) == probe.EXIT_OK
        assert "create" not in runner.kinds()
        assert probe.run([*argv, "--now", "2026-12-31T02:18:00+00:00"],
                         runner=runner, urlopen=live_urlopen(), log=lambda line: None) == probe.EXIT_OK
        assert "create" in runner.kinds()
        body = runner.calls[-1][-1]
        assert body.splitlines()[0] == "配信は live ですがゲーム領域が黒画面の待機表示のままです。"
        assert "黒画面待機検出: 2 回" in body
    finally:
        THUMBNAIL = original


def test_black_waiting_inside_the_cdn_window_is_not_independent_evidence(tmp_path):
    global THUMBNAIL
    original = THUMBNAIL
    THUMBNAIL = waiting_jpeg()
    try:
        runner = FakeRunner()
        state_file = tmp_path / "state.json"
        argv = ["--repo", "azumag/docich", "--state-file", str(state_file), "--run-id", "99"]
        probe.run([*argv, "--now", "2026-12-31T02:07:00+00:00"],
                  runner=runner, urlopen=live_urlopen(), log=lambda line: None)
        before = json.loads(state_file.read_text(encoding="utf-8"))
        assert before["blank_streak"] == 1
        probe.run([*argv, "--now", "2026-12-31T02:09:00+00:00"],
                  runner=runner, urlopen=live_urlopen(), log=lambda line: None)
        assert json.loads(state_file.read_text(encoding="utf-8")) == before
    finally:
        THUMBNAIL = original


@pytest.mark.parametrize("bad_at", ["not-a-time", "2026-12-23T14:00:00+00:00"])
def test_black_waiting_streak_resets_across_stale_or_invalid_baselines(tmp_path, bad_at):
    global THUMBNAIL
    original = THUMBNAIL
    THUMBNAIL = waiting_jpeg()
    try:
        runner = FakeRunner()
        state = frozen_state(20, streak=0)
        state["at"] = bad_at
        state["blank_streak"] = 1
        state["first_blank_at"] = "2026-12-23T17:40:00+00:00"
        code, out = run_probe(tmp_path, runner, state=state)
        assert code == probe.EXIT_OK
        # The old sample is not consecutive evidence.  This observation may
        # start a new blank streak, but it must not become the second half of
        # a ten-minute blackout spanning a stale or unparsable baseline.
        assert out["blank_streak"] == 1
        assert out["first_blank_at"] == "2026-12-23T18:00:00+00:00"
        assert "create" not in runner.kinds()
    finally:
        THUMBNAIL = original


class FakeRunner:
    def __init__(self, open_number=None):
        self.calls = []
        self.open_number = open_number

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[:2] == ["issue", "list"]:
            return f"{self.open_number}\n" if self.open_number else ""
        return ""

    def kinds(self):
        return [call[1] for call in self.calls if len(call) > 1 and call[0] == "issue"]


def run_probe(tmp_path, runner, state=None, when="2026-12-23T18:00:00+00:00"):
    state_file = tmp_path / "state.json"
    if state is not None:
        state_file.write_text(json.dumps(state), encoding="utf-8")
    code = probe.run(
        ["--repo", "azumag/docich", "--state-file", str(state_file),
         "--run-id", "99", "--now", when],
        runner=runner, urlopen=live_urlopen(), log=lambda line: None)
    stored = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    return code, stored


def frozen_state(minutes_ago, streak=1, when="2026-12-23T18:00:00+00:00"):
    import datetime as dt
    now = dt.datetime.fromisoformat(when)
    then = (now - dt.timedelta(minutes=minutes_ago)).isoformat()
    return {"version": 1, "sample": base64.b64encode(sample_of(jpeg())).decode(),
            "at": then, "streak": streak,
            "first_frozen_at": then if streak else None}


def test_first_run_only_takes_a_baseline(tmp_path):
    runner = FakeRunner()
    code, state = run_probe(tmp_path, runner)
    assert code == probe.EXIT_OK
    assert state["streak"] == 0 and state["fraction"] is None
    assert "create" not in runner.kinds()


def test_a_single_frozen_comparison_does_not_file(tmp_path):
    runner = FakeRunner()
    code, state = run_probe(tmp_path, runner, state=frozen_state(20, streak=0))
    assert code == probe.EXIT_OK
    assert state["frozen".replace("frozen", "streak")] == 1
    assert "create" not in runner.kinds()


def test_a_long_frozen_streak_files_one_deduplicated_alert(tmp_path):
    runner = FakeRunner()
    start = "2026-12-23T17:00:00+00:00"
    state = frozen_state(45, streak=2)
    state["first_frozen_at"] = start
    code, out = run_probe(tmp_path, runner, state=state)
    assert code == probe.EXIT_OK
    assert "create" in runner.kinds()
    body = runner.calls[-1][-1]
    assert "凍結" in body and str(probe.FROZEN_FRACTION) in body


def test_an_existing_alert_is_refreshed_not_duplicated(tmp_path):
    runner = FakeRunner(open_number=7788)
    state = frozen_state(45, streak=2)
    state["first_frozen_at"] = "2026-12-23T17:00:00+00:00"
    run_probe(tmp_path, runner, state=state)
    kinds = runner.kinds()
    assert "comment" in kinds and "create" not in kinds


def test_measured_motion_closes_the_open_alert(tmp_path):
    runner = FakeRunner(open_number=7788)
    frozen = frozen_state(20, streak=1)
    # The stored baseline differs from what the fake thumbnail fetch returns,
    # so the comparison measures motion.
    frozen["sample"] = base64.b64encode(
        sample_of(jpeg(mark=((100, 200, 400, 240), (255, 255, 255))))).decode()
    code, out = run_probe(tmp_path, runner, state=frozen)
    assert code == probe.EXIT_OK
    assert "close" in runner.kinds()
    assert out["streak"] == 0


def test_motion_without_an_open_alert_does_nothing(tmp_path):
    runner = FakeRunner()
    state = frozen_state(20, streak=0)
    state["sample"] = base64.b64encode(
        sample_of(jpeg(mark=((100, 200, 400, 240), (255, 255, 255))))).decode()
    code, _ = run_probe(tmp_path, runner, state=state)
    assert code == probe.EXIT_OK
    assert runner.kinds() == ["list"]


def test_transition_into_black_waiting_does_not_close_an_existing_alert(tmp_path):
    global THUMBNAIL
    original = THUMBNAIL
    THUMBNAIL = waiting_jpeg()
    try:
        runner = FakeRunner(open_number=8995)
        state = frozen_state(20, streak=1)
        state["sample"] = base64.b64encode(
            sample_of(jpeg(mark=((100, 200, 400, 240), (255, 255, 255))))).decode()
        code, out = run_probe(tmp_path, runner, state=state)
        assert code == probe.EXIT_OK
        assert out["blank_streak"] == 1
        assert "close" not in runner.kinds()
    finally:
        THUMBNAIL = original


def test_a_baseline_inside_the_cdn_window_skips_the_comparison(tmp_path):
    runner = FakeRunner()
    before = frozen_state(2, streak=1)
    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps(before), encoding="utf-8")
    code = probe.run(
        ["--repo", "azumag/docich", "--state-file", str(state_file),
         "--run-id", "99", "--now", "2026-12-23T18:00:00+00:00"],
        runner=runner, urlopen=live_urlopen(), log=lambda line: None)
    # The CDN caches thumbnails for five minutes, so a two-minute gap means
    # both samples are the same cached object: byte-identical even for live
    # content.  The comparison must not count that as a frozen measurement,
    # and the older baseline is kept so the next run can span a cache window.
    assert code == probe.EXIT_UNAVAILABLE
    assert json.loads(state_file.read_text(encoding="utf-8")) == before
    assert runner.kinds() == []


def test_a_stale_baseline_resets_the_streak(tmp_path):
    runner = FakeRunner()
    code, out = run_probe(tmp_path, runner, state=frozen_state(200, streak=2))
    assert out["streak"] == 0
    assert "create" not in runner.kinds()


def test_an_offline_channel_leaves_everything_untouched(tmp_path):
    runner = FakeRunner(open_number=7788)
    state_file = tmp_path / "state.json"
    before = frozen_state(20, streak=2)
    state_file.write_text(json.dumps(before), encoding="utf-8")
    code = probe.run(["--repo", "azumag/docich", "--state-file", str(state_file)],
                     runner=runner, urlopen=live_urlopen(payload=False),
                     log=lambda line: None)
    assert code == probe.EXIT_UNAVAILABLE
    assert json.loads(state_file.read_text(encoding="utf-8")) == before
    assert runner.kinds() == []     # not even the alert lookup runs


def test_an_unreachable_thumbnail_leaves_everything_untouched(tmp_path):
    def failing_urlopen(request, timeout=0):
        raise OSError("network down")
    runner = FakeRunner()
    state_file = tmp_path / "state.json"
    code = probe.run(["--repo", "azumag/docich", "--state-file", str(state_file)],
                     runner=runner, urlopen=failing_urlopen, log=lambda line: None)
    assert code == probe.EXIT_UNAVAILABLE
    assert not state_file.exists() or json.loads(state_file.read_text()) == {}


def test_unparsable_image_bytes_fail_closed(tmp_path):
    global THUMBNAIL
    original = THUMBNAIL
    THUMBNAIL = b"not an image"
    try:
        runner = FakeRunner()
        code, _ = run_probe(tmp_path, runner)
        assert code == probe.EXIT_UNAVAILABLE
        assert "create" not in runner.kinds()
    finally:
        THUMBNAIL = original


def test_the_crop_excludes_the_animated_rails():
    # A change confined to the right telemetry rail or the bottom strip must
    # not count as game motion: those regions animate even on a dead game.
    x_right = int(1280 * 0.85)
    rail_change = jpeg(mark=((x_right, 200, 1270, 400), (255, 255, 255)))
    bottom_change = jpeg(mark=((100, 700 - 30, 500, 700), (255, 255, 255)))
    for changed in (rail_change, bottom_change):
        fraction = probe.changed_fraction(sample_of(jpeg()), sample_of(changed))
        assert fraction < probe.FROZEN_FRACTION


def test_a_mutation_failure_reports_the_exit_code(tmp_path):
    class FailingRunner(FakeRunner):
        def __call__(self, argv):
            if argv[:2] == ["issue", "list"]:
                return ""
            if argv[1] in ("create", "comment", "close"):
                raise probe.QueryError("boom")
            return ""
    state = frozen_state(45, streak=2)
    state["first_frozen_at"] = "2026-12-23T17:00:00+00:00"
    code, _ = run_probe(tmp_path, FailingRunner(), state=state)
    assert code == probe.EXIT_PUBLISH_FAILED
