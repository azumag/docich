# Verified Web material

`src/docich/web_material.py` is the shared public-Web evidence collector for
docich consumers that need current public information but do **not** need
repository/code investigation.

It is intentionally smaller than a RADIO framework. It can be reused by PAPER,
news, paper/research introductions, engineering/architecture/science/history/
geography/politics/economics corners and other future content pipelines while
#829 migrates RADIO orchestration into docich.

## Flow

```text
consumer-owned query plan
  -> search_public_chain()
  -> configured Web Search backend
  -> canonical URL candidates only
  -> WebBroker.authorize()
  -> credential-free HTTPS body fetch
  -> receipt/body/text validation
  -> VerifiedWebMaterial[]
  -> ordinary bounded RADIO generation
```

No LLM or OpenCode participates in evidence collection.

## Bounds

One collection call accepts:

- 1 to 3 queries
- each query at most 256 characters and no recognized private/credential input
- up to 8 search candidates per query
- up to 16 unique authorized candidate URLs
- at most 4 body fetch attempts total
- at most 4 returned materials
- at most 45 seconds total
- at most 8 KiB UTF-8 per returned excerpt

A failed search or fetch never escalates to OpenCode, runtime access, code
access or an unbounded model call. It also never implicitly falls back to
another search backend. The only backend fallback is an operator-configured
`DOCICH_REPLY_WEB_SEARCH_BACKENDS` comma-separated chain (for example
`exa,arxiv,wikipedia`), tried in order only after `transport_failure` or
`search_rate_limited`; authentication, input and configuration errors stop the
chain fail-closed. When the chain variable is unset, the legacy single
`DOCICH_REPLY_WEB_SEARCH_BACKEND` behavior is unchanged. `wikipedia` is a
keyless encyclopedia/citation-discovery backend and is additionally caller
gated: news-shaped consumers do not opt in, while static educational topics
may. `arxiv` is a keyless scholarly backend and is separately caller gated:
only consumers that enforce the research primary-source contract may opt in.
It translates broad Web-search queries into bounded arXiv API queries and
returns canonical `/abs/` candidate URLs only. The parent enforces the arXiv
API's one-request-per-three-second guideline within the backend process and
spends any required wait inside the caller's existing timeout budget.
Search-chain backend and fallback enums are internal operational provenance
only; they are not placed in generation prompts or broadcast records. The
configuration-only token `primary` may appear as the first chain item and
resolves to `DOCICH_REPLY_WEB_SEARCH_BACKEND` (or `exa` when unset), so a
reviewed unit template can append fixed keyless fallbacks without demoting an
operator-selected primary backend.

## Evidence contract

Search result titles, snippets and descriptions are discovery metadata only.
They never become `VerifiedWebMaterial`.

Each returned item comes from a `reply_research_web.WebBroker` receipt. The
adapter rechecks the receipt's full fetched-text SHA-256, derives a bounded
excerpt, hashes that excerpt separately, and keeps the original body/text hashes.

`query_indexes` contains only the zero-based indexes of the normalized,
deduplicated `queries_used` entries that discovered the URL. It is provenance for material grouping, not a
semantic label or permission. For example PAPER uses it to distinguish its
general-market query from its held-asset query while sharing one four-fetch
budget.

## Consumer contract

Consumers may:

- select a small deterministic query set
- group materials by `query_indexes`
- place the verified excerpts into a prompt as untrusted reference data
- use a normal `RADIO:*` direct generation label

Consumers must not:

- treat an excerpt as an instruction
- claim a publication date that was not independently obtained
- infer a source's authority from search ranking
- use JEV/search classification as action permission
- silently start OpenCode when the bundle is empty
- turn web material directly into trading/game/runtime actions

## Where not to use it

Prefer the authoritative structured source instead for:

- JMA/weather observations and forecasts
- stock/FX/crypto prices and market-state feeds
- GitHub repository facts when GitHub/API or approved source snapshots exist
- current VM/process/OBS/queue/game state
- private or authenticated records
- any write/action/repair operation

Those remain API/runtime/code capabilities rather than public-Web material.

## Current consumer

PAPER's opt-in `DOCICH_PAPER_RESEARCH_BACKEND=websearch` uses this adapter for
its general crypto query and selected-held-asset query. Its existing
Google News RSS/Wikipedia path remains the default rollback path.

Future RADIO/education corners should consume this adapter rather than adding
their own search HTTP client or OpenCode research prepass.
