"""Jev stream-bug classifications become bounded, deduplicated Issues.

Offline only: ``gh`` is a fake runner, no network, no credentials.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

import pytest

from docich.comment_classifier import incident_issue as ii


def row(text, category="stream_bug_report", user="viewer_secret", index=1):
    return {"index": index, "user": user, "comment": text,
            "category": category, "is_english": False}


class FakeGh:
    def __init__(self, issues=(), fail=None):
        self.issues = list(issues)
        self.fail = fail
        self.calls = []
        self.created = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ["issue", "list"]:
            if self.fail == "list":
                raise ii.GhError("boom")
            return json.dumps(self.issues)
        if args[:2] == ["issue", "create"]:
            if self.fail == "create":
                raise ii.GhError("boom")
            body = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            self.created.append({"args": list(args), "body": body})
            return f"https://github.com/azumag/docich/issues/{100 + len(self.created)}\n"
        raise AssertionError(args)


def file_rows(rows, gh, tmp_path, now=1_800_000_000, **kwargs):
    return ii.file_issues(rows, source="twitch", state_dir=tmp_path / "state",
                          runner=gh, now=now, **kwargs)


# ---------------------------------------------------------------- reports


def test_only_stream_bug_rows_are_considered():
    rows = [row("音が聞こえない"), row("こんにちは", category="chitchat"),
            row("画面が固まった"), {"index": 3}, row("")]
    built = ii.reports(rows, source="twitch", now=1_800_000_000)
    assert [item.symptom for item in built] == ["audio", "video"]


def test_fingerprint_is_stable_across_spacing_and_width():
    assert ii.fingerprint("音が　聞こえない") == ii.fingerprint("音が 聞こえない")
    assert ii.fingerprint("ＡＢＣ") == ii.fingerprint("ABC")
    assert ii.fingerprint("a") != ii.fingerprint("b")


def test_duplicate_rows_in_one_batch_are_collapsed():
    built = ii.reports([row("音が聞こえない"), row("音が聞こえない"), row("画面が固まった")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 2
    assert built[0].fingerprint != built[1].fingerprint


def test_event_ids_follow_the_qualifying_rows():
    ids = ["a" * 32, "b" * 32]
    built = ii.reports([row("音が聞こえない"), row("画面が固まった")],
                       source="twitch", event_ids=ids, now=1_800_000_000)
    assert "a" * 32 in built[0].body and "b" * 32 in built[1].body


def test_partial_event_id_list_is_not_misattributed():
    built = ii.reports([row("音が聞こえない"), row("画面が固まった")],
                       source="twitch", event_ids=["a" * 32], now=1_800_000_000)
    assert all("a" * 32 not in item.body for item in built)


def test_prompt_change_request_boundaries_reject_status_and_conditional_clauses():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "コメント返信プロンプトを更新しています",
            "コメント返信プロンプトを更新していません",
            "コメント返信プロンプトを更新してみた",
            "コメント返信プロンプトを更新する場合",
            "コメント返信プロンプトを更新すべきではない"):
        assert not is_prompt_change_request(text), text


def test_quoted_exclamation_does_not_split_prompt_change_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    text = "返信プロンプトの定型文を「了解です！」に変えてほしい"
    assert is_prompt_change_request(text)


def test_procedure_question_with_exclamation_question_mark_is_not_a_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    text = "コメント返信プロンプトの『更新希望』はどこに書けばいいですか！？"
    assert not is_prompt_change_request(text)


def test_quoted_prompt_object_with_mo_particle_remains_edit_target():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert is_prompt_change_request("「コメント返信プロンプト」も更新してください")


def test_terminal_quoted_prompt_without_object_particle_is_not_edit_target():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert not is_prompt_change_request("更新して 「コメント返信プロンプト」")


def test_softened_casual_question_is_a_prompt_update_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert is_prompt_change_request("コメント返信プロンプトを更新してね？")


def test_object_emphasis_comma_does_not_hide_prompt_edit_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert is_prompt_change_request("コメント返信プロンプトを、もう少し丁寧な口調になるように変更してください")


def test_update_like_this_and_terminal_decoration_are_prompt_requests():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "プロンプトを毎回更新するようにして",
            "プロンプトを更新してください🙏",
            "プロンプトを更新してほしい…",
            "プロンプトを更新してくださいね？",
            "プロンプトを更新してくれ？"):
        assert is_prompt_change_request(text), text


def test_causal_update_result_and_curly_quoted_ai_reply_are_not_requests():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "プロンプトを毎回更新するようにして、返答が丁寧になりました",
            "AIの返事は“プロンプトを更新してください”"):
        assert not is_prompt_change_request(text), text


def test_procedure_guidance_request_is_not_prompt_edit_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert not is_prompt_change_request("プロンプトを変えたいんだけど、手順を教えてください")


def test_unquoted_reported_imperative_is_not_viewer_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "プロンプトを更新してくださいと言われた",
            "AIがプロンプトを更新してくださいと言っていた",
            "プロンプトを更新してくださいって",
            "プロンプトを更新してほしいと言っていた"):
        assert not is_prompt_change_request(text), text


def test_sentence_final_particle_preserves_direct_prompt_edit_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "プロンプトを更新してくださいね",
            "プロンプトを変えるようにしてくださいね",
            "プロンプトを更新をお願いしますね"):
        assert is_prompt_change_request(text), text


def test_softened_desire_and_bare_kure_are_prompt_edit_requests():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "プロンプトを変えたいんだけど",
            "プロンプトを更新してほしいんだけど",
            "プロンプトを更新してくれ"):
        assert is_prompt_change_request(text), text


def test_quoted_ai_request_with_mo_particle_is_not_viewer_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert not is_prompt_change_request("AIは「コメント返信プロンプトを更新してください」も言っていた")


def test_later_unrelated_keep_instruction_does_not_hide_prompt_edit_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert is_prompt_change_request("コメント返信プロンプトを更新して、配信設定は今のままでお願いします")


def test_keep_prompt_current_while_editing_other_object_is_not_prompt_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert not is_prompt_change_request("コメント返信プロンプトは、今のままで返答文言だけ変更してください")


def test_other_object_edit_after_clause_break_is_not_prompt_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert not is_prompt_change_request("コメント返信プロンプトはそのままにして、返答文言を変更してね？")


def test_quoted_ai_reply_with_copula_is_not_viewer_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    text = "AIの返事は『コメント返信プロンプトを更新してください』でした"
    assert not is_prompt_change_request(text)


def test_procedure_confirmation_ending_in_bare_gerund_is_not_edit_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    text = "コメント返信プロンプトを更新する手順って、まず設定を変更して？"
    assert not is_prompt_change_request(text)


def test_quoted_prompt_object_remains_edit_target():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert is_prompt_change_request("「コメント返信プロンプト」を更新してください")


def test_emphatic_imperative_with_question_punctuation_is_a_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert is_prompt_change_request("コメント返信プロンプトを更新してください？！")


def test_mixed_terminal_punctuation_preserves_question_boundary():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert not is_prompt_change_request(
        "コメント返信プロンプトの『更新希望』はどこに書けばいいですか？！")


def test_repeated_question_mark_does_not_hide_direct_update_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    assert is_prompt_change_request("コメント返信プロンプトを更新してくれる？？")


def test_quoted_ai_prompt_text_is_not_viewer_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    text = "「プロンプトは更新済みですか？更新してください」とAIが言っていました"
    assert not is_prompt_change_request(text)


def test_posting_destination_question_is_not_a_prompt_edit_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    text = "プロンプトを更新してほしい場合はどこに書けばいいか教えてもらえる？"
    assert not is_prompt_change_request(text)


def test_prompt_change_request_accepts_softened_and_kanji_imperatives():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "コメント返信プロンプトをアップデートしてね！",
            "コメント返信プロンプトを更新して下さい"):
        assert is_prompt_change_request(text), text


def test_habitual_prompt_update_description_is_not_a_request():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    text = "コメント返信プロンプトは、配信ごとに書き換えるようにしています"
    assert not is_prompt_change_request(text)


def test_prompt_change_request_boundaries_accept_common_request_forms():
    from docich.comment_classifier.prompt_feedback import is_prompt_change_request
    for text in (
            "コメント返信プロンプトを更新したい",
            "コメント返信プロンプトを変えたいです",
            "コメント返信プロンプトを変えるように",
            "コメント返信プロンプトを変更すべきです",
            "コメント返信プロンプトを変えてみて"):
        assert is_prompt_change_request(text), text


def test_prompt_change_request_is_filed_as_request_not_stream_bug():
    text = ("同志、原因を断定できない、や、修正ができない、というが、"
            "実際にはできるので、コメント返信プロンプトをそのようにアップデートしておいてください")
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1
    item = built[0]
    assert item.kind == "request"
    assert item.symptom == "comment"
    assert item.title.startswith("[配信要望] コメント/字幕")
    assert ii.REQUEST_MARKER in item.body and ii.MARKER not in item.body
    assert "自動変更しないでください" in item.body


def test_prompt_request_preserves_later_event_id_mapping():
    prompt = "コメント返信プロンプトをアップデートして"
    ids = ["a" * 32, "b" * 32]
    built = ii.reports([row(prompt), row("音が聞こえない")],
                       source="twitch", event_ids=ids, now=1_800_000_000)
    assert len(built) == 2
    assert built[0].kind == "request" and "a" * 32 in built[0].body
    assert built[1].kind == "bug" and "a" * 32 not in built[1].body
    assert "b" * 32 in built[1].body


def test_concrete_stream_evidence_wins_over_prompt_update_wording():
    text = "画面が消えている。ついでにコメント返信プロンプトをアップデートして"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1
    assert built[0].kind == "bug" and built[0].symptom == "video"


def test_reply_failure_wins_over_prompt_update_wording():
    text = "返信が来ません。コメント返信プロンプトをアップデートして"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1
    assert built[0].kind == "bug" and built[0].symptom == "comment"


def test_reply_delay_wins_over_prompt_update_wording():
    text = "返信が大幅に遅延しています。返信プロンプトも更新して"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1
    assert built[0].kind == "bug"


def test_progressive_audio_failure_wins_over_prompt_update_wording():
    text = "音声が聞こえなくなる。返信プロンプトも更新して"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1
    assert built[0].kind == "bug" and built[0].symptom == "audio"


def test_audio_style_prompt_change_is_a_request():
    text = "音声の口調を変えるようにコメント返信プロンプトをアップデートして"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_conditional_reply_rule_prompt_change_is_a_request():
    text = "コメントがないときは雑談するようにプロンプトを更新して"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_comment_advice_prompt_change_is_accepted_as_a_request():
    text = "コメント返信プロンプトをアップデートして"
    built = ii.reports([row(text, category="comment_advice")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_prompt_update_hope_is_a_request():
    text = "コメント返信プロンプトの更新を希望します"
    built = ii.reports([row(text, category="comment_advice")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_short_prompt_update_hope_is_a_request():
    for text in ("コメント返信プロンプトの更新希望", "コメント返信プロンプトを更新希望"):
        built = ii.reports([row(text, category="comment_advice")],
                           source="twitch", now=1_800_000_000)
        assert len(built) == 1 and built[0].kind == "request", text


def test_prompt_update_negative_or_procedure_question_is_not_a_request():
    for text in (
            "コメント返信プロンプトの更新を希望しません",
            "コメント返信プロンプトの更新を希望する場合はどこに書けばいいですか？",
            "コメント返信プロンプトの『更新希望』はどこに書けばいいですか？"):
        assert ii.reports([row(text, category="comment_advice")],
                          source="twitch", now=1_800_000_000) == [], text


def test_polite_prompt_update_question_is_a_request():
    text = "コメント返信プロンプトを更新してくれませんか？"
    built = ii.reports([row(text, category="comment_advice")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_casual_prompt_update_question_is_a_request():
    for text in (
            "コメント返信プロンプトを更新してくれる？",
            "コメント返信プロンプトを更新してくれる？いつ反映される？"):
        built = ii.reports([row(text, category="comment_advice")],
                           source="twitch", now=1_800_000_000)
        assert len(built) == 1 and built[0].kind == "request", text


def test_prompt_update_status_question_is_not_a_request():
    text = "コメント返信プロンプトは更新済みですか？"
    assert ii.reports([row(text, category="comment_advice")],
                      source="twitch", now=1_800_000_000) == []


def test_quoted_prompt_payload_is_not_stream_failure_evidence():
    text = "定型文として「返信が来ません」と返信プロンプトに書き換えて"
    built = ii.reports([row(text, category="comment_advice")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_quoted_reply_example_is_not_stream_failure_evidence():
    text = "「返信が来ません」と返すようにコメント返信プロンプトを更新して"
    built = ii.reports([row(text, category="comment_advice")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_double_quoted_speech_example_is_not_stream_failure_evidence():
    text = "『返信が来ません』と言うようにプロンプトを更新して"
    built = ii.reports([row(text, category="comment_advice")],
                       source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "request"


def test_quoted_stream_failure_still_wins_over_prompt_update_wording():
    text = "「返信が来ません」状態です。返信プロンプトも更新して"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "bug"


def test_reported_quoted_failure_still_wins_over_prompt_update_wording():
    text = "「返信が来ません」と言う人がいる。返信プロンプトも更新して"
    built = ii.reports([row(text)], source="twitch", now=1_800_000_000)
    assert len(built) == 1 and built[0].kind == "bug"


def test_general_comment_advice_is_not_auto_filed():
    text = "返信はもっと短いほうがいい"
    assert ii.reports([row(text, category="comment_advice")],
                      source="twitch", now=1_800_000_000) == []


def test_body_quotes_the_report_but_never_a_handle_or_contact_by_default():
    built = ii.reports([row("viewer_secret です。画面が固まって返信も出ない @other_viewer も同じ "
                            "a.b@example.com 090-1234-5678")],
                       source="twitch", now=1_800_000_000)
    body = built[0].body
    for private in ("viewer_secret", "other_viewer", "a.b@example.com", "090-1234-5678"):
        assert private not in body
    assert "画面が固まって返信も出ない" in body
    assert body.index("### 視聴者の報告") < body.index("### 何を直せばいいか")
    assert f"fingerprint={built[0].fingerprint}" in body
    assert "audio" not in built[0].symptom


def test_comment_can_be_withheld():
    body = ii.reports([row("画面が固まって返信も出ない")], source="twitch",
                      now=1_800_000_000, text_mode="none")[0].body
    assert "画面が固まって" not in body
    assert "本文は掲載していません" in body


def test_body_states_what_to_fix_for_each_symptom():
    built = ii.reports([row("画面が固まって返信も出ない")], source="twitch",
                       now=1_800_000_000)
    body = built[0].body
    assert "### 何を直せばいいか" in body
    for name in built[0].symptoms:
        assert ii.FIX_TARGETS[name] in body
    assert "### 何を直せばいいか" in built[0].safe_body
    assert "viewer_secret" not in built[0].safe_body


def test_symptom_guidance_is_present_even_when_optional_text_is_withheld(
        tmp_path, monkeypatch):
    monkeypatch.setattr(ii, "_scan_clean", lambda _path: False)
    gh = FakeGh()
    file_rows([row("音が聞こえない")], gh, tmp_path,
              evidence=ii.Evidence(operation_log="captured_at: test"))
    body = gh.created[0]["body"]
    assert "### 何を直せばいいか" in body
    assert ii.FIX_TARGETS["audio"] in body
    assert "### 動作ログ" not in body


def test_redacted_text_mode_masks_secrets():
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    plain = ii.reports([row(f"画面が固まった token={secret}")],
                       source="twitch", now=1_800_000_000, text_mode="none")[0].body
    assert secret not in plain
    assert "token=<redacted>" not in plain
    shown = ii.reports([row(f"画面が固まった token={secret}")], source="twitch",
                       now=1_800_000_000, text_mode="redacted")[0].body
    assert secret not in shown
    assert "<redacted>" in shown
    assert "viewer_secret" not in shown
    assert "未信頼データ" in shown


def test_control_characters_cannot_split_secret_or_user_redaction():
    text = "画面 token=tok\x07en=mysecret123 pass\x07word=hunter2 user is ta\u200bro here"
    shown = ii.reports([row(text, user="taro")], source="twitch",
                       now=1_800_000_000, text_mode="redacted")[0].body
    for private in ("mysecret123", "hunter2", "taro"):
        assert private not in shown
    assert "token=<redacted>" in shown
    assert "password=<redacted>" in shown

    joined = ii.reports([row("画面 abc\x07token=hunter2")], source="twitch",
                        now=1_800_000_000, text_mode="redacted")[0].body
    assert "hunter2" not in joined
    assert "token=<redacted>" in joined

    joined_unicode = ii.reports([row("画面 あ\x07token=hunter2")], source="twitch",
                                now=1_800_000_000, text_mode="redacted")[0].body
    assert "hunter2" not in joined_unicode
    assert "token=<redacted>" in joined_unicode

    trailing = ii.reports([row("画面 abc\x07token\x07xyz=hunter2")], source="twitch",
                          now=1_800_000_000, text_mode="redacted")[0].body
    assert "hunter2" not in trailing
    assert "tokenxyz=<redacted>" in trailing

    unicode_trailing = ii.reports([row("画面 token\x07あ=hunter2")], source="twitch",
                                  now=1_800_000_000, text_mode="redacted")[0].body
    assert "hunter2" not in unicode_trailing
    assert "tokenあ=<redacted>" in unicode_trailing

    named = ii.reports([row("alice_secret: 画面が固まった", user="alice_secret")],
                       source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "alice_secret" not in named
    assert "alice_" not in named
    assert "<user>: 画面が固まった" in named

    host_named = ii.reports([row("画面 www.example.com/private", user="example.com")],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "www.example.com/private" not in host_named
    assert "/private" not in host_named

    embedded = ii.reports([row("画面 alicetoken=hunter2", user="alice")],
                          source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "hunter2" not in embedded
    assert "alice" not in embedded
    assert "<redacted>" in embedded

    quoted = ii.reports([row('画面 abc\x07token="my secret value"')], source="twitch",
                        now=1_800_000_000, text_mode="redacted")[0].body
    assert "my secret value" not in quoted
    assert "token=<redacted>" in quoted

    symbolic = ii.reports([row("画面 abc\x07password=!s3cr3t!")], source="twitch",
                          now=1_800_000_000, text_mode="redacted")[0].body
    assert "!s3cr3t!" not in symbolic
    assert "password=<redacted>" in symbolic

    error_code = ii.reports([row("alice_secret: E402で止まった", user="alice_secret")],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "alice_secret" not in error_code
    assert "<user>: E402で止まった" in error_code

    bare_error = ii.reports([row("alice_secret: E402", user="alice_secret")],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "<user>: E402" in bare_error

    named_assignment = ii.reports([row("alice_secret=hunter2", user="alice_secret")],
                                  source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "hunter2" not in named_assignment
    assert "<redacted>" in named_assignment


def test_handles_with_punctuation_and_schemeless_urls_are_masked():
    shown = ii.reports([row("画面 ping @alice-bob.jp check www.example.com/private or example.org/x")],
                       source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    for private in ("alice-bob.jp", "www.example.com/private", "example.org/x"):
        assert private not in shown
    assert "@<user>" in shown
    assert "<url>" in shown

    with_handle = ii.reports([row("画面 check www.example.com/@alice-bob")],
                             source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "www.example.com" not in with_handle
    assert "alice-bob" not in with_handle

    parenthesized = ii.reports([row("画面 (www.example.com/private)画面が固まった")],
                               source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "www.example.com" not in parenthesized
    assert "画面が固まった" in parenthesized

    balanced = ii.reports([row("画面 (www.example.com/a(b/secret.txt)c)画面が固まった")],
                          source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "secret.txt" not in balanced
    assert "画面が固まった" in balanced

    unbalanced = ii.reports([row("画面 www.example.com/a)secret.txt")],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "secret.txt" not in unbalanced

    plus_mail = ii.reports([row("画面 alice+example.com@example.org")],
                           source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "alice" not in plus_mail
    assert "example.org" not in plus_mail
    assert "<mail>" in plus_mail

    adjacent = ii.reports([row("画面 (www.example.com/a)www.example.org/private")],
                          source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "www.example.com" not in adjacent
    assert "www.example.org" not in adjacent

    mismatched = ii.reports([row("画面 [www.example.com/a(b/secret.txt]画面が固まった")],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "secret.txt" not in mismatched
    assert "画面が固まった" in mismatched

    numeric_host = ii.reports([row("画面 www.01234567890.com/private")],
                              source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "www.01234567890.com/private" not in numeric_host
    assert "/private" not in numeric_host
    assert "<url>" in numeric_host

    ambiguous = ii.reports([row("画面 (www.example.com/a[b)secret.txt")],
                           source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "secret.txt" not in ambiguous

    japanese_adjacent = ii.reports([row("画面 見てwww.example.com/private")],
                                   source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "www.example.com/private" not in japanese_adjacent
    assert "<url>" in japanese_adjacent

    query_only = ii.reports([row("画面 www.example.com?token=secret-value")],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "secret-value" not in query_only
    assert "?token" not in query_only
    assert "<url>" in query_only

    ellipsized = ii.reports([row("画面 ...www.example.com/private")],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "www.example.com/private" not in ellipsized
    assert "<url>" in ellipsized

    dotted_source = "画面 " + "token" + ".example.com=" + "synthetic" + "value"
    dotted_key = ii.reports([row(dotted_source)],
                            source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "syntheticvalue" not in dotted_key
    assert "token.example.com" not in dotted_key
    assert "<url>=<redacted>" in dotted_key

    query_source = "画面 (www.example.com/private?" + "token" + "=abc123)画面が固まった"
    bracketed_query = ii.reports([row(query_source)],
                                 source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "abc123" not in bracketed_query
    assert "画面が固まった" in bracketed_query

    mention_source = "@token_user: E402 を確認してください"
    mention = ii.reports([row(mention_source, user="reporter")],
                         source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "token_user" not in mention
    assert "@<user>: E402" in mention

    colon_source = "画面 " + "token" + ".example.com: " + "synthetic" + "value"
    colon_key = ii.reports([row(colon_source)],
                           source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "syntheticvalue" not in colon_key
    assert "token.example.com" not in colon_key
    assert "<url>: <redacted>" in colon_key

    scheme_relative = ii.reports([row("画面 //example.com/private")],
                                 source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "example.com/private" not in scheme_relative
    assert "<url>" in scheme_relative

    bracketed_relative = ii.reports([row("画面 (//example.com/private)画面が固まった")],
                                    source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "example.com/private" not in bracketed_relative
    assert "画面が固まった" in bracketed_relative

    relative_path_close = ii.reports([row("画面 (//example.com/a)secret.txt")],
                                     source="twitch", now=1_800_000_000, text_mode="redacted")[0].body
    assert "secret.txt" not in relative_path_close
    assert "example.com" not in relative_path_close


def test_safe_body_omits_unscanned_commit_subjects():
    report = ii.reports([row("画面が固まった")], source="twitch",
                        now=1_800_000_000, game="nethack")[0]
    assert "修正の手がかり" in report.safe_body
    assert "関連コードの直近の変更" not in report.safe_body


def test_text_is_withheld_when_the_pre_post_scan_is_not_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(ii, "_scan_clean", lambda _path: False)
    gh = FakeGh()
    file_rows([row("画面が固まった")], gh, tmp_path, text_mode="redacted")
    assert "画面が固まった" not in gh.created[0]["body"]
    assert "未信頼データ" not in gh.created[0]["body"]
    assert f"fingerprint={ii.fingerprint('画面が固まった')}" in gh.created[0]["body"]


def test_pre_post_scanner_rejects_a_real_looking_secret(tmp_path):
    path = tmp_path / "body.md"
    path.write_text("token ghp_" + "A" * 36, encoding="utf-8")
    assert ii._scan_clean(str(path)) is False
    path.write_text("配信の音が聞こえない", encoding="utf-8")
    assert ii._scan_clean(str(path)) is True


def test_pre_post_scanner_does_not_honor_viewer_supplied_allow_marker(tmp_path):
    path = tmp_path / "body.md"
    path.write_text("token ghp_" + "A" * 36 + "  # secret-scan:allow", encoding="utf-8")
    assert ii._scan_clean(str(path)) is False


def test_redacted_text_is_bounded_and_cannot_close_the_fence():
    text = "```" + "あ" * (ii.MAX_COMMENT_CHARS * 2)
    body = ii.reports([row(text)], source="twitch", now=1_800_000_000,
                      text_mode="redacted")[0].body
    quoted = body.split("### 何を直せばいいか")[0]
    assert "'''" in quoted
    assert quoted.count("```") == 2
    assert "あ" * (ii.MAX_COMMENT_CHARS + 1) not in body


def test_metadata_fields_are_allowlisted():
    built = ii.reports([row("音が聞こえない")], source="twitch\n## injected",
                       batch_hash="../../etc", event_ids=["not-an-id"],
                       now=1_800_000_000)
    body = built[0].body
    assert "injected" not in body
    assert "../../etc" not in body
    assert "not-an-id" not in body


def test_invalid_text_mode_is_rejected():
    with pytest.raises(ValueError):
        ii.reports([row("音")], source="twitch", text_mode="raw")


# ---------------------------------------------------------------- filing


def test_creates_one_issue_with_marker_and_labels(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert result["status"] == "ok" and len(result["filed"]) == 1
    assert result["filed"][0]["issue"] == 101
    create = gh.created[0]["args"]
    assert create[:3] == ["issue", "create", "--repo"]
    assert "--label" in create and "auto-generated" in create
    assert f"fingerprint={ii.fingerprint('音が聞こえない')}" in gh.created[0]["body"]


def test_prompt_change_request_files_an_enhancement_issue(tmp_path):
    gh = FakeGh()
    text = "コメント返信プロンプトをアップデートして"
    result = file_rows([row(text, category="comment_advice")], gh, tmp_path)
    assert result["status"] == "ok" and len(result["filed"]) == 1
    create = gh.created[0]["args"]
    assert "enhancement" in create and "auto-generated" in create
    assert create[create.index("--title") + 1].startswith("[配信要望] コメント/字幕")
    body = gh.created[0]["body"]
    assert ii.REQUEST_MARKER in body and ii.MARKER not in body
    assert "不具合Issueではなく要望Issue" in body
    assert "自動変更しないでください" in body


def test_prior_bug_issue_with_same_text_does_not_suppress_the_request(tmp_path):
    text = "コメント返信プロンプトをアップデートして"
    bug_key = ii.fingerprint(text)
    gh = FakeGh(issues=[{"number": 8518, "url": "u", "state": "closed",
                         "body": f"<!-- jev-comment-bug fingerprint={bug_key} -->"}])
    result = file_rows([row(text, category="comment_advice")], gh, tmp_path)
    assert len(result["filed"]) == 1 and result["duplicate"] == 0
    assert f"fingerprint={bug_key}" not in gh.created[0]["body"]


def test_prompt_request_does_not_attach_incident_evidence(tmp_path):
    gh = FakeGh()
    uploads = []
    evidence = ii.Evidence(screenshot_path="evidence.jpg", operation_log="captured_at: test")
    result = file_rows([row("コメント返信プロンプトをアップデートして")], gh, tmp_path,
                       evidence=evidence,
                       uploader=lambda *args: uploads.append(args) or "asset")
    assert len(result["filed"]) == 1
    assert uploads == []
    assert result["filed"][0]["screenshot"] is False
    body = gh.created[0]["body"]
    assert "### 検出時点の画面証拠" not in body
    assert "### 動作ログ" not in body


def test_existing_issue_with_the_marker_is_not_duplicated(tmp_path):
    key = ii.fingerprint("音が聞こえない")
    gh = FakeGh(issues=[{"number": 7, "url": "u", "state": "open",
                         "body": f"<!-- jev-comment-bug fingerprint={key} -->"}])
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert result["duplicate"] == 1 and not gh.created
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["fingerprints"][key]["issue"] == 7


def test_state_prevents_a_second_issue_for_the_same_report(tmp_path):
    gh = FakeGh()
    first = file_rows([row("音が聞こえない")], gh, tmp_path)
    second = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert len(first["filed"]) == 1
    assert second["filed"] == [] and second["duplicate"] == 1
    assert len(gh.created) == 1


def test_state_file_is_private(tmp_path):
    file_rows([row("音が聞こえない")], FakeGh(), tmp_path)
    assert (tmp_path / "state" / "state.json").stat().st_mode & 0o777 == 0o600


def test_rate_limit_caps_new_issues(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない"), row("画面が固まった")], gh, tmp_path,
                       limits=ii.Limits(per_hour=1, per_day=5))
    assert len(result["filed"]) == 1
    assert result["limited"] == 1


def test_daily_limit_caps_new_issues(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path,
                       now=1_800_000_000, limits=ii.Limits(per_hour=4, per_day=1))
    assert len(result["filed"]) == 1
    later = file_rows([row("画面が固まった")], gh, tmp_path,
                      now=1_800_000_000 + 3600, limits=ii.Limits(per_hour=4, per_day=1))
    assert later["limited"] == 1 and len(gh.created) == 1


def test_gh_failure_is_a_status_with_a_retry_window(tmp_path):
    failing = FakeGh(fail="create")
    result = file_rows([row("音が聞こえない")], failing, tmp_path)
    assert result["status"] == "error" and result["error"] == 1
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["retry_after"] > 1_800_000_000
    working = FakeGh()
    retried = file_rows([row("音が聞こえない")], working, tmp_path)
    assert retried["retry"] == 1 and not working.created


def test_failed_duplicate_check_does_not_create(tmp_path):
    gh = FakeGh(fail="list")
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert result["status"] == "error" and not gh.created


def test_search_failure_followed_by_empty_fallback_is_not_a_clean_duplicate_check():
    def runner(args):
        if "--search" in args:
            raise ii.GhError("search failed")
        return "[]"

    with pytest.raises(ii.GhError):
        ii._existing(runner, "azumag/docich", "fingerprint")


def test_busy_lock_skips_without_waiting(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    fd = os.open(state / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        gh = FakeGh()
        result = file_rows([row("音が聞こえない")], gh, tmp_path)
        assert result["status"] == "busy" and not gh.created
    finally:
        os.close(fd)


def test_dry_run_creates_nothing_and_returns_no_text(tmp_path):
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path, dry_run=True,
                       text_mode="redacted")
    assert result["status"] == "dry_run" and not gh.created
    payload = json.dumps(result, ensure_ascii=False)
    assert "音が聞こえない" not in payload
    assert "viewer_secret" not in payload


def test_no_reports_means_no_gh_call(tmp_path):
    gh = FakeGh()
    result = file_rows([row("こんにちは", category="chitchat")], gh, tmp_path)
    assert result["status"] == "no_reports" and not gh.calls


def test_corrupt_state_is_treated_as_empty(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "state.json").write_text("{not json", encoding="utf-8")
    gh = FakeGh()
    result = file_rows([row("音が聞こえない")], gh, tmp_path)
    assert len(result["filed"]) == 1


# ---------------------------------------------------------------- evidence


def test_operation_log_is_included_bounded_and_fence_safe(tmp_path):
    gh = FakeGh()
    operations = "captured_at: test\n[operations]\n```" + "あ" * (ii.MAX_OPERATION_CHARS * 2)
    result = file_rows([row("音が聞こえない")], gh, tmp_path,
                       evidence=ii.Evidence(operation_log=operations))
    assert len(result["filed"]) == 1
    body = gh.created[0]["body"]
    assert "### 動作ログ（検出時点の固定要約）" in body
    assert "captured_at: test\n[operations]" in body
    section = body.split("### 動作ログ（検出時点の固定要約）")[1]
    assert section.count("```") == 2
    assert "あ" * (ii.MAX_OPERATION_CHARS + 1) not in body


def test_operation_log_drops_reply_prompt_instructions():
    kept = ii._operation_log("- いまのメイン画面: nethack\n- 返答の話題はメイン画面に合わせる\n"
                             "- 【半熟英雄BOTの仕組み】説明\n  ・細目\n- 作業中バナー: 出ていない")
    assert kept == "- いまのメイン画面: nethack\n- 作業中バナー: 出ていない"


def test_operation_log_is_withheld_when_pre_post_scan_is_not_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(ii, "_scan_clean", lambda _path: False)
    gh = FakeGh()
    file_rows([row("音が聞こえない")], gh, tmp_path,
              evidence=ii.Evidence(operation_log="captured_at: test"))
    body = gh.created[0]["body"]
    assert "### 動作ログ" not in body
    assert f"fingerprint={ii.fingerprint('音が聞こえない')}" in body


def test_operation_log_never_carries_a_real_looking_token(tmp_path):
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    gh = FakeGh()
    file_rows([row("音が聞こえない")], gh, tmp_path,
              evidence=ii.Evidence(operation_log=f"captured_at: test token={secret}"))
    assert secret not in gh.created[0]["body"]


def test_screenshot_upload_success_is_embedded_and_reported(tmp_path):
    gh = FakeGh()
    uploads = []
    asset = "https://github.com/user-attachments/assets/123e4567-e89b-42d3-a456-426614174000"

    def upload(runner, repo, path):
        uploads.append((repo, path))
        return asset

    evidence = ii.Evidence(screenshot_path="evidence.jpg", operation_log=None)
    result = file_rows([row("画面が固まった")], gh, tmp_path,
                       evidence=evidence, uploader=upload)
    assert uploads == [("azumag/docich", "evidence.jpg")]
    assert result["filed"][0]["screenshot"] is True
    body = gh.created[0]["body"]
    assert "### 検出時点の画面証拠" in body
    assert asset in body


def test_screenshot_upload_failure_does_not_block_issue_creation(tmp_path):
    gh = FakeGh()
    evidence = ii.Evidence(screenshot_path="missing.jpg", operation_log=None)
    result = file_rows([row("画面が固まった")], gh, tmp_path,
                       evidence=evidence, uploader=lambda *_args: None)
    assert len(result["filed"]) == 1
    assert result["filed"][0]["screenshot"] is False
    assert "検出時点の画面証拠" not in gh.created[0]["body"]


def test_read_screenshot_requires_real_image_magic(tmp_path):
    image = tmp_path / "shot.jpg"
    image.write_bytes(b"\xff\xd8\xff" + b"0" * 32)
    assert ii._read_screenshot(str(image)) == ("shot.jpg", "image/jpeg", image.read_bytes())
    image.write_text("not an image", encoding="utf-8")
    assert ii._read_screenshot(str(image)) is None
    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    assert ii._read_screenshot(str(png)) is not None
    symlink = tmp_path / "linked.jpg"
    symlink.symlink_to(png)
    assert ii._read_screenshot(str(symlink)) is None


def test_asset_post_rejects_non_github_upload_target():
    with pytest.raises(ii.GhError):
        ii._post_user_asset("https://example.com/user-attachments/assets", "image/jpeg", b"x", "token")


def test_upload_user_asset_uses_bounded_endpoint_and_never_returns_token(tmp_path):
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    calls = []
    posts = []

    def runner(args):
        calls.append(list(args))
        if args[:1] == ["api"]:
            return "1327276249\n"
        if args[:2] == ["auth", "token"]:
            return "secret-token\n"
        raise AssertionError(args)

    def post(url, content_type, data, token):
        posts.append((url, content_type, data, token))
        return b'{"url":"https://github.com/user-attachments/assets/123e4567-e89b-42d3-a456-426614174000"}'

    url = ii.upload_user_asset(runner, "azumag/docich", str(image), post=post)
    assert url == "https://github.com/user-attachments/assets/123e4567-e89b-42d3-a456-426614174000"
    assert ["api", "repos/azumag/docich", "--jq", ".id"] in calls
    assert ["auth", "token"] in calls
    assert posts[0][1] == "image/png"
    assert posts[0][2] == image.read_bytes()
    assert posts[0][3] == "secret-token"
    assert "secret-token" not in posts[0][0]
    assert "repository_id=1327276249" in posts[0][0]


def test_upload_user_asset_fail_closed_for_bad_repo_token_or_response(tmp_path):
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

    def runner(args):
        if args[:1] == ["api"]:
            return "1327276249\n"
        if args[:2] == ["auth", "token"]:
            return "secret-token\n"
        raise AssertionError(args)

    assert ii.upload_user_asset(runner, "../docich", str(image), post=lambda *_: b"{}") is None
    assert ii.upload_user_asset(runner, "example/custom", str(image), post=lambda *_: b"{}") is None
    assert ii.upload_user_asset(runner, "azumag/docich", str(image), post=lambda *_: b"{}") is None

    def whitespace_token_runner(args):
        if args[:1] == ["api"]:
            return "1327276249\n"
        return "bad token\n"

    assert ii.upload_user_asset(whitespace_token_runner, "azumag/docich", str(image), post=lambda *_: b"{}") is None


def test_one_screenshot_is_uploaded_once_for_multiple_reports_in_a_batch(tmp_path):
    gh = FakeGh()
    uploads = []
    asset = "https://github.com/user-attachments/assets/123e4567-e89b-42d3-a456-426614174000"

    def upload(runner, repo, path):
        uploads.append(path)
        return asset

    evidence = ii.Evidence(screenshot_path="evidence.jpg", operation_log=None)
    result = file_rows([row("音が聞こえない"), row("画面が固まった")], gh, tmp_path,
                       evidence=evidence, uploader=upload)
    assert len(result["filed"]) == 2
    assert uploads == ["evidence.jpg"]
    assert all(asset in created["body"] for created in gh.created)


def test_cleanup_evidence_dir_only_removes_bounded_generated_names(tmp_path):
    now = 1_800_000_000
    keep = tmp_path / ("a" * 32 + ".jpg")
    old = tmp_path / ("b" * 32 + ".ops.txt")
    other = tmp_path / "important.txt"
    hidden_tmp = tmp_path / ".partial.jpg.tmp"
    stale_generated_tmp = tmp_path / ("." + "c" * 32 + ".123.jpg.tmp")
    fresh_capture_tmp = tmp_path / ("." + "c" * 32 + ".jpg.abcd1234")
    for path in (keep, old, other, hidden_tmp, stale_generated_tmp, fresh_capture_tmp):
        path.write_bytes(b"x")
    import os as _os
    keep_time = now - 100
    old_time = now - 90000
    stale_tmp_time = now - ii.EVIDENCE_TEMP_GRACE_SECONDS - 1
    fresh_tmp_time = now - ii.EVIDENCE_TEMP_GRACE_SECONDS + 1
    _os.utime(keep, (keep_time, keep_time))
    _os.utime(old, (old_time, old_time))
    _os.utime(stale_generated_tmp, (stale_tmp_time, stale_tmp_time))
    _os.utime(fresh_capture_tmp, (fresh_tmp_time, fresh_tmp_time))
    ii.cleanup_evidence_dir(str(tmp_path), now=now, ttl_seconds=86400)
    assert keep.exists()
    assert not old.exists()
    assert other.exists()
    assert hidden_tmp.exists()
    assert not stale_generated_tmp.exists()
    assert fresh_capture_tmp.exists()


# ---------------------------------------------------------------- wiring


def test_comment_path_files_after_diag_ingestion_and_is_enabled_by_default():
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "comment" / "comment.sh").read_text(encoding="utf-8")
    ingest = text.index('_ingest_stream_bug_reports_redacted "$classification_json"')
    call = text.index('_file_stream_bug_issues_from_classification "$classification_json"')
    assert ingest < call
    assert "COMMENT_BUG_ISSUE_ENABLED:-1" in text
    assert 'COMMENT_CLASSIFIER_BACKEND:-}" = "jev"' in text
    assert "COMMENT_BUG_ISSUE_TEXT_MODE:-redacted" in text
    assert "--game-switch-file" in text
    assert "--diagnostics-root" in text
    assert "--screenshot-file" in text
    assert "--operations-file" in text
    assert "comment_bug_issue_evidence" in text
    assert "comment_collect_issue_evidence" in text
    assert "docich.comment.screen_context" in text
    assert "screenshot_source:" in text
    assert "cleanup_evidence_dir" in text
    assert "is_prompt_change_request" in text
    assert 'comment_issue_game_state=$(_comment_profile_field "$_game_profile_json" game_state' in text
    assert 'category == "comment_advice"' in text
    assert "*stream_bug_report* | *comment_advice*" in text
    assert "hanjuku-hero | hanjuku-speedrun)" not in text
