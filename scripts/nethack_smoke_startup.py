#!/usr/bin/env python3
"""Drive NetHack's bounded startup for the isolated CLI presenter smoke.

The smoke must not race the production-shaped agent through character
creation.  It disables that agent in its private game config and uses the
same pure startup gate here, one controlled observation/action at a time,
until a complete gameplay frame is visible.  The helper never logs raw pane
text: startup state is a fixed enum and timeout diagnostics stay sanitized.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from docich.actions import Action  # noqa: E402
from docich.nethack_observation import NethackObservation, normalize_tty  # noqa: E402
from docich.nethack_startup import NethackStartup  # noqa: E402


class StartupTimeoutError(RuntimeError):
    """The bounded startup did not reach a complete gameplay frame."""


_INITIAL_WELCOME_RE = re.compile(
    r"^(?:Salutations|Konnichi wa|Aloha|Hello|Velkommen) "
    r"[A-Za-z0-9_]{1,31}, welcome to NetHack!"
)
_INTRO_HEADING_RE = re.compile(
    r"^\s*It is written in the Book of [A-Za-z][A-Za-z '\-]{0,47}:\s*$"
)
_MORE_SUFFIX_RE = re.compile(r"--More--\s*$")


def _pre_status_rows(obs: NethackObservation) -> list[str]:
    # The smoke's tty is fixed at 80x24 and NetHack's two status rows are at
    # the bottom in this controlled startup. Introductory pages can overlay
    # random dungeon glyphs before --More--, so row-local probes must not
    # depend on the exact map contents.
    return obs.raw_text.splitlines()[:21]


def _startup_pager_visible(obs: NethackObservation) -> bool:
    """Recognize only the bounded startup pagers this driver is allowed to pass.

    The production tty parser is deliberately stricter because arbitrary prose
    before a lower ``--More--`` is ambiguous. In this controlled smoke the
    introductory Book page is identified by its heading and fixed creation
    anchors; once those match, random dungeon glyphs sharing the marker row
    (for example gold ``$``) must not hold startup forever. Likewise, the
    initial welcome can hard-wrap so the marker is attached to the role name
    on the continuation row. No raw screen text is logged or returned here.
    """
    if obs.prompt == "more":
        return True
    rows = _pre_status_rows(obs)
    has_more_suffix = any(_MORE_SUFFIX_RE.search(row.strip()) for row in rows[1:])
    if not has_more_suffix:
        return False
    if _INITIAL_WELCOME_RE.match(obs.message):
        return True
    if not rows or not _INTRO_HEADING_RE.match(rows[0].strip()):
        return False
    body = rows[1:]
    return bool(
        any(re.search(r"After the Creation,.*\bMoloch\b", row) for row in body)
        and any("Marduk the Creator" in row for row in body)
    )


def gameplay_ready(obs: NethackObservation) -> bool:
    complete_frame = (
        obs.player is not None
        and obs.vitals.dungeon_level is not None
        and obs.vitals.hp is not None
        and obs.vitals.hp > 0
        and obs.vitals.hp_max is not None
        and obs.vitals.hp_max > 0
    )
    if not complete_frame:
        return False
    if obs.prompt == "none":
        return True
    return obs.prompt == "unknown" and _INITIAL_WELCOME_RE.match(obs.message) is not None


def drive_startup(
    observe_text: Callable[[], str],
    send_action: Callable[[Action], None],
    *,
    timeout_s: float = 75.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    startup = NethackStartup(enabled=True)
    deadline = clock() + timeout_s
    answered_pagers: set[str] = set()
    last_obs: NethackObservation | None = None
    while True:
        obs = normalize_tty(observe_text(), cols=80, rows=24)
        last_obs = obs
        actions = startup.consider(obs)
        if actions is None and startup.state == "gameplay":
            startup_pager = _startup_pager_visible(obs)
            if startup_pager and obs.raw_text not in answered_pagers:
                answered_pagers.add(obs.raw_text)
                actions = [Action(type="text", text=" ")]
            elif startup_pager:
                actions = []
            elif gameplay_ready(obs):
                return True
            else:
                actions = []
        if actions:
            for action in actions:
                send_action(action)
        remaining = deadline - clock()
        if remaining <= 0:
            detail = ""
            if last_obs is not None:
                detail = (
                    f", prompt={last_obs.prompt}, player={last_obs.player is not None}"
                    f", hp={last_obs.vitals.hp}, hp_max={last_obs.vitals.hp_max}"
                    f", dlvl={last_obs.vitals.dungeon_level}, pagers={len(answered_pagers)}"
                )
            raise StartupTimeoutError(
                "NetHack startup did not reach gameplay "
                f"(state={startup.state}, observations={startup.observations}, actions={startup.actions}{detail})"
            )
        sleep(min(0.5, remaining))


def _observe_text(docich: Path) -> str:
    raw = subprocess.check_output(
        [str(docich), "obs", "nethack"],
        text=True,
        stderr=subprocess.DEVNULL,
    )
    payload = json.loads(raw)
    text = payload.get("text")
    return text if isinstance(text, str) else ""


def _send_action(docich: Path, action: Action) -> None:
    if action.type != "text":
        raise ValueError(f"unsupported startup action type: {action.type}")
    payload = json.dumps({"type": "text", "text": action.text}, separators=(",", ":"))
    subprocess.run(
        [str(docich), "send", "nethack", payload],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout-s", type=float, default=75.0)
    args = parser.parse_args(argv)
    docich = REPO_ROOT / "bin" / "docich"
    drive_startup(
        lambda: _observe_text(docich),
        lambda action: _send_action(docich, action),
        timeout_s=args.timeout_s,
    )
    print("smoke_cli: nethack gameplay ready (controlled startup)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
