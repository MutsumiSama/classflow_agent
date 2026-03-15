"""Tests for UI schedule helpers."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import unittest

from src.ui import (
    build_setup_status_snapshot,
    build_ui_schedule_items,
    get_expected_panel_path,
    resolve_due_ui_schedule_items,
)


class UiScheduleTests(unittest.TestCase):
    """Validate UI-side schedule parsing and triggering."""

    def test_build_ui_schedule_items_requires_valid_hhmm(self) -> None:
        items = build_ui_schedule_items(
            {
                "first": "19:05",
                "second": "19:20",
                "final": "19:40",
            }
        )

        self.assertEqual(
            items,
            [("first", "19:05"), ("second", "19:20"), ("final", "19:40")],
        )

    def test_build_ui_schedule_items_rejects_invalid_time(self) -> None:
        with self.assertRaises(ValueError):
            build_ui_schedule_items({"first": "25:99"})

    def test_resolve_due_ui_schedule_items_skips_triggered_stages(self) -> None:
        due_items = resolve_due_ui_schedule_items(
            planned_items=[("first", "19:05"), ("second", "19:20"), ("final", "19:40")],
            now=datetime(2026, 3, 14, 19, 25),
            triggered_stage_ids={"first"},
        )

        self.assertEqual(due_items, [("second", "19:20")])

    def test_get_expected_panel_path_returns_txt_targets(self) -> None:
        project_root = Path("E:/Codemao/classflow_agent")

        realtime_path = get_expected_panel_path(
            project_root,
            ["-m", "src.main", "realtime", "19:40"],
        )
        now_path = get_expected_panel_path(
            project_root,
            ["-m", "src.main", "now"],
        )
        download_only_path = get_expected_panel_path(
            project_root,
            ["-m", "src.main", "--download-only", "realtime", "19:40"],
        )

        self.assertEqual(
            realtime_path,
            project_root / "data" / "output" / "execution_panel_19_40.txt",
        )
        self.assertEqual(
            now_path,
            project_root / "data" / "output" / "execution_panel_now.txt",
        )
        self.assertIsNone(download_only_path)

    def test_build_setup_status_snapshot_reflects_readiness(self) -> None:
        snapshot = build_setup_status_snapshot(
            config={
                "crm": {
                    "cookie": "cookie=value",
                    "browser_cookie": {
                        "enabled": False,
                        "start_url": "https://codecamp-crm.codemao.cn/layout/my-class?id=1",
                    },
                    "mode_payload_overrides": {
                        "realtime": {"term_id": 1},
                        "now": {"term_id": 2},
                    },
                }
            },
            secrets_exists=True,
            output_ready=True,
        )

        self.assertEqual(snapshot["secrets"], (True, "已创建"))
        self.assertEqual(snapshot["cookie"], (True, "已就绪"))
        self.assertEqual(snapshot["realtime"], (True, "已配置"))
        self.assertEqual(snapshot["now"], (True, "已配置"))
        self.assertEqual(snapshot["page"], (True, "已记住"))
        self.assertEqual(snapshot["output"], (True, "可写入"))


if __name__ == "__main__":
    unittest.main()
