"""The stream category follows the running game through the reviewed script."""
from __future__ import annotations

import os
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich import stream_category_runner  # noqa: E402
from docich.adapters.program import PAPER_VIEW_NAME  # noqa: E402
from docich.stream_category import (  # noqa: E402
    PAPER_CATEGORY_ID,
    PAPER_CATEGORY_NAME,
    MYSTERY_CATEGORY_ID,
    MYSTERY_CATEGORY_NAME,
    MYSTERY_VIEW_NAME,
    SCRIPT_NAME,
    StreamCategoryError,
    announce_running_view,
    announce_stream_game,
    announce_stream_paper,
    announce_stream_mystery,
    announce_stream_flyhome,
    announce_running_view,
    FLYHOME_CATEGORY_ID,
    FLYHOME_CATEGORY_NAME,
    commit_hook,
    script_path,
    twitch_category,
    viewer_title_args,
    VIEWER_GAME_NAMES,
    VIEW_TAGS,
    intended_stream_game,
    last_announced_game,
    reconcile_stream_metadata,
)


class StreamCategoryTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        (self.root / "config" / "games").mkdir(parents=True)
        self.soren = (self.root / "soren")
        self.soren.mkdir()
        self.soren = self.soren.resolve()
        (self.root / "config" / "docich.toml").write_text(
            "[paths]\nstate_dir = \"run\"\ngames_dir = \"config/games\"\n"
            f"[webui]\nsoren_root = \"{self.soren}\"\n",
            encoding="utf-8",
        )
        self._write_game("nethack", twitch=True)
        self._write_game("plain", twitch=False)
        self.g = config.load_global(self.root)
        self.spawned: list[dict] = []

    def _write_game(self, name: str, *, twitch: bool, category_id: str = "130") -> None:
        text = (
            f'[game]\nname = "{name}"\ntitle = "{name}"\nadapter = "cli"\n'
            f'[cli]\ncommand = "{name}"\n[agent]\nenabled = false\n'
        )
        if twitch:
            text += (
                f'[twitch]\ncategory_id = "{category_id}"\n'
                f'category_name = "NetHack"\ntitle_prefix = "[NetHack]"\n'
            )
        (self.root / "config" / "games" / f"{name}.toml").write_text(text, encoding="utf-8")

    def _install_script(self, *, executable: bool = True) -> Path:
        path = self.soren / SCRIPT_NAME
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        path.chmod(0o755 if executable else 0o644)
        return path

    def _recorder(self, argv, *, cwd, log_path):
        self.spawned.append({"argv": list(argv), "cwd": Path(cwd), "log_path": Path(log_path)})


