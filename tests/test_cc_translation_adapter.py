import json
import threading
import unittest
import urllib.error
import urllib.request

from docich import captions
import socket
import unittest.mock

from docich.cc_translation_adapter import (
    describe_health,
    dispatch_translator,
    make_server,
    parse_upstream,
    parse_upstreams,
    probe_health,
)


def _post(url, payload, *, raw=None):
    data = raw if raw is not None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class CcTranslationAdapterTest(unittest.TestCase):
    def setUp(self):
        self.prompts = []
        self.result = ("", "")

        def translate(prompt, timeout):
            self.prompts.append((prompt, timeout))
            return self.result

        self.server = make_server(translate, port=0, timeout=7.0, upstream="vercel-api:m")
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.port}/v1/chat/completions"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def _payload(self, content="hello"):
        return {
            "model": "ignored-by-adapter",
            "messages": [{"role": "user", "content": content}],
            "temperature": 0,
        }

    def test_success_returns_openai_shaped_content_and_forwards_timeout(self):
        self.result = ('{"translations":["hi"]}', "")
        status, body = _post(self.url, self._payload("ja"))
        self.assertEqual(status, 200)
        self.assertEqual(body["choices"][0]["message"]["content"], '{"translations":["hi"]}')
        self.assertEqual(self.prompts, [("ja", 7.0)])

    def test_failure_returns_502_with_kind_only(self):
        self.result = ("", "rate_limit")
        status, body = _post(self.url, self._payload("secret prompt text"))
        self.assertEqual(status, 502)
        self.assertEqual(body, {"error": {"type": "rate_limit"}})
        self.assertNotIn("secret prompt text", json.dumps(body))

    def test_rejects_unknown_path_and_bad_bodies_without_calling_upstream(self):
        url = f"http://127.0.0.1:{self.port}/other"
        status, body = _post(url, self._payload())
        self.assertEqual((status, body["error"]["type"]), (404, "not_found"))
        for payload in (
            {"messages": []},
            {"messages": [{"role": "system", "content": "x"}]},
            {"messages": [{"role": "user", "content": 1}]},
        ):
            status, body = _post(self.url, payload)
            self.assertEqual((status, body["error"]["type"]), (400, "invalid_request"))
        status, body = _post(self.url, None, raw=b"not json")
        self.assertEqual((status, body["error"]["type"]), (400, "invalid_request"))
        self.assertEqual(self.prompts, [])

    def test_healthz_reports_upstream_name_and_failure_counters(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/healthz", timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
        self.assertEqual(
            body,
            {
                "status": "ok",
                "upstream": "vercel-api:m",
                "consecutive_failures": 0,
                "last_failure_kind": "",
            },
        )

    def test_healthz_counts_failures_and_resets_on_success(self):
        self.result = ("", "rate_limit")
        _post(self.url, self._payload())
        _post(self.url, self._payload())
        self.result = ('{"translations":["hi"]}', "")
        _post(self.url, self._payload())
        self.result = ("", "provider_failed")
        _post(self.url, self._payload())
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/healthz", timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
        self.assertEqual(body["consecutive_failures"], 1)
        self.assertEqual(body["last_failure_kind"], "provider_failed")
        health = probe_health(self.port, timeout=2.0)
        self.assertEqual(health["consecutive_failures"], 1)
        self.assertEqual(health["last_failure_kind"], "provider_failed")
        self.assertIn("consecutive_failures=1", describe_health(health))
        self.assertIn("last_failure=provider_failed", describe_health(health))

    def test_concurrent_failures_and_health_reads_are_consistent(self):
        # Requests are handled by separate ThreadingHTTPServer worker threads.
        # A barrier makes the failure completions overlap rather than run serially.
        from concurrent.futures import ThreadPoolExecutor

        count = 12
        barrier = threading.Barrier(count)

        def failing_translate(prompt, timeout):
            barrier.wait(timeout=5)
            return "", "rate_limit"

        server = make_server(failing_translate, port=0, upstream="vercel-api:m")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with ThreadPoolExecutor(max_workers=count + 1) as pool:
                futures = [
                    pool.submit(_post, url + "/v1/chat/completions", self._payload())
                    for _ in range(count)
                ]
                health_reads = [
                    pool.submit(urllib.request.urlopen, url + "/healthz", timeout=5)
                    for _ in range(3)
                ]
                for future in futures:
                    self.assertEqual(future.result(timeout=10)[0], 502)
                for future in health_reads:
                    with future.result(timeout=10) as response:
                        body = json.loads(response.read().decode("utf-8"))
                    self.assertEqual(body["last_failure_kind"], "" if body["consecutive_failures"] == 0 else "rate_limit")
            with urllib.request.urlopen(url + "/healthz", timeout=5) as response:
                health = json.loads(response.read().decode("utf-8"))
            self.assertEqual(health["consecutive_failures"], count)
            self.assertEqual(health["last_failure_kind"], "rate_limit")
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_bind_is_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_upstream_must_be_direct_chat_provider(self):
        spec = parse_upstream("vercel-api:some-model")
        self.assertEqual((spec.provider, spec.model), ("vercel-api", "some-model"))
        for raw in ("opencode:x", "vercel-api:", "vercel-api", ""):
            with self.assertRaises(ValueError):
                parse_upstream(raw)

    def test_upstream_list_parses_fallback_chain(self):
        specs = parse_upstreams("vercel-api:m1, amd-api:DeepSeek-V4.1-Flash ,sarashina-api:sarashina3-nano")
        self.assertEqual(
            [(s.provider, s.model) for s in specs],
            [
                ("vercel-api", "m1"),
                ("amd-api", "DeepSeek-V4.1-Flash"),
                ("sarashina-api", "sarashina3-nano"),
            ],
        )
        self.assertEqual(parse_upstreams("vercel-api:m")[0].raw, "vercel-api:m")
        for raw in ("", "vercel-api:m,", ",vercel-api:m", "vercel-api:m,,amd-api:x", "opencode:x",
                    "local:gemma4:12b", "vercel-api:m,local:x"):
            with self.assertRaises(ValueError):
                parse_upstreams(raw)

    def test_timeout_bounds(self):
        with self.assertRaises(ValueError):
            make_server(lambda p, t: ("", ""), port=0, timeout=60)

    def test_existing_caption_client_works_against_adapter(self):
        self.result = ('{"translations":["Hello there"]}', "")
        client = captions.TranslationRuntimeClient(
            endpoint=self.url, models=("upstream-model",), timeout=5.0, attempts_per_model=1
        )
        self.assertEqual(client.translate(["こんにちは"], max_chars=64), ["Hello there"])


class CcAdapterHealthProbeTest(unittest.TestCase):
    def _serve(self, upstream):
        server = make_server(lambda p, t: ("", ""), port=0, timeout=7.0, upstream=upstream)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, timeout=5)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_probe_reports_upstream_name_from_live_adapter(self):
        port = self._serve("vercel-api:m")
        health = probe_health(port, timeout=2.0)
        self.assertEqual(health["state"], "ok")
        self.assertEqual(health["upstream"], "vercel-api:m")
        self.assertEqual(health["consecutive_failures"], 0)
        self.assertEqual(describe_health(health), "ok (upstream=vercel-api:m)")

    def test_probe_unreachable_when_nothing_listens(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        health = probe_health(port, timeout=0.5)
        self.assertEqual(health, {"state": "unreachable"})
        self.assertEqual(describe_health(health), "unreachable")

    def test_probe_rejects_non_adapter_health_body(self):
        port = self._serve("vercel-api:m")
        with unittest.mock.patch(
            "docich.cc_translation_adapter.json.loads", return_value={"status": "down"}
        ):
            health = probe_health(port, timeout=2.0)
        self.assertEqual(health, {"state": "invalid"})
        self.assertEqual(describe_health(health), "invalid response")


if __name__ == "__main__":
    unittest.main()


class CcTranslationDispatchIntegrationTest(unittest.TestCase):
    """Real dispatch_translator -> real call_agent -> real _direct_chat gate.

    Only the transport (complete_chat_once) is replaced, so a label or gate regression
    surfaces here instead of being hidden behind a stub translator.
    """

    ENV = {
        "AI_GATEWAY_API_KEY": "SYNTHETIC_KEY",
        "DOCICH_CHAT_VERCEL_UPSTREAM": "openai",
        "DOCICH_CHAT_VERCEL_BILLING_MODE": "credits_only",
    }

    def _serve(self, translate):
        server = make_server(translate, port=0, timeout=7.0, upstream="vercel-api:openai/gpt-4.1-nano")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, timeout=5)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"

    def test_adapter_request_passes_real_gate_and_returns_transport_output(self):
        from docich.cc_translation_adapter import dispatch_translator
        spec = parse_upstream("vercel-api:openai/gpt-4.1-nano")
        translate = dispatch_translator((spec,), self.ENV)
        with unittest.mock.patch(
            "docich.llm.direct_http.complete_chat_once", return_value='{"translations":["hi"]}'
        ) as answer:
            output, failure = translate("ja", 5.0)
        self.assertEqual((output, failure), ('{"translations":["hi"]}', ""))
        self.assertEqual(answer.call_count, 1)

    def test_gate_rejection_surfaces_as_502_kind_without_prompt_leak(self):
        from docich.cc_translation_adapter import dispatch_translator
        spec = parse_upstream("vercel-api:openai/gpt-4.1-nano")
        translate = dispatch_translator((spec,), {})  # no key: gate must fail before transport
        url = self._serve(translate)
        with unittest.mock.patch("docich.llm.direct_http.complete_chat_once") as answer:
            status, body = _post(url, {"messages": [{"role": "user", "content": "secret prompt text"}]})
        self.assertEqual(status, 502)
        self.assertNotIn("secret prompt text", json.dumps(body))
        self.assertIn(body["error"]["type"], {"invalid_provider", "provider_failed"})
        answer.assert_not_called()


