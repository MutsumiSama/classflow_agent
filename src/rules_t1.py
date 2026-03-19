"""T+1 rule definitions for next-day follow-up scenarios."""

from __future__ import annotations

from typing import Any

import pandas as pd


def describe_t1_rules() -> list[str]:
    """Return a concise teacher-facing summary of the T+1 follow-up rules."""
    return [
        "本周未完成目标名单：筛选当前仍未完课的学生。",
        "连续未完课名单：最近两次快照都未完课，优先按 student_id，缺失时回退 student_name 匹配。",
        "电话优先级 P1：未到课且未完课。",
        "电话优先级 P2：已到课但未完课。",
        "电话优先级 P3：自主学习，需确认当前进度。",
        "电话优先级 P4：请假或常规补充跟进。",
    ]


def generate_t1_outputs(
    df: pd.DataFrame,
    config: dict[str, Any] | None = None,
    history_df: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """Generate T+1 output sheets from a normalized dataset."""
    working_df = _prepare_t1_dataframe(df)

    weekly_target_df = _build_weekly_target_incomplete_sheet(working_df)
    continuous_incomplete_df = _build_continuous_incomplete_sheet(working_df, history_df)
    phone_priority_df = _build_phone_priority_sheet(working_df)

    return {
        "weekly_target_incomplete": weekly_target_df,
        "continuous_incomplete": continuous_incomplete_df,
        "phone_priority": phone_priority_df,
    }


def _prepare_t1_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Ensure required boolean columns exist and are safe to evaluate."""
    working_df = df.copy()
    boolean_fields = ["is_attended", "is_completed", "is_leave", "is_self_study"]

    for field in boolean_fields:
        if field not in working_df.columns:
            working_df[field] = False
        working_df[field] = working_df[field].fillna(False).astype(bool)

    for field in ["student_name", "student_id"]:
        if field not in working_df.columns:
            working_df[field] = None

    return working_df


def _build_weekly_target_incomplete_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """Build the weekly incomplete target list."""
    result = df.loc[~df["is_completed"]].copy()
    result["t1_bucket"] = "本周未完成目标名单"
    result["t1_reason"] = result.apply(_resolve_weekly_reason, axis=1)
    result["followup_action"] = "次日跟进完课"
    return result


def _build_continuous_incomplete_sheet(
    df: pd.DataFrame,
    history_df: pd.DataFrame | None,
) -> pd.DataFrame:
    """Build the consecutive incomplete list using the latest history snapshot when available."""
    current_incomplete = df.loc[~df["is_completed"]].copy()
    if history_df is None or history_df.empty:
        result = current_incomplete.iloc[0:0].copy()
        result["t1_bucket"] = pd.Series(dtype="object")
        result["t1_reason"] = pd.Series(dtype="object")
        result["followup_action"] = pd.Series(dtype="object")
        return result

    history_working_df = _prepare_t1_dataframe(history_df)
    history_incomplete = history_working_df.loc[~history_working_df["is_completed"]].copy()
    if history_incomplete.empty:
        result = current_incomplete.iloc[0:0].copy()
        result["t1_bucket"] = pd.Series(dtype="object")
        result["t1_reason"] = pd.Series(dtype="object")
        result["followup_action"] = pd.Series(dtype="object")
        return result

    join_key = _select_history_join_key(current_incomplete, history_incomplete)
    if join_key is None:
        result = current_incomplete.iloc[0:0].copy()
        result["t1_bucket"] = pd.Series(dtype="object")
        result["t1_reason"] = pd.Series(dtype="object")
        result["followup_action"] = pd.Series(dtype="object")
        return result

    history_keys = set(history_incomplete[join_key].dropna().astype(str))
    result = current_incomplete.loc[
        current_incomplete[join_key].fillna("").astype(str).isin(history_keys)
    ].copy()
    result["t1_bucket"] = "连续未完课名单"
    result["t1_reason"] = "最近两次快照均未完课"
    result["followup_action"] = "优先电话跟进"
    return result


def _build_phone_priority_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """Build the phone priority list with placeholder but structured rules."""
    result = df.loc[~df["is_completed"]].copy()
    result["phone_priority"] = result.apply(_assign_phone_priority, axis=1)
    result["priority_reason"] = result.apply(_resolve_phone_priority_reason, axis=1)
    result["followup_action"] = "电话跟进"
    return result.sort_values(
        by=["phone_priority", "student_name"],
        ascending=[True, True],
        na_position="last",
    )


def _select_history_join_key(current_df: pd.DataFrame, history_df: pd.DataFrame) -> str | None:
    """Choose the safest join key available for consecutive tracking."""
    for field in ["student_id", "student_name"]:
        if field not in current_df.columns or field not in history_df.columns:
            continue

        current_has_values = current_df[field].notna().any()
        history_has_values = history_df[field].notna().any()
        if current_has_values and history_has_values:
            return field
    return None


def _resolve_weekly_reason(row: pd.Series) -> str:
    """Describe why a student is still in the weekly incomplete list."""
    if bool(row.get("is_leave")):
        return "请假后仍未完课"
    if bool(row.get("is_self_study")):
        return "自主学习状态仍未完课"
    if bool(row.get("is_attended")):
        return "已到课但仍未完课"
    return "未到课且未完课"


def _assign_phone_priority(row: pd.Series) -> str:
    """Assign a placeholder phone priority using current normalized fields."""
    if bool(row.get("is_self_study")):
        return "P3"
    if bool(row.get("is_leave")):
        return "P4"
    if not bool(row.get("is_attended")) and not bool(row.get("is_completed")) and not bool(
        row.get("is_leave")
    ):
        return "P1"
    if bool(row.get("is_attended")) and not bool(row.get("is_completed")):
        return "P2"
    return "P4"


def _resolve_phone_priority_reason(row: pd.Series) -> str:
    """Describe why a student received the assigned phone priority."""
    if bool(row.get("is_self_study")):
        return "自主学习待确认"
    if bool(row.get("is_leave")):
        return "请假信息复核"
    if not bool(row.get("is_attended")) and not bool(row.get("is_completed")) and not bool(
        row.get("is_leave")
    ):
        return "未到课且未完课"
    if bool(row.get("is_attended")) and not bool(row.get("is_completed")):
        return "已到课但未完课"
    return "常规跟进"