class TestAnnounceStreamGame(StreamCategoryTestBase):
    def test_fixed_argv_names_only_the_game_and_the_reviewed_games_dir(self) -> None:
        script = self._install_script()

        self.assertTrue(announce_stream_game(self.g, "nethack", spawn=self._recorder))

        call = self.spawned[0]
        self.assertEqual(
            call["argv"],
            [
                str(script.resolve()),
                "--game",
                "nethack",
                "--games-dir",
                str(Path(self.g.games_dir).resolve()),
                "--activity", "NetHack", "--strategy", "私が迷宮を探索。罠も空腹も、ソ連式の粘りで突破する",
            ],
        )
        # The script loads its own .env from the Soren root, so it must run
        # there -- and no token/channel id is ever passed through this call.
        self.assertEqual(call["cwd"].resolve(), self.soren)
        joined = " ".join(call["argv"]).lower()
        for secret in ("token", "client_id", "broadcaster", "oauth"):
            self.assertNotIn(secret, joined)

    def test_paper_view_uses_explicit_non_game_category(self) -> None:
        script = self._install_script()

        self.assertTrue(announce_stream_paper(self.g, spawn=self._recorder))

        call = self.spawned[0]
        self.assertEqual(
            call["argv"],
            [
                str(script.resolve()),
                "--category-id",
                PAPER_CATEGORY_ID,
                "--category-name",
                PAPER_CATEGORY_NAME,
                "--activity", "暗号通貨", "--strategy", "私の売買判断を観察。仮想資金と本番資金で資本主義の綻びを検証",
                "--tag", "暗号通貨", "--tag", "ペーパートレード",
            ],
        )
        self.assertNotIn("--game", call["argv"])
        self.assertNotIn("--title-prefix", call["argv"])

    def test_mystery_view_uses_explicit_category_and_title(self) -> None:
        script = self._install_script()

        self.assertTrue(announce_stream_mystery(self.g, spawn=self._recorder))

        call = self.spawned[0]
        self.assertEqual(
            call["argv"],
            [
                str(script.resolve()),
                "--category-id",
                MYSTERY_CATEGORY_ID,
                "--category-name",
                MYSTERY_CATEGORY_NAME,
                "--activity", "AI探偵ミステリー",
                "--strategy", "視聴者参加の推理ゲーム。私と同志諸君で犯人を暴こう",
                "--tag", "ミステリー", "--tag", "参加型",
            ],
        )
        self.assertEqual(MYSTERY_CATEGORY_ID, "509658")
        self.assertEqual(MYSTERY_CATEGORY_NAME, "Just Chatting")
        self.assertNotIn("--game", call["argv"])

    def test_commit_hook_follows_the_mystery_view_and_restores_the_previous_game(
            self) -> None:
        self._install_script()

        self.assertTrue(announce_running_view(self.g, MYSTERY_VIEW_NAME, spawn=self._recorder))
        self.assertIn("--category-id", self.spawned[-1]["argv"])
        self.assertNotIn("--game", self.spawned[-1]["argv"])

        # The restore re-announces the displaced game through its own TOML.
        self.assertTrue(announce_running_view(self.g, "nethack", spawn=self._recorder))
        self.assertEqual(self.spawned[-1]["argv"][1:3], ["--game", "nethack"])

    def test_flyhome_view_uses_its_own_category_and_title(self) -> None:
        script = self._install_script()

        self.assertTrue(announce_stream_flyhome(self.g, spawn=self._recorder))
        self.assertEqual(self.spawned[0]["argv"], [
            str(script.resolve()), "--category-id", FLYHOME_CATEGORY_ID,
            "--category-name", FLYHOME_CATEGORY_NAME,
            "--activity", "Fly Me To The Home!", "--strategy", "全50面クリアに挑戦",
            "--tag", "特別企画",
        ])
        self.assertEqual(FLYHOME_CATEGORY_ID, "1202315854")

    def test_special_view_uses_saved_webui_settings(self) -> None:
        from docich.special_corner import save_settings

        script = self._install_script()
        save_settings(self.g.state_dir, {
            "title": "ゲームA", "title_suffix": "初見クリアに挑戦", "category_id": "33214",
            "category_name": "Game A", "comment_prompt": "", "closing_prompt": "",
        })
        self.assertTrue(announce_running_view(self.g, "external-video-view", spawn=self._recorder))
        self.assertEqual(self.spawned[-1]["argv"], [
            str(script.resolve()), "--category-id", "33214", "--category-name", "Game A",
            "--activity", "ゲームA", "--strategy", "初見クリアに挑戦",
            "--tag", "特別企画",
        ])
        # The restore still announces the previous game through its own TOML.
        self.assertTrue(announce_running_view(self.g, "nethack", spawn=self._recorder))
        self.assertEqual(self.spawned[-1]["argv"][1:3], ["--game", "nethack"])

    def test_special_category_and_title_share_one_settings_read(self) -> None:
        from docich import special_corner as sc, stream_category as category

        script = self._install_script()
        first = dict(sc.DEFAULTS, title="ゲームA", title_suffix="挑戦A",
                     category_id="33214", category_name="Game A")
        second = dict(first, title="ゲームB", title_suffix="挑戦B",
                      category_id="33215", category_name="Game B")
        sc.save_settings(self.g.state_dir, first)
        original = category._special_settings

        def edit_after_read(g):
            loaded = original(g)
            sc.save_settings(g.state_dir, second)
            return loaded

        with mock.patch.object(category, "_special_settings", side_effect=edit_after_read) as read:
            self.assertTrue(announce_stream_flyhome(self.g, spawn=self._recorder))
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.spawned[-1]["argv"], [
            str(script.resolve()), "--category-id", "33214", "--category-name", "Game A",
            "--activity", "ゲームA", "--strategy", "挑戦A",
            "--tag", "特別企画",
        ])

    def test_explicit_committed_settings_do_not_read_future_settings(self) -> None:
        from docich import special_corner as sc, stream_category as category

        self._install_script()
        snapshot = dict(sc.DEFAULTS, title="ゲームA", title_suffix="挑戦A")
        with mock.patch.object(category, "_special_settings", side_effect=AssertionError("future read")):
            self.assertTrue(category.announce_stream_special(self.g, settings=snapshot,
                                                            spawn=self._recorder))
        self.assertEqual(self.spawned[-1]["argv"][-6:-2],
                         ["--activity", "ゲームA", "--strategy", "挑戦A"])
        self.assertEqual(self.spawned[-1]["argv"][-2:], ["--tag", "特別企画"])

    def test_commit_follow_routes_flyhome_and_restores_the_previous_game(self) -> None:
        self._install_script()
        self.assertTrue(announce_running_view(self.g, "external-video-view", spawn=self._recorder))
        self.assertIn("--category-id", self.spawned[-1]["argv"])
        self.assertNotIn("--game", self.spawned[-1]["argv"])
        self.assertTrue(announce_running_view(self.g, "nethack", spawn=self._recorder))
        self.assertEqual(self.spawned[-1]["argv"][1:3], ["--game", "nethack"])

    def test_a_game_without_a_twitch_category_is_left_alone(self) -> None:
        self._install_script()
        self.assertFalse(announce_stream_game(self.g, "plain", spawn=self._recorder))
        self.assertEqual(self.spawned, [])

    def test_an_empty_or_non_string_category_id_is_not_announced(self) -> None:
        self._install_script()
        for raw in ('category_id = ""', "category_id = 130", "# no category_id"):
            with self.subTest(raw=raw):
                (self.root / "config" / "games" / "odd.toml").write_text(
                    '[game]\nname = "odd"\ntitle = "odd"\nadapter = "cli"\n'
                    '[cli]\ncommand = "odd"\n[agent]\nenabled = false\n'
                    f"[twitch]\n{raw}\n",
                    encoding="utf-8",
                )
                self.assertIsNone(twitch_category(self.g, "odd"))
                self.assertFalse(announce_stream_game(self.g, "odd", spawn=self._recorder))
        self.assertEqual(self.spawned, [])

    def test_an_unknown_game_is_not_announced(self) -> None:
        self._install_script()
        self.assertFalse(announce_stream_game(self.g, "absent", spawn=self._recorder))
        self.assertEqual(self.spawned, [])

    def test_a_bogus_game_name_never_reaches_the_script(self) -> None:
        self._install_script()
        for name in ("", "../escape", "nethack;id", "net hack", "a" * 200):
            with self.subTest(name=name):
                with self.assertRaises(StreamCategoryError):
                    announce_stream_game(self.g, name, spawn=self._recorder)
        self.assertEqual(self.spawned, [])

    def test_a_missing_or_non_executable_script_is_reported_not_guessed(self) -> None:
        with self.assertRaises(StreamCategoryError):
            announce_stream_game(self.g, "nethack", spawn=self._recorder)
        self._install_script(executable=False)
        with self.assertRaises(StreamCategoryError):
            announce_stream_game(self.g, "nethack", spawn=self._recorder)
        self.assertEqual(self.spawned, [])

    def test_script_path_follows_the_configured_soren_root(self) -> None:
        self.assertEqual(script_path(self.g), self.soren / SCRIPT_NAME)


