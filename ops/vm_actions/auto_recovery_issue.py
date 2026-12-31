#!/usr/bin/env python3
"""自動復旧の視聴者アンケートの結果を Issue に反映する。

``vm-corner-monitor.yml`` が読んだ sanitized diagnostics だけを入力にする。障害1件
(incident)につき Issue は1つ。聞き直しの結果は同じ Issue の本文へ足し、直ったら
閉じる。人が閉じた Issue は開き直さない。診断が読めないときは何も変えない。

終了コードは corner_health.py と同じ(0 同期済み、2 読み取り不可、3 書き込み失敗)。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from corner_health import (  # noqa: E402
    EXIT_OK, EXIT_PUBLISH_FAILED, EXIT_UNAVAILABLE, PublishError, QueryError,
    _publish, _query, gh_runner)

PREFIX = "[auto recovery] 視聴者アンケート"
JST = dt.timezone(dt.timedelta(hours=9))
LABELS = {
    "plane-recover": "ゲーム切替の失敗", "loop-pause": "ゲームの一時停止",
    "base-game": "ソ連ゲームの停止", "rotation-latch": "コーナー進行の停止",
    "yield-unpark": "裏のソ連ゲームの停止", "soren-round": "ソ連ゲームの固まり",
    "hanjuku-dead": "半熟英雄の停止", "dead-runtime": "ゲームの停止",
    "rotation-unowned": "コーナー開始前の停止",
    "rotation-execute-overdue": "コーナー終了処理の停止",
    "switch-fifo-expired": "ゲーム切替の期限切れ停止", "bgm-mute": "BGMの無音",
}
DECISIONS = {
    "retry": "もう一度復旧を試した", "wait": "このまま待つ",
    "unreadable": "結果を読めず、待つ扱い", "cancelled": "途中で直ったため終了",
}


def _jst(epoch) -> str:
    return dt.datetime.fromtimestamp(epoch, JST).strftime("%Y-%m-%d %H:%M JST")


def _count(value) -> str:
    return str(value) if type(value) is int else "-"


def incidents(document) -> dict:
    """``{title: {"body", "recovered"}}``。読めない診断は QueryError。"""
    diagnostics = document.get("diagnostics") if isinstance(document, dict) else None
    section = diagnostics.get("auto_recovery") if isinstance(diagnostics, dict) else None
    polls = section.get("polls") if isinstance(section, dict) else None
    if not isinstance(polls, list):
        raise QueryError("auto recovery diagnostics unavailable")
    groups: dict = {}
    for poll in polls:
        # 投票中のものは結果が出てから載せる。
        if poll.get("rule") in LABELS and poll.get("decision") in DECISIONS:
            groups.setdefault((poll["incident"], poll["rule"]), []).append(poll)
    result = {}
    for (incident, rule), rows in groups.items():
        recovered = rows[-1].get("recovered_at")
        lines = [
            f"「{LABELS[rule]}」が自動復旧を5回試しても直らず、視聴者に"
            "「もう一度復旧を試す／このまま待つ」を聞いた結果です。", "",
            "| アンケート開始 | もう一度試す | このまま待つ | 結果 |", "| --- | --- | --- | --- |",
        ]
        lines += [f"| {_jst(row['asked_at'])} | {_count(row.get('yes'))} | "
                  f"{_count(row.get('no'))} | {DECISIONS[row['decision']]} |" for row in rows]
        lines += ["", (f"状態: 直ったことを確認（{_jst(recovered)}）" if recovered is not None
                       else "状態: まだ直っていません。人の確認が必要です。"), "",
                  "対象と条件は `docs/operations/auto-recovery.md`。この本文は自動で更新されます。"]
        result[f"{PREFIX}: {LABELS[rule]}（{_jst(incident)}）"] = {
            "body": "\n".join(lines), "recovered": recovered is not None}
    return result


def _existing(runner, repo) -> dict:
    """検索 index は作成直後に遅れるので、新しい順の一覧も合わせて見る。"""
    found = {}
    for extra in (["--search", f'"{PREFIX}" in:title'], []):
        try:
            rows = json.loads(_query(runner, [
                "issue", "list", "--repo", repo, "--state", "all", *extra,
                "--limit", "100", "--json", "number,title,body,state"]) or "[]")
            for row in rows:
                found.setdefault(row["title"], row)
        except (ValueError, KeyError, TypeError) as exc:
            raise QueryError("unexpected issue list shape") from exc
    return found


def sync(runner, *, repo, document, log=print) -> None:
    wanted = incidents(document)
    if not wanted:
        log("auto recovery polls: none")
        return
    existing = _existing(runner, repo)
    for title, item in wanted.items():
        issue = existing.get(title)
        if issue is None:
            url = _create(runner, repo, title, item["body"])
            log("auto recovery poll issue: create")
            number = url.strip().rsplit("/", 1)[-1]
        elif str(issue["state"]).upper() != "OPEN":
            continue
        else:
            number = str(issue["number"])
            if (issue.get("body") or "").strip() != item["body"].strip():
                _publish(runner, ["issue", "edit", number, "--repo", repo,
                                  "--body", item["body"]])
                log("auto recovery poll issue: edit")
        # 作成直後に番号を読めなければ、次回の同期で閉じる。
        if item["recovered"] and number.isdigit():
            _publish(runner, ["issue", "close", number, "--repo", repo, "--comment",
                              "異常が直ったことを確認しました。自動クローズします。"])
            log("auto recovery poll issue: close")


def _create(runner, repo, title, body) -> str:
    try:
        return runner(["issue", "create", "--repo", repo, "--title", title,
                       "--body", body]) or ""
    except Exception as exc:
        raise PublishError("gh publish failed") from exc


def main(argv=None, runner=gh_runner) -> int:
    parser = argparse.ArgumentParser(prog="auto_recovery_issue.py")
    parser.add_argument("--diagnostics", type=Path, required=True)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(argv)
    try:
        sync(runner, repo=args.repo,
             document=json.loads(args.diagnostics.read_text(encoding="utf-8")))
    except (OSError, ValueError, QueryError):
        print("auto recovery polls unavailable; issues left unchanged")
        return EXIT_UNAVAILABLE
    except PublishError:
        print("auto recovery poll issue could not be published")
        return EXIT_PUBLISH_FAILED
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
