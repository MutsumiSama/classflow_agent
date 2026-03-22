"""Tests for optional browser cookie loading."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.api_client import CRMApiClient
from src.browser_cookie import (
    _build_debug_user_data_dir,
    _create_page_target_websocket_url,
    _sync_debug_browser_bookmarks,
    _install_export_capture_hooks,
    capture_export_payload_from_debug_port,
    launch_browser_remote_debugging,
    normalize_captured_payload,
)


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

    def test_install_export_capture_hooks_matches_export_paths(self) -> None:
        with patch("src.browser_cookie._evaluate_debug_expression") as evaluate_mock:
            _install_export_capture_hooks(unittest.mock.Mock())

        expression = str(evaluate_mock.call_args.args[1])
        self.assertIn('"/export"', expression)
        self.assertIn("/annual/class/course-detail/export", expression)
        self.assertIn("/annual/class/overview/export", expression)

    def test_create_page_target_websocket_url_returns_created_target_ws(self) -> None:
        fake_browser_socket = unittest.mock.Mock()

        response_one = unittest.mock.Mock()
        response_one.__enter__ = lambda s: s
        response_one.__exit__ = lambda s, *args: None
        response_one.read.return_value = b'[{"id":"target-1","webSocketDebuggerUrl":"ws://127.0.0.1:9222/devtools/page/target-1"}]'

        with (
            patch("src.browser_cookie._get_debugger_websocket_url", return_value="ws://browser"),
            patch("src.browser_cookie.websocket.create_connection", return_value=fake_browser_socket),
            patch("src.browser_cookie._send_debug_command", return_value={"targetId": "target-1"}) as mock_send,
            patch("src.browser_cookie.urllib.request.urlopen", return_value=response_one),
        ):
            websocket_url = _create_page_target_websocket_url(9222, "https://example.com/page")

        mock_send.assert_called()
        self.assertEqual(websocket_url, "ws://127.0.0.1:9222/devtools/page/target-1")

    def test_shift_pool_import_brings_page_to_front_after_preparation(self) -> None:
        fake_socket = unittest.mock.Mock()

        with (
            patch("src.browser_cookie._create_page_target_websocket_url", return_value="ws://page"),
            patch("src.browser_cookie.websocket.create_connection", return_value=fake_socket),
            patch("src.browser_cookie._send_debug_command") as send_mock,
            patch(
                "src.browser_cookie._evaluate_debug_expression",
                side_effect=[
                    "https://codecamp-crm.codemao.cn/layout/class-shift-pool",
                    "complete",
                    {"ok": True, "selected_count": 2, "qywx_clicked": True, "message_filled": True},
                ],
            ),
        ):
            from src.browser_cookie import automate_shift_pool_import_from_debug_port

            automate_shift_pool_import_from_debug_port(ids=["1", "2"], message_text="hello", port=9222)

        self.assertTrue(any(call.args[2] == "Page.bringToFront" for call in send_mock.call_args_list))

    def test_sync_debug_browser_bookmarks_copies_regular_profile_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            source_root = temp_root / "source"
            profile_dir = source_root / "Profile 7"
            profile_dir.mkdir(parents=True)
            (profile_dir / "Bookmarks").write_text('{"roots":{}}', encoding="utf-8")
            (profile_dir / "Bookmarks.bak").write_text("backup", encoding="utf-8")

            debug_root = temp_root / "debug"
            _sync_debug_browser_bookmarks(
                browser="chrome",
                profile="Profile 7",
                debug_user_data_dir=debug_root,
                user_data_dir=source_root,
            )

            self.assertEqual((debug_root / "Profile 7" / "Bookmarks").read_text(encoding="utf-8"), '{"roots":{}}')
            self.assertEqual((debug_root / "Profile 7" / "Bookmarks.bak").read_text(encoding="utf-8"), "backup")

    def test_launch_debug_browser_syncs_bookmarks_before_start(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            source_root = temp_root / "source"
            profile_dir = source_root / "Default"
            profile_dir.mkdir(parents=True)
            (profile_dir / "Bookmarks").write_text("bookmark-data", encoding="utf-8")

            debug_root = temp_root / "debug"
            fake_process = unittest.mock.Mock()

            with (
                patch("src.browser_cookie.find_browser_executable", return_value=Path("C:/Chrome/chrome.exe")),
                patch("src.browser_cookie._build_debug_user_data_dir", return_value=debug_root),
                patch("src.browser_cookie.get_user_data_dir", return_value=source_root),
                patch("src.browser_cookie.subprocess.Popen", return_value=fake_process) as popen_mock,
            ):
                result = launch_browser_remote_debugging(
                    browser="chrome",
                    profile="Default",
                    port=9333,
                    start_url="https://example.com",
                )

            self.assertIs(result, fake_process)
            self.assertEqual((debug_root / "Default" / "Bookmarks").read_text(encoding="utf-8"), "bookmark-data")
            command = popen_mock.call_args.args[0]
            self.assertIn("--profile-directory=Default", command)
            self.assertIn(f"--user-data-dir={debug_root}", command)


if __name__ == "__main__":
    unittest.main()
