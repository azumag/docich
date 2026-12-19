"""Offline contract tests for the projection-only ``!timetable`` command."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import corner_timetable, timetable_chat
from docich.puyo_chat_inbox import append_chat


def _sender(sent):
    def send(text, delivery_key):
        sent.append((text, delivery_key))
    return send


def test_exact_command_posts_remaining_schedule_then_explanation(tmp_path):
    state_dir = tmp_path / "run"
    corner_timetable.write_projection(state_dir, ["weather", "meriken", "paper"], 1_000_000)
    sent = []
    result = timetable_chat.handle_chat(
        state_dir, text="!timetable", msg_id="m1",
        clock=lambda: 1_000_100.0, sender=_sender(sent),
    )
    assert result["status"] == "replied"
    assert len(sent) >= 2
    assert sent[0][0].startswith(corner_timetable.REMAINING_HEADING)
    assert "天気予報" in sent[0][0]
    assert "!timetable" in sent[-1][0]
    assert sent[-1][0] != "!timetable"
    assert all(len(text.encode("utf-8")) <= corner_timetable.CHAT_CHUNK_BYTES
               for text, _key in sent)
    assert all("m1" not in text for text, _key in sent)


def test_non_exact_or_response_text_does_not_retrigger(tmp_path):
    sent = []
    for text in ("!timetable now", "prefix !timetable", "!TIMETABLE",
                 "  !timetable  ", "!timetable\n"):
        assert timetable_chat.handle_chat(
            tmp_path, text=text, msg_id=text, clock=lambda: 1.0, sender=_sender(sent),
        ) is None
    corner_timetable.write_projection(tmp_path, ["weather"], 1.0)
    timetable_chat.handle_chat(
        tmp_path, text="!timetable", msg_id="m1", clock=lambda: 10.0, sender=_sender(sent),
    )
    response = sent[-1][0]
    assert timetable_chat.handle_chat(
        tmp_path, text=response, msg_id="echo", clock=lambda: 20.0, sender=_sender(sent),
    ) is None


def test_missing_or_corrupt_projection_uses_fixed_unavailable_response(tmp_path):
    sent = []
    result = timetable_chat.handle_chat(
        tmp_path, text="!timetable", msg_id="m1",
        clock=lambda: 100.0, sender=_sender(sent),
    )
    assert result["status"] == "replied"
    assert sent[0][0] == corner_timetable.UNAVAILABLE_TEXT
    assert len(sent) == 2

    state_dir = tmp_path / "other"
    state_dir.mkdir()
    corner_timetable.projection_path(state_dir).write_text("not json")
    sent2 = []
    result = timetable_chat.handle_chat(
        state_dir, text="!timetable", msg_id="m2",
        clock=lambda: 100.0, sender=_sender(sent2),
    )
    assert result["status"] == "replied"
    assert sent2[0][0] == corner_timetable.UNAVAILABLE_TEXT


def test_cooldown_and_msg_id_dedup_suppress_repeat_sends(tmp_path):
    corner_timetable.write_projection(tmp_path, ["weather"], 1.0)
    sent = []
    kwargs = dict(clock=lambda: 100.0, sender=_sender(sent))
    first = timetable_chat.handle_chat(tmp_path, text="!timetable", msg_id="m1", **kwargs)
    assert first["status"] == "replied"
    count = len(sent)

    second = timetable_chat.handle_chat(tmp_path, text="!timetable", msg_id="m2", **kwargs)
    assert second["status"] == "cooldown"
    duplicate = timetable_chat.handle_chat(tmp_path, text="!timetable", msg_id="m1", **kwargs)
    assert duplicate["status"] == "duplicate"
    assert len(sent) == count

    later = dict(kwargs)
    later["clock"] = lambda: 100.0 + timetable_chat.COOLDOWN_SECONDS
    third = timetable_chat.handle_chat(tmp_path, text="!timetable", msg_id="m1", **later)
    assert third["status"] == "duplicate"
    assert len(sent) == count

    fourth = timetable_chat.handle_chat(tmp_path, text="!timetable", msg_id="m3", **later)
    assert fourth["status"] == "replied"
    assert len(sent) > count


def test_send_failure_is_not_retried_inside_the_cooldown(tmp_path):
    corner_timetable.write_projection(tmp_path, ["weather"], 1.0)
    calls = []

    def failing(text, delivery_key):
        calls.append(text)
        raise RuntimeError("queue unavailable")

    first = timetable_chat.handle_chat(
        tmp_path, text="!timetable", msg_id="m1", clock=lambda: 1.0, sender=failing,
    )
    assert first["status"] == "send-failed"
    assert len(calls) == 1
    sent = []
    second = timetable_chat.handle_chat(
        tmp_path, text="!timetable", msg_id="m2", clock=lambda: 2.0, sender=_sender(sent),
    )
    assert second["status"] == "cooldown"
    assert sent == []


def test_append_chat_delegates_the_command_before_requiring_a_puyo_slot(tmp_path):
    state_dir = tmp_path / "run"
    corner_timetable.write_projection(state_dir, ["weather"], 1.0)
    result = append_chat(
        state_dir, user_id="1", display_name="viewer", text="!timetable", msg_id="cmd-1",
    )
    # There is no GameSwitch/puyo runtime in this fixture, but the command is
    # game-independent and is still claimed/handled from the projection.
    assert result["status"] == "skipped"
    assert result["reason"] in {"switch_busy", "no_puyo_slot"}
    assert result["timetable"]["status"] in {"replied", "send-failed"}
