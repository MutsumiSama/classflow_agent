"""Tests for optional browser cookie loading."""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

from src.api_client import CRMApiClient
from src.browser_cookie import capture_export_payload_from_debug_port, normalize_captured_payload


class BrowserCookieResolutionTests(unittest.TestCase):
    """Verify optional browser cookie loading and fallback behavior."""

    def test_browser_cookie_takes_priority_when_enabled(self) -> None:
        config = {
            "crm": {
                "export_url": "https://example.com/export",
                "cookie": "cookie=from-config",
                "default_payload": {"term_id": 1},
                "browser_cookie": {
                    "enabled": True,
                    "browser": "edge",
                    "domain_name": "crm.codemao.cn",
                    "fallback_domain_name": "codemao.cn",
                },
            }
        }

        with patch.object(
            CRMApiClient,
            "_resolve_cookie_from_browser",
            return_value="cookie=from-browser; other=value",
        ):
            client = CRMApiClient(config=config, raw_dir=Path("."))

        self.assertEqual(client.cookie, "cookie=from-browser; other=value")

    def test_parse_cookie_header_handles_multiple_pairs(self) -> None:
        config = {
            "crm": {
                "export_url": "https://example.com/export",
                "cookie": "cookie=from-config",
                "default_payload": {"term_id": 1},
            }
        }
        client = CRMApiClient(config=config, raw_dir=Path("."))

        parsed = client.parse_cookie_header("a=1; b=2; a=3")

        self.assertEqual(parsed["a"], "3")
        self.assertEqual(parsed["b"], "2")

    def test_normalize_captured_payload_accepts_json_string(self) -> None:
        payload = normalize_captured_payload('{"term_id": 1, "class_id": 2, "course_ids": [3]}')

        self.assertEqual(payload["term_id"], 1)
        self.assertEqual(payload["class_id"], 2)
        self.assertEqual(payload["course_ids"], [3])

    def test_capture_export_payload_wrapper_returns_payload_only(self) -> None:
        with patch(
            "src.browser_cookie.capture_export_context_from_debug_port",
            return_value={"payload": {"term_id": 1}, "page_url": "https://example.com"},
        ):
            payload = capture_export_payload_from_debug_port(["crm.codemao.cn"])

        self.assertEqual(payload, {"term_id": 1})


if __name__ == "__main__":
    unittest.main()