class TestRunningView(StreamCategoryTestBase):
    """A committed switch announces whichever view it put on screen."""

    def test_every_adapter_view_has_its_own_category_and_title(self) -> None:
        """未登録の画面は前のゲームのタイトルを配信に残すため、登録漏れを落とす。"""
        import inspect
        import re

        from docich import adapters
        from docich.stream_category import SPECIAL_VIEW_NAME, VIEW_CATEGORIES
        from docich.stream_title_context import CHALLENGES

        views = set(re.findall(r'"([a-z0-9-]+-view)"', inspect.getsource(adapters)))
        from docich.new_corner_runtime import CORNER_SPECS
        views.update(f"{corner_id}-view" for corner_id in CORNER_SPECS)
        self.assertIn("tsuitate-view", views)
        self.assertEqual(views - {SPECIAL_VIEW_NAME}, set(VIEW_CATEGORIES))

        self._install_script()
        for view, (category_id, _name) in VIEW_CATEGORIES.items():
            with self.subTest(view=view):
                self.assertTrue(announce_running_view(self.g, view, spawn=self._recorder))
                argv = self.spawned[-1]["argv"]
                self.assertEqual(argv[1:3], ["--category-id", category_id])
                self.assertIn(VIEWER_GAME_NAMES[view], argv)
                self.assertIn(CHALLENGES[view], argv)
                self.assertLessEqual(len(CHALLENGES[view]), 40)
                self.assertIn(view, VIEW_TAGS)
                for tag in VIEW_TAGS[view]:
                    self.assertTrue(tag.strip())
                    self.assertLessEqual(len(tag), 25)
                self.assertEqual(last_announced_game(self.g), view)


    def test_every_new_corner_runtime_view_has_stream_metadata(self) -> None:
        from docich.new_corner_runtime import CORNER_SPECS
        from docich.stream_category import VIEW_CATEGORIES, VIEW_TAGS
        from docich.stream_title_context import CHALLENGES

        for corner_id in CORNER_SPECS:
            view = f"{corner_id}-view"
            with self.subTest(view=view):
                self.assertIn(view, VIEW_CATEGORIES)
                self.assertIn(view, VIEW_TAGS)
                self.assertIn(view, VIEWER_GAME_NAMES)
                self.assertIn(view, CHALLENGES)
                self.assertLessEqual(len(CHALLENGES[view]), 40)

    def test_a_committed_kenbun_view_uses_explicit_metadata(self) -> None:
        self._install_script()
        self.assertTrue(announce_running_view(self.g, "geography-world-view", spawn=self._recorder))
        argv = self.spawned[-1]["argv"]
        self.assertEqual(argv[1:3], ["--category-id", PAPER_CATEGORY_ID])
        self.assertIn("世界地理", argv)
        self.assertIn("--tag", argv)
        self.assertIn("世界地理", argv[argv.index("--tag") + 1:])

    def test_a_committed_game_uses_its_twitch_category(self) -> None:
        script = self._install_script()
        self.assertTrue(announce_running_view(self.g, "nethack", spawn=self._recorder))
        self.assertEqual(self.spawned[0]["argv"][0], str(script.resolve()))
        self.assertIn("--game", self.spawned[0]["argv"])
        self.assertIn("nethack", self.spawned[0]["argv"])

    def test_a_committed_paper_view_uses_the_explicit_category(self) -> None:
        script = self._install_script()
        self.assertTrue(announce_running_view(self.g, PAPER_VIEW_NAME, spawn=self._recorder))
        self.assertEqual(
            self.spawned[0]["argv"],
            [
                str(script.resolve()),
                "--category-id",
                PAPER_CATEGORY_ID,
                "--category-name",
                PAPER_CATEGORY_NAME,
                "--activity", "暗号通貨", "--strategy", "私の売買判断を観察。仮想資金と本番資金で資本主義の綻びを検証",
                "--tag", "暗号通貨", "--tag", "ペーパートレード",
            ],
        )

    def test_a_game_without_a_category_is_left_alone(self) -> None:
        self._install_script()
        self.assertFalse(announce_running_view(self.g, "plain", spawn=self._recorder))
        self.assertEqual(self.spawned, [])

    def test_commit_hook_announces_the_game_it_is_given(self) -> None:
        self._install_script()
        hook = commit_hook(self.g, spawn=self._recorder)
        hook("nethack")
        self.assertEqual(self.spawned[0]["argv"][-4:], viewer_title_args("nethack"))
        self.assertIn("nethack", self.spawned[0]["argv"])

    def test_each_switch_replaces_the_previous_game_title(self) -> None:
        self._install_script()
        for game in ("hanjuku-hero", "sorengame", "soren91"):
            self._write_game(game, twitch=True)
        hook = commit_hook(self.g, spawn=self._recorder)
        sequence = ("hanjuku-hero", "sorengame", "soren91", "paper-view", "hanjuku-hero")
        with mock.patch.dict(os.environ, {"STREAM_GAME_STRATEGY": "PRIVATE-OLD-STRATEGY"}):
            for game in sequence:
                hook(game)
        self.assertEqual(len(self.spawned), len(sequence))
        for game, call in zip(sequence, self.spawned):
            argv = call["argv"]
            activity_at = argv.index("--activity")
            self.assertEqual(argv[activity_at:activity_at + 4], viewer_title_args(game))
            self.assertNotIn("--category-only", argv)
            self.assertNotIn("--title-only", argv)
            self.assertNotIn("--day", argv)  # day stays owned by the reviewed updater
            self.assertNotIn("PRIVATE-OLD-STRATEGY", " ".join(argv))

    def test_all_catalog_games_have_public_viewer_labels(self) -> None:
        catalog = Path(__file__).resolve().parents[1] / "config" / "games"
        for path in catalog.glob("*.toml"):
            self.assertIn(path.stem, VIEWER_GAME_NAMES)
        self.assertEqual(viewer_title_args("hanjuku-hero")[1], "半熟英雄")
        self.assertEqual(viewer_title_args("hanjuku-speedrun")[1], "半熟英雄 スピードランチャレンジ")
        self.assertEqual(viewer_title_args("sorengame")[1], "ソ連ゲーム")

    def test_unknown_safe_id_is_explicit_and_bad_ids_are_rejected(self) -> None:
        self.assertEqual(viewer_title_args("new-game"),
                         ["--activity", "new-game", "--strategy", "私がどこまで進めるか。試行錯誤も計画のうちだ"])
        for game in ("", "../secret", "x;id", "bad name"):
            with self.assertRaises(ValueError):
                viewer_title_args(game)

    def test_title_update_preserves_hook_error_contract(self) -> None:
        self._install_script()
        # The coordinator already catches StreamCategoryError from this hook;
        # adding title arguments does not introduce another transport path.
        with mock.patch("docich.stream_category._spawn", side_effect=StreamCategoryError("unavailable")):
            with self.assertRaises(StreamCategoryError):
                commit_hook(self.g)("nethack")

    def test_reviewed_updater_receives_public_title_and_category_together(self) -> None:
        source = Path(__file__).resolve().parents[1] / "games/soviet_now/update_stream_game.sh"
        if not source.is_file():
            self.skipTest("pinned soviet_now submodule not initialized")
        script = self.soren / SCRIPT_NAME
        shutil.copyfile(source, script)
        script.chmod(0o755)
        # The updater composes public titles through lib/stream_title_public.py
        # and fails closed when it is missing (docich#789). Mirror the deployed
        # soren layout — script plus its lib/ — instead of a stripped copy.
        helper = Path(__file__).resolve().parents[1] / "games/soviet_now/lib/stream_title_public.py"
        self.assertTrue(helper.is_file(), "pinned soviet_now lacks the public title helper")
        (self.soren / "lib").mkdir(exist_ok=True)
        shutil.copyfile(helper, self.soren / "lib" / "stream_title_public.py")
        # The pinned helper is a fail-closed delegation shim (ADR 0006): it
        # needs docich_queue_helper.py beside it and a readable canonical
        # target under DOCICH_ROOT/lib/. Mirror both like the deployed VM.
        queue_helper = Path(__file__).resolve().parents[1] / "games/soviet_now/lib/docich_queue_helper.py"
        self.assertTrue(queue_helper.is_file(), "pinned soviet_now lacks the delegation resolver")
        shutil.copyfile(queue_helper, self.soren / "lib" / "docich_queue_helper.py")
        canonical = Path(__file__).resolve().parents[1] / "lib" / "stream_title_public.py"
        self.assertTrue(canonical.is_file(), "docich canonical title helper missing")
        docich_root = self.root / "docich-root"
        (docich_root / "lib").mkdir(parents=True)
        shutil.copyfile(canonical, docich_root / "lib" / "stream_title_public.py")
        # The pinned updater itself is also a delegation shim. Mirror the
        # canonical executable under DOCICH_ROOT, while runtime-owned helpers
        # stay beside the copied updater in the temporary Soren root.
        canonical_updater = Path(__file__).resolve().parents[1] / "update_stream_game.sh"
        self.assertTrue(canonical_updater.is_file(), "docich canonical stream game command missing")
        shutil.copyfile(canonical_updater, docich_root / "update_stream_game.sh")
        (docich_root / "update_stream_game.sh").chmod(0o755)
        curl_secure = Path(__file__).resolve().parents[1] / "lib" / "curl_secure.sh"
        self.assertTrue(curl_secure.is_file(), "docich curl secure helper missing")
        shutil.copyfile(curl_secure, self.soren / "lib" / "curl_secure.sh")
        stub_dir = self.root / "stub-bin"
        stub_dir.mkdir()
        result = self.soren / "patch.json"
        stub = stub_dir / "curl"
        stub.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "a=sys.argv[1:]\n"
            "if '-X' in a:\n"
            " assert a[a.index('-X')+1]=='PATCH'\n"
            " pathlib.Path('patch.json').write_text(a[a.index('-d')+1])\n"
            " pathlib.Path(a[a.index('-o')+1]).write_text('')\n"
            " print('204',end='')\n"
            "elif any('oauth2/validate' in x for x in a):\n"
            " print(json.dumps({'client_id':'test','login':'test','user_id':'test-only','scopes':['channel:manage:broadcast']}))\n"
            "else:\n"
            " print(json.dumps({'data':[{'title':'OLD PRIVATE WORK','game_id':'1','game_name':'Old'}]}))\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        env = {
            "PATH": str(stub_dir) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
            "TWITCH_GAME_TOKEN": "test-only", "TWITCH_BROADCASTER_ID": "test-only",
            "STREAM_GAME_STRATEGY": "PRIVATE-OLD-STRATEGY",
            "OPS_BRIEF_FILE": str(self.root / "private-brief"),
            "DOCICH_ROOT": str(docich_root),
        }
        (self.root / "private-brief").write_text("- PRIVATE-OPS-BRIEF\n")
        for game in ("nethack", "sorengame", "hanjuku-hero", "paper-view"):
            if game != "paper-view":
                self._write_game(game, twitch=True)
            announce_running_view(self.g, game, spawn=self._recorder)
            argv = self.spawned[-1]["argv"]
            proc = subprocess.run([*argv, "--day", "202"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(result.read_text())
            args = viewer_title_args(game)
            self.assertEqual(payload["title"], f"[day202] {args[1]} {args[3]}")
            self.assertEqual(payload["game_id"], PAPER_CATEGORY_ID if game == "paper-view" else "130")
            self.assertNotIn("PRIVATE", json.dumps(payload))


class TestSpawnMechanics(StreamCategoryTestBase):
    def test_child_is_detached_and_its_output_kept_in_a_private_log(self) -> None:
        script = self._install_script()
        with mock.patch.dict(os.environ, {"INVOCATION_ID": ""}, clear=False), \
             mock.patch("docich.stream_category.subprocess.Popen") as popen:
            announce_stream_game(self.g, "nethack")

        kwargs = popen.call_args.kwargs
        child = popen.call_args.args[0]
        runner = Path(__file__).resolve().parents[1] / "src/docich/stream_category_runner.py"
        self.assertEqual(Path(child[0]).resolve(), Path(sys.executable).resolve())
        self.assertEqual(Path(child[1]).resolve(), runner.resolve())
        self.assertEqual(
            Path(child[2]).resolve(),
            (Path(self.g.state_dir) / "logs" / "stream-category.lock").resolve(),
        )
        self.assertEqual(child[3], "--")
        self.assertEqual(Path(child[4]).resolve(), script.resolve())
        self.assertTrue(kwargs["start_new_session"])
        self.assertEqual(Path(kwargs["cwd"]).resolve(), self.soren)
        log = Path(self.g.state_dir) / "logs" / "stream-game.log"
        self.assertTrue(log.is_file())
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(log.parent.stat().st_mode), 0o700)

    def test_systemd_oneshot_submits_an_independent_transient_unit(self) -> None:
        script = self._install_script()
        calls = []

        def fake_run(argv, **kwargs):
            calls.append((argv, kwargs))
            return subprocess.CompletedProcess(argv, 0, "", "")

        # Reproduce the tick service environment that caused the production
        # failures: no user-bus variables at all (#947).
        with mock.patch.object(sys, "platform", "linux"), \
             mock.patch.dict(os.environ, {"INVOCATION_ID": "parent-corner"}, clear=True), \
             mock.patch("docich.stream_category.subprocess.run", side_effect=fake_run), \
             mock.patch("docich.stream_category.subprocess.Popen",
                        side_effect=AssertionError("unsafe parent cgroup")):
            announce_stream_game(self.g, "nethack")

        self.assertEqual(len(calls), 1)
        argv, kwargs = calls[0]
        self.assertEqual(argv[:4], ["systemd-run", "--user", "--quiet", "--collect"])
        self.assertTrue(any(item.startswith("--unit=docich-stream-category-") for item in argv))
        self.assertIn("--property=Type=exec", argv)
        self.assertIn("--property=RuntimeMaxSec=120", argv)
        self.assertIn("--property=TimeoutStopSec=15", argv)
        self.assertTrue(any(item.startswith("--property=StandardOutput=append:") for item in argv))
        self.assertTrue(any(item.startswith("--working-directory=") for item in argv))
        separator = argv.index("--")
        child = argv[separator + 1:]
        runner = Path(__file__).resolve().parents[1] / "src/docich/stream_category_runner.py"
        self.assertEqual(Path(child[0]).resolve(), Path(sys.executable).resolve())
        self.assertEqual(Path(child[1]).resolve(), runner.resolve())
        self.assertEqual(
            Path(child[2]).resolve(),
            (Path(self.g.state_dir) / "logs" / "stream-category.lock").resolve(),
        )
        self.assertEqual(child[3], "--")
        self.assertEqual(Path(child[4]).resolve(), script.resolve())
        self.assertFalse(kwargs["check"])
        self.assertEqual(kwargs["timeout"], 30)
        # The submission carries the user-bus environment itself; the tick unit
        # it runs under does not reliably provide it (#947).
        self.assertEqual(kwargs["env"]["XDG_RUNTIME_DIR"], f"/run/user/{os.getuid()}")

    def test_category_runner_executes_the_reviewed_command_under_the_lock(self) -> None:
        lock = self.root / "run" / "logs" / "stream-category.lock"
        command = ["/bin/echo", "category-only"]
        completed = subprocess.CompletedProcess(command, 0)
        with mock.patch(
            "docich.stream_category_runner.subprocess.run", return_value=completed
        ) as run:
            self.assertEqual(
                stream_category_runner.main([str(lock), "--", *command]), 0
            )
        run.assert_called_once_with(
            command, check=False, env=stream_category_runner.updater_env())
        self.assertTrue(lock.is_file())

    def test_the_corner_owner_update_passes_the_broadcast_yield_gate(self) -> None:
        # 2026-12-22 11:07: the yield of the hanjuku corner itself silenced
        # its own title update, and the stream kept the previous game's title.
        state = self.root / "broadcast_yield.json"
        state.write_text('{"active": true}', encoding="utf-8")
        seen = self.root / "seen.txt"
        script = self.root / "updater.sh"
        script.write_text(
            "#!/bin/bash\n"
            'if [ -f "${BROADCAST_YIELD_STATE_FILE:-$1}" ]; then exit 0; fi\n'
            'echo updated >"$2"\n', encoding="utf-8")
        lock = self.root / "run" / "logs" / "stream-category.lock"
        self.assertEqual(stream_category_runner.main(
            [str(lock), "--", "/bin/bash", str(script), str(state), str(seen)]), 0)
        self.assertEqual(seen.read_text(encoding="utf-8"), "updated\n")
        self.assertNotIn("BROADCAST_YIELD_STATE_FILE", os.environ)

    def test_category_runner_does_not_interleave_updates(self) -> None:
        lock = self.root / "run" / "logs" / "stream-category.lock"
        events = self.root / "events.txt"
        worker = self.root / "worker.py"
        worker.write_text(
            "import pathlib, sys, time\n"
            "pathlib.Path(sys.argv[1]).open('a').write('start:' + sys.argv[2] + '\\n')\n"
            "time.sleep(0.1)\n"
            "pathlib.Path(sys.argv[1]).open('a').write('end:' + sys.argv[2] + '\\n')\n",
            encoding="utf-8",
        )
        runner = Path(__file__).resolve().parents[1] / "src/docich/stream_category_runner.py"
        command = [sys.executable, str(runner), str(lock), "--",
                   sys.executable, str(worker), str(events)]
        first = subprocess.Popen([*command, "first"])
        time.sleep(0.02)
        second = subprocess.Popen([*command, "second"])
        self.assertEqual(first.wait(timeout=5), 0)
        self.assertEqual(second.wait(timeout=5), 0)
        lines = events.read_text(encoding="utf-8").splitlines()
        self.assertIn(lines, [
            ["start:first", "end:first", "start:second", "end:second"],
            ["start:second", "end:second", "start:first", "end:first"],
        ])

    def test_log_is_appended_so_history_survives_repeated_switches(self) -> None:
        self._install_script()
        log = Path(self.g.state_dir) / "logs" / "stream-game.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("earlier\n", encoding="utf-8")
        os.chmod(log, 0o600)
        with mock.patch.dict(os.environ, {"INVOCATION_ID": ""}, clear=False), \
             mock.patch("docich.stream_category.subprocess.Popen"):
            announce_stream_game(self.g, "nethack")
        self.assertEqual(log.read_text(encoding="utf-8"), "earlier\n")

    def test_a_failed_spawn_is_a_stream_category_error(self) -> None:
        self._install_script()
        with mock.patch.dict(os.environ, {"INVOCATION_ID": ""}, clear=False), \
             mock.patch(
                 "docich.stream_category.subprocess.Popen", side_effect=OSError("no exec")
             ):
            with self.assertRaises(StreamCategoryError):
                announce_stream_game(self.g, "nethack")


class StreamTitleSyncSkipObservationTests(StreamCategoryTestBase):
    def test_missing_category_records_fixed_skip_reason(self):
        with mock.patch("docich.stream_category._record_title_sync_skip") as record:
            self.assertFalse(announce_stream_game(self.g, "plain", spawn=self._recorder))
        record.assert_called_once_with(self.g, "category_not_configured")
        self.assertEqual(self.spawned, [])

    def test_missing_updater_records_fixed_skip_reason(self):
        with mock.patch("docich.stream_category._record_title_sync_skip") as record:
            with self.assertRaises(StreamCategoryError):
                announce_stream_game(self.g, "nethack", spawn=self._recorder)
        record.assert_called_once_with(self.g, "updater_missing")
        self.assertEqual(self.spawned, [])

    def test_dispatch_failure_records_fixed_skip_reason_and_preserves_error(self):
        self._install_script()
        failure = StreamCategoryError("dispatch failed")
        with mock.patch("docich.stream_category._record_title_sync_skip") as record:
            with mock.patch("docich.stream_category._spawn", side_effect=failure):
                with self.assertRaisesRegex(StreamCategoryError, "dispatch failed"):
                    announce_stream_game(self.g, "nethack")
        record.assert_called_once_with(self.g, "dispatch_failed")

    def test_recorder_uses_fixed_cli_reason_and_minimal_environment(self):
        from docich.stream_category import _record_title_sync_skip

        helper = self.soren / "lib" / "stream_title_sync.py"
        helper.parent.mkdir()
        helper.write_text("# test helper\\n", encoding="utf-8")
        with mock.patch("docich.stream_category.subprocess.run") as run:
            _record_title_sync_skip(self.g, "dispatch_failed")
        argv = run.call_args.args[0]
        kwargs = run.call_args.kwargs
        self.assertEqual(argv, [sys.executable, str(helper), "--record-skip", "dispatch_failed"])
        self.assertEqual(kwargs["cwd"], str(self.soren))
        self.assertEqual(kwargs["env"], {"PATH": "/usr/bin:/bin"})
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertIs(kwargs["stdout"], subprocess.DEVNULL)
        self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], 2)
        self.assertFalse(kwargs["check"])
        run.reset_mock()
        _record_title_sync_skip(self.g, "PRIVATE-TITLE")
        run.assert_not_called()


