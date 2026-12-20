"""shared overlay PiP プリセット・スロットの単一カタログ読み出し。

配置幾何の正本は ``overlays/broadcast_pip_presets.json``。Python 側の
yield 判定と overlay state builder が同じカタログを参照し、片方だけが
新しいプリセットを受理して配置事故を起こさないようにする。カタログが
読めない・検証できない場合はプリセットも矩形も受理しない（fail-closed）。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Mapping

PIP_RECT_PATTERN = re.compile(
    r"^\s*(\d+)\s*x\s*(\d+)\s*@\s*\(?\s*(-?\d+)\s*,\s*(-?\d+)\s*\)?\s*$")
CATALOG_PATH = (
    Path(__file__).resolve().parents[2] / "overlays" / "broadcast_pip_presets.json"
)


class BroadcastPipCatalogError(ValueError):
    """PiP カタログがスキーマ・幾何の整合条件を満たさない。"""


def parse_pip_rect(text) -> tuple[int, int, int, int] | None:
    """``WxH@(X,Y)`` 形式を (w, h, x, y) に展開する。形式不正は None。"""
    if not isinstance(text, str):
        return None
    match = PIP_RECT_PATTERN.match(text)
    if not match:
        return None
    w, h, x, y = (int(match.group(i)) for i in range(1, 5))
    if w < 16 or h < 16 or x < 0 or y < 0:
        return None
    return (w, h, x, y)


def _number(mapping: Mapping[str, object], key: str) -> int | float:
    value = mapping.get(key)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise BroadcastPipCatalogError(f"{key} is not numeric")
    return value


def _validate_sidebar(slot: Mapping[str, object], screen: Mapping[str, object]) -> None:
    if not (0 <= _number(slot, "x") < _number(screen, "width")):
        raise BroadcastPipCatalogError("sidebar x is outside the screen")
    if not (0 < _number(slot, "minW") <= _number(slot, "maxW")):
        raise BroadcastPipCatalogError("sidebar width bounds are invalid")
    if not (0 < _number(slot, "minH") <= _number(slot, "maxH")):
        raise BroadcastPipCatalogError("sidebar height bounds are invalid")
    if _number(slot, "bandMargin") < 0:
        raise BroadcastPipCatalogError("sidebar bandMargin is invalid")


def _validate_bottom_rail(slot: Mapping[str, object]) -> None:
    if not (0 <= _number(slot, "x") < _number(slot, "maxX")):
        raise BroadcastPipCatalogError("bottom-rail x bounds are invalid")
    if not (0 <= _number(slot, "y") < _number(slot, "maxY")):
        raise BroadcastPipCatalogError("bottom-rail y bounds are invalid")
    if not (0 < _number(slot, "minW") <= _number(slot, "maxW")):
        raise BroadcastPipCatalogError("bottom-rail width bounds are invalid")
    if not (0 < _number(slot, "minH") <= _number(slot, "maxH")):
        raise BroadcastPipCatalogError("bottom-rail height bounds are invalid")
    if _number(slot, "gap") < 0 or _number(slot, "columns") < 1:
        raise BroadcastPipCatalogError("bottom-rail layout values are invalid")


def _fits_sidebar(rect: tuple[int, int, int, int], catalog: Mapping[str, object]) -> bool:
    w, h, x, y = rect
    slot = catalog["slots"]["sidebar"]
    screen = catalog["screen"]
    if not (slot["minW"] <= w <= slot["maxW"]):
        return False
    if not (slot["minH"] <= h <= slot["maxH"]):
        return False
    if x < slot["x"] or x + w > screen["width"]:
        return False
    if y < 0 or y + h > screen["height"]:
        return False
    top_band = y <= slot["bandMargin"]
    bottom_band = y + h >= screen["height"] - slot["bandMargin"]
    return top_band or bottom_band


def _fits_bottom_rail(rect: tuple[int, int, int, int], catalog: Mapping[str, object]) -> bool:
    w, h, x, y = rect
    slot = catalog["slots"]["bottom-rail"]
    if not (slot["minW"] <= w <= slot["maxW"]):
        return False
    if not (slot["minH"] <= h <= slot["maxH"]):
        return False
    return (x >= slot["x"] and x + w <= slot["maxX"]
            and y >= slot["y"] and y + h <= slot["maxY"])


def pip_rect_slot_kind(
    rect: tuple[int, int, int, int],
    catalog: Mapping[str, object] | None = None,
) -> str | None:
    """矩形が収まるスロット種別を返す。どちらにも収まらなければ None。"""
    catalog = load_catalog() if catalog is None else catalog
    if not catalog:
        return None
    if _fits_sidebar(rect, catalog):
        return "sidebar"
    if _fits_bottom_rail(rect, catalog):
        return "bottom-rail"
    return None


def _validate_presets(catalog: Mapping[str, object]) -> None:
    presets = catalog["presets"]
    for required in ("default", "small", "320p", "live_status"):
        if required not in presets:
            raise BroadcastPipCatalogError(f"preset {required} is missing")
    for name, entry in presets.items():
        if not isinstance(name, str) or not name:
            raise BroadcastPipCatalogError("preset name is invalid")
        if not isinstance(entry, dict):
            raise BroadcastPipCatalogError(f"preset {name} is not an object")
        slot = entry.get("slot")
        if slot not in catalog["slots"]:
            raise BroadcastPipCatalogError(f"preset {name} has an unknown slot")
        rect = parse_pip_rect(entry.get("rect"))
        if rect is None:
            raise BroadcastPipCatalogError(f"preset {name} rect is invalid")
        if pip_rect_slot_kind(rect, catalog) != slot:
            raise BroadcastPipCatalogError(f"preset {name} does not fit its slot")


def validate_catalog(raw: object) -> dict:
    """カタログ JSON を検証して返す。不正なら BroadcastPipCatalogError。"""
    if not isinstance(raw, dict) or type(raw.get("schema")) is not int or raw.get("schema") != 1:
        raise BroadcastPipCatalogError("schema is not 1")
    screen = raw.get("screen")
    slots = raw.get("slots")
    presets = raw.get("presets")
    if not isinstance(screen, dict) or not isinstance(slots, dict) or not isinstance(presets, dict):
        raise BroadcastPipCatalogError("screen/slots/presets are missing")
    if _number(screen, "width") <= 0 or _number(screen, "height") <= 0:
        raise BroadcastPipCatalogError("screen dimensions are invalid")
    for name in ("sidebar", "bottom-rail"):
        slot = slots.get(name)
        if not isinstance(slot, dict) or slot.get("kind") != name:
            raise BroadcastPipCatalogError(f"slot {name} is missing or invalid")
    _validate_sidebar(slots["sidebar"], screen)
    _validate_bottom_rail(slots["bottom-rail"])
    catalog = {"schema": 1, "screen": screen, "slots": slots, "presets": presets}
    _validate_presets(catalog)
    return catalog


@lru_cache(maxsize=8)
def _load_catalog_cached(path_text: str) -> dict:
    try:
        return validate_catalog(json.loads(Path(path_text).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def load_catalog(path: str | Path | None = None) -> dict:
    """正本カタログを読み込む。欠損・破損・不整合では空 dict（fail-closed）。"""
    catalog_path = Path(path) if path is not None else CATALOG_PATH
    return _load_catalog_cached(str(catalog_path))


def preset_rects(catalog: Mapping[str, object] | None = None) -> dict[str, str]:
    """プリセット名から実矩形文字列への写像を返す。"""
    catalog = load_catalog() if catalog is None else catalog
    if not catalog:
        return {}
    return {
        name: str(entry["rect"])
        for name, entry in catalog["presets"].items()
        if isinstance(entry, dict) and isinstance(entry.get("rect"), str)
    }


def preset_rect(name, catalog: Mapping[str, object] | None = None) -> str | None:
    """プリセット名を実矩形へ解決する。未知名は None。大文字小文字は無視。"""
    if not isinstance(name, str):
        return None
    return preset_rects(catalog).get(name.strip().lower())
