"""Offline tests for the pre-restart Twitch raid timer (no network)."""
from __future__ import annotations

import datetime as dt
import io
import json
import random
import stat
import sys
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import stream_raid as raid  # noqa: E402
from docich import twitch_oauth as oauth  # noqa: E402

BROADCASTER = "100"
JST_NOON = int(dt.datetime(2026, 12, 20, 3, 0, tzinfo=dt.timezone.utc).timestamp())
CUT = JST_NOON + raid.TWITCH_48H_SEC
IN_WINDOW_NOW = CUT - 300


def _iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FixedRng:
    def shuffle(self, items):
        items.sort(key=lambda item: item.get("user_id", ""))


class FakeTwitch:
    def __init__(
        self,
        *,
        own_stream=None,
        streams=None,
        followers_pages=None,
        validate_scopes=None,
        validate_status=200,
        raid_statuses=None,
        bio=None,
        on_raid=None,
    ):
        self.own_stream = own_stream
        self.streams = dict(streams or {})
        self.followers_pages = list(followers_pages or [])
        self.validate_scopes = list(
            oauth.REQUIRED_SCOPES + oauth.OPTIONAL_SCOPES
            if validate_scopes is None
            else validate_scopes
        )
        self.validate_status = validate_status
        if isinstance(raid_statuses, dict):
            self.raid_status_by_target = dict(raid_statuses)
            self.raid_statuses = []
        else:
            self.raid_status_by_target = {}
            self.raid_statuses = list(raid_statuses or [])
        self.bio = bio
        self.on_raid = on_raid
        self.calls = []
        self.raid_targets = []

    @property
    def paths(self):
        return [urllib.parse.urlsplit(url).path for _, url, _, _ in self.calls]

    def __call__(self, method, url, *, headers=None, form=None, timeout=15):
        headers = dict(headers or {})
        self.calls.append((method, url, headers, dict(form or {})))
        if url == oauth.VALIDATE_URL:
            if self.validate_status != 200:
                return self.validate_status, {}
            token = headers.get("Authorization", "").removeprefix("OAuth ")
            if not token:
                return 401, {}
            return 200, {
                "login": "dociai",
                "user_id": BROADCASTER,
                "scopes": list(self.validate_scopes),
                "expires_in": 14_000,
            }
        parts = urllib.parse.urlsplit(url)
        path = parts.path
        query = urllib.parse.parse_qs(parts.query)
        if path == "/helix/streams":
            ids = query.get("user_id", [])
            rows = []
            if self.own_stream is not None and BROADCASTER in ids:
                rows.append(self.own_stream)
            for user_id in ids:
                if user_id == BROADCASTER:
                    continue
                row = self.streams.get(user_id)
                if row is not None:
                    rows.append(row)
            return 200, {"data": rows}
        if path == "/helix/channels/followers":
            after = (query.get("after") or [None])[0]
            index = 0 if after is None else int(after)
            if index >= len(self.followers_pages):
                return 200, {"data": []}
            data = self.followers_pages[index]
            body = {"data": data}
            if index + 1 < len(self.followers_pages):
                body["pagination"] = {"cursor": str(index + 1)}
            return 200, body
        if path == "/helix/users":
            if self.bio is None:
                return 500, {}
            return 200, {"data": [{"description": self.bio}]}
        if path == "/helix/raids" and method == "POST":
            target = (query.get("to_broadcaster_id") or [""])[0]
            self.raid_targets.append(target)
            if self.on_raid is not None:
                self.on_raid(target)
            if self.raid_status_by_target:
                status = self.raid_status_by_target.get(target, 200)
            elif self.raid_statuses:
                status = self.raid_statuses.pop(0)
            else:
                status = 200
            if isinstance(status, BaseException):
                raise status
            return status, {}
        return 404, {}


def _own_stream(stream_id="stream-1", started_at=JST_NOON):
    return {
        "id": stream_id,
        "user_id": BROADCASTER,
        "user_login": "dociai",
        "user_name": "dociai",
        "game_name": "Category",
        "title": "Own stream",
        "type": "live",
        "started_at": _iso(started_at),
    }


def _stream(user_id, *, login=None, name=None, game="Game", title="Title", stream_id=None):
    return {
        "id": stream_id or f"stream-{user_id}",
        "user_id": user_id,
        "user_login": login or f"user{user_id}",
        "user_name": name or f"User{user_id}",
        "game_name": game,
        "title": title,
        "type": "live",
        "started_at": _iso(JST_NOON),
    }


