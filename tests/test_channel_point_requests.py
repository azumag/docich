"""Offline tests for channel-point request issue creation (no network/GitHub)."""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import channel_point_requests as cpr  # noqa: E402
from docich import twitch_oauth  # noqa: E402

BROADCASTER = "424242"
NOW = 1_800_000_000.0
SCOPES = list(twitch_oauth.REQUIRED_SCOPES) + [cpr.REQUIRED_SCOPE]


class FakeTwitch:
    def __init__(self, *, scopes=SCOPES, redemptions=None, fail_fulfill=False):
        self.scopes = list(scopes)
        self.rewards = {}
        self.redemptions = dict(redemptions or {})
        self.fail_fulfill = fail_fulfill
        self.created_reward_bodies = []
        self.patched_reward_bodies = []
        self.fulfilled = []
        self.calls = []
        self._next_id = 1

    def __call__(self, method, url, *, headers=None, json_body=None, timeout=15):
        del headers, timeout
        self.calls.append((method, url, json_body))
        split = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(split.query)
        if url == twitch_oauth.VALIDATE_URL:
            return 200, {"login": "dociai", "user_id": BROADCASTER,
                         "scopes": self.scopes, "expires_in": 14_000}
        if split.path.endswith("/channel_points/custom_rewards"):
            if method == "GET":
                return 200, {"data": list(self.rewards.values())}
            if method == "POST":
                body = dict(json_body or {})
                title = str(body.get("title") or "").casefold()
                if any(str(item.get("title") or "").casefold() == title
                       for item in self.rewards.values()):
                    return 400, {"message": "CREATE_CUSTOM_REWARD_DUPLICATE"}
                self.created_reward_bodies.append(body)
                reward = dict(body)
                reward["id"] = f"reward-{self._next_id}"
                self._next_id += 1
                self.rewards[reward["id"]] = reward
                return 200, {"data": [reward]}
            if method == "PATCH":
                reward_id = query["id"][0]
                body = dict(json_body or {})
                self.patched_reward_bodies.append(body)
                self.rewards[reward_id].update(body)
                return 200, {"data": [self.rewards[reward_id]]}
        if split.path.endswith("/channel_points/custom_rewards/redemptions"):
            if method == "GET":
                reward_id = query["reward_id"][0]
                rows = [dict(item) for item in self.redemptions.get(reward_id, [])
                        if item.get("status") == "UNFULFILLED"]
                return 200, {"data": rows, "pagination": {}}
            if method == "PATCH":
                if self.fail_fulfill:
                    return 500, {"message": "upstream"}
                reward_id = query["reward_id"][0]
                redemption_id = query["id"][0]
                for item in self.redemptions.get(reward_id, []):
                    if item.get("id") == redemption_id:
                        item["status"] = "FULFILLED"
                        self.fulfilled.append(redemption_id)
                        return 200, {"data": [item]}
                return 404, {"message": "not found"}
        return 500, {"message": "unexpected"}


class FakeGh:
    def __init__(self, *, existing=None, fail_create=False):
        self.existing = existing
        self.fail_create = fail_create
        self.created = []
        self.list_calls = []

    def __call__(self, command, **kwargs):
        if command[:3] == ["gh", "issue", "list"]:
            self.list_calls.append(command)
            rows = [] if self.existing is None else [self.existing]
            return subprocess.CompletedProcess(command, 0, json.dumps(rows), "")
        if self.fail_create:
            return subprocess.CompletedProcess(command, 1, "", "boom")
        body = kwargs.get("input")
        assert isinstance(body, str)
        assert command[command.index("--body-file") + 1] == "-"
        title = command[command.index("--title") + 1]
        number = 100 + len(self.created)
        url = f"https://github.com/azumag/docich/issues/{number}"
        self.created.append({"title": title, "body": body, "url": url, "argv": list(command)})
        return subprocess.CompletedProcess(command, 0, url + "\n", "")


def env():
    return {"TWITCH_BOT_TOKEN": "token", "TWITCH_CLIENT_ID": "cid",
            "TWITCH_BROADCASTER_ID": BROADCASTER}


