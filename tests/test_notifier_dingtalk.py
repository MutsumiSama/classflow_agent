"""Tests for DingTalk markdown notification helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.notifier_dingtalk import DingtalkNotifier


class DingtalkNotifierTests(unittest.TestCase):
    """Verify DingTalk notification formatting and dispatch."""

    def test_build_markdown_text_contains_keyword_and_headings(self) -> None:
        notifier = DingtalkNotifier(
            config={
                "dingtalk": {
                    "enabled": True,
                    "webhook": "https://example.com",
                    "keyword": "classflow",
                    "notify_modes": {"realtime": True},
                }
            }
        )

        markdown_text = notifier._build_markdown_text(
            "【执行时间】\n19:05\n\n【ID 列表】\n12345\n23456\n",
            "classflow 课中跟进 19:05",
        )

        self.assertIn("## classflow 课中跟进 19:05", markdown_text)
        self.assertIn("> classflow", markdown_text)
        self.assertIn("### 执行时间", markdown_text)
        self.assertIn("```", markdown_text)

    def test_send_markdown_posts_expected_payload(self) -> None:
        notifier = DingtalkNotifier(
            config={
                "dingtalk": {
                    "enabled": True,
                    "webhook": "https://example.com",
                    "keyword": "classflow",
                    "notify_modes": {"realtime": True},
                }
            }
        )

        response = Mock()
        response.json.return_value = {"errcode": 0, "errmsg": "ok"}
        response.raise_for_status.return_value = None

        with patch("src.notifier_dingtalk.requests.post", return_value=response) as mock_post:
            notifier.send_markdown("title", "body")

        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["msgtype"], "markdown")
        self.assertEqual(payload["markdown"]["title"], "title")

    def test_send_panel_file_reads_local_panel(self) -> None:
        notifier = DingtalkNotifier(
            config={
                "dingtalk": {
                    "enabled": True,
                    "webhook": "https://example.com",
                    "keyword": "classflow",
                    "notify_modes": {"t1": True},
                }
            }
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            panel_path = Path(temp_dir) / "execution_panel_now.txt"
            panel_path.write_text("【执行模式】\nNow 跟进\n", encoding="utf-8")

            with patch.object(notifier, "send_markdown") as mock_send:
                notifier.send_panel_file(panel_path=panel_path, mode="t1", time_point=None)

        self.assertTrue(mock_send.called)


if __name__ == "__main__":
    unittest.main()
