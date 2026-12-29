import docich.research_paper_discovery as discovery_module
from docich.reply_research_web import SearchResult
from docich.research_paper_discovery import ENABLE_ENV, discover_candidates


ENV = {
    ENABLE_ENV: "1",
    "DOCICH_REPLY_WEB_SEARCH_ENABLED": "1",
}


def test_disabled_discovery_has_zero_search_calls():
    called = []
    result = discover_candidates(
        ["recent robotics research"], env={},
        searcher=lambda *args: called.append(args) or [],
    )
    assert result.status == "disabled"
    assert called == []


def test_search_snippets_cannot_enter_candidate_contract():
    # The search seam returns URLs only. Candidate DTOs have no title, summary,
    # description, excerpt or free-form evidence field to receive a snippet.
    result = discover_candidates(
        ["recent robotics research"], env=ENV,
        searcher=lambda query, timeout: [
            "https://arxiv.org/abs/2610.12345",
            "https://news.example.org/story",
        ],
    )
    assert result.ok
    assert len(result.candidates) == 1
    wire = result.candidates[0].wire()
    assert wire == {
        "url": "https://arxiv.org/abs/2610.12345",
        "source_kind": "preprint",
        "query_indexes": [0],
        "rank": 1,
    }
    assert not ({"title", "summary", "description", "excerpt"} & set(wire))


def test_pdf_and_non_primary_hosts_are_rejected():
    result = discover_candidates(
        ["recent materials research"], env=ENV,
        searcher=lambda query, timeout: [
            "https://arxiv.org/pdf/2610.12345.pdf",
            "https://example.org/paper",
            "https://arxiv.org/abs/2610.12345",
        ],
    )
    assert [candidate.url for candidate in result.candidates] == [
        "https://arxiv.org/abs/2610.12345"
    ]


def test_exact_or_www_primary_host_is_allowed_but_arbitrary_subdomain_is_not():
    result = discover_candidates(
        ["recent biology research"], env=ENV,
        searcher=lambda query, timeout: [
            "https://www.nature.com/articles/synthetic-www",
            "https://attacker.nature.com/articles/synthetic-subdomain",
        ],
    )
    assert result.ok
    assert [candidate.url for candidate in result.candidates] == [
        "https://www.nature.com/articles/synthetic-www"
    ]


def test_openreview_only_accepts_public_forum_landing_page():
    result = discover_candidates(
        ["recent machine learning research"], env=ENV,
        searcher=lambda query, timeout: [
            "https://openreview.net/profile?id=Example_Author1",
            "https://openreview.net/forum?id=synthetic-paper-id",
        ],
    )
    assert result.ok
    assert [candidate.url for candidate in result.candidates] == [
        "https://openreview.net/forum?id=synthetic-paper-id"
    ]
    assert result.candidates[0].source_kind == "review-platform"


def test_query_coverage_ranks_repeated_primary_candidate_first():
    calls = []

    def searcher(query, timeout):
        calls.append((query, timeout))
        if len(calls) == 1:
            return [
                "https://nature.com/articles/synthetic-a",
                "https://arxiv.org/abs/2610.11111",
            ]
        return [
            "https://arxiv.org/abs/2610.11111",
            "https://science.org/doi/10.0000/synthetic-b",
        ]

    result = discover_candidates(
        ["complex systems research", "emergent systems research"],
        env=ENV,
        searcher=searcher,
    )
    assert result.ok
    assert result.candidates[0].url == "https://arxiv.org/abs/2610.11111"
    assert result.candidates[0].query_indexes == (0, 1)
    assert [candidate.rank for candidate in result.candidates] == [1, 2, 3]
    assert len(calls) == 2
    assert all(0 < timeout <= 8 for _query, timeout in calls)


def test_invalid_or_private_query_holds_before_search():
    called = []
    result = discover_candidates(
        ["token=private-secret"], env=ENV,
        searcher=lambda *args: called.append(args) or [],
    )
    assert result.status == "invalid_input"
    assert called == []


def test_discovery_is_bounded_to_three_queries_and_twelve_candidates():
    too_many = discover_candidates(
        ["a", "b", "c", "d"], env=ENV,
        searcher=lambda *args: (_ for _ in ()).throw(AssertionError("search")),
    )
    assert too_many.status == "invalid_input"

    urls = [f"https://arxiv.org/abs/2610.{index:05d}" for index in range(20)]
    result = discover_candidates(
        ["bounded discovery"], env=ENV,
        searcher=lambda query, timeout: urls,
    )
    # search_public itself is consumed only up to its first eight returned URLs.
    assert len(result.candidates) == 8


def test_failed_search_does_not_fallback_to_another_provider():
    calls = []

    def searcher(query, timeout):
        calls.append(query)
        raise RuntimeError("synthetic transport failure")

    result = discover_candidates(["recent HCI research"], env=ENV, searcher=searcher)
    assert result.status == "unavailable"
    assert result.search_failures == 1
    assert result.empty_results == 0
    assert result.rejected_results == 0
    assert calls == ["recent HCI research"]


def test_empty_and_rejected_search_outcomes_are_counted_without_content():
    empty = discover_candidates(
        ["recent quiet research"], env=ENV,
        searcher=lambda query, timeout: [],
    )
    assert empty.status == "unavailable"
    assert (empty.search_failures, empty.empty_results, empty.rejected_results) == (0, 1, 0)

    rejected = discover_candidates(
        ["recent noisy research"], env=ENV,
        searcher=lambda query, timeout: [
            "not a url",
            "https://news.example.org/story",
        ],
    )
    assert rejected.status == "unavailable"
    assert (rejected.search_failures, rejected.empty_results, rejected.rejected_results) == (0, 0, 2)


