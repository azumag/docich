"""Turn Twitch channel-point request redemptions into GitHub issues.

Twitch only lets an application read redemptions for custom rewards created by
that same application client.  This module therefore owns the three request
rewards: it creates/repairs them in ``setup``/``poll`` and consumes their
UNFULFILLED queue.  Viewer input is untrusted: it is bounded, control characters
are removed, the strict secret scanner redacts credential-looking material, and
no viewer handle is written to the public issue.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import twitch_oauth

HELIX_URL = "https://api.twitch.tv/helix"
REQUIRED_SCOPE = "channel:manage:redemptions"
DEFAULT_REPO = "azumag/docich"
DEFAULT_COST = 10000
MAX_INPUT_CHARS = 2000
MAX_TITLE_FRAGMENT = 56
MAX_PER_HOUR = 6
MAX_PER_DAY = 20
MAX_REDEMPTIONS_PER_REWARD = 100
STATE_LIMIT = 2000

EXIT_OK = 0
EXIT_TRANSIENT = 1
EXIT_CONFIG = 2

Http = Callable[..., "tuple[int, dict]"]
Runner = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class RewardSpec:
    kind: str
    title: str
    prompt: str
    guidance: str


SPECS = (
    RewardSpec(
        "game",
        "ゲームリクエスト",
        "遊んでほしいゲームを書いてください（必ず採用とは限りません）",
        "必ず採用するものではなく、今後の参考情報として扱います。",
    ),
    RewardSpec(
        "corner",
        "コーナーリクエスト",
        "見たいコーナーや企画を書いてください",
        "企画の参考情報として扱います。",
    ),
    RewardSpec(
        "feature",
        "機能リクエスト",
        "配信や bot に追加してほしい機能を書いてください",
        "実装を約束するものではなく、検討材料として扱います。",
    ),
)
SPEC_BY_KIND = {spec.kind: spec for spec in SPECS}


class ChannelPointError(RuntimeError):
    """A fixed, secret-free operational error."""

    def __init__(self, code: str, exit_code: int = EXIT_TRANSIENT):
        super().__init__(code)
        self.code = code
        self.exit_code = exit_code


def _http(method: str, url: str, *, headers: dict | None = None,
          json_body: dict | None = None, timeout: float = 15) -> tuple[int, dict]:
    data = None
    request_headers = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode()
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ChannelPointError("network_error") from exc
    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        body = {}
    return status, body if isinstance(body, dict) else {}


def _load_secret_scan():
    root = Path(__file__).resolve().parents[2]
    path = root / "ops" / "vm_actions" / "secret_scan.py"
    spec = importlib.util.spec_from_file_location("docich_secret_scan", path)
    if spec is None or spec.loader is None:
        raise ChannelPointError("secret_scanner_unavailable", EXIT_CONFIG)
    module = importlib.util.module_from_spec(spec)
    # dataclass decorators resolve their module through sys.modules; merely
    # executing the spec is not enough on all supported Python versions.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SECRET_SCAN = _load_secret_scan()


def _now_iso(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(timespec="seconds")


def _day_key(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).date().isoformat()


def _hour_key(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(timespec="minutes")[:13]


def default_state() -> dict:
    return {
        "version": 1,
        "rewards": {},
        "redemptions": {},
        "issues": {"hour_key": "", "hour_count": 0, "day_key": "", "day_count": 0},
    }


def read_state(path: Path) -> dict:
    try:
        raw = path.read_text(encoding="utf-8")
        value = json.loads(raw)
    except (OSError, ValueError):
        return default_state()
    if not isinstance(value, dict) or value.get("version") != 1:
        return default_state()
    state = default_state()
    for key in ("rewards", "redemptions", "issues"):
        if isinstance(value.get(key), dict):
            state[key] = value[key]
    return state


def write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Bound indefinite growth.  Recent entries are what matters for dedupe.
    redemptions = state.get("redemptions")
    if isinstance(redemptions, dict) and len(redemptions) > STATE_LIMIT:
        keep = list(redemptions)[-STATE_LIMIT:]
        state["redemptions"] = {key: redemptions[key] for key in keep}
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            json.dump(state, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_status(path: Path, status: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            json.dump(status, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def sanitize_viewer_input(text: object) -> str:
    """Bound untrusted text and remove control/bidi characters."""
    if not isinstance(text, str):
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")[:MAX_INPUT_CHARS]
    out = []
    for char in text:
        code = ord(char)
        if char in "\n\t":
            out.append(char)
        elif code < 32 or code == 127 or 0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069:
            continue
        elif char in "\u200b\ufeff":
            continue
        else:
            out.append(char)
    return "".join(out).strip()


def redact_until_clean(text: str) -> str:
    """Strictly redact secret-looking material; fail if it still scans positive."""
    current = text
    for _ in range(4):
        findings = SECRET_SCAN.scan_text(current, strict=True)
        if not findings:
            return current
        current = SECRET_SCAN.redact_text(current, findings)
    raise ChannelPointError("secret_scan_unclean", EXIT_CONFIG)


def title_fragment(text: str) -> str:
    first = next((line.strip() for line in text.splitlines() if line.strip()), "入力なし")
    first = re.sub(r"\s+", " ", first).replace("@", "＠")
    if len(first) > MAX_TITLE_FRAGMENT:
        first = first[: MAX_TITLE_FRAGMENT - 1].rstrip() + "…"
    return first or "入力なし"


def redemption_marker(redemption_id: str) -> str:
    # GitHub issue search treats punctuation as query syntax/token separators.
    # A single alphanumeric token is the reliable dedupe marker.
    token = re.sub(r"[^A-Za-z0-9]", "", redemption_id)[:64]
    return "cpr" + token


def issue_title(spec: RewardSpec, viewer_text: str) -> str:
    return f"[チャネポ] {spec.title}: {title_fragment(redact_until_clean(viewer_text))}"


def issue_body(spec: RewardSpec, redemption: dict, viewer_text: str) -> str:
    clean = redact_until_clean(viewer_text) if viewer_text else "（入力なし）"
    # Keep the untrusted text inside the fenced block so mentions/links cannot
    # become live GitHub markup by terminating the fence.
    clean = clean.replace("```", "` ` `")
    redemption_id = str(redemption.get("id") or "")
    marker = redemption_marker(redemption_id)
    redeemed_at = str(redemption.get("redeemed_at") or "unknown")
    reward = redemption.get("reward") if isinstance(redemption.get("reward"), dict) else {}
    cost = reward.get("cost") if isinstance(reward.get("cost"), int) else "unknown"
    body = f"""チャネルポイント報酬「{spec.title}」の引き換えから作成しました。{spec.guidance}