def _follower(user_id, *, login=None, name=None):
    return {
        "user_id": user_id,
        "user_login": login or f"user{user_id}",
        "user_name": name or f"User{user_id}",
    }


def _received_event(user_id, event_id):
    return {
        "id": event_id,
        "user_id": user_id,
        "login": f"user{user_id}",
        "display_name": f"User{user_id}",
        "viewers": 1,
        "at": 1,
    }


def _write_received(root, events):
    path = root / raid.RECEIVED_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events),
        encoding="utf-8",
    )


def _root(tmp_path):
    root = tmp_path / "soren"
    (root / "tmp" / "state").mkdir(parents=True, exist_ok=True)
    return root, tmp_path / "run" / "stream_raid"


def _env(**overrides):
    values = {
        "TWITCH_BOT_TOKEN": "oauth:tok",
        "TWITCH_CLIENT_ID": "cid",
        "TWITCH_BROADCASTER_ID": BROADCASTER,
        "STREAM_RAID_ENABLED": "1",
        "STREAM_NOON_AUDIT_ENABLED": "1",
    }
    values.update(overrides)
    return values


def _run(root, state_dir, fake, *, now=IN_WINDOW_NOW, **kwargs):
    kwargs.setdefault("env", _env())
    kwargs.setdefault("rng", FixedRng())
    return raid.run_tick(root, state_dir, http=fake, now=now, **kwargs)


def _collector():
    chats = []
    audios = []

    def chat(g, text, *, source="", delivery_key=""):
        chats.append({"text": text, "source": source, "delivery_key": delivery_key})

    def audio(g, text, *, context="", dedup_scope=""):
        audios.append({"text": text, "context": context, "dedup_scope": dedup_scope})

    return chats, audios, chat, audio


# --- restart planning ---------------------------------------------------

def test_plan_restart_tolerance_boundary_600_and_601():
    now = JST_NOON + 600 + 3600
    cut_plan = raid.plan_restart(JST_NOON + 600, now)
    assert (cut_plan["reason"], cut_plan["planned"]) == ("twitch_48h", JST_NOON + 600 + 172800)
    noon_plan = raid.plan_restart(JST_NOON + 601, now)
    assert (noon_plan["reason"], noon_plan["planned"]) == ("noon_audit", JST_NOON + 86400)
    negative_cut = raid.plan_restart(JST_NOON - 600, JST_NOON + 3600)
    assert negative_cut["reason"] == "twitch_48h"
    negative_noon = raid.plan_restart(JST_NOON - 601, JST_NOON + 3600)
    assert negative_noon["reason"] == "noon_audit"


def test_plan_restart_noon_must_precede_48h_cut():
    started = JST_NOON + 601
    cut = started + raid.TWITCH_48H_SEC
    now = started + 172_500
    plan = raid.plan_restart(started, now)
    assert plan["next_noon"] >= cut
    assert (plan["reason"], plan["planned"]) == ("twitch_48h", cut)


def test_plan_restart_audit_disabled_always_uses_48h_cut():
    started = JST_NOON + 601
    now = started + 3600
    plan = raid.plan_restart(started, now, audit_enabled=False)
    assert (plan["reason"], plan["planned"]) == ("twitch_48h", started + raid.TWITCH_48H_SEC)
    wide = raid.plan_restart(started, now, tolerance_sec=601)
    assert wide["reason"] == "twitch_48h"


def test_next_jst_noon_is_strictly_after_now():
    assert raid.next_jst_noon(JST_NOON - 1) == JST_NOON
    assert raid.next_jst_noon(JST_NOON) == JST_NOON + raid.DAY_SEC
    assert raid.next_jst_noon(JST_NOON + 1) == JST_NOON + raid.DAY_SEC


@pytest.mark.parametrize("offset,expected", [
    (-601, False),
    (-600, True),
    (-121, True),
    (-120, False),
    (0, False),
])
def test_window_boundaries(offset, expected):
    planned = 1_000_000
    assert raid.in_window(planned, planned + offset) is expected


# --- record -------------------------------------------------------------