def test_discovery_timeout_is_distinguished_from_unavailable():
    ticks = iter([0.0, 0.0, 6.0])
    result = discover_candidates(
        ["first query", "second query"], env=ENV, timeout_sec=5.0,
        searcher=lambda query, timeout: [], clock=lambda: next(ticks),
    )
    assert result.status == "timeout"
    assert result.queries_used == ("first query",)
    assert (result.search_failures, result.empty_results, result.rejected_results) == (0, 1, 0)


def test_default_search_transport_failure_is_not_counted_as_empty(monkeypatch):
    monkeypatch.setattr(
        discovery_module, "search_public_chain",
        lambda query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False: SearchResult((), "transport_failure"),
    )
    result = discover_candidates(["recent quiet research"], env=ENV)
    assert result.status == "unavailable"
    assert (result.search_failures, result.empty_results, result.rejected_results) == (1, 0, 0)


def test_default_search_empty_result_is_not_counted_as_transport_failure(monkeypatch):
    monkeypatch.setattr(
        discovery_module, "search_public_chain",
        lambda query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False: SearchResult((), "ok"),
    )
    result = discover_candidates(["recent quiet research"], env=ENV)
    assert result.status == "unavailable"
    assert (result.search_failures, result.empty_results, result.rejected_results) == (0, 1, 0)


def test_default_search_invalid_config_stops_before_later_queries(monkeypatch):
    calls = []

    def search(query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False):
        calls.append(query)
        return SearchResult((), "invalid_config")

    monkeypatch.setattr(discovery_module, "search_public_chain", search)
    result = discover_candidates(["first query", "second query"], env=ENV)
    assert result.status == "invalid_config"
    assert result.queries_used == ("first query",)
    assert calls == ["first query"]


def test_default_search_rate_limit_stops_before_later_queries(monkeypatch):
    calls = []

    def search(query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False):
        calls.append(query)
        return SearchResult((), "search_rate_limited")

    monkeypatch.setattr(discovery_module, "search_public_chain", search)
    result = discover_candidates(["first query", "second query"], env=ENV)
    assert result.status == "rate_limited"
    assert result.rate_limited is True
    assert result.queries_used == ("first query",)
    assert (result.search_failures, result.empty_results, result.rejected_results) == (1, 0, 0)
    assert calls == ["first query"]


def test_default_search_auth_failure_stops_before_later_queries(monkeypatch):
    calls = []

    def search(query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False):
        calls.append(query)
        return SearchResult((), "search_auth_failed")

    monkeypatch.setattr(discovery_module, "search_public_chain", search)
    result = discover_candidates(["first query", "second query"], env=ENV)
    assert result.status == "auth_failed"
    assert result.auth_failed is True
    assert result.queries_used == ("first query",)
    assert (result.search_failures, result.empty_results, result.rejected_results) == (1, 0, 0)
    assert calls == ["first query"]


def test_later_auth_failure_preserves_candidates_from_completed_queries(monkeypatch):
    calls = []

    def search(query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False):
        calls.append(query)
        if len(calls) == 1:
            return SearchResult(("https://arxiv.org/abs/2610.12345",), "ok")
        return SearchResult((), "search_auth_failed")

    monkeypatch.setattr(discovery_module, "search_public_chain", search)
    result = discover_candidates(["first query", "second query", "third query"], env=ENV)
    assert result.ok
    assert result.auth_failed is True
    assert [candidate.url for candidate in result.candidates] == [
        "https://arxiv.org/abs/2610.12345"
    ]
    assert result.queries_used == ("first query", "second query")
    assert result.search_failures == 1
    assert calls == ["first query", "second query"]


def test_later_rate_limit_preserves_candidates_from_completed_queries(monkeypatch):
    calls = []

    def search(query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False):
        calls.append(query)
        if len(calls) == 1:
            return SearchResult(("https://arxiv.org/abs/2610.12345",), "ok")
        return SearchResult((), "search_rate_limited")

    monkeypatch.setattr(discovery_module, "search_public_chain", search)
    result = discover_candidates(["first query", "second query", "third query"], env=ENV)
    assert result.ok
    assert result.rate_limited is True
    assert [candidate.url for candidate in result.candidates] == [
        "https://arxiv.org/abs/2610.12345"
    ]
    assert result.queries_used == ("first query", "second query")
    assert result.search_failures == 1
    assert calls == ["first query", "second query"]


def test_default_search_backend_chain_provenance_is_aggregated(monkeypatch):
    def search(query, timeout, *, env, allow_wikipedia=False, allow_arxiv=False):
        assert allow_wikipedia is True
        assert allow_arxiv is True
        return SearchResult(
            ("https://arxiv.org/abs/2610.12345",), "ok",
            "wikipedia", "search_rate_limited", ("exa", "wikipedia"),
        )

    monkeypatch.setattr(discovery_module, "search_public_chain", search)
    result = discover_candidates(["recent systems research"], env=ENV)
    assert result.ok
    assert result.search_backends == ("wikipedia",)
    assert result.search_fallback_reasons == ("search_rate_limited",)
    assert result.search_attempted_backends == ("exa", "wikipedia")
