"""docich-owned comment prompt layer (#829 PR-3a): byte parity with the legacy
soviet_now shell, pinned by tests/fixtures/comment_prompt_golden.json.
No network, no secrets, no game checkout needed (the drift guard skips)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docich.comment import prompt  # noqa: E402

GOLDEN = json.loads((ROOT / "tests/fixtures/comment_prompt_golden.json").read_text(encoding="utf-8"))
SOVIET_NOW = ROOT / "games/soviet_now"


def legacy_shell_text(relpath):
    """Verbatim text of a legacy shell implementation file.

    After ADR 0006 PR12/14/16 the pin's ``broadcast/`` entries are fail-closed
    delegation shims whose canonical implementation lives in this repository
    under ``scripts/comment/`` — the same target production delegates to.
    """
    text = (SOVIET_NOW / relpath).read_text(encoding="utf-8")
    if "docich delegation target unavailable" not in text:
        return text
    candidate = ROOT / "scripts" / "comment" / relpath.rsplit("/", 1)[-1]
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return text


def test_golden_is_from_a_real_legacy_run():
    assert len(GOLDEN["provenance"]["soviet_now_commit"]) == 40
    assert len(GOLDEN["prompts"]) == 30
    assert sum("prompt" in case for case in GOLDEN["prompts"]) == 2


@pytest.mark.parametrize("case", GOLDEN["prompts"], ids=[f"{c['mode']}-{c['category']}" for c in GOLDEN["prompts"]])
def test_full_prompt_is_byte_identical_to_the_legacy_shell(case, tmp_path):
    ctx = GOLDEN["contexts"][case["mode"]]
    built = prompt.build_prompt(case["category"], ctx, comments_block=GOLDEN["comments_block"],
                                classifications=GOLDEN["classifications"],
                                gacha_list_file=tmp_path / "gacha.txt")
    rendered = prompt.with_reply_contract(built)
    if "prompt" in case:
        assert rendered == case["prompt"]
    raw = rendered.encode("utf-8")
    assert (len(raw), hashlib.sha256(raw).hexdigest()) == (case["bytes"], case["sha256"])


def test_chitchat_template_uses_ui_memo_for_targetless_surprise_reactions():
    text = prompt.asset("comment_response_chitchat.md")
    assert "short targetless surprise or reaction" in text
    assert "なぜですか？" in text and "どうしましたか？" in text
    assert "何かありましたか？" in text
    assert "do not force a game topic" in text


def test_reply_contract_forbids_downgrading_viewer_praise():
    contract = prompt.asset("comment_reply_contract.md")
    assert "視聴者の褒め言葉・好意・肯定的感想" in contract
    assert "「薄味」「淡白」「浅い」などと評価・格下げしない" in contract
    assert "相手の好意そのものを否定しない" in contract


def test_chitchat_template_exempts_praise_from_playful_teasing():
    text = prompt.asset("comment_response_chitchat.md")
    assert "compliment, praise, or positive reaction" in text
    assert "never call it 「薄味」「淡白」「浅い」" in text
    assert "do not apply to praise" in text
    assert "playful turn when natural for non-praise" in text


def test_chitchat_prompt_includes_praise_guard(tmp_path):
    ctx = dict(GOLDEN["contexts"]["main"])
    built = prompt.build_prompt(
        "chitchat",
        ctx,
        comments_block="もと子ちゃん: ええこというやん",
        classifications='[{"index":1,"user":"もと子ちゃん","comment":"ええこというやん","category":"chitchat"}]',
        gacha_list_file=tmp_path / "gacha.txt",
    )
    rendered = prompt.with_reply_contract(built)
    assert "視聴者の褒め言葉・好意・肯定的感想" in rendered
    assert "do not apply to praise" in rendered


def test_reply_contract_does_not_deny_fix_capability(tmp_path):
    """#8518: 視聴者報告 — 「原因を断定できない」「修正できない」と返信しない。

    不具合報告は改善メモ（CODEX_ADVICE）や不具合診断の記録・起票の仕組み
    （stream_bug_report 分類 → redacted diag event + GitHub issue）に載り、
    運用（自動起票・エージェント修正・デプロイ）が実際に原因調査と修正を
    行う。返信が運用の能力を否定するのは事実とずれるため、契約で明示的に
    抑止する。レンダリング済みプロンプトにも載ることを確認する。
    """
    contract = prompt.asset("comment_reply_contract.md")
    assert "「原因を断定できない」「修正できない」「直せない」" in contract
    assert "運用の能力を否定しないこと" in contract
    assert "調査・修正へ回る旨" in contract
    ctx = dict(GOLDEN["contexts"]["main"])
    built = prompt.build_prompt(
        "chitchat",
        ctx,
        comments_block="viewer: 原因を断定できないんですか",
        classifications='[{"index":1,"user":"viewer","comment":"x","category":"chitchat"}]',
        gacha_list_file=tmp_path / "gacha.txt",
    )
    rendered = prompt.with_reply_contract(built)
    assert "運用の能力を否定しないこと" in rendered


def test_mechanical_uncertainty_disclaimers_are_explicitly_suppressed():
    template = prompt.asset("comment_template.md")
    assert "「確認できていません」「確認できません」「手元のメモにはありません」「未確認です」" in template
    assert "感想・リアクション・ツッコミ・雑談" in template
    assert template.count("外部の事実確認が必要なら") == 1
    assert "推測を事実として述べないこと" in template
    contract = prompt.asset("comment_reply_contract.md")
    assert "システム・監査報告調の留保フレーズを反射的に使わない" in contract
    assert "知らない事実や数値を作らないこと" in contract
    assert "分かる範囲を先に答え" in contract
    for name in ("comment_response_game.md", "comment_response_chitchat.md"):
        text = prompt.asset(name)
        assert "audit-report-style Japanese disclaimers" in text
        assert "Never invent unsupported numbers, wins/losses, or screen details" in text


def test_announcement_template_is_wired_and_renders(tmp_path):
    assert prompt.category_template("announcement") == "comment_response_announcement.md"
    ctx = dict(GOLDEN["contexts"]["main"])
    built = prompt.build_prompt(
        "announcement",
        ctx,
        comments_block="dociai: 第15次遠征は終了しました。",
        classifications='[{"index":1,"user":"dociai","comment":"第15次遠征は終了しました。","category":"announcement"}]',
        gacha_list_file=tmp_path / "gacha.txt",
    )
    assert "Category: Announcement" in built
    assert "第15次遠征は終了しました。" in built
    assert "${self_chat_context}" not in built
    assert "${CATEGORY_COMMENTS}" not in built
    rendered = prompt.with_reply_contract(built)
    assert "分類が announcement の行" in rendered


def test_poll_results_are_expanded_not_just_read_aloud():
    # The poll worker only posts to chat; this reading is the single spoken one.
    for name in ("comment_response_announcement.md", "comment_template.md"):
        rule = next(line for line in prompt.asset(name).splitlines() if "「アンケート結果：」" in line)
        assert "4-6 sentences" in rule or "4〜6文" in rule


def test_mode_assets_equal_the_legacy_context_values():
    for mode in prompt.MODES:
        expected = GOLDEN["contexts"][mode]
        for name, value in prompt.mode_assets(mode).items():
            assert value == expected[name], (mode, name)


@pytest.mark.parametrize("case", GOLDEN["sanitize"])
def test_sanitize_context(case):
    assert prompt.sanitize_context(case["input"]) == case["output"]


@pytest.mark.parametrize("case", GOLDEN["prompt_defaults"])
def test_defaults_resolution(case):
    resolved = prompt.with_defaults(case["input"])
    assert {name: resolved[name] for name in case["output"]} == case["output"]


@pytest.mark.parametrize("case", GOLDEN["dominant_category"])
def test_dominant_category(case):
    expected = case["output"].rstrip("\n") if case["rc"] == 0 else None
    assert prompt.dominant_category(case["classification"]) == expected


def test_sanitize_context_preserves_display_names_ending_in_429():
    line = "的中率トップは同志Alice429（1回中1回）。"
    assert prompt.sanitize_context(line) == line
    assert prompt.sanitize_context("HTTP 429 Too Many Requests") == prompt.NONE
    assert prompt.sanitize_context("API error: 429") == prompt.NONE


def test_429_error_pattern_is_synchronized_with_shell_and_contexts():
    canonical = next(pattern.pattern for pattern in prompt._ERROR_PATTERNS
                     if "rate limit" in pattern.pattern)
    shell = (ROOT / "scripts/comment/comment.sh").read_text(encoding="utf-8")
    contexts = (ROOT / "src/docich/comment/contexts.py").read_text(encoding="utf-8")
    assert shell.count(canonical) == 2
    assert contexts.count(canonical) == 1


def test_dominant_category_rejects_malformed_rows_like_the_legacy_exit_1():
    assert prompt.dominant_category(["not-a-dict"]) is None
    assert prompt.dominant_category("[]") is None


# ------------------------------------------------- catchphrase cooldown (#ソ連定番フレーズ抑制)

def test_catchphrase_cooldown_note_detects_and_lists_terms():
    note = prompt.catchphrase_cooldown_note("[10:00] 私の国では計画経済で回っています\n[10:05] 五か年計画は順調です")
    assert "頻度注意" in note
    for term in ("私の国では", "計画経済", "五か年計画"):
        assert term in note
    assert "例外" in note


def test_catchphrase_cooldown_note_empty_without_hits():
    assert prompt.catchphrase_cooldown_note("") == ""
    assert prompt.catchphrase_cooldown_note("（なし）") == ""
    assert prompt.catchphrase_cooldown_note("[10:00] 盤面の高さが心配です\n[10:05] 次のピースは何でしょう") == ""


def test_catchphrase_cooldown_note_respects_lookback():
    ctx = "[09:00] 私の国では配給が安定しています\n[10:00] こんにちは\n[10:05] 盤面きれいですね"
    assert prompt.catchphrase_cooldown_note(ctx, lookback_lines=2) == ""
    assert prompt.catchphrase_cooldown_note(ctx, lookback_lines=3) != ""


def test_catchphrase_cooldown_note_does_not_double_count_overlapping_terms():
    note = prompt.catchphrase_cooldown_note("[10:00] 私の国では粛清を恐れます")
    assert "私の国では" in note and "私の国）" not in note


def test_build_prompt_appends_cooldown_note_only_when_detected(tmp_path):
    ctx = dict(GOLDEN["contexts"]["main"])
    ctx["recent_spoken_comment_context"] = "[10:00] 私の国では計画経済です"
    rendered = prompt.build_prompt("chitchat", ctx, comments_block=GOLDEN["comments_block"],
                                   classifications=GOLDEN["classifications"],
                                   gacha_list_file=tmp_path / "gacha.txt")
    assert "【頻度注意】" in rendered and "計画経済" in rendered
    # 呼び出し側の ctx は変更しない
    assert "頻度注意" not in ctx["recent_spoken_comment_context"]

    clean = dict(ctx)
    clean["recent_spoken_comment_context"] = "[10:00] 盤面きれいですね"
    rendered_clean = prompt.build_prompt("chitchat", clean, comments_block=GOLDEN["comments_block"],
                                         classifications=GOLDEN["classifications"],
                                         gacha_list_file=tmp_path / "gacha.txt")
    assert "【頻度注意】" not in rendered_clean


def test_catchphrase_cooldown_note_matches_the_legacy_shell():
    """docich の注記文は soviet_now ``_build_soviet_catchphrase_note`` と
    バイト一致すること(挙動パリティ)。サブモジュール未取得なら skip。"""
    if not (SOVIET_NOW / "broadcast/comment.sh").is_file():
        pytest.skip("games/soviet_now not checked out")
    import subprocess
    src = legacy_shell_text("broadcast/comment.sh")
    start = src.index("_build_soviet_catchphrase_note() {")
    end = src.index("\n}\n", start) + len("\n}\n")
    fn = src[start:end]
    samples = [
        "[10:00] 私の国では計画経済で回っています\n[10:05] 五か年計画は順調です",
        "[10:00] 盤面の高さが心配です",
        "",
        "[09:00] 私の国では配給が安定しています\n[10:00] こんにちは\n[10:05] 盤面きれいですね",
    ]
    for text in samples:
        legacy = subprocess.run(
            ["bash", "-c", fn + '\n_build_soviet_catchphrase_note "$1"', "_", text],
            capture_output=True, text=True).stdout
        assert prompt.catchphrase_cooldown_note(text) == legacy.rstrip("\n"), text


@pytest.mark.parametrize("case", GOLDEN["english_count"])
def test_english_count(case):
    assert str(prompt.english_count(case["classification"])) == case["output"].strip()


@pytest.mark.parametrize("case", GOLDEN["formatted_classifications"])
def test_format_classifications(case):
    assert prompt.format_classifications(case["classification"], case["batch_lines"]) == case["output"].rstrip("\n")


def test_format_classifications_failure_is_empty_as_a_whole():
    assert prompt.format_classifications([{"index": 1}, "bad"], ["u: c"]) == ""


@pytest.mark.parametrize("case", GOLDEN["gacha_completion_note"])
def test_gacha_completion_note_and_its_list_file(case, tmp_path):
    list_file = tmp_path / "gacha.txt"
    list_file.write_text(case["known"], encoding="utf-8")
    assert prompt.gacha_completion_note(case["block"], list_file) == case["note"]
    assert list_file.read_text(encoding="utf-8") == case["known_after"]


def test_time_period_for_every_hour():
    assert {f"{h:02d}": prompt.time_period(h) for h in range(24)} == GOLDEN["time_period"]


def test_retry_prompt_appends_the_legacy_addendum_and_mode_policy():
    assert prompt.retry_prompt("P", "main") == "P" + GOLDEN["retry_addendum_heredoc"]
    assert prompt.retry_prompt("P", "soren91") == ("P" + GOLDEN["retry_addendum_heredoc"]
                                                   + GOLDEN["soren91_retry_length_policy"] + "\n")


def test_envsubst_semantics():
    names = ("a", "b_1")
    assert prompt.envsubst("$a ${a} $b_1x ${b_1} $c ${c} $$a ${a", names, {"a": "$b_1", "b_1": "B"}) \
        == "$b_1 $b_1 $b_1x B $c ${c} $$b_1 ${a"
    assert prompt.envsubst("$aの", names, {"a": "A"}) == "Aの"  # ASCII identifiers only
    assert prompt.envsubst("[$a]", names, {}) == "[]"  # listed but unset -> empty


def test_gacha_list_file_default_matches_the_legacy_resolution():
    assert prompt.gacha_list_file({}) == Path("tmp/history/gacha_completed_users.txt")
    assert prompt.gacha_list_file({"TMP_HISTORY_DIR": "h"}) == Path("h/gacha_completed_users.txt")
    assert prompt.gacha_list_file({"GACHA_COMPLETED_USERS_FILE": "g.txt", "TMP_HISTORY_DIR": "h"}) == Path("g.txt")


# ------------------------------------------------------------------ drift guard

LEGACY_ASSETS = [p.name for p in prompt.PROMPTS_DIR.glob("*.md")
                 if p.name.startswith(("comment_template", "comment_response_", "comment_persona_",
                                       "comment_ui_memo_", "comment_channel_intro_", "comment_game_rules",
                                       "speech_vocabulary_rule"))]


@pytest.mark.parametrize("name", sorted(LEGACY_ASSETS))
def test_legacy_copy_has_not_drifted_while_soviet_now_still_serves_replies(name):
    """Until the comment cutover, soviet_now still renders live replies from its
    own copies: a prompt edit there must be mirrored here (and vice versa)."""
    legacy = SOVIET_NOW / "prompts" / name
    if not legacy.is_file():
        pytest.skip("games/soviet_now not checked out")
    assert (prompt.PROMPTS_DIR / name).read_bytes() == legacy.read_bytes()


def test_extracted_heredocs_have_not_drifted():
    comment_sh = SOVIET_NOW / "broadcast/comment.sh"
    if not comment_sh.is_file():
        pytest.skip("games/soviet_now not checked out")
    for source, asset, marker in (("broadcast/comment.sh", "comment_reply_contract.md", "COMMENTREPLYCONTRACT"),
                                  ("broadcast/comment.sh", "comment_retry_addendum.md", "RETRYCOMMENT"),
                                  ("broadcast/comment_runtime_policy.sh", "comment_reply_policy_contract.md",
                                   "COMMENTRUNTIMEPOLICY")):
        text = legacy_shell_text(source)
        start = text.index(f"<<'{marker}'\n") + len(marker) + 5
        assert text[start:text.index(f"{marker}\n", start)] == prompt.asset(asset), asset


def test_only_the_reply_contract_is_rewrapped_by_later_legacy_layers():
    """The golden loads eloop_lib.sh like production; if another layer starts
    wrapping a prompt function, the port (and this list) must be revisited."""
    # After ADR 0006 PR12/14/16 the canonical implementation (and thus the
    # layering this guard watches) lives in this repository's scripts/comment/;
    # the pin's broadcast/ entries are delegation shims to the same files.
    import subprocess
    wrapped = subprocess.run(
        ["git", "-C", str(ROOT), "grep", "-l", "-E",
         r"^(_build_category_prompt|_append_comment_reply_contract|_build_gacha_completion_note|"
         r"_sanitize_comment_prompt_context|_comment_classification_english_count)\(\)", "--",
         "scripts/comment/*.sh"],
        capture_output=True, text=True).stdout.split()
    assert sorted(wrapped) == ["scripts/comment/comment.sh", "scripts/comment/comment_runtime_policy.sh"]


def test_golden_regenerates_identically_on_this_linux_host():
    """CI (Ubuntu, submodule checked out): a fresh run of the legacy at the
    checked-out gitlink must equal the committed golden (provenance commit aside)."""
    import subprocess
    if not (SOVIET_NOW / "eloop_lib.sh").is_file() or sys.platform != "linux":
        pytest.skip("needs the soviet_now checkout on Linux (GNU tools, like production)")
    out = Path(subprocess.check_output(["mktemp"], text=True).strip())
    subprocess.run([sys.executable, str(ROOT / "scripts/golden/comment_prompt_golden.py"),
                    "--soviet-now", str(SOVIET_NOW), "--out", str(out)], check=True, capture_output=True)
    fresh = json.loads(out.read_text(encoding="utf-8"))
    fresh["provenance"].pop("soviet_now_commit")
    pinned = json.loads(json.dumps(GOLDEN))
    pinned["provenance"].pop("soviet_now_commit")
    # Against the *checked-out* gitlink: a legacy change fails here until the port follows.
    assert fresh == pinned


# --------------------------------------------------------- batched golden shell parity

def _golden_shell_helpers():
    scripts = str(ROOT / "scripts/golden")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import comment_prompt_golden
    return comment_prompt_golden


def _fake_legacy_checkout(tmp_path):
    checkout = tmp_path / "legacy"
    checkout.mkdir()
    (checkout / "eloop_lib.sh").write_text(
        'LOADER_SAW="${PARITY_ENV:-unset}"\n'
        'PARITY_ENV="loader-overrode"\n',
        encoding="utf-8",
    )
    return checkout


def test_bash_many_matches_bash_io_env_and_stderr_contract(tmp_path):
    golden = _golden_shell_helpers()
    checkout = _fake_legacy_checkout(tmp_path)
    script = (
        'printf "%s|%s|" "$LOADER_SAW" "$PARITY_ENV"; '
        'cat; '
        'printf "|%s|%s" "$1" "$2"; '
        'printf "ignored-stderr" >&2'
    )
    stdin = "line1\r\nline2\r\n"
    args = ("a b", "x'y")
    env = {"PARITY_ENV": "from-env"}
    expected = golden.bash(script, checkout, env=env, stdin=stdin, args=args)
    assert golden.bash_many(
        checkout, [{"script": script, "stdin": stdin, "args": args}], env=env
    ) == [(expected, 0)]


def test_bash_many_failure_matches_bash_stderr_and_is_fail_fast(tmp_path):
    golden = _golden_shell_helpers()
    checkout = _fake_legacy_checkout(tmp_path)
    script = 'printf "legacy-boom" >&2; exit 7'
    with pytest.raises(SystemExit) as single:
        golden.bash(script, checkout)

    sentinel = tmp_path / "must-not-run"
    with pytest.raises(SystemExit) as batch:
        golden.bash_many(
            checkout,
            [
                {"script": script},
                {"script": 'printf ran > "$SENTINEL"',
                 "env": {"SENTINEL": str(sentinel)}},
            ],
        )

    assert str(batch.value) == str(single.value)
    assert not sentinel.exists()


def test_bash_many_keeps_old_marker_looking_stdout_opaque(tmp_path, monkeypatch):
    golden = _golden_shell_helpers()
    checkout = _fake_legacy_checkout(tmp_path)
    # The previous stdout framing used this value when os.urandom returned
    # eight zero bytes. Pinning it makes the regression fail on that parser.
    monkeypatch.setattr(golden.os, "urandom", lambda size: b"\0" * size)
    payload = (
        "__docich_batch_0000000000000000[0]\n"
        "legacy-output\n"
        "__docich_batch_0000000000000000[0]=rc=9\n"
    )
    expected = golden.bash("cat", checkout, stdin=payload)
    assert golden.bash_many(
        checkout, [{"script": "cat", "stdin": payload}]
    ) == [(expected, 0)]



def test_bash_many_preserves_loader_errexit_semantics(tmp_path):
    golden = _golden_shell_helpers()
    checkout = tmp_path / "legacy-errexit"
    checkout.mkdir()
    (checkout / "eloop_lib.sh").write_text("set -e\n", encoding="utf-8")
    script = 'false; printf "must-not-print"'

    with pytest.raises(SystemExit) as single:
        golden.bash(script, checkout)
    with pytest.raises(SystemExit) as batch:
        golden.bash_many(checkout, [{"script": script}])

    assert str(batch.value) == str(single.value)


# ------------------------------------------------- comment.sh sanitizer / defaults block

COMMENT_SH = ROOT / "scripts/comment/comment.sh"
BASH = shutil.which("bash") or "/bin/bash"
_DEFAULTS_START = "\t\t# Pre-resolve defaults for envsubst\n"
_DEFAULTS_END = "\n\n\t\t# Export all template variables"
_DEFAULTS_FIRST_BATCH_NAMES = {
    "comment_batch_context",
    "strategy_advice_candidates",
    "comment_advice_candidates",
    "codex_advice_candidates",
    "comment_advice_context",
    "previous_comments_context",
    "recent_spoken_comment_context",
    "viewer_memory_context",
    "comment_followup_hints",
    "comment_ops_context",
    "self_chat_context",
}
_DEFAULTS_OUTPUT_NAMES = (
    "comment_batch_context",
    "strategy_advice_candidates",
    "comment_advice_candidates",
    "codex_advice_candidates",
    "comment_advice_context",
    "previous_comments_context",
    "recent_spoken_comment_context",
    "viewer_memory_context",
    "comment_followup_hints",
    "celebration_history_context",
    "comment_thumbnail_ocr_context",
    "game_state_context",
    "comment_ops_context",
    "self_chat_context",
)


def _run_comment_sh(script, args=()):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PYTHONUTF8", "1")
    return subprocess.run(
        [BASH, "-c", "source " + shlex.quote(str(COMMENT_SH)) + "\n" + script, "test", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        timeout=60,
    )


def _split_nul(raw: bytes):
    assert raw.endswith(b"\0"), raw
    return raw[:-1].split(b"\0")


def test_sanitize_batch_matches_single_in_order(tmp_path):
    values = [
        "",
        "   \n\n",
        "  前後空白+改行  \n",
        "Error: drop\n✗ read failed\n→ grep\n残す",
        "日本語の行\nHTTP 429 Too Many Requests\n残す",
        "タブ\tと行末空白   \n次の行  ",
        "（なし）",
        "  \n\nError: x\n盤面A\n",
    ]
    input_file = tmp_path / "input.bin"
    out_single = tmp_path / "single.bin"
    out_batch = tmp_path / "batch.bin"
    input_file.write_bytes(b"\0".join(v.encode("utf-8") for v in values) + b"\0")
    script = r'''
input_file="$1"
out_single="$2"
out_batch="$3"
_sanitize_comment_prompt_context_batch < "$input_file" > "$out_batch"
: > "$out_single"
while IFS= read -r -d '' item; do
	single=$(printf '%s' "$item" | _sanitize_comment_prompt_context)
	printf '%s\0' "$single" >> "$out_single"
done < "$input_file"
'''
    proc = _run_comment_sh(script, (str(input_file), str(out_single), str(out_batch)))
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    single = _split_nul(out_single.read_bytes())
    batch = _split_nul(out_batch.read_bytes())
    assert len(single) == len(values)
    assert len(batch) == len(values)
    assert single == batch
    assert [p.decode("utf-8") for p in batch] == [prompt.sanitize_context(v) for v in values]


def test_shell_defaults_block_matches_golden_defaults():
    text = COMMENT_SH.read_text(encoding="utf-8")
    assert text.count(_DEFAULTS_START) == 1
    assert text.count(_DEFAULTS_END) == 1
    start = text.index(_DEFAULTS_START)
    end = text.index(_DEFAULTS_END, start)
    block = text[start:end]
    for case in GOLDEN["prompt_defaults"]:
        lines = ["unset " + " ".join(_DEFAULTS_OUTPUT_NAMES)]
        for name, value in case["input"].items():
            # By this point the front-context batch has already sanitized these
            # variables in production; only the two late contexts enter this block raw.
            if name in _DEFAULTS_FIRST_BATCH_NAMES:
                value = prompt.sanitize_context(value)
            lines.append(f"{name}={shlex.quote(value)}")
        lines.append(block)
        lines.append(
            "printf '%s\\0' "
            + " ".join(f'"${{{name}-}}"' for name in _DEFAULTS_OUTPUT_NAMES)
        )
        proc = _run_comment_sh("\n".join(lines) + "\n")
        assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
        parts = _split_nul(proc.stdout)
        assert len(parts) == len(_DEFAULTS_OUTPUT_NAMES)
        got = {
            name: part.decode("utf-8")
            for name, part in zip(_DEFAULTS_OUTPUT_NAMES, parts)
        }
        expected = dict(case["output"])
        for name in _DEFAULTS_FIRST_BATCH_NAMES:
            if name in case["input"]:
                expected[name] = prompt.sanitize_context(case["input"][name])
        assert got == expected


def test_sanitize_or_none_short_circuits_empty_without_sanitizer(tmp_path):
    log = tmp_path / "called.log"
    input_log = tmp_path / "input.log"
    script = r'''
log="$1"
input_log="$2"
_sanitize_comment_prompt_context() {
	printf 'CALLED\n' >> "$log"
	cat > "$input_log"
	printf 'STUBBED'
}
r_empty=$(_sanitize_comment_prompt_context_or_none "")
if [ -e "$log" ]; then empty_called=1; else empty_called=0; fi
r_nonempty=$(_sanitize_comment_prompt_context_or_none "abc")
printf '%s\0%s\0%s\0' "$r_empty" "$r_nonempty" "$empty_called"
'''
    proc = _run_comment_sh(script, (str(log), str(input_log)))
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    parts = [p.decode("utf-8") for p in _split_nul(proc.stdout)]
    assert parts == ["（なし）", "STUBBED", "0"]
    assert log.read_text(encoding="utf-8") == "CALLED\n"
    assert input_log.read_text(encoding="utf-8") == "abc"

    real_values = ["", "   \n\n", "Error: x\n盤面A"]
    lines = []
    for i, value in enumerate(real_values):
        q = shlex.quote(value)
        lines.append(f"v{i}={q}")
        lines.append(f'r{i}=$(_sanitize_comment_prompt_context_or_none "$v{i}")')
        lines.append(f"s{i}=$(printf '%s' \"$v{i}\" | _sanitize_comment_prompt_context)")
    lines.append(
        "printf '%s\\0' "
        + " ".join(f'"${{r{i}}}" "${{s{i}}}"' for i in range(len(real_values)))
    )
    proc = _run_comment_sh("\n".join(lines) + "\n")
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    parts = [p.decode("utf-8") for p in _split_nul(proc.stdout)]
    assert len(parts) == len(real_values) * 2
    for i, value in enumerate(real_values):
        assert parts[2 * i] == parts[2 * i + 1]
        assert parts[2 * i] == prompt.sanitize_context(value)
    assert parts[0] == "（なし）"
    assert parts[2] == "（なし）"
    assert parts[4] == "盤面A"


def test_sanitize_front_context_batch_12_values_match_single(tmp_path):
    values = [
        "",
        "   \n\n",
        "直前コメント\nError: drop",
        "盤面A\n✗ read failed\n残す",
        "HTTP 429 Too Many Requests",
        "（なし）",
        "  前後空白  ",
        "タブ\tと行末   \n次の行",
        "Error: 私の国では計画経済",
        "→ grep\nread ok",
        "日本語\n\n複数行",
        "最後の値",
    ]
    assert len(values) == 12
    input_file = tmp_path / "input.bin"
    out_single = tmp_path / "single.bin"
    out_batch = tmp_path / "batch.bin"
    input_file.write_bytes(b"\0".join(v.encode("utf-8") for v in values) + b"\0")
    script = r'''
input_file="$1"
out_single="$2"
out_batch="$3"
_sanitize_comment_prompt_context_batch < "$input_file" > "$out_batch"
: > "$out_single"
while IFS= read -r -d '' item; do
	single=$(printf '%s' "$item" | _sanitize_comment_prompt_context)
	printf '%s\0' "$single" >> "$out_single"
done < "$input_file"
'''
    proc = _run_comment_sh(script, (str(input_file), str(out_single), str(out_batch)))
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    single = _split_nul(out_single.read_bytes())
    batch = _split_nul(out_batch.read_bytes())
    assert len(single) == len(values)
    assert len(batch) == len(values)
    assert single == batch
    assert [p.decode("utf-8") for p in batch] == [prompt.sanitize_context(v) for v in values]


def _run_comment_sh_at(cwd, script, args=(), env=None):
    base = dict(os.environ)
    base["PYTHONIOENCODING"] = "utf-8"
    base.setdefault("PYTHONUTF8", "1")
    base["COMMENT_SH"] = str(COMMENT_SH)
    if env:
        base.update(env)
    return subprocess.run(
        [BASH, "-c", script, "test", *args],
        cwd=cwd,
        env=base,
        capture_output=True,
        timeout=60,
    )


_FRONT_CONTEXT_HARNESS = r'''
source "$COMMENT_SH"
log(){ printf '%s\n' "$*" >> "$LOG_FILE"; }
_kill_comment_gen(){ :; }
_comment_failure_backoff_remaining(){ printf '0'; }
_filter_already_processed_comment_lines(){ printf '%s' "$1"; }
_comment_needs_thumbnail_context(){ return 1; }
_split_self_comment_batch(){
  printf '%s\n' 'viewer1: 画面見て' > "$3"
  : > "$4"
  printf '%s\n' 'dociai: 自分の投稿' > "$5"
  printf '%s\n' '{"login":"dociai"}' > "$6"
  return 0
}
_comment_batch_metadata_path(){ printf '%s.meta' "$1"; }
_is_recent_comment_batch_processed(){ return 1; }
_is_comment_batch_inflight(){ return 1; }
_mark_comment_batch_inflight(){ :; }
_clear_comment_batch_inflight(){ :; }
_mark_comment_batch_processed(){ :; }
_record_processed_comment_lines(){ :; }
_has_processed_comment_line(){ return 1; }
_write_comment_gen_detail(){ :; }
_radio_past_topics_block(){ :; }
_broadcast_host_mode(){ printf main; }
_comment_game_profile(){ :; }
_comment_log_game_profile(){ :; }
_comment_profile_field(){ return 1; }
_build_comment_game_context(){ :; }
_build_comment_celebration_history_context(){ :; }
_build_self_chat_context(){
  if [ -s "${1:-}" ]; then printf 'SELF_PRESENT:%s\n' "$1" >> "$ORDER_LOG"; else printf 'SELF_MISSING:%s\n' "${1:-}" >> "$ORDER_LOG"; fi
  printf 'self raw line\nError: drop'
}
_build_recent_spoken_comment_context(){ printf '私の国では計画経済\nError: drop'; }
_build_comment_viewer_memory_context(){ :; }
_build_comment_ops_context(){ :; }
_build_comment_followup_hints(){ :; }
_extract_structured_advice_from_comments(){ :; }
_read_advice_context_tail(){ :; }
eval "$(declare -f _build_soviet_catchphrase_note | sed '1s/_build_soviet_catchphrase_note/_orig_build_soviet_catchphrase_note/')"
_build_soviet_catchphrase_note(){
  printf 'CATCHPHRASE:%s\n' "${1:-}" >> "$ORDER_LOG"
  _orig_build_soviet_catchphrase_note "$@"
}
eval "$(declare -f _sanitize_comment_prompt_context_batch | sed '1s/_sanitize_comment_prompt_context_batch/_orig_sanitize_comment_prompt_context_batch/')"
_sanitize_comment_prompt_context_batch(){
  printf 'BATCH_START\n' >> "$ORDER_LOG"
  local _in _out
  _in=$(mktemp)
  _out=$(mktemp)
  cat > "$_in"
  cat "$_in" >> "$BATCH_INPUT_FILE"
  _orig_sanitize_comment_prompt_context_batch < "$_in" > "$_out"
  cat "$_out" >> "$BATCH_OUTPUT_FILE"
  printf 'BATCH_DONE\n' >> "$ORDER_LOG"
  cat "$_out"
  rm -f "$_in" "$_out"
}
eval "$(declare -f _sanitize_comment_prompt_context | sed '1s/_sanitize_comment_prompt_context/_orig_sanitize_comment_prompt_context/')"
_sanitize_comment_prompt_context(){
  printf 'SINGLE\n' >> "$ORDER_LOG"
  _orig_sanitize_comment_prompt_context "$@"
}
_classify_comments(){ printf '[]'; }
_apply_announcement_classification(){ printf '%s' "$1"; }
_comment_classification_english_count(){ printf '0'; }
_comment_category_allows_advice_append(){ return 0; }
_append_structured_strategy_advice_at_intake(){ :; }
_queue_stream_bug_reports_from_classification(){ :; }
_ingest_stream_bug_reports_redacted(){ :; }
_maybe_gc_redacted_diag_spool(){ :; }
_comment_special_corner_memo(){ :; }
_comment_profile_apply_persona(){ return 1; }
_comment_generate_attempt_text(){ printf 'viewer1: 了解です。'; return 0; }
_my_pid(){ printf '%s' "$$"; }
disown(){ :; }
COMMENT_QUEUE_DIR=tmp/.comment_queue
COMMENT_GEN_STATE_FILE=tmp/state/generation
COMMENT_GEN_DETAIL_FILE=tmp/state/detail.json
COMMENT_BATCH_HISTORY_FILE=tmp/state/batch_history
COMMENT_BATCH_INFLIGHT_FILE=tmp/state/inflight
COMMENT_BATCH_DEDUP_TTL=900
COMMENT_PROCESSED_LINES_FILE=tmp/state/processed
COMMENT_PROCESSED_LINES_TTL=900
COMMENT_PROCESSED_LINES_MAX=4000
COMMENT_ADVICE_FILE=tmp/advice
COMMENT_SPOKEN_HISTORY_DIR=tmp/state/spoken
COMMENT_SPOKEN_HISTORY_MAX_FILES=20
COMMENT_CONTEXT_HISTORY_FILE=tmp/.viewer_chat/comment_context_history.log
ELOOP_LIB_DIR="$LIB_DIR"
COMMENT_THUMBNAIL_OCR_CACHE_FILE=tmp/state/comment_thumbnail_ocr_cache.json
generate_comment_response twitch
wait
'''


def test_front_context_batch_wiring_and_catchphrase_order(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    for rel in ("tmp/.twitch_chat", "tmp/.comment_queue", "tmp/state", "tmp/.viewer_chat"):
        (work / rel).mkdir(parents=True, exist_ok=True)
    (work / "tmp/twitch_comments.txt").write_text("viewer1: 画面見て\n", encoding="utf-8")
    history = work / "tmp/.viewer_chat/comment_context_history.log"
    old_lines = [f"old-{i}" for i in range(1, 14)]
    history.write_text("\n".join(old_lines) + "\n", encoding="utf-8")
    (work / "twitch_chat.sh").write_text(
        '#!/bin/bash\ncase "$1" in fetch) exit 0;; ack-batch) exit 0;; esac\n',
        encoding="utf-8",
    )
    (work / "twitch_chat.sh").chmod(0o755)
    lib_dir = tmp_path / "lib"
    (lib_dir / "soren91").mkdir(parents=True)
    (lib_dir / "soren91/result_screen_ocr.mjs").write_text("// stub\n", encoding="utf-8")
    prompts = lib_dir / "prompts"
    prompts.mkdir()
    for name in (
        "comment_persona_main.md",
        "comment_ui_memo_main.md",
        "comment_channel_intro_main.md",
        "comment_game_rules.md",
        "comment_game_rules_ja.md",
        "comment_template.md",
    ):
        (prompts / name).write_text("stub\n", encoding="utf-8")
    (lib_dir / "lib").mkdir()
    order_log = tmp_path / "order.log"
    batch_input = tmp_path / "batch.in"
    batch_output = tmp_path / "batch.out"
    log_file = tmp_path / "log.txt"
    (tmp_path / "home").mkdir()
    proc = _run_comment_sh_at(
        work,
        _FRONT_CONTEXT_HARNESS,
        env={
            "LIB_DIR": str(lib_dir),
            "LOG_FILE": str(log_file),
            "ORDER_LOG": str(order_log),
            "BATCH_INPUT_FILE": str(batch_input),
            "BATCH_OUTPUT_FILE": str(batch_output),
            "HOME": str(tmp_path / "home"),
            "PYTHONPATH": str(ROOT / "src"),
        },
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")

    order_lines = order_log.read_text(encoding="utf-8").splitlines()
    assert "SINGLE" not in order_lines
    assert order_lines.count("BATCH_START") == 2
    assert order_lines.count("BATCH_DONE") == 2
    catchphrase_lines = [line for line in order_lines if line.startswith("CATCHPHRASE:")]
    assert catchphrase_lines == ["CATCHPHRASE:私の国では計画経済"]
    self_lines = [
        line for line in order_lines
        if line.startswith("SELF_PRESENT:") or line.startswith("SELF_MISSING:")
    ]
    assert len(self_lines) == 1
    assert self_lines[0].startswith("SELF_PRESENT:")
    self_path = Path(self_lines[0].split(":", 1)[1])
    assert not self_path.exists()
    assert order_lines.index(self_lines[0]) < order_lines.index("BATCH_START")
    batch_starts = [i for i, line in enumerate(order_lines) if line == "BATCH_START"]
    batch_dones = [i for i, line in enumerate(order_lines) if line == "BATCH_DONE"]
    catchphrase_index = order_lines.index("CATCHPHRASE:私の国では計画経済")
    assert batch_dones[0] < catchphrase_index < batch_starts[1]

    in_parts = [part.decode("utf-8") for part in _split_nul(batch_input.read_bytes())]
    out_parts = [part.decode("utf-8") for part in _split_nul(batch_output.read_bytes())]
    assert len(in_parts) == 15
    assert len(out_parts) == 15
    expected_prev = "\n".join(old_lines[-12:])
    assert in_parts[0] == expected_prev
    assert out_parts[0] == expected_prev
    assert "viewer1: 画面見て" not in in_parts[0]
    assert in_parts[2] == "self raw line\nError: drop"
    assert out_parts[2] == "self raw line"
    assert in_parts[3] == "私の国では計画経済\nError: drop"
    assert out_parts[3] == "私の国では計画経済"
    assert out_parts[4] == "（該当する投稿者別メモなし）"
    assert out_parts[5] == "（取得失敗）"
    assert in_parts[12:14] == ["（通常コメントのためサムネイルOCR省略）", "（取得失敗）"]
    assert out_parts[12:14] == in_parts[12:14]
    assert in_parts[14].startswith("【頻度注意】直近の返答でソ連定番フレーズ")
    assert out_parts[14] == in_parts[14]
    assert history.read_text(encoding="utf-8").splitlines() == old_lines + ["viewer1: 画面見て"]