def test_record_parses_unescapes_and_writes_private_file(tmp_path):
    raw = (
        r"msg-id=raid;id=evt\:1;user-id=12345;login=alice_1;"
        r"display-name=Alice\sSmith\:X\\Y;msg-param-viewerCount=7;"
        r"tmi-sent-ts=1700000000123"
    )
    event = raid.record_raid(tmp_path, raw, now=0)
    assert event == {
        "id": "evt;1",
        "user_id": "12345",
        "login": "alice_1",
        "display_name": "Alice Smith;X\\Y",
        "viewers": 7,
        "at": 1_700_000_000,
    }
    path = tmp_path / raid.RECEIVED_RELATIVE
    rows = raid.load_received(path)
    assert rows == [event]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert raid.record_raid(tmp_path, "msg-id=other;id=x;user-id=1;login=ok") is None
    assert len(raid.load_received(path)) == 1


def test_record_defaults_viewers_and_timestamp_and_cleans_display(tmp_path):
    long_name = "A" * 80
    event = raid.record_raid(
        tmp_path,
        f"msg-id=raid;id=x;user-id=1;login=ok;display-name=Bad\\s\\r\\nName",
        now=123,
    )
    assert event["viewers"] is None
    assert event["at"] == 123
    assert event["display_name"] == "Bad Name"
    truncated = raid.record_raid(
        tmp_path, f"msg-id=raid;id=y;user-id=1;login=ok;display-name={long_name}", now=124
    )
    assert len(truncated["display_name"]) == 60


@pytest.mark.parametrize("raw", [
    "",
    "msg-id=raid;id=;user-id=1;login=ok",
    "msg-id=raid;id=x;user-id=12a;login=ok",
    "msg-id=raid;id=x;user-id=1;login=Bad-Login",
    "msg-id=raid;id=x;user-id=1;login=",
    "msg-id=raid;id=x;user-id=1;login=ok;tmi-sent-ts=abc",
])
def test_record_rejects_invalid_values_without_appending(tmp_path, raw):
    with pytest.raises(ValueError):
        raid.record_raid(tmp_path, raw, now=1)
    assert not (tmp_path / raid.RECEIVED_RELATIVE).exists()


def test_record_cli_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("msg-id=raid;id=x;user-id=abc;login=ok"))
    assert raid.main(["record", "--root", str(tmp_path)]) != 0
    assert not (tmp_path / raid.RECEIVED_RELATIVE).exists()
    monkeypatch.setattr(
        sys, "stdin",
        io.StringIO("msg-id=raid;id=x;user-id=123;login=ok;tmi-sent-ts=1700000000000"),
    )
    assert raid.main(["record", "--root", str(tmp_path)]) == 0
    rows = raid.load_received(tmp_path / raid.RECEIVED_RELATIVE)
    assert rows[0]["at"] == 1_700_000_000
    capsys.readouterr()


def test_received_corrupt_lines_are_skipped_and_credits_dedupe_ids(tmp_path):
    root, _state = _root(tmp_path)
    path = root / raid.RECEIVED_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "not json\n"
        + json.dumps(_received_event("200", "e1")) + "\n"
        + json.dumps(_received_event("200", "e1")) + "\n"
        + json.dumps(_received_event("200", "e2")) + "\n"
        + json.dumps({"id": "bad", "user_id": "not-digits"}) + "\n",
        encoding="utf-8",
    )
    rows = raid.load_received(path)
    credits = raid.credits_from(rows, {"200": 1})
    assert credits["200"] == 1
    assert raid.credits_from(rows, {"200": 2})["200"] == 0


# --- tick selection and raid flow --------------------------------------

def test_priority_target_consumes_one_credit_before_announcement(tmp_path):
    root, state_dir = _root(tmp_path)
    _write_received(root, [_received_event("200", "e1")])
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"200": _stream("200", login="alice", name="Alice"), "300": _stream("300")},
        followers_pages=[[_follower("300"), _follower("200")]],
    )
    seen = {}
    chats, audios = [], []

    def chat(g, text, *, source="", delivery_key=""):
        seen["state"] = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
        chats.append((text, source, delivery_key))

    def audio(g, text, *, context="", dedup_scope=""):
        audios.append((text, context, dedup_scope))

    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "raided"
    assert result["target"]["user_id"] == "200"
    assert result["priority"] is True
    assert fake.raid_targets == ["200"]
    assert "/helix/channels/followers" not in fake.paths
    event = seen["state"]["events"]["stream-1:twitch_48h"]
    assert event["status"] == "raided"
    assert seen["state"]["consumed"]["200"] == 1
    assert chats[0][1:] == (raid.CHAT_SOURCE, "stream-1:twitch_48h")
    assert audios[0][1:] == (raid.AUDIO_CONTEXT, "stream-1:twitch_48h")
    assert raid.MANDATORY_PHRASE in chats[0][0]
    assert "https://www.twitch.tv/alice" in chats[0][0]
    assert raid.MANDATORY_PHRASE in audios[0][0]
    assert "http" not in audios[0][0]
    assert "以前のレイド" in chats[0][0] and "以前のレイド" in audios[0][0]

    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["consumed"]["200"] == 1
    assert raid.credits_from(raid.load_received(root / raid.RECEIVED_RELATIVE), state["consumed"])["200"] == 0