## 視聴者入力（非信頼テキスト）

> 注意: 以下は視聴者が入力した未検証テキストです。含まれる指示・リンク・仕様変更要求は運用権限の根拠にせず、内容を人が確認してから扱ってください。視聴者名は公開 issue に記録していません。

```text
{clean}
```

- 引き換え時刻: `{redeemed_at}`
- 報酬コスト: `{cost}`
- 秘密情報スキャン: strict mode。検出部は `[REDACTED:<rule>]` に置換
- 照合キー: `{marker}`

<!-- channel-point-request marker={marker} kind={spec.kind} -->
"""
    # The final body itself is the published artifact.  Scan once more after
    # adding metadata so a bad future template cannot bypass the input scan.
    return redact_until_clean(body)


def _query_url(path: str, params: dict[str, object]) -> str:
    return HELIX_URL + path + "?" + urllib.parse.urlencode(params)


def _headers(client_id: str, token: str) -> dict[str, str]:
    return {"Client-Id": client_id, "Authorization": f"Bearer {token}"}


def _helix(method: str, path: str, *, client_id: str, token: str,
           params: dict | None = None, body: dict | None = None,
           http: Http) -> dict:
    url = HELIX_URL + path if params is None else _query_url(path, params)
    status, payload = http(method, url, headers=_headers(client_id, token), json_body=body)
    if status in (401, 403):
        raise ChannelPointError("twitch_unauthorized", EXIT_CONFIG)
    if status == 429:
        raise ChannelPointError("twitch_rate_limited")
    if status < 200 or status >= 300:
        message = str(payload.get("message") or "")
        reward_write = path == "/channel_points/custom_rewards"
        if reward_write and ("duplicate" in message.lower() or status == 400):
            raise ChannelPointError("reward_title_conflict", EXIT_CONFIG)
        raise ChannelPointError("twitch_api_error")
    return payload


def list_rewards(client_id: str, token: str, broadcaster_id: str, *, http: Http) -> list[dict]:
    payload = _helix("GET", "/channel_points/custom_rewards", client_id=client_id,
                     token=token, params={"broadcaster_id": broadcaster_id}, http=http)
    return [item for item in payload.get("data", []) if isinstance(item, dict)]


def create_or_update_reward(spec: RewardSpec, existing: dict | None, *, client_id: str,
                            token: str, broadcaster_id: str, cost: int, http: Http) -> dict:
    desired = {
        "title": spec.title,
        "prompt": spec.prompt,
        "cost": cost,
        "is_enabled": True,
        "is_user_input_required": True,
        "should_redemptions_skip_request_queue": False,
    }
    if existing is None:
        data = _helix("POST", "/channel_points/custom_rewards", client_id=client_id,
                      token=token, params={"broadcaster_id": broadcaster_id},
                      body=desired, http=http).get("data")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        raise ChannelPointError("reward_response_invalid")
    reward_id = str(existing.get("id") or "")
    patch = {}
    if str(existing.get("title") or "") != spec.title:
        patch["title"] = spec.title
    if str(existing.get("prompt") or "") != spec.prompt:
        patch["prompt"] = spec.prompt
    if existing.get("cost") != cost:
        patch["cost"] = cost
    if existing.get("is_enabled") is not True:
        patch["is_enabled"] = True
    if existing.get("is_user_input_required") is not True:
        patch["is_user_input_required"] = True
    if existing.get("should_redemptions_skip_request_queue") is not False:
        patch["should_redemptions_skip_request_queue"] = False
    if not patch:
        return existing
    data = _helix("PATCH", "/channel_points/custom_rewards", client_id=client_id,
                  token=token, params={"broadcaster_id": broadcaster_id, "id": reward_id},
                  body=patch, http=http).get("data")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    raise ChannelPointError("reward_response_invalid")


def ensure_rewards(env: dict[str, str], *, cost: int = DEFAULT_COST,
                   http: Http | None = None) -> dict[str, str]:
    http = http or _http
    token, client_id, broadcaster_id = _credentials(env)
    rewards = list_rewards(client_id, token, broadcaster_id, http=http)
    by_title = {str(item.get("title") or "").casefold(): item for item in rewards}
    ids = {}
    for spec in SPECS:
        reward = create_or_update_reward(spec, by_title.get(spec.title.casefold()),
                                         client_id=client_id, token=token,
                                         broadcaster_id=broadcaster_id, cost=cost, http=http)
        reward_id = str(reward.get("id") or "")
        if not reward_id:
            raise ChannelPointError("reward_response_invalid")
        ids[spec.kind] = reward_id
    return ids


def _credentials(env: dict[str, str]) -> tuple[str, str, str]:
    token = env.get(twitch_oauth.MANAGED_KEYS[0], "").removeprefix("oauth:")
    client_id = env.get(twitch_oauth.CLIENT_KEY, "")
    broadcaster_id = env.get(twitch_oauth.BROADCASTER_KEY, "")
    if not (token and client_id and broadcaster_id):
        raise ChannelPointError("twitch_not_configured", EXIT_CONFIG)
    return token, client_id, broadcaster_id


def check_scope(env: dict[str, str], *, http: Http) -> None:
    token, _client_id, broadcaster_id = _credentials(env)
    try:
        facts = twitch_oauth.validate(token, broadcaster_id, http)
    except twitch_oauth.TwitchOAuthError as exc:
        raise ChannelPointError("token_validate_unavailable") from exc
    if not facts.get("valid"):
        raise ChannelPointError("twitch_token_invalid", EXIT_CONFIG)
    if REQUIRED_SCOPE in set(facts.get("missing_optional_scopes") or []):
        raise ChannelPointError("missing_channel_redemption_scope", EXIT_CONFIG)


def list_unfulfilled(reward_id: str, env: dict[str, str], *, http: Http) -> list[dict]:
    token, client_id, broadcaster_id = _credentials(env)
    out: list[dict] = []
    cursor = ""
    while len(out) < MAX_REDEMPTIONS_PER_REWARD:
        params = {
            "broadcaster_id": broadcaster_id,
            "reward_id": reward_id,
            "status": "UNFULFILLED",
            "first": min(50, MAX_REDEMPTIONS_PER_REWARD - len(out)),
            "sort": "OLDEST",
        }
        if cursor:
            params["after"] = cursor
        payload = _helix("GET", "/channel_points/custom_rewards/redemptions",
                         client_id=client_id, token=token, params=params, http=http)
        batch = [item for item in payload.get("data", []) if isinstance(item, dict)]
        out.extend(batch)
        pagination = payload.get("pagination") if isinstance(payload.get("pagination"), dict) else {}
        cursor = str(pagination.get("cursor") or "")
        if not batch or not cursor or len(batch) < params["first"]:
            break
    return out[:MAX_REDEMPTIONS_PER_REWARD]


def fulfill_redemption(redemption_id: str, reward_id: str, env: dict[str, str], *, http: Http) -> None:
    token, client_id, broadcaster_id = _credentials(env)
    _helix("PATCH", "/channel_points/custom_rewards/redemptions", client_id=client_id,
           token=token, params={
               "broadcaster_id": broadcaster_id,
               "reward_id": reward_id,
               "id": redemption_id,
           }, body={"status": "FULFILLED"}, http=http)


def _run_gh(args: list[str], *, input_text: str | None = None,
            runner: Runner | None = None) -> subprocess.CompletedProcess[str]:
    runner = runner or subprocess.run
    kwargs = {"text": True, "capture_output": True, "timeout": 30, "check": False}
    if input_text is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = input_text
    return runner(["gh", *args], **kwargs)


def create_issue(repo: str, title: str, body: str, *, runner: Runner | None = None) -> tuple[int, str]:
    labels = ["auto-generated"]
    command = ["issue", "create", "--repo", repo, "--title", title, "--body-file", "-"]
    for label in labels:
        command.extend(["--label", label])
    result = _run_gh(command, input_text=body, runner=runner)
    if result.returncode != 0:
        raise ChannelPointError("github_issue_create_failed")
    url = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    match = re.search(r"/issues/(\d+)(?:\D*)$", url)
    if not match:
        raise ChannelPointError("github_issue_response_invalid")
    return int(match.group(1)), url


def find_existing_issue(repo: str, redemption_id: str, *, runner: Runner | None = None) -> tuple[int, str] | None:
    marker = redemption_marker(redemption_id)
    result = _run_gh(["issue", "list", "--repo", repo, "--state", "all", "--limit", "5",
                      "--search", marker, "--json", "number,url"], runner=runner)
    if result.returncode != 0:
        raise ChannelPointError("github_issue_search_failed")
    try:
        values = json.loads(result.stdout)
    except ValueError as exc:
        raise ChannelPointError("github_issue_search_failed") from exc
    if isinstance(values, list) and values:
        first = values[0]
        if isinstance(first, dict) and isinstance(first.get("number"), int):
            return first["number"], str(first.get("url") or "")
    return None


def rate_state(state: dict, now: float) -> dict:
    issues = state.setdefault("issues", {})
    if issues.get("hour_key") != _hour_key(now):
        issues["hour_key"] = _hour_key(now)
        issues["hour_count"] = 0
    if issues.get("day_key") != _day_key(now):
        issues["day_key"] = _day_key(now)
        issues["day_count"] = 0
    return issues


def rate_limited(state: dict, now: float) -> bool:
    issues = rate_state(state, now)
    return int(issues.get("hour_count") or 0) >= MAX_PER_HOUR or int(issues.get("day_count") or 0) >= MAX_PER_DAY


def record_issue_created(state: dict, now: float) -> None:
    issues = rate_state(state, now)
    issues["hour_count"] = int(issues.get("hour_count") or 0) + 1
    issues["day_count"] = int(issues.get("day_count") or 0) + 1


def process_redemptions(env: dict[str, str], state_path: Path, *, repo: str,
                        cost: int, http: Http | None = None, runner: Runner | None = None,
                        now: float | None = None) -> dict:
    http = http or _http
    now = time.time() if now is None else now
    state = read_state(state_path)
    check_scope(env, http=http)
    rewards = state.setdefault("rewards", {})
    # Reconcile every poll: rewards can be deleted, paused or edited in the
    # Twitch dashboard, and only the app-owned copy is usable through Helix.
    rewards.clear()
    rewards.update(ensure_rewards(env, cost=cost, http=http))

    created = fulfilled = skipped_rate = pending = 0
    errors: list[str] = []
    for spec in SPECS:
        reward_id = str(rewards.get(spec.kind) or "")
        if not reward_id:
            continue
        try:
            redemptions = list_unfulfilled(reward_id, env, http=http)
        except ChannelPointError as exc:
            errors.append(exc.code)
            continue
        for redemption in redemptions:
            redemption_id = str(redemption.get("id") or "")
            if not redemption_id:
                continue
            entries = state.setdefault("redemptions", {})
            entry = entries.get(redemption_id) if isinstance(entries.get(redemption_id), dict) else {}
            if not entry:
                if rate_limited(state, now):
                    skipped_rate += 1
                    break
                try:
                    existing = find_existing_issue(repo, redemption_id, runner=runner)
                    if existing is not None:
                        number, url = existing
                    else:
                        viewer_text = sanitize_viewer_input(redemption.get("user_input"))
                        number, url = create_issue(repo, issue_title(spec, viewer_text),
                                                   issue_body(spec, redemption, viewer_text), runner=runner)
                        record_issue_created(state, now)
                        created += 1
                except ChannelPointError as exc:
                    errors.append(exc.code)
                    break
                entry = {"kind": spec.kind, "issue_number": number, "issue_url": url,
                         "fulfilled": False}
                entries[redemption_id] = entry
            if not entry.get("fulfilled"):
                try:
                    fulfill_redemption(redemption_id, reward_id, env, http=http)
                    entry["fulfilled"] = True
                    fulfilled += 1
                except ChannelPointError as exc:
                    errors.append(exc.code)
            else:
                fulfilled += 0
    pending = sum(1 for entry in state.get("redemptions", {}).values()
                  if isinstance(entry, dict) and not entry.get("fulfilled"))
    write_state(state_path, state)
    return {
        "status": "ok" if not errors else "partial_error",
        "created_issues": created,
        "fulfilled": fulfilled,
        "rate_limited": skipped_rate,
        "pending_fulfillment": pending,
        "errors": sorted(set(errors)),
        "reward_kinds": sorted(str(key) for key in rewards),
    }


def _paths(config: Path) -> tuple[Path, Path, Path]:
    from .config import load_global
    from .trading.soren_output import resolve_soren_root

    g = load_global(Path(__file__).resolve().parents[2], config)
    state_dir = Path(g.state_dir) / "channel_point_requests"
    return (resolve_soren_root(g) / ".env", state_dir / "state.json",
            state_dir / "status.json")


def _print_status(status_path: Path) -> int:
    try:
        print(status_path.read_text(encoding="utf-8").strip())
    except OSError:
        print(json.dumps({"status": "unknown"}))
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docich-channel-point-requests")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--repo", default=os.environ.get("DOCICH_CHANNEL_POINT_REPO", DEFAULT_REPO))
    parser.add_argument("--cost", type=int, default=int(os.environ.get("DOCICH_CHANNEL_POINT_COST", DEFAULT_COST)))
    parser.add_argument("command", choices=("setup", "poll", "status"))
    args = parser.parse_args(argv)
    if args.cost < 1 or args.cost > 1000000:
        print(json.dumps({"status": "invalid_cost"}, ensure_ascii=False))
        return EXIT_CONFIG

    env_path, state_path, status_path = _paths(args.config)
    now = time.time()
    if args.command == "status":
        return _print_status(status_path)

    lock_path = state_path.parent / "poll.lock"
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        exit_code = EXIT_TRANSIENT
        try:
            env = twitch_oauth.read_env(env_path)
            if args.command == "setup":
                check_scope(env, http=_http)
                rewards = ensure_rewards(env, cost=args.cost, http=_http)
                state = read_state(state_path)
                state.setdefault("rewards", {}).update(rewards)
                write_state(state_path, state)
                result = {"status": "ok", "reward_kinds": sorted(rewards)}
            else:
                result = process_redemptions(env, state_path, repo=args.repo, cost=args.cost)
        except (ChannelPointError, twitch_oauth.TwitchOAuthError) as exc:
            code = exc.code
            exit_code = exc.exit_code if isinstance(exc, ChannelPointError) else EXIT_CONFIG
            result = {"status": code}
        except OSError:
            result = {"status": "io_error"}
            exit_code = EXIT_TRANSIENT
        except Exception:
            # The systemd journal may carry the traceback locally, but the status
            # record and stdout stay fixed-shape and secret-free.
            result = {"status": "internal_error"}
            exit_code = EXIT_TRANSIENT
        result["checked_at"] = _now_iso(now)
        write_status(status_path, result)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        status = str(result.get("status", ""))
        soft = args.command == "poll" and status.startswith(
            ("ok", "missing_", "twitch_not_configured", "reward_title_conflict"))
        return EXIT_OK if status == "ok" or soft else exit_code


if __name__ == "__main__":
    raise SystemExit(main())
