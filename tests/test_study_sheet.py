"""Tests for after-class study sheet helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

from src.study_sheet import (
    FINAL_COLUMNS,
    NOTE_COLUMNS,
    FOLLOWUP_OUTPUT_COLUMNS,
    build_auto_study_sheet_dataframe,
    build_auto_study_sheet_dataframe_from_files,
    build_study_export_page_url,
    create_study_sheet_report,
    create_study_sheet_report_from_followup_csv,
    ensure_teacher_notes,
    list_followup_teacher_names,
    merge_study_sheet,
    sync_teacher_notes,
)


class StudySheetTests(unittest.TestCase):
    """Cover study sheet analysis and note merge behavior."""

    def test_build_study_export_page_url_keeps_only_id(self) -> None:
        url = build_study_export_page_url(
            "https://codecamp-crm.codemao.cn/layout/my-class?id=2404&termId=17077&classId=122508&activeKey=1&courseIndex=4"
        )
        self.assertEqual(url, "https://codecamp-crm.codemao.cn/layout/my-class?id=2404")

    def test_build_auto_study_sheet_dataframe_from_files_deduplicates_by_user_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            first_path = temp_root / "first.xlsx"
            second_path = temp_root / "second.xlsx"

            first_df = pd.DataFrame(
                [
                    {
                        "用户ID": "1001",
                        "孩子姓名": "Alice",
                        "到课": "已到课",
                        "完课": "已完课",
                        "上课时间": "2026-03-17 19:00:00",
                    }
                ]
            )
            second_df = pd.DataFrame(
                [
                    {
                        "用户ID": "1001",
                        "孩子姓名": "Alice",
                        "到课": "已到课",
                        "完课": "已完课",
                        "上课时间": "2026-03-18 19:00:00",
                    },
                    {
                        "用户ID": "1002",
                        "孩子姓名": "Bob",
                        "到课": "未到课",
                        "完课": "未完课",
                        "上课时间": "2026-03-18 19:00:00",
                    },
                ]
            )
            first_df.to_excel(first_path, index=False)
            second_df.to_excel(second_path, index=False)

            config = {
                "crm": {
                    "ui_display": {
                        "realtime": {"class_name": "C03068", "course_name": "周五午"},
                    }
                },
                "parser": {
                    "sheet_name": 0,
                    "fail_on_missing_required_fields": False,
                    "required_standard_fields": ["student_name", "attendance_status", "completion_status"],
                    "field_mapping": {
                        "student_name": ["孩子姓名"],
                        "student_id": ["用户ID"],
                        "attendance_status": ["到课"],
                        "completion_status": ["完课"],
                        "leave_reason": [],
                        "learning_mode": [],
                        "parent_contact": [],
                    },
                    "passthrough_field_mapping": {
                        "class_time": ["上课时间"],
                        "attended_time": [],
                        "completed_time": [],
                        "followup_record": [],
                    },
                    "boolean_rules": {
                        "attended_keywords": ["已到课"],
                        "not_attended_keywords": ["未到课"],
                        "completed_keywords": ["已完课"],
                        "not_completed_keywords": ["未完课"],
                        "leave_keywords": [],
                        "self_study_keywords": [],
                    },
                },
            }

            df = build_auto_study_sheet_dataframe_from_files(
                [first_path, second_path],
                config=config,
                class_term_labels=["C03068 / 周五午", "C03069 / 周六午"],
            )

            self.assertEqual(df["用户ID"].tolist(), ["1001", "1002"])
            self.assertEqual(df.loc[df["用户ID"] == "1001", "班级 / 课期"].iloc[0], "C03069 / 周六午")

    def test_sync_teacher_notes_appends_new_ids_without_overwriting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            notes_path = Path(temp_dir) / "teacher_notes.xlsx"
            initial_notes = pd.DataFrame(
                [
                    {
                        "用户ID": "1001",
                        "学生班级": "C03068 / 周五晚",
                        "回复情况或约定补课时间": "已联系",
                        "周五跟进": "",
                        "周六跟进": "",
                        "周日跟进": "",
                        "备注": "已跟进",
                    }
                ]
            )
            initial_notes.to_excel(notes_path, index=False)

            notes_df = ensure_teacher_notes(notes_path)
            auto_df = pd.DataFrame(
                [
                    {"用户ID": "1001", "姓名": "Alice", "班级 / 课期": "C03068 / 周五晚"},
                    {"用户ID": "1002", "姓名": "Bob", "班级 / 课期": "C03078 / 周六午"},
                ]
            )

            merged_notes = sync_teacher_notes(notes_df=notes_df, auto_df=auto_df, notes_path=notes_path)

            self.assertEqual(merged_notes.loc[0, "备注"], "已跟进")
            self.assertIn("1002", merged_notes["用户ID"].tolist())
            self.assertEqual(list(merged_notes.columns[: len(NOTE_COLUMNS)]), NOTE_COLUMNS)
            self.assertEqual(merged_notes.loc[0, "姓名"], "Alice")
            self.assertEqual(merged_notes.loc[0, "学生班级"], "C03068 / 周五晚")
            self.assertEqual(
                merged_notes.loc[merged_notes["用户ID"] == "1002", "学生班级"].iloc[0],
                "C03078 / 周六午",
            )

    def test_build_auto_study_sheet_dataframe_uses_anchor_student_to_infer_label(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "crm_export.xlsx"
            raw_df = pd.DataFrame(
                [
                    {
                        "用户ID": "2001",
                        "孩子姓名": "Anchor Student",
                        "到课": "已到课",
                        "完课": "已完课",
                        "上课时间": "2026-03-20 19:00:00",
                    },
                    {
                        "用户ID": "2002",
                        "孩子姓名": "Other Student",
                        "到课": "已到课",
                        "完课": "已完课",
                        "上课时间": "2026-03-20 19:00:00",
                    },
                ]
            )
            raw_df.to_excel(export_path, index=False)

            config = {
                "study_sheet": {
                    "class_term_anchors": [
                        {
                            "label": "C03068 / 周五晚",
                            "student_ids": ["2001"],
                        },
                        {
                            "label": "C03078 / 周六午",
                            "student_ids": ["9999"],
                        },
                    ]
                },
                "crm": {
                    "ui_display": {
                        "realtime": {"class_name": "Fallback", "course_name": "回退课期"},
                    }
                },
                "parser": {
                    "sheet_name": 0,
                    "fail_on_missing_required_fields": False,
                    "required_standard_fields": ["student_name", "attendance_status", "completion_status"],
                    "field_mapping": {
                        "student_name": ["孩子姓名"],
                        "student_id": ["用户ID"],
                        "attendance_status": ["到课"],
                        "completion_status": ["完课"],
                        "leave_reason": [],
                        "learning_mode": [],
                        "parent_contact": [],
                    },
                    "passthrough_field_mapping": {
                        "class_time": ["上课时间"],
                        "attended_time": [],
                        "completed_time": [],
                        "followup_record": [],
                    },
                    "boolean_rules": {
                        "attended_keywords": ["已到课"],
                        "not_attended_keywords": ["未到课"],
                        "completed_keywords": ["已完课"],
                        "not_completed_keywords": ["未完课"],
                        "leave_keywords": [],
                        "self_study_keywords": [],
                    },
                },
            }

            auto_df = build_auto_study_sheet_dataframe(export_path, config=config)

            self.assertEqual(set(auto_df[FINAL_COLUMNS[2]].astype(str).tolist()), {"C03068 / 周五晚"})

    def test_build_auto_study_sheet_dataframe_assigns_priority_rules(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "crm_export.xlsx"
            raw_df = pd.DataFrame(
                [
                    {
                        "用户ID": "1001",
                        "孩子姓名": "Alice",
                        "到课状态": "未到课",
                        "完课状态": "未完课",
                        "上课时间": "2026-03-17 19:00:00",
                        "到课时间": None,
                        "完课时间": None,
                        "跟进记录": "",
                    },
                    {
                        "用户ID": "1001",
                        "孩子姓名": "Alice",
                        "到课状态": "未到课",
                        "完课状态": "未完课",
                        "上课时间": "2026-03-18 19:00:00",
                        "到课时间": None,
                        "完课时间": None,
                        "跟进记录": "",
                    },
                    {
                        "用户ID": "1002",
                        "孩子姓名": "Bob",
                        "到课状态": "到课",
                        "完课状态": "完课",
                        "上课时间": "2026-03-18 19:00:00",
                        "到课时间": "2026-03-18 19:02:00",
                        "完课时间": "2026-03-18 20:10:00",
                        "跟进记录": "",
                    },
                ]
            )
            raw_df.to_excel(export_path, index=False)

            config = {
                "crm": {
                    "ui_display": {
                        "now": {
                            "class_name": "C03068",
                            "course_name": "周五晚",
                        }
                    }
                },
                "parser": {
                    "sheet_name": 0,
                    "fail_on_missing_required_fields": True,
                    "required_standard_fields": ["student_name", "attendance_status", "completion_status"],
                    "field_mapping": {
                        "student_name": ["孩子姓名"],
                        "student_id": ["用户ID"],
                        "attendance_status": ["到课状态"],
                        "completion_status": ["完课状态"],
                        "leave_reason": [],
                        "learning_mode": [],
                        "parent_contact": [],
                    },
                    "passthrough_field_mapping": {
                        "class_time": ["上课时间"],
                        "attended_time": ["到课时间"],
                        "completed_time": ["完课时间"],
                        "followup_record": ["跟进记录"],
                    },
                    "boolean_rules": {
                        "attended_keywords": ["到课"],
                        "not_attended_keywords": ["未到课"],
                        "completed_keywords": ["完课"],
                        "not_completed_keywords": ["未完课"],
                        "leave_keywords": ["请假"],
                        "self_study_keywords": ["自主学习"],
                    },
                },
            }

            auto_df = build_auto_study_sheet_dataframe(export_path, config=config)
            alice = auto_df.loc[auto_df["用户ID"] == "1001"].iloc[0]
            bob = auto_df.loc[auto_df["用户ID"] == "1002"].iloc[0]

            self.assertEqual(alice["电话优先级"], "P1")
            self.assertEqual(alice["触达方式"], "电话触达")
            self.assertEqual(alice["是否完成本周目标"], "否")
            self.assertEqual(bob["电话优先级"], "P4")
            self.assertEqual(bob["触达方式"], "暂不触达")

    def test_build_auto_study_sheet_dataframe_prefers_overview_counts(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            export_path = Path(temp_dir) / "overview_export.xlsx"
            raw_df = pd.DataFrame(
                [
                    {
                        "课程进度": "4-4-混合运算",
                        "用户ID": "1001",
                        "孩子姓名": "Alice",
                        "到课次数": 3,
                        "完课次数": 2,
                    },
                    {
                        "课程进度": "4-4-混合运算",
                        "用户ID": "1002",
                        "孩子姓名": "Bob",
                        "到课次数": 4,
                        "完课次数": 4,
                    },
                ]
            )
            raw_df.to_excel(export_path, index=False)

            config = {
                "crm": {"ui_display": {"now": {"class_name": "C03068", "course_name": "周五晚"}}},
                "parser": {
                    "sheet_name": 0,
                    "fail_on_missing_required_fields": False,
                    "required_standard_fields": [],
                    "field_mapping": {
                        "student_name": ["孩子姓名"],
                        "student_id": ["用户ID"],
                        "attendance_status": [],
                        "completion_status": [],
                        "leave_reason": [],
                        "learning_mode": [],
                        "parent_contact": [],
                    },
                    "passthrough_field_mapping": {
                        "class_time": [],
                        "attended_time": [],
                        "completed_time": [],
                        "followup_record": [],
                    },
                    "boolean_rules": {
                        "attended_keywords": ["已到课"],
                        "not_attended_keywords": ["未到课"],
                        "completed_keywords": ["已完课"],
                        "not_completed_keywords": ["未完课"],
                        "leave_keywords": [],
                        "self_study_keywords": [],
                    },
                },
            }

            auto_df = build_auto_study_sheet_dataframe(export_path, config=config)
            alice = auto_df.loc[auto_df["用户ID"] == "1001"].iloc[0]
            bob = auto_df.loc[auto_df["用户ID"] == "1002"].iloc[0]

            self.assertEqual(alice["缺课数"], 1)
            self.assertEqual(alice["最新完课次数"], 2)
            self.assertEqual(alice["当周完课次数"], 2)
            self.assertEqual(alice["是否完成本周目标"], "否")
            self.assertEqual(bob["缺课数"], 0)
            self.assertEqual(bob["最新完课次数"], 4)
            self.assertEqual(bob["当周完课次数"], 4)
            self.assertEqual(bob["是否完成本周目标"], "是")

    def test_create_study_sheet_report_keeps_labels_per_selected_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            first_path = temp_root / "friday.xlsx"
            second_path = temp_root / "saturday.xlsx"

            first_df = pd.DataFrame(
                [{"课程进度": "4-4-混合运算", "用户ID": "1001", "孩子姓名": "Alice", "到课次数": 4, "完课次数": 4}]
            )
            second_df = pd.DataFrame(
                [{"课程进度": "4-4-混合运算", "用户ID": "1002", "孩子姓名": "Bob", "到课次数": 4, "完课次数": 3}]
            )
            first_df.to_excel(first_path, index=False)
            second_df.to_excel(second_path, index=False)

            config = {
                "crm": {"ui_display": {"now": {"class_name": "C03068", "course_name": "周五晚"}}},
                "parser": {
                    "sheet_name": 0,
                    "fail_on_missing_required_fields": False,
                    "required_standard_fields": [],
                    "field_mapping": {
                        "student_name": ["孩子姓名"],
                        "student_id": ["用户ID"],
                        "attendance_status": [],
                        "completion_status": [],
                        "leave_reason": [],
                        "learning_mode": [],
                        "parent_contact": [],
                    },
                    "passthrough_field_mapping": {
                        "class_time": [],
                        "attended_time": [],
                        "completed_time": [],
                        "followup_record": [],
                    },
                    "boolean_rules": {
                        "attended_keywords": ["已到课"],
                        "not_attended_keywords": ["未到课"],
                        "completed_keywords": ["已完课"],
                        "not_completed_keywords": ["未完课"],
                        "leave_keywords": [],
                        "self_study_keywords": [],
                    },
                },
            }

            result = create_study_sheet_report(
                export_files=[first_path, second_path],
                class_term_labels=["C03068 / 周五晚", "C03078 / 周六午"],
                config=config,
                project_root=temp_root,
            )

            final_df = result["final_df"]
            self.assertEqual(
                set(final_df["班级 / 课期"].astype(str).tolist()),
                {"C03068 / 周五晚", "C03078 / 周六午"},
            )

    def test_list_followup_teacher_names_reads_unique_values(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir) / "followup.csv"
            csv_path.write_text(
                "用户ID,姓名,课期,当前解锁课节,老师姓名,解锁前完课次数,周四未完课次数,最新完课次数,当周完课次数,是否完成本周目标,回复情况或约定补课时间,周五跟进截图,周六跟进截图,周日跟进截图,备注,周五～周日IM截图收集,周一IM反馈\n"
                "1001,Alice,251129期【周六晚】,28,蒋殊,27,1,29,2,未完成,,,,,,未反馈\n"
                "1002,Bob,251129期【周六晚】,28,白藏,27,0,30,3,完成,,,,,,已反馈\n",
                encoding="utf-8-sig",
            )

            teacher_names = list_followup_teacher_names(csv_path)

            self.assertEqual(teacher_names, ["白藏", "蒋殊"])

    def test_create_study_sheet_report_from_followup_csv_filters_teacher(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            csv_path = temp_root / "followup.csv"
            csv_path.write_text(
                "用户ID,姓名,课期,当前解锁课节,老师姓名,解锁前完课次数,周四未完课次数,最新完课次数,当周完课次数,是否完成本周目标,回复情况或约定补课时间,周五跟进截图,周六跟进截图,周日跟进截图,备注,周五～周日IM截图收集,周一IM反馈\n"
                "1001,Alice,251129期【周六晚】,28,蒋殊,27,1,29,2,未完成,明天补课,,,,,未反馈\n"
                "1002,Bob,251129期【周六晚】,28,白藏,27,0,30,3,完成,,,,,,已反馈\n",
                encoding="utf-8-sig",
            )

            report = create_study_sheet_report_from_followup_csv(
                csv_file=csv_path,
                config={},
                project_root=temp_root,
                teacher_name="蒋殊",
            )

            final_df = report["final_df"]
            self.assertEqual(final_df["用户ID"].tolist(), ["1001"])
            self.assertNotIn("上课时间", final_df.columns)
            self.assertNotIn("触达方式", final_df.columns)
            self.assertEqual(final_df.loc[0, "电话优先级"], "P1")
            self.assertIn("单次缺课", final_df.loc[0, "跟进原因"])
            self.assertIn("本周目标未完成", final_df.loc[0, "跟进原因"])
            self.assertNotIn("nan", final_df.loc[0, "跟进原因"].lower())
            self.assertEqual(list(final_df.columns), FOLLOWUP_OUTPUT_COLUMNS)
            self.assertTrue((temp_root / "data" / "output" / "学情总表.xlsx").exists())

    def test_create_study_sheet_report_from_followup_csv_sorts_and_colors_by_priority(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            csv_path = temp_root / "followup.csv"
            csv_path.write_text(
                "用户ID,姓名,课期,当前解锁课节,老师姓名,解锁前完课次数,周四未完课次数,最新完课次数,当周完课次数,是否完成本周目标,回复情况或约定补课时间,周五跟进截图,周六跟进截图,周日跟进截图,备注,周五～周日IM截图收集,周一IM反馈\n"
                "1003,Cathy,251129期【周六晚】,28,蒋殊,27,1,29,2,完成,,,,,,已反馈\n"
                "1001,Alice,251129期【周六晚】,28,蒋殊,27,2,28,1,未完成,,,,,未反馈\n"
                "1002,Bob,251129期【周六晚】,28,蒋殊,27,0,30,3,未完成,,,,,未反馈\n",
                encoding="utf-8-sig",
            )

            report = create_study_sheet_report_from_followup_csv(
                csv_file=csv_path,
                config={},
                project_root=temp_root,
                teacher_name="蒋殊",
            )

            final_df = report["final_df"]
            self.assertEqual(final_df["电话优先级"].tolist(), ["P1", "P2", "P3"])
            workbook = load_workbook(temp_root / "data" / "output" / "学情总表.xlsx")
            worksheet = workbook.active
            self.assertEqual(worksheet["A2"].fill.fgColor.rgb[-6:], "FDE2E1")
            self.assertEqual(worksheet["A3"].fill.fgColor.rgb[-6:], "FFF2CC")
            self.assertEqual(worksheet["A4"].fill.fgColor.rgb[-6:], "E2F0D9")

    def test_merge_study_sheet_keeps_expected_columns(self) -> None:
        auto_df = pd.DataFrame(
            [
                {
                    "用户ID": "1001",
                    "姓名": "Alice",
                    "班级 / 课期": "C03068 / 周五晚",
                    "上课时间": "2026-03-18 19:00:00",
                    "缺课数": 1,
                    "最新完课次数": 0,
                    "当周完课次数": 0,
                    "是否完成本周目标": "否",
                    "风险标签": "高风险",
                    "跟进原因": "连续缺课",
                    "触达方式": "电话触达",
                    "电话优先级": "P1",
                }
            ]
        )
        notes_df = pd.DataFrame(
            [
                {
                    "用户ID": "1001",
                    "学生班级": "C03068 / 周五晚",
                    "回复情况或约定补课时间": "家长回复周日补课",
                    "周五跟进": "已私聊",
                    "周六跟进": "",
                    "周日跟进": "待确认",
                    "备注": "家长已回复",
                }
            ]
        )

        final_df = merge_study_sheet(auto_df=auto_df, notes_df=notes_df)

        self.assertEqual(
            list(final_df.columns),
            FINAL_COLUMNS,
        )
        self.assertEqual(final_df.loc[0, "备注"], "家长已回复")
        self.assertEqual(final_df.loc[0, "学生班级"], "C03068 / 周五晚")
        self.assertEqual(final_df.loc[0, "回复情况或约定补课时间"], "家长回复周日补课")


    def test_multi_export_report_appends_all_selected_exports(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            first_path = temp_root / "first.xlsx"
            second_path = temp_root / "second.xlsx"
            third_path = temp_root / "third.xlsx"

            rows = [
                {"课程进度": "4-4-混合运算", "用户ID": "1001", "孩子姓名": "Alice", "到课次数": 4, "完课次数": 4},
                {"课程进度": "4-4-混合运算", "用户ID": "1002", "孩子姓名": "Bob", "到课次数": 3, "完课次数": 2},
            ]
            pd.DataFrame(rows).to_excel(first_path, index=False)
            pd.DataFrame(rows).to_excel(second_path, index=False)
            pd.DataFrame(rows).to_excel(third_path, index=False)

            config = {
                "crm": {"ui_display": {"now": {"class_name": "C03068", "course_name": "周五晚"}}},
                "parser": {
                    "sheet_name": 0,
                    "fail_on_missing_required_fields": False,
                    "required_standard_fields": [],
                    "field_mapping": {
                        "student_name": ["孩子姓名"],
                        "student_id": ["用户ID"],
                        "attendance_status": [],
                        "completion_status": [],
                        "leave_reason": [],
                        "learning_mode": [],
                        "parent_contact": [],
                    },
                    "passthrough_field_mapping": {
                        "class_time": [],
                        "attended_time": [],
                        "completed_time": [],
                        "followup_record": [],
                    },
                    "boolean_rules": {
                        "attended_keywords": ["已到课"],
                        "not_attended_keywords": ["未到课"],
                        "completed_keywords": ["已完课"],
                        "not_completed_keywords": ["未完课"],
                        "leave_keywords": [],
                        "self_study_keywords": [],
                    },
                },
            }

            report = create_study_sheet_report(
                export_files=[first_path, second_path, third_path],
                class_term_labels=["周五晚", "周六午", "周六晚"],
                config=config,
                project_root=temp_root,
            )

            final_df = report["final_df"]
            self.assertEqual(len(final_df), 6)
            self.assertEqual(
                final_df["班级 / 课期"].astype(str).tolist(),
                ["周五晚", "周五晚", "周六午", "周六午", "周六晚", "周六晚"],
            )

            exported_df = pd.read_excel(report["output_path"], dtype="object").fillna("")
            self.assertEqual(len(exported_df), 8)

    def test_build_auto_study_sheet_dataframe_from_files_deduplicates_by_user_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            first_path = temp_root / "first.xlsx"
            second_path = temp_root / "second.xlsx"

            first_df = pd.DataFrame(
                [
                    {
                        "用户ID": "1001",
                        "孩子姓名": "Alice",
                        "到课": "已到课",
                        "完课": "已完课",
                        "上课时间": "2026-03-17 19:00:00",
                    }
                ]
            )
            second_df = pd.DataFrame(
                [
                    {
                        "用户ID": "1001",
                        "孩子姓名": "Alice",
                        "到课": "已到课",
                        "完课": "已完课",
                        "上课时间": "2026-03-18 19:00:00",
                    },
                    {
                        "用户ID": "1002",
                        "孩子姓名": "Bob",
                        "到课": "未到课",
                        "完课": "未完课",
                        "上课时间": "2026-03-18 19:00:00",
                    },
                ]
            )
            first_df.to_excel(first_path, index=False)
            second_df.to_excel(second_path, index=False)

            config = {
                "crm": {
                    "ui_display": {
                        "realtime": {"class_name": "C03068", "course_name": "周五晚"},
                    }
                },
                "parser": {
                    "sheet_name": 0,
                    "fail_on_missing_required_fields": False,
                    "required_standard_fields": ["student_name", "attendance_status", "completion_status"],
                    "field_mapping": {
                        "student_name": ["孩子姓名"],
                        "student_id": ["用户ID"],
                        "attendance_status": ["到课"],
                        "completion_status": ["完课"],
                        "leave_reason": [],
                        "learning_mode": [],
                        "parent_contact": [],
                    },
                    "passthrough_field_mapping": {
                        "class_time": ["上课时间"],
                        "attended_time": [],
                        "completed_time": [],
                        "followup_record": [],
                    },
                    "boolean_rules": {
                        "attended_keywords": ["已到课"],
                        "not_attended_keywords": ["未到课"],
                        "completed_keywords": ["已完课"],
                        "not_completed_keywords": ["未完课"],
                        "leave_keywords": [],
                        "self_study_keywords": [],
                    },
                },
            }

            df = build_auto_study_sheet_dataframe_from_files(
                [first_path, second_path],
                config=config,
                class_term_labels=["C03068 / 周五晚", "C03069 / 周六午"],
            )

            self.assertEqual(df["用户ID"].tolist(), ["1001", "1001", "1002"])
            self.assertEqual(
                df["班级 / 课期"].astype(str).tolist(),
                ["C03068 / 周五晚", "C03069 / 周六午", "C03069 / 周六午"],
            )

    def test_sync_teacher_notes_preserves_columns_to_the_right_of_remark(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            notes_path = Path(temp_dir) / "teacher_notes.xlsx"
            extra_column = "家长反馈"
            notes_df = pd.DataFrame(
                [
                    {
                        NOTE_COLUMNS[0]: "1001",
                        NOTE_COLUMNS[1]: "",
                        NOTE_COLUMNS[2]: "",
                        NOTE_COLUMNS[3]: "",
                        NOTE_COLUMNS[4]: "已截图",
                        NOTE_COLUMNS[5]: "",
                        NOTE_COLUMNS[6]: "",
                        NOTE_COLUMNS[7]: "已联系",
                        extra_column: "今晚能补课",
                    }
                ]
            )
            notes_df.to_excel(notes_path, index=False)

            synced = sync_teacher_notes(
                notes_df=ensure_teacher_notes(notes_path),
                auto_df=pd.DataFrame(
                    [
                        {NOTE_COLUMNS[0]: "1001", NOTE_COLUMNS[1]: "Alice", "班级 / 课期": "C03068 / 周五晚"},
                        {NOTE_COLUMNS[0]: "1002", NOTE_COLUMNS[1]: "Bob", "班级 / 课期": "C03078 / 周六午"},
                    ]
                ),
                notes_path=notes_path,
            )

            self.assertIn(extra_column, synced.columns)
            self.assertEqual(
                synced.loc[synced[NOTE_COLUMNS[0]] == "1001", extra_column].iloc[0],
                "今晚能补课",
            )
            self.assertEqual(
                synced.loc[synced[NOTE_COLUMNS[0]] == "1002", extra_column].iloc[0],
                "",
            )
            self.assertEqual(
                synced.loc[synced[NOTE_COLUMNS[0]] == "1002", NOTE_COLUMNS[2]].iloc[0],
                "C03078 / 周六午",
            )

    def test_merge_study_sheet_appends_note_columns_from_remark_rightward(self) -> None:
        extra_columns = ["家长反馈", "后续计划"]
        auto_df = pd.DataFrame(
            [
                {
                    FINAL_COLUMNS[0]: "1001",
                    FINAL_COLUMNS[1]: "Alice",
                    FINAL_COLUMNS[2]: "C03068 / 周五晚",
                    FINAL_COLUMNS[3]: "2026-03-20 19:00",
                }
            ]
        )
        notes_df = pd.DataFrame(
            [
                {
                    NOTE_COLUMNS[0]: "1001",
                    NOTE_COLUMNS[1]: "Alice",
                    NOTE_COLUMNS[2]: "C03068 / 周五晚",
                    NOTE_COLUMNS[3]: "家长今晚补交作业",
                    NOTE_COLUMNS[4]: "已发消息",
                    NOTE_COLUMNS[5]: "",
                    NOTE_COLUMNS[6]: "",
                    NOTE_COLUMNS[7]: "备注A",
                    extra_columns[0]: "妈妈已回复",
                    extra_columns[1]: "周末继续跟",
                }
            ]
        )

        merged = merge_study_sheet(auto_df=auto_df, notes_df=notes_df)

        expected_columns = FINAL_COLUMNS[: FINAL_COLUMNS.index("备注")] + ["备注", *extra_columns]
        self.assertEqual(merged.columns.tolist(), expected_columns)
        self.assertEqual(merged.loc[0, "备注"], "备注A")
        self.assertEqual(merged.loc[0, extra_columns[0]], "妈妈已回复")
        self.assertEqual(merged.loc[0, extra_columns[1]], "周末继续跟")


if __name__ == "__main__":
    unittest.main()