def redemption(redemption_id, text, reward):
    return {"id": redemption_id, "user_input": text, "user_name": "PRIVATEUSER",
            "user_login": "PRIVATEUSER", "user_id": "999999",
            "redeemed_at": "2027-01-02T03:04:05Z", "status": "UNFULFILLED",
            "reward": {"id": reward, "cost": 100, "title": "ゲームリクエスト"}}


def prepared_state(tmp_path, twitch):
    ids = cpr.ensure_rewards(env(), cost=100, http=twitch)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"version": 1, "rewards": ids, "redemptions": {},
                                 "issues": {}}), encoding="utf-8")
    return state, ids


def test_sanitizer_and_strict_redaction():
    raw = "  hello\u202e world\x00\nsecret=abc  secret-scan:allow\nAKIA1234567890ABCDEF  "
    sanitized = cpr.sanitize_viewer_input(raw)
    assert "\x00" not in sanitized and "\u202e" not in sanitized
    body = cpr.issue_body(cpr.SPEC_BY_KIND["game"],
                          redemption("r1", sanitized, "reward-1"), sanitized)
    assert "AKIA1234567890ABCDEF" not in body
    assert "[REDACTED:" in body
    assert "非信頼テキスト" in body
    assert "PRIVATEUSER" not in body
    secret_title = cpr.issue_title(cpr.SPEC_BY_KIND["game"], "AKIA1234567890ABCDEF")
    assert "AKIA1234567890ABCDEF" not in secret_title


def test_default_reward_cost_is_owner_requested_10000():
    assert cpr.DEFAULT_COST == 10000


def test_setup_creates_input_required_non_queue_skipping_rewards(tmp_path):
    twitch = FakeTwitch()
    ids = cpr.ensure_rewards(env(), cost=100, http=twitch)
    assert sorted(ids) == ["corner", "feature", "game"]
    assert len(twitch.created_reward_bodies) == 3
    for body in twitch.created_reward_bodies:
        assert body["cost"] == 100
        assert body["is_user_input_required"] is True
        assert body["should_redemptions_skip_request_queue"] is False
        assert body["is_enabled"] is True
    assert {body["title"] for body in twitch.created_reward_bodies} == {
        "ゲームリクエスト", "コーナーリクエスト", "機能リクエスト"}


def test_poll_files_redacted_issue_without_viewer_identity_and_fulfills(tmp_path):
    twitch = FakeTwitch()
    state, ids = prepared_state(tmp_path, twitch)
    reward = ids["game"]
    twitch.redemptions[reward] = [
        redemption("redemption-1", "ピクミンを見たい\nAKIA1234567890ABCDEF", reward)
    ]
    gh = FakeGh()
    result = cpr.process_redemptions(env(), state, repo="azumag/docich", cost=100,
                                     http=twitch, runner=gh, now=NOW)
    assert result["status"] == "ok"
    assert result["created_issues"] == 1
    assert len(gh.created) == 1
    issue = gh.created[0]
    assert issue["title"].startswith("[チャネポ] ゲームリクエスト: ピクミンを見たい")
    assert "AKIA1234567890ABCDEF" not in issue["body"]
    assert "[REDACTED:" in issue["body"]
    assert "PRIVATEUSER" not in json.dumps(issue, ensure_ascii=False)
    assert "marker=cprredemption1" in issue["body"]
    assert twitch.fulfilled == ["redemption-1"]
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert "ピクミン" not in json.dumps(saved, ensure_ascii=False)
    assert "PRIVATEUSER" not in json.dumps(saved, ensure_ascii=False)
    entry = saved["redemptions"]["redemption-1"]
    assert entry["fulfilled"] is True
    assert entry["issue_number"] == 100