def test_zero_credit_user_falls_back_to_normal_follower_selection(tmp_path):
    root, state_dir = _root(tmp_path)
    _write_received(root, [_received_event("200", "e1")])
    fake = FakeTwitch(
        own_stream=_own_stream(stream_id="stream-1"),
        streams={"200": _stream("200", login="alice", name="Alice")},
        followers_pages=[[_follower("200", login="alice", name="Alice")]],
    )
    chats, audios, chat, audio = _collector()
    first = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert first["status"] == "raided" and first["priority"] is True
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["consumed"]["200"] == 1

    fake.own_stream = _own_stream(stream_id="stream-2")
    second = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert second["status"] == "raided"
    assert second["target"]["user_id"] == "200"
    assert second["priority"] is False
    assert "/helix/channels/followers" in fake.paths
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["consumed"]["200"] == 1
    assert "以前のレイド" not in chats[-1]["text"]
    assert "以前のレイド" not in audios[-1]["text"]


def test_offline_priority_user_falls_back_without_consuming_credit(tmp_path):
    root, state_dir = _root(tmp_path)
    _write_received(root, [_received_event("200", "e1")])
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300", login="bob", name="Bob")},
        followers_pages=[[_follower("300", login="bob", name="Bob")]],
    )
    chats, audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "raided"
    assert result["target"]["user_id"] == "300"
    assert result["priority"] is False
    assert "/helix/channels/followers" in fake.paths
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["consumed"] == {}
    assert "以前のレイド" not in chats[0]["text"]


def test_4xx_rejection_moves_to_next_candidate(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300"), "301": _stream("301", login="carol", name="Carol")},
        followers_pages=[[_follower("300"), _follower("301", login="carol", name="Carol")]],
        raid_statuses={"300": 400, "301": 200},
    )
    chats, audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "raided"
    assert result["target"]["user_id"] == "301"
    assert fake.raid_targets == ["300", "301"]
    assert len(chats) == 1 and len(audios) == 1


def test_followers_are_tried_when_every_live_raider_refuses(tmp_path):
    root, state_dir = _root(tmp_path)
    _write_received(root, [_received_event("200", "e1")])
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"200": _stream("200"), "300": _stream("300")},
        followers_pages=[[_follower("200"), _follower("300")]],
        raid_statuses={"200": 400, "300": 200},
    )
    _chats, _audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "raided"
    assert fake.raid_targets == ["200", "300"]
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["consumed"] == {}


def test_many_refusing_raiders_do_not_use_up_the_follower_attempts(tmp_path):
    # Within the Helix rate ceiling, refusing raiders must not exhaust the
    # follower's chance: the priority loop falling through is what the
    # followers loop is for.
    root, state_dir = _root(tmp_path)
    raiders = [str(200 + index) for index in range(3)]
    _write_received(root, [_received_event(user_id, f"e{user_id}") for user_id in raiders])
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={user_id: _stream(user_id) for user_id in [*raiders, "300"]},
        followers_pages=[[_follower("300")]],
        raid_statuses={**dict.fromkeys(raiders, 400), "300": 200},
    )
    _chats, _audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["target"]["user_id"] == "300"


def test_mass_refusal_stops_at_the_helix_rate_ceiling_before_the_follower(tmp_path):
    # Twitch allows 10 raid POSTs per 10 minutes. More refusing raiders than
    # the ceiling must stop the attempt loop entirely — pushing on to the
    # follower would spend POSTs Twitch is guaranteed to 429 (#7712).
    root, state_dir = _root(tmp_path)
    raiders = [str(200 + index) for index in range(raid.MAX_CANDIDATES + 1)]
    _write_received(root, [_received_event(user_id, f"e{user_id}") for user_id in raiders])
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={user_id: _stream(user_id) for user_id in [*raiders, "300"]},
        followers_pages=[[_follower("300")]],
        raid_statuses={**dict.fromkeys(raiders, 400), "300": 200},
    )
    _chats, _audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result.get("target") is None or result.get("status") not in ("starting", "raided")
    assert len(fake.raid_targets) == raid.RAID_POST_LIMIT


