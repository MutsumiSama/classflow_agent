"""Excel parsing and field normalization utilities."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import pandas as pd


STANDARD_FIELDS = [
    "student_name",
    "student_id",
    "attendance_status",
    "completion_status",
    "leave_reason",
    "learning_mode",
    "parent_contact",
    "is_attended",
    "is_completed",
    "is_leave",
    "is_self_study",
]

PASSTHROUGH_FIELDS = [
    "course_progress",
    "class_time",
    "attended_time",
    "completed_time",
    "followup_record",
]

TEXT_FIELDS = [
    "student_name",
    "student_id",
    "attendance_status",
    "completion_status",
    "leave_reason",
    "learning_mode",
    "parent_contact",
    "course_progress",
    "class_time",
    "attended_time",
    "completed_time",
    "followup_record",
]


class ExcelParser:
    """Read CRM Excel files and normalize columns to standard fields."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.logger = logging.getLogger(self.__class__.__name__)
        parser_config = config.get("parser", {})
        self.sheet_name = parser_config.get("sheet_name", 0)
        self.field_mapping = parser_config.get("field_mapping", {})
        self.passthrough_field_mapping = parser_config.get("passthrough_field_mapping", {})
        self.boolean_rules = parser_config.get("boolean_rules", {})
        self.required_standard_fields = parser_config.get("required_standard_fields", [])
        self.fail_on_missing_required_fields = bool(
            parser_config.get("fail_on_missing_required_fields", True)
        )

        self._validate_parser_config()

    def read_excel(self, file_path: str | Path) -> pd.DataFrame:
        """Load an Excel file into a pandas DataFrame."""
        target_path = Path(file_path)
        if not target_path.exists():
            raise FileNotFoundError(f"Excel file not found: {target_path}")

        self.logger.info("Reading Excel file: %s", target_path)
        return pd.read_excel(target_path, sheet_name=self.sheet_name)

    def normalize_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Map source columns to standard fields using configured aliases."""
        normalized = pd.DataFrame(index=df.index)
        missing_required_fields: list[str] = []
        matched_columns: dict[str, str] = {}

        for field in STANDARD_FIELDS:
            if field.startswith("is_"):
                continue

            candidate_columns = [field, *self.field_mapping.get(field, [])]
            source_column = self._find_first_existing_column(df, candidate_columns)

            if source_column:
                normalized[field] = df[source_column]
                matched_columns[field] = source_column
            else:
                normalized[field] = pd.Series([None] * len(df), index=df.index, dtype="object")
                if field in self.required_standard_fields:
                    missing_required_fields.append(field)
                self.logger.warning("Missing source column for standard field: %s", field)

        for field in PASSTHROUGH_FIELDS:
            candidate_columns = [field, *self.passthrough_field_mapping.get(field, [])]
            source_column = self._find_first_existing_column(df, candidate_columns)
            if source_column:
                normalized[field] = df[source_column]
            else:
                normalized[field] = pd.Series([None] * len(df), index=df.index, dtype="object")

        if matched_columns:
            self.logger.info("Field mapping matched columns: %s", matched_columns)

        self._raise_if_missing_required_fields(missing_required_fields)
        return self.normalize_text_fields(normalized)

    def normalize_text_fields(self, df: pd.DataFrame) -> pd.DataFrame:
        """Clean whitespace and normalize empty strings in standard text fields."""
        result = df.copy()
        for field in TEXT_FIELDS:
            if field not in result.columns:
                result[field] = pd.Series([None] * len(result), index=result.index, dtype="object")
                continue

            if field == "parent_contact":
                result[field] = result[field].apply(self._sanitize_parent_contact)
            else:
                result[field] = result[field].apply(self._normalize_text_value)

        return result

    def add_boolean_fields(self, df: pd.DataFrame) -> pd.DataFrame:
        """Derive standard boolean fields from normalized text columns."""
        result = df.copy()
        row_count = len(result)

        result["is_attended"] = self._contains_keywords(
            result.get("attendance_status"),
            self.boolean_rules.get("attended_keywords", []),
            self.boolean_rules.get("not_attended_keywords", []),
            row_count,
        )
        result["is_completed"] = self._contains_keywords(
            result.get("completion_status"),
            self.boolean_rules.get("completed_keywords", []),
            self.boolean_rules.get("not_completed_keywords", []),
            row_count,
        )
        result["is_leave"] = self._contains_keywords(
            result.get("leave_reason"),
            self.boolean_rules.get("leave_keywords", []),
            [],
            row_count,
        )
        result["is_self_study"] = self._contains_keywords(
            result.get("learning_mode"),
            self.boolean_rules.get("self_study_keywords", []),
            [],
            row_count,
        )

        for field in STANDARD_FIELDS + PASSTHROUGH_FIELDS:
            if field not in result.columns:
                if field.startswith("is_"):
                    result[field] = pd.Series([False] * row_count, index=result.index, dtype=bool)
                else:
                    result[field] = pd.Series([None] * row_count, index=result.index, dtype="object")

        return result[STANDARD_FIELDS + PASSTHROUGH_FIELDS]

    def parse(self, file_path: str | Path) -> pd.DataFrame:
        """End-to-end parsing: read Excel, normalize columns, and derive fields."""
        raw_df = self.read_excel(file_path)
        normalized_df = self.normalize_columns(raw_df)
        return self.add_boolean_fields(normalized_df)

    def _validate_parser_config(self) -> None:
        """Validate parser-related configuration."""
        if not isinstance(self.field_mapping, dict):
            raise ValueError("parser.field_mapping must be a mapping.")

        invalid_required_fields = [
            field for field in self.required_standard_fields if field not in STANDARD_FIELDS
        ]
        if invalid_required_fields:
            raise ValueError(
                f"parser.required_standard_fields contains invalid fields: {invalid_required_fields}"
            )

    def _find_first_existing_column(
        self,
        df: pd.DataFrame,
        candidate_columns: list[str] | tuple[str, ...],
    ) -> str | None:
        """Return the first source column name that exists in the DataFrame."""
        normalized_source_columns = {str(column).strip().lower(): column for column in df.columns}
        for candidate in candidate_columns:
            candidate_name = str(candidate).strip().lower()
            if candidate_name in normalized_source_columns:
                return str(normalized_source_columns[candidate_name])
        return None

    def _raise_if_missing_required_fields(self, missing_required_fields: list[str]) -> None:
        """Raise an explicit error when required mapped fields are missing."""
        if not missing_required_fields or not self.fail_on_missing_required_fields:
            return

        raise ValueError(
            "Missing required mapped fields: "
            + ", ".join(missing_required_fields)
            + ". Please update parser.field_mapping in config.yaml."
        )

    def _contains_keywords(
        self,
        series: pd.Series | None,
        keywords: list[str] | tuple[str, ...],
        deny_keywords: list[str] | tuple[str, ...],
        row_count: int,
    ) -> pd.Series:
        """Convert a text series to boolean by checking whether keywords appear."""
        if series is None:
            return pd.Series([False] * row_count, dtype=bool)

        normalized_keywords = [str(keyword).strip() for keyword in keywords if str(keyword).strip()]
        normalized_deny_keywords = [
            str(keyword).strip() for keyword in deny_keywords if str(keyword).strip()
        ]
        if not normalized_keywords:
            return pd.Series([False] * row_count, index=series.index, dtype=bool)

        numeric_series = pd.to_numeric(series, errors="coerce")
        non_empty_mask = series.notna() & (series.astype(str).str.strip() != "")
        if non_empty_mask.any() and numeric_series[non_empty_mask].notna().all():
            return (numeric_series.fillna(0) > 0).astype(bool)

        text_series = series.fillna("").astype(str)
        return text_series.apply(
            lambda value: self._match_keywords(
                value=value,
                keywords=normalized_keywords,
                deny_keywords=normalized_deny_keywords,
            )
        )

    def _normalize_text_value(self, value: Any) -> str | None:
        """Normalize a cell value to trimmed text, keeping empty values as None."""
        if pd.isna(value):
            return None

        text = str(value).strip()
        return text or None

    def _sanitize_parent_contact(self, value: Any) -> str | None:
        """Trim CRM-masked phone values so junk suffixes like base64 tails are not shown."""
        normalized = self._normalize_text_value(value)
        if not normalized:
            return None

        match = re.match(r"^([0-9*\\-]{7,})", normalized)
        if match:
            return match.group(1)
        return normalized

    def _match_keywords(
        self,
        value: Any,
        keywords: list[str],
        deny_keywords: list[str],
    ) -> bool:
        """Match positive keywords while letting deny keywords take priority."""
        normalized_value = (self._normalize_text_value(value) or "").lower()
        if not normalized_value:
            return False

        if any(keyword.lower() in normalized_value for keyword in deny_keywords):
            return False

        return any(keyword.lower() in normalized_value for keyword in keywords)
