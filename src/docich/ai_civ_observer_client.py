"""Read-only passive MoYoGarden observation client.

The client intentionally uses only ``GET /api/meta``, ``GET /api/health`` and
``GET /api/world/snapshot``.  It does **not** call ``GET /api/events``: the
upstream Durable Object currently marks activity for that path, while the
corner contract requires observation not to trigger simulation activity.  The
snapshot already carries the same bounded public event list, so events are
filtered locally.  The snapshot request carries ``x-moyo-prefetch: 1``, the
upstream passive-read exemption.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .ai_civilization_observer_runtime import (
    OBSERVATION_MAX_BYTES,
    OBSERVATION_MAX_EVENTS_PER_RUN,
    OBSERVATION_HTTP_TIMEOUT_S,
    OBSERVATION_TOTAL_FETCH_BUDGET_S,
    OBSERVER_HALO_DIRECTIONS,
    OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT,
    validate_observation,
)

ALLOWED_HOSTS = frozenset({"moyo.bluemoon.works"})
MAX_REGION_CHARS = 64
_REGION_RE = re.compile(r"[A-Za-z0-9_,+.-]{1,64}")
USER_AGENT = "docich-ai-civ-observer/1"


class AiCivObserverFetchError(ValueError):
    """The passive observation could not be fetched or validated."""


@dataclass(frozen=True)
class FetchResponse:
    url: str
    status: int
    text: str


@dataclass(frozen=True)
class FetchedObservation:
    observation: dict
    responses: tuple[FetchResponse, ...]
    region_id: str


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_base_url(value: str) -> str:
    try:
        parsed = urlsplit(str(value or ""))
    except ValueError:
        raise AiCivObserverFetchError("invalid base URL") from None
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        raise AiCivObserverFetchError("base URL is outside the reviewed observer allowlist") from None
    if (parsed.scheme != "https" or host not in ALLOWED_HOSTS
            or parsed.username is not None or parsed.password is not None
            or port not in (None, 443)
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise AiCivObserverFetchError("base URL is outside the reviewed observer allowlist")
    return f"https://{host}"


def validate_region_id(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) > MAX_REGION_CHARS or _REGION_RE.fullmatch(text) is None:
        raise AiCivObserverFetchError("invalid observer region")
    return text


def _decode_json(response: FetchResponse):
    try:
        return json.loads(response.text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise AiCivObserverFetchError("observer response is not valid JSON") from None


def default_get(url: str, *, timeout_s: float, headers: dict[str, str] | None = None) -> FetchResponse:
    request_headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if headers:
        request_headers.update(headers)
    request = Request(url, headers=request_headers, method="GET")
    opener = build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout_s) as response:
            status = int(getattr(response, "status", response.getcode()))
            raw = response.read(OBSERVATION_MAX_BYTES + 1)
    except HTTPError as exc:
        raise AiCivObserverFetchError(f"observer GET returned HTTP {exc.code}") from None
    except (OSError, URLError, TimeoutError):
        raise AiCivObserverFetchError("observer GET failed") from None
    if status != 200:
        raise AiCivObserverFetchError(f"observer GET returned HTTP {status}")
    if len(raw) > OBSERVATION_MAX_BYTES:
        raise AiCivObserverFetchError("observer response exceeds the byte bound")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise AiCivObserverFetchError("observer response is not UTF-8") from None
    return FetchResponse(url=url, status=status, text=text)


def _remaining(deadline: float) -> float:
    remaining = min(OBSERVATION_HTTP_TIMEOUT_S, deadline - monotonic())
    if remaining <= 0:
        raise AiCivObserverFetchError("observer fetch budget exhausted")
    return remaining


def _halo_neighbor_requests(meta: dict, observed_region: str) -> tuple:
    """Adjacent region ids declared by public meta, in deterministic direction order."""

    topology = meta.get("world", {}).get("regionTopology") if isinstance(meta.get("world"), dict) else None
    if topology is None:
        return ()
    if not isinstance(topology, dict) or not isinstance(topology.get("regions"), list):
        raise AiCivObserverFetchError("observer meta halo topology is invalid")
    center = None
    for entry in topology["regions"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise AiCivObserverFetchError("observer meta halo topology is invalid")
        if entry["id"] == observed_region:
            center = entry
            break
    if center is None or not isinstance(center.get("neighbors"), dict):
        raise AiCivObserverFetchError("observer meta halo topology does not describe the observed region")
    neighbors = center["neighbors"]
    unknown = [key for key in neighbors if key not in OBSERVER_HALO_DIRECTIONS and neighbors.get(key) is not None]
    if unknown:
        raise AiCivObserverFetchError("observer meta halo topology has unsupported directions")
    result = []
    seen = set()
    for direction in OBSERVER_HALO_DIRECTIONS:
        raw = neighbors.get(direction)
        if raw is None:
            continue
        region = validate_region_id(raw)
        if not region or region == observed_region or region in seen:
            raise AiCivObserverFetchError("observer meta halo regions are invalid")
        seen.add(region)
        result.append((direction, region))
    return tuple(result)


def _world_layout(meta: dict, observed_region: str, neighbor_requests: tuple) -> dict | None:
    """Extract bounded public global-cell origins when meta provides them.

    Older/meta-minimal responses may have no layout.  In that case the combined
    map is simply unavailable; a malformed present origin is contradictory and
    fails closed.
    """

    topology = meta.get("world", {}).get("regionTopology") if isinstance(meta.get("world"), dict) else None
    if not isinstance(topology, dict) or not isinstance(topology.get("regions"), list):
        return None
    entries = {}
    for entry in topology["regions"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise AiCivObserverFetchError("observer meta halo topology is invalid")
        if entry["id"] in entries:
            raise AiCivObserverFetchError("observer meta halo topology regions must be unique")
        entries[entry["id"]] = entry

    rows = []
    for region in (observed_region, *(neighbor for _direction, neighbor in neighbor_requests)):
        entry = entries.get(region)
        if entry is None or "globalCellOrigin" not in entry:
            return None
        origin = entry["globalCellOrigin"]
        if not isinstance(origin, dict) or set(origin) != {"x", "y"}:
            raise AiCivObserverFetchError("observer meta global cell origin is invalid")
        x = origin.get("x")
        y = origin.get("y")
        if (type(x) is not int or isinstance(x, bool)
                or type(y) is not int or isinstance(y, bool)
                or abs(x) > OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT or abs(y) > OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT):
            raise AiCivObserverFetchError("observer meta global cell origin is invalid")
        rows.append({"regionId": region, "globalCellOrigin": {"x": x, "y": y}})
    return {"schemaVersion": 1, "coordinateSpace": "global-grid", "regions": rows}


def fetch_observation(
    base_url: str,
    *,
    region_id: str | None = None,
    previous: dict | None = None,
    timeout_s: float = OBSERVATION_TOTAL_FETCH_BUDGET_S,
    transport=default_get,
) -> FetchedObservation:
    """Fetch one bounded passive observation and validate it fail-closed."""

    base = validate_base_url(base_url)
    configured_region = validate_region_id(region_id)
    deadline = monotonic() + min(float(timeout_s), OBSERVATION_TOTAL_FETCH_BUDGET_S)

    meta_query = f"?{urlencode({'region': configured_region})}" if configured_region else ""
    meta_url = f"{base}/api/meta{meta_query}"
    meta_response = transport(meta_url, timeout_s=_remaining(deadline), headers=None)
    meta = _decode_json(meta_response)
    if not isinstance(meta, dict):
        raise AiCivObserverFetchError("observer meta response is invalid")
    observed_region = configured_region or validate_region_id(meta.get("defaultRegion"))
    if not observed_region:
        raise AiCivObserverFetchError("observer meta response has no default region")

    query = urlencode({"region": observed_region})
    health_url = f"{base}/api/health?{query}"
    snapshot_url = f"{base}/api/world/snapshot?{query}"
    health_response = transport(health_url, timeout_s=_remaining(deadline), headers=None)
    snapshot_response = transport(
        snapshot_url,
        timeout_s=_remaining(deadline),
        headers={"X-Moyo-Prefetch": "1"},
    )
    health = _decode_json(health_response)
    snapshot = _decode_json(snapshot_response)
    if not isinstance(health, dict) or not isinstance(snapshot, dict):
        raise AiCivObserverFetchError("observer health/snapshot response is invalid")
    if snapshot.get("regionId") != observed_region or health.get("regionId") != observed_region:
        raise AiCivObserverFetchError("observer region changed during the fetch")

    previous_tick = previous.get("tick") if isinstance(previous, dict) else None
    if type(previous_tick) is int and not isinstance(previous_tick, bool):
        after_tick = previous_tick
    elif type(snapshot.get("tick")) is int and not isinstance(snapshot.get("tick"), bool):
        # The first observation is a baseline, not a diff window.  Replaying
        # the retained historical event tail would present stale pre-baseline
        # events as if they had just happened.
        after_tick = snapshot["tick"]
    else:
        after_tick = -1
    raw_events = snapshot.get("events")
    if not isinstance(raw_events, list):
        raise AiCivObserverFetchError("observer snapshot events are invalid")
    for event in raw_events:
        if (not isinstance(event, dict)
                or type(event.get("tick")) is not int
                or isinstance(event.get("tick"), bool)):
            raise AiCivObserverFetchError("observer snapshot event shape is invalid")
    events = [
        dict(event) for event in raw_events if event["tick"] > after_tick
    ][-OBSERVATION_MAX_EVENTS_PER_RUN:]

    version = meta.get("version")
    service = meta.get("service")
    scenario = (
        f"{service}/{version}"
        if isinstance(service, str) and service and isinstance(version, str) and version
        else "moyo-garden"
    )
    responses = [meta_response, health_response, snapshot_response]
    halo_neighbors = []
    neighbor_requests = _halo_neighbor_requests(meta, observed_region)
    for direction, neighbor_region in neighbor_requests:
        neighbor_url = f"{base}/api/world/snapshot?{urlencode({'region': neighbor_region})}"
        neighbor_response = transport(
            neighbor_url,
            timeout_s=_remaining(deadline),
            headers={"X-Moyo-Prefetch": "1"},
        )
        neighbor_snapshot = _decode_json(neighbor_response)
        if not isinstance(neighbor_snapshot, dict):
            raise AiCivObserverFetchError("observer halo snapshot response is invalid")
        if neighbor_snapshot.get("regionId") != neighbor_region:
            raise AiCivObserverFetchError("observer halo region changed during the fetch")
        halo_neighbors.append({
            "regionId": neighbor_region,
            "direction": direction,
            "snapshot": neighbor_snapshot,
        })
        responses.append(neighbor_response)

    observation = {
        "schemaVersion": 1,
        "source": "moyogarden-readonly-passive-api",
        "scenario": scenario[:80],
        "health": health,
        "snapshot": snapshot,
        "previous": previous,
        "events": events,
    }
    if halo_neighbors:
        observation["halo"] = {
            "schemaVersion": 1,
            "centerRegion": observed_region,
            "radius": 1,
            "neighbors": halo_neighbors,
        }
    world_layout = _world_layout(meta, observed_region, neighbor_requests)
    if world_layout is not None:
        observation["worldLayout"] = world_layout
    return FetchedObservation(
        observation=validate_observation(observation),
        responses=tuple(responses),
        region_id=observed_region,
    )