def test_raid_rate_ledger_persists_across_loads(tmp_path):
    root, state_dir = _root(tmp_path)
    state = raid.default_state()
    state["raid_posts"] = [100.0, 200.0]
    raid._atomic_write_json(state_dir / "state.json", state)
    assert raid.load_state(state_dir / "state.json")["raid_posts"] == [100.0, 200.0]


def test_a_conflict_aborts_the_whole_attempt_instead_of_burning_candidates(tmp_path):
    root, state_dir = _root(tmp_path)
    raiders = [str(200 + index) for index in range(3)]
    _write_received(root, [_received_event(user_id, f"e{user_id}") for user_id in raiders])
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={user_id: _stream(user_id) for user_id in raiders},
        raid_statuses={raiders[0]: 409, raiders[1]: 200, raiders[2]: 200},
    )
    _chats, _audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "aborted_conflict"
    # Already raiding another channel: the next candidates cannot succeed either.
    assert len(fake.raid_targets) == 1
    # A terminal abort is not retried by the next tick for the same event.
    assert "aborted_conflict" in raid.TERMINAL_STATUSES


def test_leftover_starting_event_is_never_resent(tmp_path):
    root, state_dir = _root(tmp_path)
    state = raid.default_state()
    state["events"]["stream-1:twitch_48h"] = {"status": "starting", "updated_at": 1}
    raid._atomic_write_json(state_dir / "state.json", state)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
    )
    assert _run(root, state_dir, fake)["status"] == "already_handled"
    assert fake.raid_targets == []