class CcTranslationFallbackTest(unittest.TestCase):
    """dispatch_translator tries upstreams in order under one deadline."""

    def test_first_success_wins_and_failures_fall_through(self):
        calls = []

        def fake_call_agent(spec, request, *, timeout, env):
            calls.append((spec.raw, timeout))
            if spec.provider == "vercel-api":
                return type("R", (), {"returncode": 1, "failure_kind": "rate_limit", "output": ""})()
            return type("R", (), {"returncode": 0, "failure_kind": "", "output": "ok"})()

        specs = parse_upstreams("vercel-api:m1,amd-api:DeepSeek-V4.1-Flash")
        with unittest.mock.patch("docich.llm.providers.call_agent", side_effect=fake_call_agent):
            translate = dispatch_translator(specs, {})
            output, kind = translate("ja", 5.0)
        self.assertEqual((output, kind), ("ok", ""))
        self.assertEqual([raw for raw, _ in calls], ["vercel-api:m1", "amd-api:DeepSeek-V4.1-Flash"])
        self.assertTrue(all(0 < t <= 5.0 for _, t in calls))

    def test_all_upstreams_fail_returns_last_kind(self):
        def fake_call_agent(spec, request, *, timeout, env):
            kind = "rate_limit" if spec.provider == "vercel-api" else "provider_failed"
            return type("R", (), {"returncode": 1, "failure_kind": kind, "output": ""})()

        specs = parse_upstreams("vercel-api:m1,amd-api:DeepSeek-V4.1-Flash")
        with unittest.mock.patch("docich.llm.providers.call_agent", side_effect=fake_call_agent):
            translate = dispatch_translator(specs, {})
            output, kind = translate("ja", 5.0)
        self.assertEqual((output, kind), ("", "provider_failed"))

    def test_empty_specs_rejected(self):
        with self.assertRaises(ValueError):
            dispatch_translator((), {})


class CcAdapterSarashinaStartupTest(unittest.TestCase):
    """Startup fails before listening when the pinned endpoint or key is missing."""

    def test_missing_pin_or_key_fails_before_make_server(self):
        from docich import cc_translation_adapter as adapter
        from docich.discord_chat import ChatError
        base = {"DOCICH_CC_ADAPTER_UPSTREAM": "sarashina-api:sarashina3-nano",
                "DOCICH_CHAT_SARASHINA_UPSTREAM": "https://sarashina.example.test",
                "SARASHINA_RELAY_TOKEN": "SYNTHETIC_KEY"}
        adapter.check_sarashina_startup(base)
        with unittest.mock.patch.object(adapter, "make_server") as serve:
            for change in ({"DOCICH_CHAT_SARASHINA_UPSTREAM": ""}, {"SARASHINA_RELAY_TOKEN": ""}):
                with self.assertRaises((ValueError, ChatError)):
                    adapter.main({**base, **change})
            serve.assert_not_called()