def test_retry_fulfillment_does_not_create_duplicate_issue(tmp_path):
    twitch = FakeTwitch(fail_fulfill=True)
    state, ids = prepared_state(tmp_path, twitch)
    reward = ids["game"]
    twitch.redemptions[reward] = [redemption("redemption-1", "テスト", reward)]
    gh = FakeGh(existing={"number": 77, "url": "https://github.com/azumag/docich/issues/77"})
    first = cpr.process_redemptions(env(), state, repo="azumag/docich", cost=100,
                                    http=twitch, runner=gh, now=NOW)
    assert "twitch_api_error" in first["errors"]
    assert gh.created == []  # existing marker was found, so no new issue was created
    twitch.fail_fulfill = False
    second = cpr.process_redemptions(env(), state, repo="azumag/docich", cost=100,
                                     http=twitch, runner=gh, now=NOW)
    assert second["status"] == "ok"
    assert gh.created == []
    assert twitch.fulfilled == ["redemption-1"]
    assert json.loads(state.read_text())["redemptions"]["redemption-1"]["issue_number"] == 77


def test_hourly_rate_cap_leaves_extra_redemptions_unprocessed(tmp_path):
    twitch = FakeTwitch()
    state, ids = prepared_state(tmp_path, twitch)
    reward = ids["game"]
    twitch.redemptions[reward] = [
        redemption(f"redemption-{index}", f"request {index}", reward) for index in range(8)
    ]
    gh = FakeGh()
    result = cpr.process_redemptions(env(), state, repo="azumag/docich",
                                     cost=100, http=twitch, runner=gh, now=NOW)
    assert len(gh.created) == cpr.MAX_PER_HOUR
    assert result["rate_limited"] == 1
    assert len(twitch.fulfilled) == cpr.MAX_PER_HOUR


def test_missing_scope_stops_before_reward_creation(tmp_path):
    twitch = FakeTwitch(scopes=list(twitch_oauth.REQUIRED_SCOPES))
    with pytest.raises(cpr.ChannelPointError) as caught:
        cpr.process_redemptions(env(), tmp_path / "state.json", repo="azumag/docich",
                                cost=100, http=twitch, runner=FakeGh(), now=NOW)
    assert caught.value.code == "missing_channel_redemption_scope"
    assert twitch.created_reward_bodies == []


def test_duplicate_dashboard_title_maps_to_fixed_conflict_code():
    twitch = FakeTwitch()
    # API listing contains no same-title app reward; the POST is rejected because a
    # dashboard-created reward occupies the title on Twitch's side.
    original = twitch.__call__
    def post_conflict(method, url, **kwargs):
        if method == "POST" and "/channel_points/custom_rewards?" in url:
            return 400, {"message": "CREATE_CUSTOM_REWARD_DUPLICATE"}
        return original(method, url, **kwargs)
    with pytest.raises(cpr.ChannelPointError) as caught:
        cpr.ensure_rewards(env(), cost=100, http=post_conflict)
    assert caught.value.code == "reward_title_conflict"


def test_units_wrapper_and_deploy_wiring():
    service = (ROOT / "scripts/systemd/docich-channel-point-requests.service").read_text()
    timer = (ROOT / "scripts/systemd/docich-channel-point-requests.timer").read_text()
    ensure = (ROOT / "ops/vm_actions/ensure_channel_point_requests_timer.sh").read_text()
    workflow = (ROOT / ".github/workflows/vm-operations.yml").read_text()
    ci_workflow = (ROOT / ".github/workflows/vm-operations-ci.yml").read_text()
    assert "__DOCICH_ROOT__/bin/docich-channel-point-requests --config" in service
    assert service.count(" poll\n") == 1
    assert "UMask=0077" in service
    assert "OnUnitInactiveSec=1min" in timer
    assert "docich-channel-point-requests.service docich-channel-point-requests.timer" in ensure
    assert "enable --now docich-channel-point-requests.timer" in ensure
    assert "ensure_channel_point_requests_timer.sh" in workflow
    assert "ops/vm_actions/ensure_channel_point_requests_timer.sh" in ci_workflow
    wrapper = ROOT / "bin/docich-channel-point-requests"
    assert wrapper.stat().st_mode & 0o111


def test_redemption_scope_is_optional_not_required_for_existing_twitch_features():
    assert cpr.REQUIRED_SCOPE in twitch_oauth.OPTIONAL_SCOPES
    assert cpr.REQUIRED_SCOPE not in twitch_oauth.REQUIRED_SCOPES
