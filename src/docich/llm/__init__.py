"""Native, game-independent LLM dispatch for comment/radio migrations.

Exports load lazily (PEP 562): importing ``docich.llm.direct_http`` must not pull
in the dispatcher, because the research sandbox and the Discord image ship only
that module.
"""

from importlib import import_module

_EXPORTS = {
    "AgentSpec": "contracts",
    "DispatchRequest": "contracts",
    "DispatchResult": "contracts",
    "Dispatcher": "dispatch",
    "ProviderResult": "contracts",
}

__all__ = [
    "AgentSpec",
    "DispatchRequest",
    "DispatchResult",
    "Dispatcher",
    "ProviderResult",
]


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module("." + _EXPORTS[name], __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
