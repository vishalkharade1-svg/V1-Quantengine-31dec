"""Provider transport and evidence-reference validation tests (mocked only)."""

import json
import os
import unittest
from unittest.mock import patch
from urllib.error import URLError

from core.research.researcher.providers import (
    AnthropicProvider,
    OpenAIProvider,
    OpenRouterProvider,
    OllamaProvider,
    ProviderUnavailable,
)


class _Response:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return json.dumps(self.payload).encode("utf-8")


class ResearcherProviderAdvisoryTests(unittest.TestCase):
    def setUp(self):
        self.evidence = {
            "allowed_evidence_refs": ["campaign:C1", "experiment:E1"],
            "results": [{"experiment_id": "E1", "expectancy": 0.2}],
        }

    def test_openai_responses_transport_is_opt_in_and_returns_cited_advisory(self):
        body = {
            "status": "completed",
            "output": [{"type": "message", "content": [{
                "type": "output_text",
                "text": json.dumps({
                    "observations": [{"text": "One result is recorded.",
                                      "evidence_refs": ["experiment:E1"]}],
                    "open_questions": ["Is this stable out of sample?"],
                    "evidence_gaps": ["No independent holdout."],
                }),
            }]}],
        }
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-secret-never-print",
                                    "OPENAI_MODEL": "test-model"}), \
                patch("urllib.request.build_opener") as build:
            build.return_value.open.return_value = _Response(body)
            result = OpenAIProvider().interpret_evidence(self.evidence)
        self.assertEqual(result["observations"][0]["evidence_refs"], ["experiment:E1"])
        send = build.return_value.open
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(request.get_header("Authorization"),
                         "Bearer test-secret-never-print")
        payload = json.loads(request.data)
        self.assertFalse(payload["store"])
        self.assertEqual(payload["text"]["format"]["type"], "json_object")
        self.assertIn("allowed_evidence_refs", payload["input"])
        self.assertNotIn("test-secret-never-print", payload["input"])

    def test_provider_observations_must_cite_allowlisted_refs(self):
        provider = OpenAIProvider()
        response = {"status": "completed", "output": [{"type": "message", "content": [{
            "type": "output_text", "text": json.dumps({
                "observations": [{"text": "Unsupported claim.",
                                  "evidence_refs": ["experiment:invented"]}],
                "open_questions": [], "evidence_gaps": [],
            }),
        }]}]}
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "OPENAI_MODEL": "mock"}), \
                patch("urllib.request.build_opener") as build:
            build.return_value.open.return_value = _Response(response)
            with self.assertRaisesRegex(ProviderUnavailable, "evidence references"):
                provider.interpret_evidence(self.evidence)

    def test_provider_transport_errors_do_not_echo_credentials_or_response_details(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "top-secret-value",
                                    "OPENAI_MODEL": "mock"}), \
                patch("urllib.request.build_opener") as build:
            build.return_value.open.side_effect = URLError("Authorization: top-secret-value")
            with self.assertRaises(ProviderUnavailable) as raised:
                OpenAIProvider().interpret_evidence(self.evidence)
        self.assertNotIn("top-secret-value", str(raised.exception))
        self.assertNotIn("Authorization", str(raised.exception))

    def test_external_provider_requires_explicit_model_and_local_ollama_host(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "key"}, clear=True):
            self.assertFalse(OpenAIProvider().available())
        with patch.dict(os.environ, {"OLLAMA_HOST": "http://127.0.0.1:11434",
                                    "OLLAMA_MODEL": "local-model"}, clear=True):
            self.assertTrue(OllamaProvider().available())
        with patch.dict(os.environ, {"OLLAMA_HOST": "http://10.2.3.4:11434",
                                    "OLLAMA_MODEL": "local-model"}, clear=True):
            self.assertFalse(OllamaProvider().available())

    def test_duplicate_json_keys_and_non_json_advice_are_refused(self):
        provider = OpenAIProvider()
        for text in (
            '{"observations":[],"observations":[],"open_questions":[],"evidence_gaps":[]}',
            '{"observations":[],"open_questions":[],"evidence_gaps":[],"extra":true}',
        ):
            with patch.object(provider, "_request_text", return_value=text):
                with patch.dict(os.environ, {"OPENAI_API_KEY": "key", "OPENAI_MODEL": "mock"}):
                    with self.assertRaises(ProviderUnavailable):
                        provider.interpret_evidence(self.evidence)

    def test_non_openai_transports_use_their_documented_request_shapes(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "secret",
                                    "ANTHROPIC_MODEL": "claude-mock"}):
            anthropic = AnthropicProvider()
            with patch.object(anthropic, "_post_json", return_value={
                "stop_reason": "end_turn", "content": [{"type": "text", "text": "{}"}],
            }) as send:
                self.assertEqual(anthropic._request_text("JSON prompt"), "{}")
            self.assertEqual(send.call_args.args[0], "https://api.anthropic.com/v1/messages")
            self.assertEqual(send.call_args.args[1]["max_tokens"], 1400)
            self.assertIn("x-api-key", send.call_args.args[2])

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "secret",
                                    "OPENROUTER_MODEL": "router/mock"}):
            router = OpenRouterProvider()
            with patch.object(router, "_post_json", return_value={
                "choices": [{"message": {"content": "{}"}}],
            }) as send:
                self.assertEqual(router._request_text("JSON prompt"), "{}")
            self.assertEqual(send.call_args.args[0],
                             "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(send.call_args.args[1]["stream"], False)
            self.assertEqual(send.call_args.args[1]["response_format"]["type"], "json_object")

        with patch.dict(os.environ, {"OLLAMA_HOST": "http://localhost:11434",
                                    "OLLAMA_MODEL": "local/mock"}):
            ollama = OllamaProvider()
            with patch.object(ollama, "_post_json", return_value={
                "message": {"content": "{}"}, "done": True,
            }) as send:
                self.assertEqual(ollama._request_text("JSON prompt"), "{}")
            self.assertEqual(send.call_args.args[0], "http://localhost:11434/api/chat")
            self.assertEqual(send.call_args.args[1]["format"], "json")


if __name__ == "__main__":
    unittest.main()
