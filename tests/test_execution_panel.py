"""Tests for execution panel text export."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.exporter import ExcelExporter


def build_execution_panel_config() -> dict:
    """Return a minimal config for panel rendering tests."""
    return {
        "execution_panel": {
            "auto_open": False,
            "note_default": "请将以上 ID 粘贴到 CRM 中筛选后，全选并点击群发。",
            "phone_note_19_40": "请优先联系电话跟进名单中的学生家长。",
            "time_configs": {
                "19:05": {
                    "target_sheet": "unattended",
                    "audience": "未到课学生",
                    "message": "第一轮提醒文案",
                },
                "19:20": {
                    "target_sheet": "unattended",
                    "audience": "未到课学生",
                    "message": "第二轮提醒文案",
                },
                "19:40": {
                    "target_sheet": "phone_followup_19_40",
                    "audience": "电话跟进学生",
                    "message": "电话跟进提示文案",
                },
            },
            "now_config": {
                "note_default": "请将以上 ID 粘贴到 CRM 中筛选后，继续执行跟进或电话联系。",
                "sections": [
                    {
                        "target_sheet": "weekly_target_incomplete",
                        "title": "本周未完成目标名单",
                        "audience": "本周仍需继续跟进的学生",
                        "message": "本周未完成提醒",
                    },
                    {
                        "target_sheet": "phone_priority",
                        "title": "电话优先级名单",
                        "audience": "建议优先电话跟进的学生",
                        "message": "电话跟进提醒",
                        "note": "优先处理 P1/P2",
                    },
                ],
            },
        }
    }


class ExecutionPanelTests(unittest.TestCase):
    """Execution panel behavior tests."""

    def test_render_execution_panel_uses_one_id_per_line(self) -> None:
        """ID list should be line-separated rather than comma-separated."""
        exporter = ExcelExporter()
        config = build_execution_panel_config()
        sheets = {
            "unattended": pd.DataFrame(
                [
                    {"student_id": "12345", "student_name": "张三", "parent_contact": "138xxxx"},
                    {"student_id": "23456", "student_name": "李四", "parent_contact": "139xxxx"},
                ]
            )
        }

        panel_text = exporter.render_execution_panel(sheets=sheets, time_point="19:05", config=config)

        self.assertIn("12345\n23456", panel_text)
        self.assertNotIn("12345,23456", panel_text)
        self.assertIn("第一轮提醒文案", panel_text)
        self.assertIn("【学生列表】", panel_text)
        self.assertIn("12345 | 张三 | 138xxxx", panel_text)
        self.assertIn("23456 | 李四 | 139xxxx", panel_text)
        self.assertNotIn("已排除请假、自主学习", panel_text)

    def test_render_execution_panel_includes_phone_followup_section(self) -> None:
        """19:40 panel should include phone follow-up lines."""
        exporter = ExcelExporter()
        config = build_execution_panel_config()
        sheets = {
            "phone_followup_19_40": pd.DataFrame(
                [
                    {
                        "student_id": "12345",
                        "student_name": "张三",
                        "parent_contact": "138xxxx",
                        "rule_reason": "未到课",
                    },
                    {
                        "student_id": "23456",
                        "student_name": "李四",
                        "parent_contact": "139xxxx",
                        "rule_reason": "已到课未完课",
                    },
                ]
            )
        }

        panel_text = exporter.render_execution_panel(sheets=sheets, time_point="19:40", config=config)

        self.assertIn("【电话跟进名单】", panel_text)
        self.assertIn("张三 | 138xxxx | 未到课", panel_text)
        self.assertIn("李四 | 139xxxx | 已到课未完课", panel_text)
        self.assertIn("电话跟进提示文案", panel_text)

    def test_export_execution_panel_writes_expected_file_name(self) -> None:
        """Execution panel should be written to the expected output path."""
        exporter = ExcelExporter()
        config = build_execution_panel_config()
        sheets = {"unattended": pd.DataFrame([{"student_id": "12345", "student_name": "张三"}])}

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = exporter.export_execution_panel(
                sheets=sheets,
                time_point="19:20",
                output_dir=Path(temp_dir),
                config=config,
            )
            panel_text = output_path.read_text(encoding="utf-8")

        self.assertEqual(output_path.name, "execution_panel_19_20.txt")
        self.assertIn("第二轮提醒文案", panel_text)

    def test_render_now_panel_includes_three_sections(self) -> None:
        """Now panel should include configured follow-up sections."""
        exporter = ExcelExporter()
        config = build_execution_panel_config()
        sheets = {
            "weekly_target_incomplete": pd.DataFrame(
                [
                    {
                        "student_id": "12345",
                        "student_name": "张三",
                        "parent_contact": "138xxxx",
                        "t1_reason": "已到课但仍未完课",
                    },
                    {
                        "student_id": "23456",
                        "student_name": "李四",
                        "parent_contact": "139xxxx",
                        "t1_reason": "未到课且未完课",
                    },
                ]
            ),
            "phone_priority": pd.DataFrame(
                [
                    {
                        "student_id": "12345",
                        "student_name": "张三",
                        "parent_contact": "138xxxx",
                        "phone_priority": "P1",
                        "priority_reason": "未到课且未完课",
                    }
                ]
            ),
        }

        panel_text = exporter.render_now_panel(sheets=sheets, config=config)

        self.assertIn("【执行模式】", panel_text)
        self.assertIn("Now 跟进", panel_text)
        self.assertIn("【本周未完成目标名单】", panel_text)
        self.assertIn("12345\n23456", panel_text)
        self.assertIn("张三 | 138xxxx | 已到课但仍未完课", panel_text)
        self.assertIn("【电话优先级名单】", panel_text)
        self.assertIn("张三 | 138xxxx | P1 | 未到课且未完课", panel_text)

        self.assertIn("【课后跟进规则】", panel_text)
        self.assertIn("电话优先级 P1", panel_text)

    def test_export_now_panel_writes_expected_file_name(self) -> None:
        """Now panel should be written to a stable output path."""
        exporter = ExcelExporter()
        config = build_execution_panel_config()

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = exporter.export_now_panel(
                sheets={
                    "weekly_target_incomplete": pd.DataFrame(
                        [{"student_id": "12345", "student_name": "张三"}]
                    )
                },
                output_dir=Path(temp_dir),
                config=config,
            )
            panel_text = output_path.read_text(encoding="utf-8")

        self.assertEqual(output_path.name, "execution_panel_now.txt")
        self.assertIn("【执行模式】", panel_text)


if __name__ == "__main__":
    unittest.main()
