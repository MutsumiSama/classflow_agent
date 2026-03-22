"""Realtime rule definitions for classroom monitoring scenarios."""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import Any

import pandas as pd


VALID_REALTIME_TIMES = {"15:05", "15:20", "15:40", "19:05", "19:20", "19:40"}
FINAL_FOLLOWUP_TIMES = {"15:40", "19:40"}


def validate_realtime_time(time_point: str) -> None:
    """Validate supported realtime checkpoints."""
    if time_point in VALID_REALTIME_TIMES:
        return
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(time_point).strip()):
        raise ValueError(f"Unsupported realtime time: {time_point}")


def generate_realtime_outputs(
    df: pd.DataFrame,
    time_point: str,
    config: dict[str, Any] | None = None,
) -> dict[str, pd.DataFrame]:
    """Generate realtime output sheets from a normalized dataset."""
    validate_realtime_time(time_point)
    is_final_followup = _is_final_followup_checkpoint(time_point, config)

    working_df = _prepare_realtime_dataframe(df, time_point)

    excluded_mask = working_df["is_leave"] | working_df["is_self_study"]
    unattended_mask = (~working_df["is_attended"]) & (~excluded_mask)
    if is_final_followup:
        attended_not_completed_mask = pd.Series(False, index=working_df.index, dtype=bool)
    else:
        attended_not_completed_mask = (
            working_df["is_attended"] & (~working_df["is_completed"]) & (~excluded_mask)
        )

    result = {
        "unattended": _build_unattended_sheet(working_df.loc[unattended_mask].copy(), time_point),
        "attended_not_completed": _build_attended_not_completed_sheet(
            working_df.loc[attended_not_completed_mask].copy(),
            time_point,
        ),
        "excluded": _build_excluded_sheet(working_df.loc[excluded_mask].copy(), time_point),
    }

    if is_final_followup:
        followup_mask = unattended_mask
        result["phone_followup_19_40"] = _build_phone_followup_sheet(
            working_df.loc[followup_mask].copy(),
        )

    return result


def _is_final_followup_checkpoint(time_point: str, config: dict[str, Any] | None) -> bool:
    """Detect whether one checkpoint should use the final phone-followup logic."""
    if time_point in FINAL_FOLLOWUP_TIMES:
        return True
    if not isinstance(config, dict):
        return False
    panel_config = config.get("execution_panel", {})
    if not isinstance(panel_config, dict):
        return False
    time_configs = panel_config.get("time_configs", {})
    if not isinstance(time_configs, dict):
        return False
    time_config = time_configs.get(time_point, {})
    if not isinstance(time_config, dict):
        return False
    return str(time_config.get("target_sheet", "")).strip() == "phone_followup_19_40"


def _prepare_realtime_dataframe(df: pd.DataFrame, time_point: str) -> pd.DataFrame:
    """Reduce to the first lesson row per student and evaluate state at the checkpoint."""
    first_lesson_df = _select_first_lesson_rows(df)
    working_df = first_lesson_df.copy()
    source_df = df.copy()

    for field in ["is_leave", "is_self_study"]:
        if field not in working_df.columns:
            working_df[field] = False
        working_df[field] = working_df[field].fillna(False).astype(bool)
        if field not in source_df.columns:
            source_df[field] = False
        source_df[field] = source_df[field].fillna(False).astype(bool)

    checkpoint = _parse_time_point(time_point)
    source_df["_attended_at_checkpoint"] = source_df.apply(
        lambda row: _resolve_state_at_checkpoint(
            base_value=row.get("is_attended"),
            timestamp_value=row.get("attended_time"),
            checkpoint=checkpoint,
        ),
        axis=1,
    )
    source_df["_completed_at_checkpoint"] = source_df.apply(
        lambda row: _resolve_state_at_checkpoint(
            base_value=row.get("is_completed"),
            timestamp_value=row.get("completed_time"),
            checkpoint=checkpoint,
        ),
        axis=1,
    )

    key_columns = _resolve_student_key_columns(source_df)
    if key_columns:
        checkpoint_summary = (
            source_df.groupby(key_columns, dropna=False)[["_attended_at_checkpoint", "_completed_at_checkpoint"]]
            .max()
            .reset_index()
        )
        working_df = working_df.merge(checkpoint_summary, on=key_columns, how="left")
        working_df["is_attended"] = working_df["_attended_at_checkpoint"].fillna(False).astype(bool)
        working_df["is_completed"] = working_df["_completed_at_checkpoint"].fillna(False).astype(bool)
        working_df = working_df.drop(columns=["_attended_at_checkpoint", "_completed_at_checkpoint"])
    else:
        working_df["is_attended"] = source_df["_attended_at_checkpoint"]
        working_df["is_completed"] = source_df["_completed_at_checkpoint"]

    return working_df