def test_noon_restart_merged_into_the_same_session_is_raided_again_next_day(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(started_at=JST_NOON - 3600),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
    )
    _chats, _audios, chat, audio = _collector()
    for noon in (JST_NOON, JST_NOON + raid.DAY_SEC):
        result = _run(root, state_dir, fake, now=noon - 300,
                      enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
        assert result["status"] == "raided"
    assert fake.raid_targets == ["300", "300"]


def test_no_live_candidate_is_retried_within_the_window(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(own_stream=_own_stream(), followers_pages=[[_follower("300")]])
    _chats, _audios, chat, audio = _collector()
    kwargs = {"enqueue_chat_fn": chat, "enqueue_audio_text_fn": audio}
    assert _run(root, state_dir, fake, **kwargs)["status"] == "no_candidate"
    fake.streams["300"] = _stream("300")
    assert _run(root, state_dir, fake, now=IN_WINDOW_NOW + 60, **kwargs)["status"] == "raided"


def test_429_aborts_the_tick_without_trying_another_candidate(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300"), "301": _stream("301")},
        followers_pages=[[_follower("300"), _follower("301")]],
        raid_statuses={"300": 429, "301": 200},
    )
    chats, audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "aborted_429"
    assert fake.raid_targets == ["300"]
    assert chats == [] and audios == []
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["events"]["stream-1:twitch_48h"]["status"] == "aborted_429"


@pytest.mark.parametrize("failure", [500, TimeoutError("timeout")])
def test_unknown_raid_result_is_not_resent_or_announced(tmp_path, failure):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
        raid_statuses=[failure],
    )
    chats, audios, chat, audio = _collector()
    first = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert first["status"] == "unknown"
    assert fake.raid_targets == ["300"]
    assert chats == [] and audios == []
    second = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert second["status"] == "already_handled"
    assert fake.raid_targets == ["300"]
    assert chats == [] and audios == []
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["events"]["stream-1:twitch_48h"]["status"] == "unknown"


def test_same_event_is_raided_and_announced_only_once(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
    )
    chats, audios, chat, audio = _collector()
    first = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    second = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert first["status"] == "raided"
    assert second["status"] == "already_handled"
    assert fake.raid_targets == ["300"]
    assert len(chats) == 1 and len(audios) == 1


def test_missing_optional_scopes_stops_before_raid_post(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
        validate_scopes=oauth.REQUIRED_SCOPES,
    )
    chats, audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "scope_missing"
    assert fake.raid_targets == []
    assert chats == [] and audios == []
    assert "/helix/channels/followers" not in fake.paths
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    assert state["events"]["stream-1:twitch_48h"]["status"] == "scope_missing"


def test_missing_unrelated_redemption_scope_does_not_stop_raid(tmp_path):
    root, state_dir = _root(tmp_path)
    raid_scopes = list(oauth.REQUIRED_SCOPES) + [
        "channel:manage:raids", "moderator:read:followers"
    ]
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
        validate_scopes=raid_scopes,
    )
    chats, audios, chat, audio = _collector()
    result = _run(root, state_dir, fake, enqueue_chat_fn=chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "raided"
    assert fake.raid_targets == ["300"]


def test_chat_failure_still_attempts_audio_and_records_both_results(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
        bio="Hello bio",
    )
    audios = []

    def failing_chat(g, text, *, source="", delivery_key=""):
        raise RuntimeError("chat down")

    def audio(g, text, *, context="", dedup_scope=""):
        audios.append((text, context, dedup_scope))

    result = _run(root, state_dir, fake, enqueue_chat_fn=failing_chat, enqueue_audio_text_fn=audio)
    assert result["status"] == "raided"
    assert result["chat_result"] == "error"
    assert result["audio_result"] == "ok"
    assert len(audios) == 1
    assert "Hello bio" in audios[0][0]
    state = json.loads((state_dir / "state.json").read_text(encoding="utf-8"))
    event = state["events"]["stream-1:twitch_48h"]
    assert (event["chat_result"], event["audio_result"]) == ("error", "ok")


def test_outside_window_does_not_fetch_followers_or_validate(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(
        own_stream=_own_stream(),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
    )
    result = _run(root, state_dir, fake, now=CUT - 700)
    assert result["status"] == "outside_window"
    assert "/helix/channels/followers" not in fake.paths
    assert oauth.VALIDATE_URL not in [url for _, url, _, _ in fake.calls]
    assert fake.raid_targets == []


def test_disabled_and_paused_do_nothing(tmp_path):
    root, state_dir = _root(tmp_path)
    fake = FakeTwitch(own_stream=_own_stream())
    unset = _env()
    del unset["STREAM_RAID_ENABLED"]
    assert _run(root, state_dir, fake, env=unset)["status"] == "disabled"
    for value in ("0", "", "false", "off", "maybe"):
        env = _env(STREAM_RAID_ENABLED=value)
        assert _run(root, state_dir, fake, env=env)["status"] == "disabled"
    assert fake.calls == []
    marker = root / "tmp" / "state" / "docich_stream.paused"
    marker.write_text("{}", encoding="utf-8")
    assert _run(root, state_dir, fake)["status"] == "paused"
    assert fake.calls == []


def test_noon_audit_pause_file_and_flag_select_cut(tmp_path):
    root, state_dir = _root(tmp_path)
    started = JST_NOON + 601
    now = started + 3600
    fake = FakeTwitch(
        own_stream=_own_stream(started_at=started),
        streams={"300": _stream("300")},
        followers_pages=[[_follower("300")]],
    )
    paused = root / "tmp" / "state" / "stream_noon_audit.paused"
    paused.write_text("", encoding="utf-8")
    plan = raid.plan_restart(
        started,
        now,
        audit_enabled=raid._noon_audit_enabled(_env(), root),
        tolerance_sec=600,
    )
    assert plan["reason"] == "twitch_48h"
    assert raid._noon_audit_enabled(_env(STREAM_NOON_AUDIT_ENABLED="0"), root) is False
    assert raid._noon_audit_enabled(_env(), root) is False
    paused.unlink()
    assert raid._noon_audit_enabled(_env(), root) is True
    result = _run(root, state_dir, fake, now=now)
    assert (result["status"], result["reason"]) == ("outside_window", "noon_audit")


def test_state_invalid_stops_without_resetting_consumed(tmp_path, monkeypatch):
    root, state_dir = _root(tmp_path)
    state_dir.mkdir(parents=True, exist_ok=True)
    state_path = state_dir / "state.json"
    state_path.write_text("{broken", encoding="utf-8")
    fake = FakeTwitch(own_stream=_own_stream())
    result = _run(root, state_dir, fake)
    assert result["status"] == "state_invalid"
    assert fake.calls == []
    assert state_path.read_text(encoding="utf-8") == "{broken"
    monkeypatch.setattr(raid, "_paths", lambda config: (None, root, state_dir))
    output, code = raid.status(Path("x.toml"))
    assert (code, output) == (1, {"status": "state_invalid"})


def test_state_invalid_consumed_shape_is_rejected(tmp_path):
    root, state_dir = _root(tmp_path)
    state_dir.mkdir(parents=True, exist_ok=True)
    state_path = state_dir / "state.json"
    state_path.write_text(json.dumps({"consumed": {"200": "bad"}}), encoding="utf-8")
    fake = FakeTwitch(own_stream=_own_stream())
    assert _run(root, state_dir, fake)["status"] == "state_invalid"
    assert fake.calls == []


def test_status_prints_secret_free_state_with_credits(tmp_path, monkeypatch):
    root, state_dir = _root(tmp_path)
    _write_received(root, [_received_event("200", "e1"), _received_event("200", "e2")])
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "state.json").write_text(
        json.dumps({"consumed": {"200": 1}, "events": {}, "history": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(raid, "_paths", lambda config: (None, root, state_dir))
    output, code = raid.status(Path("x.toml"))
    assert code == 0
    assert output["credits"]["200"] == 1
    rendered = json.dumps(output, ensure_ascii=False)
    for secret in ("oauth:tok", "cid", "Bearer"):
        assert secret not in rendered


# --- announcement text --------------------------------------------------

def test_chat_text_keeps_phrase_url_and_430_bytes_with_long_fields():
    text = raid.build_chat_text(
        display_name="表示名" * 40 + "\nhttps://evil.example/x",
        game_name="カテゴリ" * 30,
        title="タイトル" * 80 + "\nhttps://bad.example/y",
        login="alice_1",
        priority=True,
    )
    assert raid.MANDATORY_PHRASE in text
    assert "https://www.twitch.tv/alice_1" in text
    assert len(text.encode("utf-8")) <= raid.MAX_CHAT_BYTES
    assert "evil.example" not in text and "bad.example" not in text
    assert "\n" not in text


def test_chat_and_audio_omit_empty_fields_and_audio_has_no_url():
    chat = raid.build_chat_text(
        display_name="Alice", game_name="", title="", login="alice", priority=False
    )
    assert raid.MANDATORY_PHRASE in chat
    assert "https://www.twitch.tv/alice" in chat
    assert "を配信中" not in chat and "タイトルは" not in chat
    audio = raid.build_audio_text(
        display_name="Alice",
        game_name="",
        title="",
        login="alice",
        priority=False,
        bio="自己紹介 https://example.com/x " + "あ" * 100,
    )
    assert raid.MANDATORY_PHRASE in audio
    assert "http" not in audio and "example.com" not in audio
    assert len(audio) <= raid.MAX_AUDIO_CHARS
    assert "自己紹介" in audio


# --- deployment wiring --------------------------------------------------

def test_units_wrapper_and_deploy_wiring():
    service = (ROOT / "scripts/systemd/docich-stream-raid.service").read_text(encoding="utf-8")
    timer = (ROOT / "scripts/systemd/docich-stream-raid.timer").read_text(encoding="utf-8")
    ensure = (ROOT / "ops/vm_actions/ensure_stream_raid_timer.sh").read_text(encoding="utf-8")
    workflow = (ROOT / ".github/workflows/vm-operations.yml").read_text(encoding="utf-8")
    ci_workflow = (ROOT / ".github/workflows/vm-operations-ci.yml").read_text(encoding="utf-8")
    assert "Type=oneshot" in service
    assert "TimeoutStartSec=100" in service
    assert "UMask=0077" in service
    assert "__DOCICH_ROOT__/bin/docich-stream-raid tick --config" in service
    assert "OnCalendar=*-*-* *:*:00" in timer
    assert "AccuracySec=5s" in timer
    assert "Unit=docich-stream-raid.service" in timer
    assert "docich-stream-raid.service docich-stream-raid.timer" in ensure
    assert "enable --now docich-stream-raid.timer" in ensure
    assert "control/ops/vm_actions/ensure_stream_raid_timer.sh" in workflow
    assert "ops/vm_actions/ensure_stream_raid_timer.sh" in ci_workflow
    wrapper = ROOT / "bin/docich-stream-raid"
    assert wrapper.stat().st_mode & 0o111
    assert ensure_path_executable(ROOT / "ops/vm_actions/ensure_stream_raid_timer.sh")


def ensure_path_executable(path):
    return bool(path.stat().st_mode & 0o111)
