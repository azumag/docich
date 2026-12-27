"""soren91 コーナー中のコメント返信エージェントチェーンの多段化を検証する。

2026-12-27 本番障害: soren91 モードでは COMMENT_SOREN91_AGENT +
COMMENT_SOREN91_FALLBACK のみが使われ、両方が scoped provider-failure
backoff に入った瞬間に返信生成が全滅した。soren91 固有チェーンの末尾に
COMMENT_AGENTS の未使用候補を連結する回帰テスト。
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "comment" / "comment.sh"
_CHAIN_KEYS = ("COMMENT_SOREN91_AGENT", "COMMENT_SOREN91_FALLBACK", "COMMENT_AGENTS")


class CommentReplyAgentChainTest(unittest.TestCase):
    def run_bash(self, body, env_overrides=None):
        env = os.environ.copy()
        # 実行環境の .env 由来値が結果を汚染しないよう対象キーだけ落とす。
        for key in _CHAIN_KEYS:
            env.pop(key, None)
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            ["bash", "-c", f"source {SCRIPT} && {body}"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def reply_list(self, mode, env_overrides=None):
        result = self.run_bash(
            f'_comment_reply_agent_list {mode}', env_overrides)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_soren91_appends_comment_agents_tail(self):
        chain = self.reply_list("soren91", {
            "COMMENT_SOREN91_AGENT": "amd:DeepSeek-V4.1-Flash",
            "COMMENT_SOREN91_FALLBACK": "opencode-go:muse-spark-1.2-contributor",
            "COMMENT_AGENTS": "amd:DeepSeek-V4.1-Flash,opencode-go:muse-ember-1.1,"
                              "opencode:deepseek-v4.1-flash-free,opencode-go:deepseek-v4.1-flash",
        })
        self.assertEqual(
            chain,
            "amd:DeepSeek-V4.1-Flash,opencode-go:muse-spark-1.2-contributor,"
            "opencode-go:muse-ember-1.1,opencode:deepseek-v4.1-flash-free,"
            "opencode-go:deepseek-v4.1-flash",
        )

    def test_soren91_head_order_is_preserved(self):
        chain = self.reply_list("soren91", {
            "COMMENT_SOREN91_AGENT": "local:fast",
            "COMMENT_AGENTS": "remote:a,local:fast,remote:b",
        })
        # soren91 固有の先頭が保たれ、通常チェーンの未使用候補だけが後ろへ。
        self.assertEqual(chain, "local:fast,remote:a,remote:b")

    def test_soren91_without_fallback_still_multistage(self):
        chain = self.reply_list("soren91", {
            "COMMENT_SOREN91_AGENT": "local:fast",
            "COMMENT_AGENTS": "remote:a,remote:b",
        })
        self.assertEqual(chain, "local:fast,remote:a,remote:b")

    def test_soren91_fallback_same_as_agent_is_not_duplicated(self):
        chain = self.reply_list("soren91", {
            "COMMENT_SOREN91_AGENT": "amd:X",
            "COMMENT_SOREN91_FALLBACK": "amd:X",
            "COMMENT_AGENTS": "opencode:y",
        })
        self.assertEqual(chain, "amd:X,opencode:y")

    # _peak_priority_agent_list の縮小スタブ。実装(soren core/helpers.sh)と
    # 同じく PREFERENCE 掲載項目を前方へ、残りを元の順で末尾に置く。
    _PEAK_STUB = (
        '_peak_priority_agent_list() { python3 -c \''
        'import sys; l=[x for x in sys.argv[1].split(",") if x]; '
        'p=[x for x in sys.argv[2].split(",") if x]; '
        'print(",".join([x for x in p if x in l]+[x for x in l if x not in p]))'
        "' \"$1\" \"${PEAK_HOURS_AGENT_PREFERENCE:-}\"; }"
    )

    def test_soren91_peak_reorder_stays_within_each_segment(self):
        # devin-review 指摘: 結合後リスト全体へのピーク並べ替えで通常候補が
        # 専用フォールバックを追い越していた。並べ替えはセグメント内限定。
        result = self.run_bash(
            f'{self._PEAK_STUB}; _comment_reply_agent_list soren91',
            {
                "COMMENT_SOREN91_AGENT": "amd:X",
                "COMMENT_SOREN91_FALLBACK": "spark:Y",
                "COMMENT_AGENTS": "ember:Z,deepseek:W",
                "PEAK_HOURS_AGENT_PREFERENCE": "ember:Z,amd:X",
            })
        self.assertEqual(result.returncode, 0, result.stderr)
        # 全体並べ替えなら amd:X,ember:Z,spark:Y,deepseek:W になるところ、
        # 専用チェーン amd:X,spark:Y の先頭優先が保たれる。
        self.assertEqual(
            result.stdout.strip(), "amd:X,spark:Y,ember:Z,deepseek:W")

    def test_soren91_peak_reorder_applies_within_dedicated_chain(self):
        # 専用チェーン内ではピーク優先順が反映される。
        result = self.run_bash(
            f'{self._PEAK_STUB}; _comment_reply_agent_list soren91',
            {
                "COMMENT_SOREN91_AGENT": "spark:Y",
                "COMMENT_SOREN91_FALLBACK": "amd:X",
                "COMMENT_AGENTS": "deepseek:W",
                "PEAK_HOURS_AGENT_PREFERENCE": "amd:X",
            })
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "amd:X,spark:Y,deepseek:W")

    def test_generation_site_skips_global_peak_reorder_for_soren91(self):
        # 呼び出し側で soren91 へ全体並べ替えしないことを構造的に確認する。
        # soren91 は else 側に進まず、全体並べ替えは非 soren91 のみ。
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(
            'if [ "$_comment_mode_generated" = "soren91" ]; then',
            text,
        )
        self.assertIn(
            'else\n\t\t\tcomment_agent_list=$(_peak_priority_agent_list "$comment_agent_list")',
            text,
        )

    def test_soren91_peak_note_compares_against_no_peak_chain(self):
        # soren91 の peak=1 マーカーは no_peak 変種との差分で立つ。
        # 並べ替えが変化しない設定では no_peak と一致する。
        result = self.run_bash(
            f'{self._PEAK_STUB}; '
            '_comment_reply_agent_list soren91 no_peak',
            {
                "COMMENT_SOREN91_AGENT": "amd:X",
                "COMMENT_SOREN91_FALLBACK": "spark:Y",
                "COMMENT_AGENTS": "ember:Z,deepseek:W",
                "PEAK_HOURS_AGENT_PREFERENCE": "ember:Z,amd:X",
            })
        self.assertEqual(result.returncode, 0, result.stderr)
        # no_peak ではピーク並べ替えが効かず宣言順のまま。
        self.assertEqual(
            result.stdout.strip(), "amd:X,spark:Y,ember:Z,deepseek:W")

    def test_soren91_peak_note_differs_when_reorder_changes_dedicated(self):
        # 専用チェーン内の並べ替えが実際に順序を変えると peak 差分が現れる。
        peaked = self.run_bash(
            f'{self._PEAK_STUB}; _comment_reply_agent_list soren91',
            {
                "COMMENT_SOREN91_AGENT": "spark:Y",
                "COMMENT_SOREN91_FALLBACK": "amd:X",
                "COMMENT_AGENTS": "deepseek:W",
                "PEAK_HOURS_AGENT_PREFERENCE": "amd:X",
            })
        no_peak = self.run_bash(
            f'{self._PEAK_STUB}; _comment_reply_agent_list soren91 no_peak',
            {
                "COMMENT_SOREN91_AGENT": "spark:Y",
                "COMMENT_SOREN91_FALLBACK": "amd:X",
                "COMMENT_AGENTS": "deepseek:W",
                "PEAK_HOURS_AGENT_PREFERENCE": "amd:X",
            })
        self.assertEqual(peaked.returncode, 0, peaked.stderr)
        self.assertEqual(no_peak.returncode, 0, no_peak.stderr)
        self.assertEqual(peaked.stdout.strip(), "amd:X,spark:Y,deepseek:W")
        self.assertEqual(no_peak.stdout.strip(), "spark:Y,amd:X,deepseek:W")
        self.assertNotEqual(peaked.stdout.strip(), no_peak.stdout.strip())

    def test_translation_falls_back_to_reply_chain_unreordered(self):
        # COMMENT_TRANSLATION_AGENTS 未設定時は返信チェーンをそのまま使い、
        # 翻訳側で全体並べ替えしないことを構造的に確認する。
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('translation_agents="$comment_agent_list"', text)

    def test_non_soren91_still_reorders_globally_at_generation_site(self):
        # 非 soren91 では従来どおり全体並べ替えが適用されることを確認する
        # （soren91 のガードで他モードが壊れていないこと）。
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(
            'else\n\t\t\tcomment_agent_list=$(_peak_priority_agent_list "$comment_agent_list")',
            text,
        )

    def test_non_soren91_modes_use_comment_agents_unchanged(self):
        expected = "amd:A,opencode-go:B,opencode:C"
        for mode in ("main", "hanjuku", "", "meriken"):
            with self.subTest(mode=mode):
                self.assertEqual(
                    self.reply_list(mode, {"COMMENT_AGENTS": expected}), expected)

    def test_defaults_when_env_unset(self):
        chain = self.reply_list("soren91")
        self.assertEqual(chain, "amd:DeepSeek-V4.1-Flash")

    def test_merge_helper_dedupes_trims_and_keeps_order(self):
        result = self.run_bash(
            '_comment_merge_agent_chains " a:1 , b:2 " "b:2,c:3,,a:1, d:4 "')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "a:1,b:2,c:3,d:4")

    def test_merge_helper_empty_inputs(self):
        result = self.run_bash('_comment_merge_agent_chains "" ""')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "")

    def test_generation_site_uses_reply_agent_list(self):
        # 呼び出し側がヘルパー経由で構築していることを構造的に確認する。
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(
            'comment_agent_list=$(_comment_reply_agent_list "$_comment_mode_generated")',
            text,
        )


if __name__ == "__main__":
    unittest.main()
