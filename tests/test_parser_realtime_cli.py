"""Minimal regression tests for parser, realtime rules and CLI parsing."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.main import parse_cli_args
from src.parser import ExcelParser
from src.rules_realtime import generate_realtime_outputs
from src.rules_t1 import generate_t1_outputs


def build_test_config() -> dict:
    """Return a minimal config for parser-focused tests."""
    return {
        "parser": {
            "sheet_name": 0,
            "fail_on_missing_required_fields": True,
            "required_standard_fields": [
                "student_name",
                "attendance_status",
                "completion_status",
            ],
            "field_mapping": {
                "student_name": ["学生姓名"],
                "student_id": ["学生ID"],
                "attendance_status": ["到课状态"],
                "completion_status": ["完课状态"],
                "leave_reason": ["请假原因"],
                "learning_mode": ["学习方式"],
                "parent_contact": ["家长联系方式"],
            },
            "passthrough_field_mapping": {
                "course_progress": ["课程进度"],
                "class_time": ["上课时间"],
                "attended_time": ["到课时间"],
                "completed_time": ["完课时间"],
                "followup_record": ["跟进记录"],
            },
            "boolean_rules": {
                "attended_keywords": ["已到课", "到课"],
                "not_attended_keywords": ["未到课", "缺勤"],
                "completed_keywords": ["已完课", "完课"],
                "not_completed_keywords": ["未完课", "未完成"],
                "leave_keywords": ["请假"],
                "self_study_keywords": ["自主学习"],
            },
        }
    }


class ParserTests(unittest.TestCase):
    """Parser behavior tests."""

    def test_parse_respects_negative_keywords(self) -> None:
        """Negative keywords should override broad positive substring matches."""
        config = build_test_config()
        parser = ExcelParser(config)

        df = pd.DataFrame(
            [
                {
                    "课程进度": "1-1-基础课",
                    "上课时间": "星期六19:00",
                    "到课时间": "2026-03-07 19:00",
                    "完课时间": None,
                    "跟进记录": "正常跟进",
                    "student_name": "Alice",
                    "student_id": "S001",
                    "attendance_status": "已到课",
                    "completion_status": "未完课",
                    "leave_reason": None,
                    "learning_mode": "常规上课",
                    "parent_contact": "13800000001",
                },
                {
                    "课程进度": "1-2-基础课",
                    "上课时间": "星期六19:00",
                    "到课时间": None,
                    "完课时间": None,
                    "跟进记录": "请假",
                    "student_name": "Bob",
                    "student_id": "S002",
                    "attendance_status": "未到课",
                    "completion_status": "未完课",
                    "leave_reason": "请假",
                    "learning_mode": "常规上课",
                    "parent_contact": "13800000002",
                },
            ]
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            excel_path = Path(temp_dir) / "parser_test.xlsx"
            df.to_excel(excel_path, index=False)
            parsed_df = parser.parse(excel_path)

        self.assertTrue(bool(parsed_df.loc[0, "is_attended"]))
        self.assertFalse(bool(parsed_df.loc[0, "is_completed"]))
        self.assertFalse(bool(parsed_df.loc[1, "is_attended"]))
        self.assertTrue(bool(parsed_df.loc[1, "is_leave"]))
        self.assertEqual(parsed_df.loc[0, "course_progress"], "1-1-基础课")
        self.assertEqual(parsed_df.loc[0, "followup_record"], "正常跟进")


    def test_parse_accepts_count_based_attendance_and_completion_columns(self) -> None:
        """Numeric count columns should be usable for attendance/completion detection."""
        config = {
            "parser": {
                "sheet_name": 0,
                "fail_on_missing_required_fields": True,
                "required_standard_fields": [
                    "student_name",
                    "attendance_status",
                    "completion_status",
                ],
                "field_mapping": {
                    "student_name": ["孩子姓名"],
                    "student_id": ["用户ID"],
                    "attendance_status": ["到课次数"],
                    "completion_status": ["完课次数"],
                },
                "passthrough_field_mapping": {},
                "boolean_rules": {
                    "attended_keywords": ["到课"],
                    "not_attended_keywords": ["未到课"],
                    "completed_keywords": ["完课"],
                    "not_completed_keywords": ["未完课"],
                    "leave_keywords": ["请假"],
                    "self_study_keywords": ["自主学习"],
                },
            }
        }
        parser = ExcelParser(config)

        df = pd.DataFrame(
            [
                {"孩子姓名": "Alice", "用户ID": "1001", "到课次数": 4, "完课次数": 3},
                {"孩子姓名": "Bob", "用户ID": "1002", "到课次数": 0, "完课次数": 0},
            ]
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            excel_path = Path(temp_dir) / "parser_count_test.xlsx"
            df.to_excel(excel_path, index=False)
            parsed_df = parser.parse(excel_path)

        self.assertTrue(bool(parsed_df.loc[0, "is_attended"]))
        self.assertTrue(bool(parsed_df.loc[0, "is_completed"]))
        self.assertFalse(bool(parsed_df.loc[1, "is_attended"]))
        self.assertFalse(bool(parsed_df.loc[1, "is_completed"]))


class RealtimeRuleTests(unittest.TestCase):
    """Realtime rule behavior tests."""

    def test_generate_realtime_outputs_contains_expected_students(self) -> None:
        """Realtime outputs should separate unattended, excluded and follow-up rows."""
        df = pd.DataFrame(
            [
                {
                    "student_name": "Alice",
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
                {
                    "student_name": "Bob",
                    "is_attended": False,
                    "is_completed": False,
                    "is_leave": True,
                    "is_self_study": False,
                },
                {
                    "student_name": "Cathy",
                    "is_attended": False,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": True,
                },
                {
                    "student_name": "David",
                    "is_attended": False,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
            ]
        )

        outputs = generate_realtime_outputs(df=df, time_point="19:40")

        self.assertEqual(outputs["unattended"]["student_name"].tolist(), ["David"])
        self.assertTrue(outputs["attended_not_completed"].empty)
        self.assertEqual(outputs["excluded"]["student_name"].tolist(), ["Bob", "Cathy"])
        self.assertEqual(outputs["phone_followup_19_40"]["student_name"].tolist(), ["David"])


class CliParserTests(unittest.TestCase):
    """CLI parser tests."""

    def test_subcommand_allows_common_arguments_after_mode(self) -> None:
        """Shared options should be accepted after the selected mode."""
        args = parse_cli_args(
            [
                "realtime",
                "19:40",
                "--input-file",
                "data/raw/sample.xlsx",
            ]
        )

        self.assertEqual(args.mode, "realtime")
        self.assertEqual(args.time, "19:40")
        self.assertEqual(args.input_file, "data/raw/sample.xlsx")

    def test_realtime_parser_accepts_custom_hhmm_time(self) -> None:
        args = parse_cli_args(["realtime", "01:19"])

        self.assertEqual(args.mode, "realtime")
        self.assertEqual(args.time, "01:19")

    def test_subcommand_allows_common_arguments_before_mode(self) -> None:
        """Shared options should also work before the selected mode."""
        args = parse_cli_args(
            [
                "--download-only",
                "--crm-file-name",
                "demo_file",
                "realtime",
                "--time",
                "19:05",
            ]
        )

        self.assertEqual(args.mode, "realtime")
        self.assertEqual(args.time, "19:05")
        self.assertTrue(args.download_only)
        self.assertEqual(args.crm_file_name, "demo_file")

    def test_realtime_accepts_legacy_time_flag(self) -> None:
        """Legacy --time syntax should remain supported."""
        args = parse_cli_args(
            [
                "realtime",
                "--time",
                "19:20",
            ]
        )

        self.assertEqual(args.mode, "realtime")
        self.assertEqual(args.time, "19:20")


class T1RuleTests(unittest.TestCase):
    """T+1 rule behavior tests."""

    def test_generate_t1_outputs_uses_history_for_continuous_incomplete(self) -> None:
        """History snapshot should drive the consecutive incomplete list."""
        current_df = pd.DataFrame(
            [
                {
                    "student_name": "Alice",
                    "student_id": "S001",
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
                {
                    "student_name": "Bob",
                    "student_id": "S002",
                    "is_attended": False,
                    "is_completed": False,
                    "is_leave": True,
                    "is_self_study": False,
                },
            ]
        )
        history_df = pd.DataFrame(
            [
                {
                    "student_name": "Alice",
                    "student_id": "S001",
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
                {
                    "student_name": "Carol",
                    "student_id": "S003",
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
            ]
        )

        outputs = generate_t1_outputs(df=current_df, history_df=history_df)

        self.assertEqual(outputs["continuous_incomplete"]["student_name"].tolist(), ["Alice"])
        self.assertEqual(outputs["phone_priority"]["phone_priority"].tolist(), ["P2", "P4"])


if __name__ == "__main__":
    unittest.main()