class TestReconcileStreamMetadata(StreamCategoryTestBase):
    """Metadata that no switch commit owns still has to follow the screen (#2673)."""

    def _write_plane(self, phase: str, *, game: str | None = None, generation: int = 1) -> None:
        state = {"phase": phase}
        state["active"] = (
            {"game": game, "generation": generation, "runtime_id": f"g{generation}-aaaaaaaa",
             "lease_id": "lease", "adapter": "cli"}
            if game else None
        )
        path = Path(self.g.state_dir) / "game_switch.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")

    def _write_background_state(self, *, age_s: float = 0.0) -> Path:
        path = self.soren / "game_state.json"
        path.write_text('{"state": "MOVE"}', encoding="utf-8")
        if age_s:
            past = time.time() - age_s
            os.utime(path, (past, past))
        return path

    def _write_sorengame(self) -> None:
        (self.root / "config" / "games" / "sorengame.toml").write_text(
            '[game]\nname = "sorengame"\ntitle = "sorengame"\nadapter = "soren"\n'
            '[soren]\nroot = "%s"\n'
            '[twitch]\ncategory_id = "1530787860"\ncategory_name = "Soren Game"\n'
            'title_prefix = "[Soren]"\n' % self.soren,
            encoding="utf-8",
        )

    def _write_hanjuku(self, *, cleared: int) -> None:
        (self.root / "config" / "games" / "hanjuku-hero.toml").write_text(
            '[game]\nname = "hanjuku-hero"\ntitle = "半熟英雄"\nadapter = "retroarch"\n'
            '[twitch]\ncategory_id = "11585"\ncategory_name = "Hanjuku Hero"\n',
            encoding="utf-8",
        )
        identity = {"game": "hanjuku-hero", "generation": 9,
                    "runtime_id": "g9-aaaaaaaa", "lease_id": "lease"}
        self._write_plane("ready", game="hanjuku-hero", generation=9)
        runtime = Path(self.g.state_dir) / "runtimes" / "g9-aaaaaaaa"
        runtime.mkdir(parents=True, exist_ok=True)
        digest = "a" * 64
        (runtime / "hanjuku_run.json").write_text(json.dumps({
            **identity, "schema": 1, "frame_sha256": digest, "playing": True,
            "observed_at": time.time(), "terminal_candidate": False,
            "terminal_reason": None}), encoding="utf-8")
        (runtime / "hanjuku_progress.json").write_text(json.dumps({
            **identity, "schema": 1, "cleared": cleared, "ambiguous": False,
            "frame_sha256": digest}), encoding="utf-8")

    def test_hanjuku_clear_reannounces_only_the_title_for_the_next_goal(self) -> None:
        """突破話数が増えたときだけ、カテゴリを触らずタイトルを次目標へ変える。"""
        self._install_script()
        self._write_hanjuku(cleared=2)

        self.assertTrue(reconcile_stream_metadata(self.g, spawn=self._recorder))
        first = self.spawned[0]["argv"]
        self.assertNotIn("--title-only", first)
        self.assertIn("この冒険で第2話まで突破", " ".join(first))

        # Same goal: no repeat announce.
        self.assertFalse(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertEqual(len(self.spawned), 1)

        # A cleared chapter moves the title to the next goal, title only.
        self._write_hanjuku(cleared=3)
        self.assertTrue(reconcile_stream_metadata(self.g, spawn=self._recorder))
        second = self.spawned[-1]["argv"]
        self.assertIn("--title-only", second)
        self.assertIn("この冒険で第3話まで突破", " ".join(second))
        self.assertIn("第4話", " ".join(second))

    def test_hanjuku_untrusted_progress_does_not_look_like_a_goal_change(self) -> None:
        self._install_script()
        self._write_hanjuku(cleared=2)
        self.assertTrue(reconcile_stream_metadata(self.g, spawn=self._recorder))
        runtime = Path(self.g.state_dir) / "runtimes" / "g9-aaaaaaaa"
        run = json.loads((runtime / "hanjuku_run.json").read_text(encoding="utf-8"))
        run["observed_at"] = 1
        (runtime / "hanjuku_run.json").write_text(json.dumps(run), encoding="utf-8")

        self.assertFalse(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertEqual(len(self.spawned), 1)

    def test_idle_plane_announces_the_live_background_game(self) -> None:
        self._write_sorengame()
        self._install_script()
        self._write_plane("idle")
        self._write_background_state()

        self.assertTrue(reconcile_stream_metadata(self.g, spawn=self._recorder))

        self.assertEqual(len(self.spawned), 1)
        argv = self.spawned[0]["argv"]
        self.assertEqual(argv[1:3], ["--game", "sorengame"])
        self.assertEqual(last_announced_game(self.g), "sorengame")

    def test_same_runtime_is_not_re_announced(self) -> None:
        self._write_sorengame()
        self._install_script()
        self._write_plane("idle")
        self._write_background_state()

        self.assertTrue(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertFalse(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertEqual(len(self.spawned), 1)

    def test_ready_plane_follows_the_committed_seat(self) -> None:
        self._install_script()
        self._write_plane("ready", game="nethack")

        self.assertTrue(reconcile_stream_metadata(self.g, spawn=self._recorder))

        argv = self.spawned[0]["argv"]
        self.assertEqual(argv[1:3], ["--game", "nethack"])

    def test_ready_plane_follows_a_synthetic_view_once(self) -> None:
        self._install_script()
        self._write_plane("ready", game="tsuitate-view")

        self.assertTrue(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertFalse(reconcile_stream_metadata(self.g, spawn=self._recorder))

        self.assertEqual(len(self.spawned), 1)
        self.assertIn("ついたて将棋", self.spawned[0]["argv"])
        self.assertEqual(last_announced_game(self.g), "tsuitate-view")

    def test_transition_phases_are_left_alone(self) -> None:
        self._write_sorengame()
        self._install_script()
        self._write_plane("failed")
        self._write_background_state()

        self.assertFalse(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertEqual(self.spawned, [])
        self.assertIsNone(intended_stream_game(self.g))

    def test_stale_background_state_is_not_treated_as_running(self) -> None:
        self._write_sorengame()
        self._install_script()
        self._write_plane("idle")
        self._write_background_state(age_s=600)

        self.assertFalse(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertEqual(self.spawned, [])

    def test_missing_updater_is_non_fatal(self) -> None:
        # No script installed: the announce raises, reconciliation swallows it.
        self._write_sorengame()
        self._write_plane("idle")
        self._write_background_state()

        self.assertFalse(reconcile_stream_metadata(self.g, spawn=self._recorder))
        self.assertEqual(self.spawned, [])

    def test_announce_records_the_runtime_it_asked_for(self) -> None:
        self._install_script()

        self.assertTrue(announce_stream_game(self.g, "nethack", spawn=self._recorder))
        self.assertEqual(last_announced_game(self.g), "nethack")

    def test_commit_hook_records_view_announces_too(self) -> None:
        self._install_script()
        hook = commit_hook(self.g, spawn=self._recorder)

        hook("nethack")

        self.assertEqual(last_announced_game(self.g), "nethack")

    def test_failed_dispatch_backs_off_before_retrying(self) -> None:
        self._write_sorengame()
        self._write_plane("idle")
        self._write_background_state()

        def boom(argv, *, cwd, log_path):
            raise OSError("updater unavailable")

        # No script installed: the first attempt fails and is remembered.
        self.assertFalse(reconcile_stream_metadata(self.g, spawn=boom))
        # Immediately afterwards the same intended runtime is not retried.
        self.assertFalse(reconcile_stream_metadata(self.g, spawn=boom))

        record = json.loads(
            (Path(self.g.state_dir) / "stream_metadata_last.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["game"], "sorengame")


if __name__ == "__main__":
    unittest.main()
