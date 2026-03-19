"""Excel and text export helpers for output files."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import pandas as pd
from src.rules_t1 import describe_t1_rules


class ExcelExporter:
    """Export Excel workbooks and execution panel text files."""

    REALTIME_PANEL_FALLBACKS = {
        "15:05": "19:05",
        "15:20": "19:20",
        "15:40": "19:40",
    }

    def __init__(self) -> None:
        self.logger = logging.getLogger(self.__class__.__name__)

    def export_multi_sheet(self, sheets: dict[str, pd.DataFrame], output_path: str | Path) -> Path:
        """Write multiple DataFrames to separate sheets in one Excel file."""
        target_path = Path(output_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)

        self.logger.info("Exporting result workbook: %s", target_path)
        with pd.ExcelWriter(target_path, engine="openpyxl") as writer:
            for sheet_name, dataframe in sheets.items():
                safe_sheet_name = self._sanitize_sheet_name(sheet_name)
                dataframe.to_excel(writer, sheet_name=safe_sheet_name, index=False)

        return target_path

    def export_execution_panel(
        self,
        sheets: dict[str, pd.DataFrame],
        time_point: str,
        output_dir: str | Path,
        config: dict[str, Any],
    ) -> Path:
        """Render and save the realtime execution panel text file."""
        target_path = Path(output_dir) / f"execution_panel_{time_point.replace(':', '_')}.txt"
        target_path.parent.mkdir(parents=True, exist_ok=True)

        panel_text = self.render_execution_panel(sheets=sheets, time_point=time_point, config=config)
        target_path.write_text(panel_text, encoding="utf-8")
        self.logger.info("Execution panel created: %s", target_path)

        if self._should_auto_open(config):
            self.try_open_file(target_path)

        return target_path

    def export_now_panel(
        self,
        sheets: dict[str, pd.DataFrame],
        output_dir: str | Path,
        config: dict[str, Any],
    ) -> Path:
        """Render and save the now follow-up execution panel text file."""
        target_path = Path(output_dir) / "execution_panel_now.txt"
        target_path.parent.mkdir(parents=True, exist_ok=True)

        panel_text = self.render_now_panel(sheets=sheets, config=config)
        target_path.write_text(panel_text, encoding="utf-8")
        self.logger.info("Now panel created: %s", target_path)

        if self._should_auto_open(config):
            self.try_open_file(target_path)

        return target_path

    def render_execution_panel(
        self,
        sheets: dict[str, pd.DataFrame],
        time_point: str,
        config: dict[str, Any],
    ) -> str:
        """Build execution panel text from realtime output sheets."""
        panel_config = config.get("execution_panel", {})
        time_configs = panel_config.get("time_configs", {})
        time_config = time_configs.get(time_point, {})
        if not isinstance(time_config, dict) or not time_config:
            fallback_key = self.REALTIME_PANEL_FALLBACKS.get(time_point)
            time_config = time_configs.get(fallback_key, {}) if fallback_key else {}

        target_sheet = str(time_config.get("target_sheet", "unattended"))
        audience = str(time_config.get("audience", "未到课学生"))
        message = str(time_config.get("message", ""))
        note_default = str(
            panel_config.get("note_default", "请将以上 ID 粘贴到 CRM 中筛选后，全选并点击群发。")
        )

        target_df = sheets.get(target_sheet, pd.DataFrame()).copy()
        unique_target_df = self._deduplicate_students(target_df)

        sections = [
            "【执行时间】",
            time_point,
            "",
            "【群发对象】",
            audience,
            "",
            "【学生人数】",
            str(len(unique_target_df)),
            "",
            "【ID 列表】",
            self._build_id_lines(unique_target_df),
            "",
            "【群发文案】",
            message,
            "",
            "【学生列表】",
            self._build_student_contact_lines(unique_target_df),
            "",
        ]

        if time_point in {"15:40", "19:40"}:
            phone_df = sheets.get("phone_followup_19_40", pd.DataFrame()).copy()
            sections.extend(
                [
                    "【电话跟进名单】",
                    self._build_phone_followup_lines(phone_df),
                    "",
                    "【备注】",
                    str(panel_config.get("phone_note_19_40", note_default)),
                ]
            )
        else:
            sections.extend(
                [
                    "【备注】",
                    note_default,
                ]
            )

        return "\n".join(sections).strip() + "\n"

    def render_now_panel(
        self,
        sheets: dict[str, pd.DataFrame],
        config: dict[str, Any],
    ) -> str:
        """Build a follow-up execution panel text from now output sheets."""
        panel_config = config.get("execution_panel", {})
        now_config = panel_config.get("now_config", {})
        note_default = str(
            now_config.get(
                "note_default",
                "请将以上 ID 粘贴到 CRM 中筛选后，继续执行跟进或电话联系。",
            )
        )

        sections: list[str] = [
            "【执行模式】",
            "Now 跟进",
            "",
        ]

        for section_config in now_config.get("sections", []):
            if not isinstance(section_config, dict):
                continue

            sheet_name = str(section_config.get("target_sheet", "")).strip()
            if not sheet_name:
                continue

            title = str(section_config.get("title", sheet_name))
            audience = str(section_config.get("audience", "需要跟进的学生"))
            message = str(section_config.get("message", ""))
            note = str(section_config.get("note", note_default))

            target_df = sheets.get(sheet_name, pd.DataFrame()).copy()
            unique_target_df = self._deduplicate_students(target_df)

            sections.extend(
                [
                    f"【{title}】",
                    "",
                    "【群发对象】",
                    audience,
                    "",
                    "【学生人数】",
                    str(len(unique_target_df)),
                    "",
                    "【ID 列表】",
                    self._build_id_lines(unique_target_df),
                    "",
                ]
            )

            if message:
                sections.extend(
                    [
                        "【群发文案】",
                        message,
                        "",
                    ]
                )

            detail_lines = self._build_now_detail_lines(unique_target_df, sheet_name)
            sections.extend(
                [
                    "【名单明细】",
                    detail_lines,
                    "",
                    "【备注】",
                    note,
                    "",
                ]
            )

        rule_lines = describe_t1_rules()
        if rule_lines:
            sections.extend(
                [
                    "【课后跟进规则】",
                    "\n".join(rule_lines),
                    "",
                ]
            )

        return "\n".join(sections).strip() + "\n"

    def try_open_file(self, file_path: str | Path) -> None:
        """Try to open a generated file on Windows without interrupting the main flow."""
        target_path = Path(file_path)
        try:
            if hasattr(os, "startfile"):
                os.startfile(target_path)  # type: ignore[attr-defined]
            else:
                self.logger.info("Auto-open execution panel is only enabled for Windows startfile.")
        except OSError as exc:
            self.logger.warning("Failed to auto-open file %s: %s", target_path, exc)

    def _build_id_lines(self, df: pd.DataFrame) -> str:
        """Build one-ID-per-line output for direct copy-paste."""
        if "student_id" not in df.columns or df.empty:
            return "无"

        ids = [
            str(value).strip()
            for value in df["student_id"].tolist()
            if str(value).strip() and str(value).strip().lower() != "nan"
        ]
        return "\n".join(ids) if ids else "无"

    def _build_phone_followup_lines(self, df: pd.DataFrame) -> str:
        """Build line-separated phone follow-up rows."""
        unique_df = self._deduplicate_students(df)
        if unique_df.empty:
            return "无"

        lines: list[str] = []
        for _, row in unique_df.iterrows():
            student_name = self._display_value(row.get("student_name"))
            parent_contact = self._display_value(row.get("parent_contact"))
            followup_reason = self._display_value(row.get("rule_reason"))
            lines.append(f"{student_name} | {parent_contact} | {followup_reason}")
        return "\n".join(lines)

    def _build_student_contact_lines(self, df: pd.DataFrame) -> str:
        """Build simple student list lines for quick reference below the message."""
        unique_df = self._deduplicate_students(df)
        if unique_df.empty:
            return "无"

        lines: list[str] = []
        for _, row in unique_df.iterrows():
            student_id = self._display_value(row.get("student_id"))
            student_name = self._display_value(row.get("student_name"))
            parent_contact = self._display_value(row.get("parent_contact"))
            lines.append(f"{student_id} | {student_name} | {parent_contact}")
        return "\n".join(lines)

    def _build_now_detail_lines(self, df: pd.DataFrame, sheet_name: str) -> str:
        """Build readable detail lines for the now panel."""
        if df.empty:
            return "无"

        lines: list[str] = []
        for _, row in df.iterrows():
            student_name = self._display_value(row.get("student_name"))
            parent_contact = self._display_value(row.get("parent_contact"))
            if sheet_name == "phone_priority":
                priority = self._display_value(row.get("phone_priority"))
                reason = self._display_value(row.get("priority_reason"))
                lines.append(f"{student_name} | {parent_contact} | {priority} | {reason}")
            else:
                reason = self._display_value(row.get("t1_reason"))
                lines.append(f"{student_name} | {parent_contact} | {reason}")
        return "\n".join(lines)

    def _deduplicate_students(self, df: pd.DataFrame) -> pd.DataFrame:
        """Deduplicate rows by student ID first, then fallback to student name."""
        if df.empty:
            return df.copy()

        working_df = df.copy()
        if "student_id" in working_df.columns:
            valid_id_mask = working_df["student_id"].notna() & (
                working_df["student_id"].astype(str).str.strip() != ""
            )
            with_id = working_df.loc[valid_id_mask].drop_duplicates(subset=["student_id"], keep="first")
            without_id = working_df.loc[~valid_id_mask]
            if "student_name" in without_id.columns:
                without_id = without_id.drop_duplicates(subset=["student_name"], keep="first")
            return pd.concat([with_id, without_id], ignore_index=True)

        if "student_name" in working_df.columns:
            return working_df.drop_duplicates(subset=["student_name"], keep="first")

        return working_df

    def _display_value(self, value: Any) -> str:
        """Convert nullable values to a readable display string."""
        text = str(value).strip()
        if not text or text.lower() == "nan":
            return "-"
        return text

    def _sanitize_sheet_name(self, sheet_name: str) -> str:
        """Trim sheet names to Excel-safe format."""
        invalid_chars = ["\\", "/", "*", "[", "]", ":", "?"]
        safe_name = sheet_name
        for char in invalid_chars:
            safe_name = safe_name.replace(char, "_")
        return safe_name[:31]

    def _should_auto_open(self, config: dict[str, Any]) -> bool:
        """Decide whether local auto-open should run in this process."""
        if os.environ.get("CLASSFLOW_AGENT_SUPPRESS_AUTO_OPEN") == "1":
            return False
        return bool(config.get("execution_panel", {}).get("auto_open", False))
