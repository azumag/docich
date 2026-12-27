#!/usr/bin/env python3
"""Export a fixed-schema replay corpus from production game history archives.

This helper is owner-triggered through the reviewed VM exec path. It reads only
game history archives under the fixed production root, projects each decision
row to the minimal replay schema used by soviet_now tools/replay_shadow.py, and
writes one short-lived bundle through the existing Soren91 evidence transport
staging contract. No paths, prompts, screenshots, or arbitrary strings are
exported: rows are validated against a fixed key/type schema and non-conforming
rows are dropped and counted, never exported.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import math
import os
import re
import stat
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPORTER_PATH = HERE / "soren91_evidence_export.py"
PRODUCTION_ROOT = Path("/home/ubuntu/soren")
HISTORY_REL = Path("game_history")
ARCHIVE_NAME_RE = re.compile(r"\d{8}_\d{6}[\w.-]*\.jsonl\Z")
HASH_RE = re.compile(r"[0-9a-z][0-9a-z_-]{0,63}\Z")
MAX_GAME_BYTES = 4 * 1024 * 1024
MAX_ROWS = 12000
# 3 MiB is the transport ceiling; stay below it with margin for chunk framing.
MAX_BUNDLE_BYTES = 2400 * 1024

# replay_shadow.py iter_turns が必要とする最小キーだけを残す。decision_x は
# --verify の再現率計測用。それ以外の監査フィールド・理由文字列・トレースは
# サイズと任意文字列混入の両方の観点から落とす。


def _load_exporter():
    spec = importlib.util.spec_from_file_location("soren91_evidence_transport", EXPORTER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("transport unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _number(value, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)) or not lo <= float(value) <= hi:
        return None
    return value


def _project_piece(piece) -> dict | None:
    """piece を固定キーへ投影する。未知のキーはコピーしないだけで落とさない
    (スキーマ漂流で古い/新しい行が全滅するのを防ぐ)。任意文字列が出力へ
    混入しないことは、whitelist キーだけを写すことで保証する。"""
    if not isinstance(piece, dict):
        return None
    out = {}
    for key in ("id", "type"):
        value = _number(piece.get(key), 0, 10**6)
        if value is None:
            return None
        out[key] = int(value)
    for key in ("x", "y", "r"):
        value = _number(piece.get(key), -1000.0, 1000.0)
        if value is None:
            return None
        out[key] = round(float(value), 3)
    for key in ("rx", "ry", "angle"):
        if key in piece:
            value = _number(piece.get(key), -10000.0, 10000.0)
            if value is None:
                return None
            out[key] = round(float(value), 3)
    return out


def _project_row(row) -> dict | None:
    """decision 行を固定 schema へ投影する。適合しない行は None。"""
    if not isinstance(row, dict):
        return None
    snapshot = row.get("state_snapshot")
    if not isinstance(snapshot, dict):
        return None
    pieces_in = snapshot.get("pieces")
    if not isinstance(pieces_in, list) or not 1 <= len(pieces_in) <= 400:
        return None
    pieces = [_project_piece(p) for p in pieces_in]
    if any(p is None for p in pieces):
        return None
    next_type = _number(row.get("next_type"), 0, 10**4)
    if next_type is None:
        return None
    out = {
        "next_type": int(next_type),
        "piece_count": len(pieces),
        "state_snapshot": {"pieces": pieces},
    }
    score = _number(row.get("score"), -10**9, 10**9)
    if score is not None:
        out["score"] = int(score)
    piece_count = _number(row.get("piece_count"), 0, 10**4)
    if piece_count is not None:
        out["piece_count"] = int(piece_count)
    nn = _number(row.get("next_next_type"), 0, 10**4)
    if nn is not None:
        out["next_next_type"] = int(nn)
    turn = _number(row.get("turn"), 0, 10**6)
    if turn is not None:
        out["turn"] = int(turn)
    dx = row.get("decision_x")
    if isinstance(dx, (int, float)) and not isinstance(dx, bool) and math.isfinite(float(dx)):
        out["decision_x"] = round(float(dx), 3)
    dy = row.get("deadline_y")
    if isinstance(dy, (int, float)) and not isinstance(dy, bool) and math.isfinite(float(dy)):
        out["deadline_y"] = round(float(dy), 3)
    out["deadline_crossed"] = bool(row.get("deadline_crossed"))
    shash = row.get("strategy_hash")
    if isinstance(shash, str) and HASH_RE.fullmatch(shash):
        out["strategy_hash"] = shash
    return out


def _read_regular(path: Path, cap: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 <= info.st_size <= cap:
            raise RuntimeError("archive file contract")
        raw = os.read(fd, cap + 1)
        if len(raw) > cap:
            raise RuntimeError("archive file contract")
    finally:
        os.close(fd)
    return raw


def _list_archives(history: Path) -> list[Path]:
    """日付順ソート可能なアーカイブ名だけを新しい順に返す。

    書き込み中の latest.jsonl は末尾に1本だけ足す ( tar 内で別名になり、
    replay_shadow の "latest" スキップに引っかからない名前へ写す )。
    """
    try:
        entries = sorted(history.iterdir())
    except OSError:
        return []
    archives = [
        p for p in entries
        if p.is_file() and not p.is_symlink() and ARCHIVE_NAME_RE.fullmatch(p.name)
    ]
    # ファイル名先頭が YYYYMMDD_HHMMSS なので名前順 == 時系列順。新しい順へ。
    archives = sorted(archives, key=lambda p: p.name, reverse=True)
    latest = history / "latest.jsonl"
    if latest.is_file() and not latest.is_symlink():
        # 書き込み中の live game は全行の中でいちばん新しい。末尾に足すと
        # 行予算の打ち切りで真っ先に落ちるので、新しい順の先頭へ置く。
        archives.insert(0, latest)
    return archives


def collect_corpus(root: Path = PRODUCTION_ROOT, max_rows: int = MAX_ROWS) -> dict:
    """新しい試合から順に行を集め、予算内の corpus を構築する。

    試合単位のアトミック性を保つため、バイト予算を超えた場合は古い試合ごと
    落とす。返り値は tar へ書く本体と統計メタ。
    """
    history = root / HISTORY_REL
    if root.resolve() not in history.resolve().parents and history.resolve() != root.resolve():
        raise RuntimeError("invalid fixed history path")
    games: list[dict] = []
    total_rows = 0
    dropped_rows = 0
    for path in _list_archives(history):
        if total_rows >= max_rows:
            break
        try:
            raw = _read_regular(path, MAX_GAME_BYTES)
        except (OSError, RuntimeError):
            continue
        rows = []
        for line in raw.decode("utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (TypeError, ValueError):
                dropped_rows += 1
                continue
            projected = _project_row(row)
            if projected is None:
                dropped_rows += 1
                continue
            rows.append(projected)
        if not rows:
            continue
        # 試合単位アトミック性と行予算の両立: 追加すると予算を超える試合は
        # 丸ごと見送る (最新1本だけは予算超過でも必ず残す)。
        if games and total_rows + len(rows) > max_rows:
            break
        is_live = path.name == "latest.jsonl"
        games.append({
            "name": "live_current_game.jsonl" if is_live else path.name,
            "rows": rows,
        })
        total_rows += len(rows)
    return {
        "games": games,
        "meta": {
            "schema": 1,
            "games": len(games),
            "rows": total_rows,
            "dropped_rows": dropped_rows,
            "scan_games": len(games),
        },
    }


def _render_bundle(games, meta) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as archive:
        # 試合ごとの jsonl を分けて入れると切り分けに便利なので rows 単位で分割する。
        for game in games:
            lines = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in game["rows"])
            payload = lines.encode()
            info = tarfile.TarInfo(f"corpus/{game['name']}")
            info.size = len(payload)
            info.mode = 0o600
            info.mtime = 0
            archive.addfile(info, io.BytesIO(payload))
        meta_body = (json.dumps(meta, sort_keys=True) + "\n").encode()
        minfo = tarfile.TarInfo("corpus/meta.json")
        minfo.size = len(meta_body)
        minfo.mode = 0o600
        minfo.mtime = 0
        archive.addfile(minfo, io.BytesIO(meta_body))
    return buf.getvalue()


def prepare(root: Path = PRODUCTION_ROOT, now_ms: int | None = None) -> dict:
    exporter = _load_exporter()
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    corpus = collect_corpus(root)
    if not corpus["games"]:
        raise RuntimeError("replay corpus empty")

    # 新しい順に積んだものを、実際の tar.gz が予算に収まるまで古い側から
    # 試合単位で半分ずつ落とす。予算超過で失敗するより、浅い corpus を
    # 確実に届けるほうが検証全体として価値が高い。
    selected = list(corpus["games"])
    bundle = b""
    meta = dict(corpus["meta"])
    # scan_games / dropped_rows は収集時点のスキャン実績 (トリムで変わらない)。
    # トリムで落とした分は trimmed_* へ別途記録する。
    scanned_games = len(selected)
    scanned_rows = sum(len(g["rows"]) for g in selected)
    while selected:
        rows = sum(len(g["rows"]) for g in selected)
        meta["games"] = len(selected)
        meta["rows"] = rows
        meta["trimmed_games"] = scanned_games - len(selected)
        meta["trimmed_rows"] = scanned_rows - rows
        bundle = _render_bundle(selected, meta)
        if len(bundle) <= MAX_BUNDLE_BYTES:
            break
        drop = max(1, len(selected) // 2)
        selected = selected[:-drop]
        bundle = b""
    if not selected or not bundle or len(bundle) > MAX_BUNDLE_BYTES:
        raise RuntimeError("corpus bundle outside size contract")
    chunk_count = math.ceil(len(bundle) / exporter.CHUNK_BYTES)
    if chunk_count < 1 or chunk_count > 256:
        raise RuntimeError("corpus chunk count outside contract")
    digest = hashlib.sha256(bundle).hexdigest()
    runtime = exporter._runtime(root)
    exporter._reject_symlink_chain(runtime, exporter._bundle_path(root))
    exporter._reject_symlink_chain(runtime, exporter._state_path(root))
    exporter._write_private(exporter._bundle_path(root), bundle)
    exporter._write_private(
        exporter._state_path(root),
        (json.dumps({
            "version": 1,
            "createdAtMs": now_ms,
            "expiresAtMs": now_ms + exporter.EXPORT_TTL_MS,
            "bundleBytes": len(bundle),
            "bundleSha256": digest,
            "chunkBytes": exporter.CHUNK_BYTES,
            "chunkCount": chunk_count,
            "currentChunk": 0,
            "evidenceMode": "replay_corpus",
            "games": [0],
        }, sort_keys=True) + "\n").encode(),
    )
    return meta


def main(argv: list[str]) -> int:
    if argv != ["prepare"]:
        return 2
    try:
        prepare()
    except Exception:
        return 20
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