def _select_first_lesson_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Keep only the first lesson row for each student based on source order."""
    working_df = df.copy().reset_index(drop=False).rename(columns={"index": "_source_index"})

    if "student_id" in working_df.columns:
        has_student_id = working_df["student_id"].notna() & (
            working_df["student_id"].astype(str).str.strip() != ""
        )
        if has_student_id.any():
            return (
                working_df.loc[has_student_id]
                .sort_values("_source_index")
                .drop_duplicates(subset=["student_id"], keep="first")
                .sort_values("_source_index")
                .drop(columns=["_source_index"])
                .reset_index(drop=True)
            )

    if "student_name" in working_df.columns:
        return (
            working_df.sort_values("_source_index")
            .drop_duplicates(subset=["student_name"], keep="first")
            .sort_values("_source_index")
            .drop(columns=["_source_index"])
            .reset_index(drop=True)
        )

    return working_df.drop(columns=["_source_index"]).reset_index(drop=True)


def _resolve_student_key_columns(df: pd.DataFrame) -> list[str]:
    """Choose the best available columns for student-level aggregation."""
    if "student_id" in df.columns:
        has_student_id = df["student_id"].notna() & (df["student_id"].astype(str).str.strip() != "")
        if has_student_id.any():
            return ["student_id"]

    if "student_name" in df.columns:
        has_student_name = df["student_name"].notna() & (df["student_name"].astype(str).str.strip() != "")
        if has_student_name.any():
            return ["student_name"]

    return []


def _resolve_state_at_checkpoint(
    base_value: Any,
    timestamp_value: Any,
    checkpoint: time,
) -> bool:
    """Evaluate attended/completed state at a realtime checkpoint."""
    parsed_timestamp = _parse_timestamp_time(timestamp_value)
    if parsed_timestamp is not None:
        return parsed_timestamp <= checkpoint
    return bool(base_value)


def _parse_time_point(time_point: str) -> time:
    """Parse a HH:MM checkpoint string."""
    return datetime.strptime(time_point, "%H:%M").time()


def _parse_timestamp_time(value: Any) -> time | None:
    """Parse a timestamp-like value and return only its time component."""
    if value is None or (isinstance(value, float) and pd.isna(value)) or pd.isna(value):
        return None

    if isinstance(value, datetime):
        return value.time()
    if hasattr(value, "to_pydatetime"):
        return value.to_pydatetime().time()

    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None


def _build_unattended_sheet(df: pd.DataFrame, time_point: str) -> pd.DataFrame:
    """Attach rule metadata for unattended students."""
    return _attach_rule_columns(
        df=df,
        rule_bucket="未到课名单",
        rule_reason=f"{time_point} 未到课且不在排除名单",
        followup_action="继续观察",
    )


def _build_attended_not_completed_sheet(df: pd.DataFrame, time_point: str) -> pd.DataFrame:
    """Attach rule metadata for attended-but-not-completed students."""
    return _attach_rule_columns(
        df=df,
        rule_bucket="已到课未完课名单",
        rule_reason=f"{time_point} 已到课但未完课",
        followup_action="提醒推进完课",
    )


def _build_excluded_sheet(df: pd.DataFrame, time_point: str) -> pd.DataFrame:
    """Attach rule metadata for excluded students."""
    result = df.copy()
    result["rule_bucket"] = "排除名单"
    result["rule_reason"] = result.apply(_resolve_excluded_reason, axis=1)
    result["followup_action"] = f"{time_point} 排除观察"
    return result


def _build_phone_followup_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """Attach rule metadata for the 19:40 phone follow-up list."""
    result = df.copy()
    result["rule_bucket"] = "19:40 电话跟进名单"
    result["rule_reason"] = result.apply(_resolve_phone_followup_reason, axis=1)
    result["followup_action"] = "电话跟进"
    return result


def _attach_rule_columns(
    df: pd.DataFrame,
    rule_bucket: str,
    rule_reason: str,
    followup_action: str,
) -> pd.DataFrame:
    """Attach the same rule metadata to all rows in a DataFrame."""
    result = df.copy()
    result["rule_bucket"] = rule_bucket
    result["rule_reason"] = rule_reason
    result["followup_action"] = followup_action
    return result


def _resolve_excluded_reason(row: pd.Series) -> str:
    """Describe why a student was excluded from realtime follow-up."""
    reasons: list[str] = []
    if bool(row.get("is_leave")):
        reasons.append("请假")
    if bool(row.get("is_self_study")):
        reasons.append("自主学习")
    return " / ".join(reasons) if reasons else "排除"


def _resolve_phone_followup_reason(row: pd.Series) -> str:
    """Describe why a student entered the 19:40 phone follow-up list."""
    if bool(row.get("is_attended")) and not bool(row.get("is_completed")):
        return "已到课未完课"
    return "未到课"
