"""Study sheet export helpers for after-class analysis."""

from __future__ import annotations

import json
import re
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import pandas as pd

from src.parser import ExcelParser


NOTE_COLUMNS = ["用户ID", "姓名", "学生班级", "回复情况或约定补课时间", "周五跟进", "周六跟进", "周日跟进", "备注"]
FINAL_COLUMNS = [
    "用户ID",
    "姓名",
    "班级 / 课期",
    "上课时间",
    "缺课数",
    "最新完课次数",
    "当周完课次数",
    "是否完成本周目标",
    "风险标签",
    "跟进原因",
    "触达方式",
    "电话优先级",
    "学生班级",
    "回复情况或约定补课时间",
    "周五跟进",
    "周六跟进",
    "周日跟进",
    "备注",
]
FOLLOWUP_OUTPUT_COLUMNS = [column for column in FINAL_COLUMNS if column not in {"上课时间", "触达方式"}]
FOLLOWUP_PRIORITY_ORDER = {"P1": 0, "P2": 1, "P3": 2, "P4": 3}
FOLLOWUP_PRIORITY_COLORS = {
    "P1": "FDE2E1",
    "P2": "FFF2CC",
    "P3": "E2F0D9",
    "P4": "E7E6E6",
}
IGNORED_EXPORT_FILE_NAMES = {"teacher_notes.xlsx", "学情总表.xlsx"}


class StudySheetCancelledError(RuntimeError):
    """Raised when the user cancels study sheet export while waiting for the CRM file."""


def build_study_export_page_url(start_url: str) -> str:
    """Normalize a CRM class page URL to the base page used for manual study export."""
    clean_url = str(start_url or "").strip()
    if not clean_url:
        return "https://codecamp-crm.codemao.cn/layout/my-class"

    parsed = urlparse(clean_url)
    query = parse_qs(parsed.query)
    if "id" in query and query["id"]:
        normalized_query = urlencode({"id": query["id"][0]})
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, normalized_query, ""))

    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, "", ""))


def get_raw_export_dir(project_root: Path) -> Path:
    """Return the raw export archive directory and ensure it exists."""
    target_dir = project_root / "data" / "raw_exports"
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def get_teacher_notes_path(project_root: Path) -> Path:
    """Return the canonical teacher notes path."""
    target_path = project_root / "data" / "teacher_notes.xlsx"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    return target_path


def get_study_sheet_output_path(project_root: Path) -> Path:
    """Return the final study sheet output path."""
    output_dir = project_root / "data" / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir / "学情总表.xlsx"


def wait_for_recent_export_file(
    *,
    project_root: Path,
    started_at: float,
    cancel_check: Callable[[], bool] | None = None,
    timeout_seconds: int = 180,
    poll_seconds: float = 1.0,
) -> Path:
    """Wait for a newly exported CRM Excel file in Downloads or the raw archive dir."""
    candidate_dirs = _candidate_export_dirs(project_root)
    initial_state = _snapshot_excel_files(candidate_dirs)
    stable_sizes: dict[Path, int] = {}
    deadline = time.time() + timeout_seconds

    while time.time() < deadline:
        if cancel_check and cancel_check():
            raise StudySheetCancelledError("已中止导出学情表。")

        current_state = _snapshot_excel_files(candidate_dirs)
        changed_paths: list[Path] = []
        for path, meta in current_state.items():
            previous_meta = initial_state.get(path)
            if previous_meta is None:
                changed_paths.append(path)
                continue
            if meta != previous_meta and meta[0] >= started_at - 2:
                changed_paths.append(path)

        changed_paths.sort(key=lambda candidate: current_state[candidate][0], reverse=True)
        for candidate in changed_paths:
            size = current_state[candidate][1]
            if size <= 0:
                continue
            previous_size = stable_sizes.get(candidate)
            stable_sizes[candidate] = size
            if previous_size == size:
                return candidate

        time.sleep(poll_seconds)

    raise TimeoutError("等待 CRM 导出学情表超时，请重新点击导出按钮后再试。")


def create_study_sheet_report(
    *,
    export_file: Path | None = None,
    export_files: list[Path] | tuple[Path, ...] | None = None,
    class_term_labels: list[str] | tuple[str, ...] | None = None,
    config: dict[str, Any],
    project_root: Path,
) -> dict[str, Any]:
    """Read one or more CRM exports and build the final merged study sheet workbook."""
    source_files = _normalize_export_files(export_file=export_file, export_files=export_files)
    archived_paths = [_archive_export_file(source_file, project_root) for source_file in source_files]
    label_list = [str(label).strip() for label in class_term_labels] if class_term_labels else []
    section_frames: list[pd.DataFrame] = []
    for index, file_path in enumerate(archived_paths):
        label = label_list[index] if index < len(label_list) else None
        frame = build_auto_study_sheet_dataframe(file_path, config=config, class_term_label=label)
        if frame.empty:
            continue
        section_frames.append(frame)

    if section_frames:
        auto_df = pd.concat(section_frames, ignore_index=True)
    else:
        auto_df = pd.DataFrame(columns=FINAL_COLUMNS[:12])

    notes_path = get_teacher_notes_path(project_root)
    notes_df = ensure_teacher_notes(notes_path)
    notes_df = sync_teacher_notes(notes_df=notes_df, auto_df=auto_df, notes_path=notes_path)
    final_df = merge_study_sheet(auto_df=auto_df, notes_df=notes_df)
    output_path = get_study_sheet_output_path(project_root)
    export_df = _insert_blank_rows_between_sections(final_df, [len(frame) for frame in section_frames])
    export_df.to_excel(output_path, index=False)
    return {
        "source_path": archived_paths[-1],
        "source_paths": archived_paths,
        "notes_path": notes_path,
        "output_path": output_path,
        "final_df": final_df,
    }


def get_raw_import_dir(project_root: Path) -> Path:
    """Return the raw CSV import archive directory and ensure it exists."""
    target_dir = project_root / "data" / "raw_imports"
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def get_followup_import_state_path(project_root: Path) -> Path:
    """Return the path that stores the latest follow-up import context."""
    return get_raw_import_dir(project_root) / "followup_import_state.json"


def save_followup_import_state(*, project_root: Path, source_path: Path, teacher_name: str | None) -> Path:
    """Persist the latest follow-up import file and selected teacher name."""
    state_path = get_followup_import_state_path(project_root)
    payload = {
        "source_path": str(source_path),
        "teacher_name": str(teacher_name or "").strip(),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return state_path


def load_followup_import_state(project_root: Path) -> dict[str, str] | None:
    """Load the latest follow-up import context when present."""
    state_path = get_followup_import_state_path(project_root)
    if not state_path.exists():
        return None
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    source_path = str(payload.get("source_path", "")).strip()
    if not source_path:
        return None
    return {
        "source_path": source_path,
        "teacher_name": str(payload.get("teacher_name", "")).strip(),
        "updated_at": str(payload.get("updated_at", "")).strip(),
    }


def get_latest_followup_import_file(project_root: Path) -> Path | None:
    """Return the most recently imported follow-up CSV file, if present."""
    archive_dir = get_raw_import_dir(project_root)
    candidates = [
        path
        for path in archive_dir.glob("followup_import_*.csv")
        if path.is_file() and path.name not in IGNORED_EXPORT_FILE_NAMES
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def list_followup_teacher_names(file_path: Path) -> list[str]:
    """Return sorted teacher names found in one follow-up CSV."""
    df = _read_followup_csv(file_path)
    teacher_column = _find_followup_column(df.columns, ["老师姓名", "教师姓名", "老师"])
    if not teacher_column:
        return []

    names = [
        str(value).strip()
        for value in df[teacher_column].fillna("").astype(str).tolist()
        if str(value).strip()
    ]
    return sorted(dict.fromkeys(names))


def create_study_sheet_report_from_followup_csv(
    *,
    csv_file: Path,
    config: dict[str, Any],
    project_root: Path,
    teacher_name: str | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Read one follow-up CSV and build the final merged study sheet workbook."""
    selected_teacher = str(teacher_name or "").strip()
    _emit_followup_progress(progress_callback, "开始导入跟进表。")
    archived_path = _archive_followup_csv_file(csv_file, project_root)
    save_followup_import_state(project_root=project_root, source_path=archived_path, teacher_name=selected_teacher)
    _emit_followup_progress(progress_callback, f"读取文件：{archived_path.name}")
    if selected_teacher:
        _emit_followup_progress(progress_callback, f"筛选老师姓名：{selected_teacher}")
    else:
        _emit_followup_progress(progress_callback, "筛选老师姓名：全部")
    auto_df = build_auto_study_sheet_dataframe_from_followup_csv(
        archived_path,
        config=config,
        teacher_name=selected_teacher or None,
    )
    _emit_followup_progress(progress_callback, "分析完成")
    notes_path = get_teacher_notes_path(project_root)
    notes_df = ensure_teacher_notes(notes_path)
    _emit_followup_progress(progress_callback, "合并备注")
    notes_df = sync_teacher_notes(notes_df=notes_df, auto_df=auto_df, notes_path=notes_path)
    final_df = merge_study_sheet(auto_df=auto_df, notes_df=notes_df)
    final_df = _sort_followup_output(final_df)
    final_df = _compact_followup_output(final_df)
    output_path = get_study_sheet_output_path(project_root)
    final_df.to_excel(output_path, index=False)
    _style_followup_output_workbook(output_path, final_df)
    _emit_followup_progress(progress_callback, "导出完成")
    return {
        "source_path": archived_path,
        "source_paths": [archived_path],
        "notes_path": notes_path,
        "output_path": output_path,
        "final_df": final_df,
        "teacher_name": selected_teacher,
    }


def build_auto_study_sheet_dataframe_from_followup_csv(
    file_path: Path,
    config: dict[str, Any],
    teacher_name: str | None = None,
) -> pd.DataFrame:
    """Parse a teacher-filtered follow-up CSV into the final automatic analysis columns."""
    raw_df = _read_followup_csv(file_path)
    if raw_df.empty:
        return pd.DataFrame(columns=FINAL_COLUMNS[:12])

    working_df = raw_df.copy()
    working_df = _normalize_followup_csv_columns(working_df)
    teacher_column = _find_followup_column(working_df.columns, ["老师姓名", "教师姓名", "老师"])
    if not teacher_column:
        raise ValueError("Follow-up CSV is missing the teacher name column.")

    working_df[teacher_column] = working_df[teacher_column].fillna("").astype(str).str.strip()
    selected_teacher = str(teacher_name or "").strip()
    if selected_teacher:
        working_df = working_df[working_df[teacher_column] == selected_teacher]

    if working_df.empty:
        raise ValueError("No follow-up rows matched the selected teacher name.")

    if "用户ID" in working_df.columns:
        working_df["用户ID"] = working_df["用户ID"].fillna("").astype(str).str.strip()
        working_df = working_df.drop_duplicates(subset=["用户ID"], keep="last")

    rows: list[dict[str, Any]] = []
    for _, row in working_df.iterrows():
        absence_count = _coerce_int(row.get("周四未完课次数"))
        latest_completed_count = _coerce_int(row.get("最新完课次数"))
        weekly_completed_count = _coerce_int(row.get("当周完课次数"))
        weekly_target_done = _is_truthy_text(row.get("是否完成本周目标"))
        reply_text = _first_non_empty_text(row.get("回复情况或约定补课时间"))
        im_feedback = _first_non_empty_text(row.get("周一IM反馈"))
        remark_text = _first_non_empty_text(row.get("备注"))

        priority, risk_label, reason_parts = _resolve_followup_priority(
            absence_count=absence_count,
            weekly_target_done=weekly_target_done,
            reply_text=reply_text,
            im_feedback=im_feedback,
            remark_text=remark_text,
        )

        rows.append(
            {
                "用户ID": _first_non_empty_text(row.get("用户ID")) or "-",
                "姓名": _first_non_empty_text(row.get("姓名"), row.get("学生姓名")) or "-",
                "班级 / 课期": _first_non_empty_text(row.get("课期"), row.get("班级"), row.get("班级 / 课期")) or "-",
                "缺课数": absence_count,
                "最新完课次数": latest_completed_count,
                "当周完课次数": weekly_completed_count,
                "是否完成本周目标": "是" if weekly_target_done else "否",
                "风险标签": risk_label,
                "跟进原因": " / ".join(dict.fromkeys([part for part in reason_parts if part])),
                "电话优先级": priority,
            }
        )

    auto_df = pd.DataFrame(rows, columns=FOLLOWUP_OUTPUT_COLUMNS[:10])
    return auto_df.fillna("")


def build_auto_study_sheet_dataframe_from_files(
    file_paths: list[Path] | tuple[Path, ...],
    config: dict[str, Any],
    class_term_labels: list[str] | tuple[str, ...] | None = None,
) -> pd.DataFrame:
    """Parse several CRM export files and combine them into one automatic analysis table."""
    frames: list[pd.DataFrame] = []
    label_list = [str(label).strip() for label in class_term_labels] if class_term_labels else []
    for index, file_path in enumerate(file_paths):
        label = label_list[index] if index < len(label_list) else None
        frame = build_auto_study_sheet_dataframe(file_path, config=config, class_term_label=label)
        if frame.empty:
            continue
        frames.append(frame)

    if not frames:
        return pd.DataFrame(columns=FINAL_COLUMNS[:12])

    combined_df = pd.concat(frames, ignore_index=True)
    user_id_column = "\u7528\u6237ID"
    if user_id_column in combined_df.columns:
        combined_df[user_id_column] = combined_df[user_id_column].fillna("").astype(str).str.strip()
        combined_df = combined_df[combined_df[user_id_column] != ""]
    return combined_df[FINAL_COLUMNS[:12]].fillna("")


def build_auto_study_sheet_dataframe(
    file_path: Path,
    config: dict[str, Any],
    class_term_label: str | None = None,
) -> pd.DataFrame:
    """Parse a CRM export Excel file and compute automatic study analysis fields."""
    parser = ExcelParser(config)
    parsed_df = parser.parse(file_path)
    if parsed_df.empty:
        return pd.DataFrame(columns=FINAL_COLUMNS[:12])

    working_df = parsed_df.copy()
    working_df["student_id"] = working_df.get("student_id", pd.Series(dtype="object")).fillna("").astype(str).str.strip()
    working_df["student_name"] = working_df.get("student_name", pd.Series(dtype="object")).fillna("").astype(str).str.strip()
    working_df["_group_key"] = working_df["student_id"]
    empty_id_mask = working_df["_group_key"] == ""
    working_df.loc[empty_id_mask, "_group_key"] = "name:" + working_df.loc[empty_id_mask, "student_name"]
    working_df = _merge_export_overview_metrics(working_df, file_path)

    for bool_field in ["is_attended", "is_completed", "is_leave", "is_self_study"]:
        working_df[bool_field] = working_df.get(bool_field, False).fillna(False).astype(bool)

    event_time_candidates = pd.DataFrame(
        {
            "class_time": pd.to_datetime(working_df.get("class_time"), errors="coerce"),
            "completed_time": pd.to_datetime(working_df.get("completed_time"), errors="coerce"),
            "attended_time": pd.to_datetime(working_df.get("attended_time"), errors="coerce"),
        }
    )
    working_df["_event_time"] = event_time_candidates.bfill(axis=1).iloc[:, 0]
    working_df = working_df.sort_values(by=["_event_time", "class_time"], kind="stable", na_position="last")

    latest_reference_time = working_df["_event_time"].dropna().max()
    if pd.isna(latest_reference_time):
        weekly_mask = pd.Series([True] * len(working_df), index=working_df.index)
    else:
        week_start = latest_reference_time.normalize() - timedelta(days=int(latest_reference_time.weekday()))
        week_end = week_start + timedelta(days=7)
        weekly_mask = working_df["_event_time"].between(week_start, week_end, inclusive="left")

    resolved_class_term_label = (
        str(class_term_label).strip()
        if str(class_term_label or "").strip()
        else _resolve_class_term_label(config=config, df=working_df)
    )
    rows: list[dict[str, Any]] = []
    for _, group_df in working_df.groupby("_group_key", dropna=False, sort=False):
        rows.append(
            _build_student_summary_row(
                group_df=group_df.copy(),
                weekly_mask=weekly_mask.loc[group_df.index],
                class_term_label=resolved_class_term_label,
            )
        )

    return pd.DataFrame(rows, columns=FINAL_COLUMNS[:12])


def _read_followup_csv(file_path: Path) -> pd.DataFrame:
    """Read one CSV with a small encoding fallback list."""
    for encoding in ("utf-8-sig", "gb18030", "gbk"):
        try:
            with file_path.open("r", encoding=encoding, errors="strict", newline="") as handle:
                return pd.read_csv(handle, dtype="object")
        except UnicodeDecodeError:
            continue
    with file_path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        return pd.read_csv(handle, dtype="object")


def _normalize_followup_csv_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Strip whitespace and embedded newlines from CSV header names."""
    result = df.copy()
    result.columns = [str(column).replace("\r", "").replace("\n", "").strip() for column in result.columns]
    return result


def _find_followup_column(columns: list[str] | pd.Index, candidates: list[str]) -> str | None:
    normalized = {str(column).replace("\r", "").replace("\n", "").strip(): str(column) for column in columns}
    for candidate in candidates:
        key = str(candidate).replace("\r", "").replace("\n", "").strip()
        if key in normalized:
            return normalized[key]
    return None


def _archive_followup_csv_file(source_path: Path, project_root: Path) -> Path:
    """Copy the selected follow-up CSV into the project archive directory."""
    source_path = source_path.resolve()
    archive_dir = get_raw_import_dir(project_root)
    if source_path.parent == archive_dir:
        return source_path

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_stem = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", source_path.stem).strip("_") or "followup"
    target_path = archive_dir / f"followup_import_{timestamp}_{safe_stem}{source_path.suffix.lower() or '.csv'}"
    shutil.copy2(source_path, target_path)
    return target_path


def _coerce_int(value: Any) -> int:
    """Return a safe integer from text or numeric source values."""
    if value is None or pd.isna(value):
        return 0
    text = str(value).strip()
    if not text:
        return 0
    try:
        return int(float(text))
    except Exception:
        return 0


def _first_non_empty_text(*values: Any) -> str:
    """Return the first non-empty string from a list of candidate values."""
    for value in values:
        if value is None or pd.isna(value):
            continue
        text = str(value).strip()
        if text and text.lower() != "nan":
            return text
    return ""


def _emit_followup_progress(progress_callback: Callable[[str], None] | None, message: str) -> None:
    """Send a progress log when a callback is available."""
    if progress_callback:
        progress_callback(message)


def _is_truthy_text(value: Any) -> bool:
    """Treat common yes/completed strings as truthy."""
    text = str(value or "").strip()
    if not text:
        return False
    normalized = text.lower()
    if any(marker in text for marker in ["未完成", "否", "不是", "未达标", "未达成", "未反馈", "未到课", "未请假", "无"]):
        return False
    if any(marker in text for marker in ["完成", "是", "已"]):
        return True
    if any(marker in normalized for marker in ["true", "yes", "done"]):
        return True
    return False


def _resolve_followup_priority(
    *,
    absence_count: int,
    weekly_target_done: bool,
    reply_text: str,
    im_feedback: str,
    remark_text: str,
) -> tuple[str, str, list[str]]:
    """Apply follow-up import priority and risk rules."""
    reason_parts: list[str] = []
    if absence_count >= 2:
        reason_parts.append("连续缺课")
    elif absence_count == 1:
        reason_parts.append("单次缺课")

    if not weekly_target_done:
        reason_parts.append("本周目标未完成")

    reply_summary = _summarize_followup_text(reply_text)
    if reply_summary:
        reason_parts.append(reply_summary)

    feedback_summary = _summarize_followup_text(im_feedback)
    if feedback_summary:
        reason_parts.append(f"周一{feedback_summary}")

    remark_summary = _summarize_followup_text(remark_text)
    if remark_summary:
        reason_parts.append(f"备注：{remark_summary}")

    if any(marker in remark_text for marker in ["请假", "已请假"]):
        return "P4", "稳定", reason_parts or ["请假"]
    if absence_count >= 2 or (absence_count >= 1 and not weekly_target_done):
        return "P1", "高风险", reason_parts or ["需要优先跟进"]
    if not weekly_target_done:
        return "P2", "中风险", reason_parts or ["本周未达标"]
    if absence_count == 1:
        return "P3", "低风险", reason_parts or ["偶发问题"]
    return "P4", "稳定", reason_parts or ["状态稳定 / 已完成目标"]


def _summarize_followup_text(text: str) -> str:
    """Compress long follow-up notes into short teacher-facing phrases."""
    clean_text = str(text or "").strip()
    if not clean_text:
        return ""
    if any(marker in clean_text for marker in ["请假", "已请假"]):
        return "请假"
    if any(marker in clean_text for marker in ["已联系", "已沟通", "已回复", "已约"]):
        return "已联系"
    if any(marker in clean_text for marker in ["未反馈", "无反馈", "没反馈"]):
        return "未反馈"
    if any(marker in clean_text for marker in ["补课", "补习", "约课"]):
        return "补课"
    if any(marker in clean_text for marker in ["已完成", "完成", "达标"]):
        return "已完成"
    if len(clean_text) > 16:
        return clean_text[:16]
    return clean_text


def _compact_followup_output(final_df: pd.DataFrame) -> pd.DataFrame:
    """Trim follow-up import output to the teacher-facing columns only."""
    working_df = final_df.copy()
    for column in FOLLOWUP_OUTPUT_COLUMNS:
        if column not in working_df.columns:
            working_df[column] = ""
    return working_df[FOLLOWUP_OUTPUT_COLUMNS].fillna("")


def _sort_followup_output(final_df: pd.DataFrame) -> pd.DataFrame:
    """Sort follow-up rows by priority and other attention signals."""
    working_df = final_df.copy()
    if "电话优先级" not in working_df.columns:
        return working_df

    def _priority_rank(value: Any) -> int:
        return FOLLOWUP_PRIORITY_ORDER.get(str(value or "").strip(), len(FOLLOWUP_PRIORITY_ORDER))

    working_df["_priority_rank"] = working_df["电话优先级"].map(_priority_rank)
    sort_columns = ["_priority_rank"]
    ascending = [True]

    if "缺课数" in working_df.columns:
        working_df["缺课数"] = pd.to_numeric(working_df["缺课数"], errors="coerce").fillna(0)
        sort_columns.append("缺课数")
        ascending.append(False)
    if "姓名" in working_df.columns:
        sort_columns.append("姓名")
        ascending.append(True)
    if "用户ID" in working_df.columns:
        sort_columns.append("用户ID")
        ascending.append(True)

    working_df = working_df.sort_values(by=sort_columns, ascending=ascending, kind="stable")
    return working_df.drop(columns=["_priority_rank"], errors="ignore")


def _style_followup_output_workbook(output_path: Path, final_df: pd.DataFrame) -> None:
    """Color-code the exported workbook by follow-up priority."""
    try:
        from openpyxl import load_workbook
        from openpyxl.styles import Font, PatternFill
    except Exception:
        return

    if not output_path.exists() or "电话优先级" not in final_df.columns:
        return

    priority_index = list(final_df.columns).index("电话优先级") + 1
    fills = {priority: PatternFill("solid", fgColor=color) for priority, color in FOLLOWUP_PRIORITY_COLORS.items()}
    workbook = load_workbook(output_path)
    worksheet = workbook.active
    for row_number, priority in enumerate(final_df["电话优先级"].tolist(), start=2):
        priority_key = str(priority or "").strip()
        fill = fills.get(priority_key)
        if fill is None:
            continue
        for column_number in range(1, worksheet.max_column + 1):
            worksheet.cell(row=row_number, column=column_number).fill = fill
        worksheet.cell(row=row_number, column=priority_index).font = Font(bold=True)
    workbook.save(output_path)


def _normalize_export_files(
    *,
    export_file: Path | None,
    export_files: list[Path] | tuple[Path, ...] | None,
) -> list[Path]:
    """Normalize single-file and multi-file inputs into a non-empty list."""
    if export_files:
        normalized_files = [Path(path) for path in export_files if str(path).strip()]
        if normalized_files:
            return normalized_files
    if export_file is not None:
        return [Path(export_file)]
    raise ValueError("At least one CRM export file must be provided.")


def ensure_teacher_notes(notes_path: Path) -> pd.DataFrame:
    """Load or create the teacher notes workbook while preserving custom columns."""
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    if not notes_path.exists():
        empty_df = pd.DataFrame(columns=NOTE_COLUMNS)
        empty_df.to_excel(notes_path, index=False)
        return empty_df

    notes_df = pd.read_excel(notes_path, dtype="object").fillna("")
    changed = False
    legacy_columns = ["请假情况", "未到课原因", "请假原因", "更新时间"]
    reply_column = "回复情况或约定补课时间"
    if reply_column not in notes_df.columns:
        legacy_reply = pd.Series([""] * len(notes_df), dtype="object")
        for legacy_column in ["请假情况", "未到课原因", "请假原因"]:
            if legacy_column in notes_df.columns:
                legacy_values = notes_df[legacy_column].fillna("").astype(str).str.strip()
                legacy_reply = legacy_reply.where(legacy_reply.astype(str).str.strip() != "", legacy_values)
        notes_df[reply_column] = legacy_reply
        changed = True
    for column in NOTE_COLUMNS:
        if column not in notes_df.columns:
            notes_df[column] = ""
            changed = True
    notes_df["用户ID"] = notes_df["用户ID"].astype(str).str.strip()
    removable_columns = [column for column in legacy_columns if column in notes_df.columns]
    if removable_columns:
        notes_df = notes_df.drop(columns=removable_columns)
        changed = True
    preferred_columns = NOTE_COLUMNS + [column for column in notes_df.columns if column not in NOTE_COLUMNS]
    if list(notes_df.columns) != preferred_columns:
        notes_df = notes_df[preferred_columns].copy()
        changed = True
    if changed:
        notes_df.to_excel(notes_path, index=False)
    return notes_df


def sync_teacher_notes(*, notes_df: pd.DataFrame, auto_df: pd.DataFrame, notes_path: Path) -> pd.DataFrame:
    """Append empty note rows for new user IDs without overwriting existing note content."""
    working_notes = notes_df.copy()
    if "用户ID" not in working_notes.columns:
        working_notes["用户ID"] = ""
    if "姓名" not in working_notes.columns:
        working_notes["姓名"] = ""
    if "学生班级" not in working_notes.columns:
        working_notes["学生班级"] = ""
    working_notes["用户ID"] = working_notes["用户ID"].fillna("").astype(str).str.strip()

    name_lookup = {
        str(row.get("用户ID", "")).strip(): str(row.get("姓名", "")).strip()
        for _, row in auto_df.fillna("").iterrows()
        if str(row.get("用户ID", "")).strip()
    }
    class_lookup = {
        str(row.get("用户ID", "")).strip(): str(row.get("班级 / 课期", "")).strip()
        for _, row in auto_df.fillna("").iterrows()
        if str(row.get("用户ID", "")).strip()
    }

    existing_ids = {value for value in working_notes["用户ID"].tolist() if value}
    new_ids = [
        str(value).strip()
        for value in auto_df.get("用户ID", pd.Series(dtype="object")).fillna("").astype(str).tolist()
        if str(value).strip() and str(value).strip() not in existing_ids
    ]

    if new_ids:
        all_columns = list(working_notes.columns)
        appended_df = pd.DataFrame(
            [
                {
                    **{column: "" for column in all_columns},
                    "用户ID": user_id,
                    "姓名": name_lookup.get(user_id, ""),
                    "学生班级": class_lookup.get(user_id, ""),
                }
                for user_id in new_ids
            ]
        )
        working_notes = pd.concat([working_notes, appended_df], ignore_index=True)

    missing_name_mask = working_notes["姓名"].fillna("").astype(str).str.strip() == ""
    working_notes.loc[missing_name_mask, "姓名"] = (
        working_notes.loc[missing_name_mask, "用户ID"].map(name_lookup).fillna("")
    )
    missing_class_mask = working_notes["学生班级"].fillna("").astype(str).str.strip() == ""
    working_notes.loc[missing_class_mask, "学生班级"] = (
        working_notes.loc[missing_class_mask, "用户ID"].map(class_lookup).fillna("")
    )

    working_notes = working_notes.drop_duplicates(subset=["用户ID"], keep="first")
    preferred_columns = NOTE_COLUMNS + [column for column in working_notes.columns if column not in NOTE_COLUMNS]
    working_notes = working_notes[preferred_columns].copy()
    working_notes.to_excel(notes_path, index=False)
    return working_notes


def merge_study_sheet(*, auto_df: pd.DataFrame, notes_df: pd.DataFrame) -> pd.DataFrame:
    """Merge automatic analysis data with teacher-maintained notes."""
    key_column = NOTE_COLUMNS[0]
    remark_column = NOTE_COLUMNS[-1]
    final_columns = list(FINAL_COLUMNS)

    merge_notes = notes_df.copy()
    if key_column not in merge_notes.columns:
        merge_notes[key_column] = ""
    merge_notes = merge_notes.drop_duplicates(subset=[key_column], keep="first")

    pre_remark_columns = [column for column in NOTE_COLUMNS[2:-1] if column in merge_notes.columns]
    note_tail_columns: list[str] = []
    if remark_column in merge_notes.columns:
        remark_index = list(merge_notes.columns).index(remark_column)
        note_tail_columns = [
            column
            for column in merge_notes.columns[remark_index:]
            if column != key_column and column != "更新时间"
        ]

    merge_columns = [key_column] + pre_remark_columns + note_tail_columns
    final_df = auto_df.merge(merge_notes[merge_columns], on=key_column, how="left")
    for column in final_columns:
        if column not in final_df.columns:
            final_df[column] = ""
    if not note_tail_columns:
        return final_df[final_columns].fillna("")

    final_remark_index = final_columns.index(remark_column)
    output_columns = final_columns[:final_remark_index] + note_tail_columns
    for column in output_columns:
        if column not in final_df.columns:
            final_df[column] = ""
    return final_df[output_columns].fillna("")


def _insert_blank_rows_between_sections(final_df: pd.DataFrame, section_lengths: list[int]) -> pd.DataFrame:
    """Append one blank row between selected export sections for easier manual reading."""
    if final_df.empty or not section_lengths:
        return final_df

    sections: list[pd.DataFrame] = []
    start = 0
    valid_lengths = [length for length in section_lengths if length > 0]
    for index, length in enumerate(valid_lengths):
        end = start + length
        sections.append(final_df.iloc[start:end].copy())
        if index < len(valid_lengths) - 1:
            sections.append(pd.DataFrame([{column: "" for column in final_df.columns}]))
        start = end

    return pd.concat(sections, ignore_index=True)


def _candidate_export_dirs(project_root: Path) -> list[Path]:
    """Return directories to watch for manual CRM exports."""
    raw_dir = get_raw_export_dir(project_root)
    downloads_dir = Path.home() / "Downloads"
    directories: list[Path] = []
    for directory in [raw_dir, downloads_dir]:
        if directory.exists() and directory not in directories:
            directories.append(directory)
    return directories


def _snapshot_excel_files(directories: list[Path]) -> dict[Path, tuple[float, int]]:
    """Capture file modification time and size for candidate Excel files."""
    snapshot: dict[Path, tuple[float, int]] = {}
    for directory in directories:
        for pattern in ("*.xlsx", "*.xls"):
            for path in directory.glob(pattern):
                if not path.is_file():
                    continue
                if path.name.startswith("~$") or path.name in IGNORED_EXPORT_FILE_NAMES:
                    continue
                stat = path.stat()
                snapshot[path] = (stat.st_mtime, stat.st_size)
    return snapshot


def _archive_export_file(source_path: Path, project_root: Path) -> Path:
    """Copy the selected CRM export into the project archive directory."""
    source_path = source_path.resolve()
    archive_dir = get_raw_export_dir(project_root)
    if source_path.parent == archive_dir:
        return source_path

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_stem = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", source_path.stem).strip("_") or "crm_export"
    target_path = archive_dir / f"crm_study_export_{timestamp}_{safe_stem}{source_path.suffix.lower() or '.xlsx'}"
    shutil.copy2(source_path, target_path)
    return target_path


def _normalize_anchor_values(value: Any) -> list[str]:
    """Normalize one configured anchor field into a list of clean strings."""
    if isinstance(value, (list, tuple, set)):
        candidates = value
    elif value is None:
        candidates = []
    else:
        candidates = [value]
    return [str(item).strip() for item in candidates if str(item).strip()]



def _resolve_class_term_label_from_anchors(config: dict[str, Any], df: pd.DataFrame) -> str:
    """Infer class label from configured anchor students when available."""
    study_config = config.get("study_sheet", {})
    if not isinstance(study_config, dict):
        return ""

    anchor_items = study_config.get("class_term_anchors", [])
    if not isinstance(anchor_items, list):
        return ""

    student_ids = {
        str(value).strip()
        for value in df.get("student_id", pd.Series(dtype="object")).fillna("").astype(str).tolist()
        if str(value).strip()
    }
    student_names = {
        str(value).strip()
        for value in df.get("student_name", pd.Series(dtype="object")).fillna("").astype(str).tolist()
        if str(value).strip()
    }

    for item in anchor_items:
        if not isinstance(item, dict):
            continue
        anchor_ids = set(_normalize_anchor_values(item.get("student_ids") or item.get("student_id")))
        anchor_names = set(_normalize_anchor_values(item.get("student_names") or item.get("student_name")))
        if not (anchor_ids or anchor_names):
            continue
        if not (student_ids & anchor_ids or student_names & anchor_names):
            continue

        label = str(item.get("label", "")).strip()
        if label:
            return label

        class_name = str(item.get("class_name", "")).strip()
        course_name = str(item.get("course_name", "")).strip()
        class_time = str(item.get("class_time", "")).strip()
        if class_name and course_name:
            return f"{class_name} / {course_name}"
        if class_name:
            return class_name
        if course_name:
            return course_name
        if class_time:
            return class_time
    return ""



def _resolve_class_term_label(config: dict[str, Any], df: pd.DataFrame) -> str:
    """Build a teacher-facing class/term label for the final workbook."""
    anchor_label = _resolve_class_term_label_from_anchors(config, df)
    if anchor_label:
        return anchor_label

    crm_config = config.get("crm", {})
    ui_display = crm_config.get("ui_display", {}) if isinstance(crm_config, dict) else {}
    summary = {}
    if isinstance(ui_display, dict):
        summary = ui_display.get("now") or ui_display.get("realtime") or {}

    class_name = str(summary.get("class_name", "")).strip() if isinstance(summary, dict) else ""
    course_name = str(summary.get("course_name", "")).strip() if isinstance(summary, dict) else ""
    page_title = str(summary.get("page_title", "")).strip() if isinstance(summary, dict) else ""

    if class_name and course_name:
        return f"{class_name} / {course_name}"
    if class_name:
        return class_name
    if course_name:
        return course_name
    if page_title:
        return page_title

    class_times = _join_unique_text(df.get("class_time", pd.Series(dtype="object")))
    return class_times or "-"


def _merge_export_overview_metrics(working_df: pd.DataFrame, file_path: Path) -> pd.DataFrame:
    """Attach count-oriented overview metrics from the raw CRM export when available."""
    result = working_df.copy()
    for field in ["_raw_attended_count", "_raw_completed_count", "_raw_target_count"]:
        if field not in result.columns:
            result[field] = pd.Series([pd.NA] * len(result), index=result.index, dtype="object")

    overview_df = _read_export_overview_metrics(file_path)
    if overview_df.empty:
        return result

    result = result.merge(overview_df, on="_group_key", how="left", suffixes=("", "_overview"))
    for field in ["_raw_attended_count", "_raw_completed_count", "_raw_target_count"]:
        overview_field = f"{field}_overview"
        if overview_field in result.columns:
            result[field] = result[overview_field].where(result[overview_field].notna(), result[field])
            result = result.drop(columns=[overview_field])
    return result


def _read_export_overview_metrics(file_path: Path) -> pd.DataFrame:
    """Read overview-style attendance/completion counts directly from the raw export file."""
    raw_df = pd.read_excel(file_path, dtype="object").fillna("")
    if raw_df.empty:
        return pd.DataFrame(columns=["_group_key", "_raw_attended_count", "_raw_completed_count", "_raw_target_count"])

    raw_df.columns = [str(column).replace("\r", "").replace("\n", "").strip() for column in raw_df.columns]
    user_id_column = _find_export_column(raw_df.columns, ["用户ID"])
    student_name_column = _find_export_column(raw_df.columns, ["孩子姓名", "姓名"])
    if not user_id_column and not student_name_column:
        return pd.DataFrame(columns=["_group_key", "_raw_attended_count", "_raw_completed_count", "_raw_target_count"])

    metrics_df = pd.DataFrame(index=raw_df.index)
    if user_id_column:
        metrics_df["_group_key"] = raw_df[user_id_column].fillna("").astype(str).str.strip()
    else:
        metrics_df["_group_key"] = pd.Series([""] * len(raw_df), index=raw_df.index, dtype="object")

    if student_name_column:
        student_names = raw_df[student_name_column].fillna("").astype(str).str.strip()
        empty_id_mask = metrics_df["_group_key"] == ""
        metrics_df.loc[empty_id_mask, "_group_key"] = "name:" + student_names.loc[empty_id_mask]

    metrics_df = metrics_df[metrics_df["_group_key"] != ""].copy()
    if metrics_df.empty:
        return pd.DataFrame(columns=["_group_key", "_raw_attended_count", "_raw_completed_count", "_raw_target_count"])

    attended_column = _find_export_column(raw_df.columns, ["到课次数"])
    completed_column = _find_export_column(raw_df.columns, ["完课次数"])
    progress_column = _find_export_column(raw_df.columns, ["课程进度"])

    if attended_column:
        metrics_df["_raw_attended_count"] = raw_df[attended_column].apply(_coerce_int)
    if completed_column:
        metrics_df["_raw_completed_count"] = raw_df[completed_column].apply(_coerce_int)
    if progress_column:
        metrics_df["_raw_target_count"] = raw_df[progress_column].apply(_extract_target_count_from_progress)

    aggregate_rules = {
        column: "max"
        for column in ["_raw_attended_count", "_raw_completed_count", "_raw_target_count"]
        if column in metrics_df.columns
    }
    if not aggregate_rules:
        return pd.DataFrame(columns=["_group_key", "_raw_attended_count", "_raw_completed_count", "_raw_target_count"])

    return metrics_df.groupby("_group_key", as_index=False).agg(aggregate_rules)


def _find_export_column(columns: list[str] | pd.Index, candidates: list[str]) -> str | None:
    """Return the first matching raw export column name."""
    normalized = {str(column).replace("\r", "").replace("\n", "").strip(): str(column) for column in columns}
    for candidate in candidates:
        key = str(candidate).replace("\r", "").replace("\n", "").strip()
        if key in normalized:
            return normalized[key]
    return None


def _extract_target_count_from_progress(value: Any) -> int:
    """Infer the current lesson target count from progress text like ``4-4-混合运算``."""
    text = str(value or "").strip()
    if not text:
        return 0
    match = pd.Series([text]).astype(str).str.extract(r"^\s*(\d+)-(\d+)").iloc[0]
    if match.notna().all():
        return max(_coerce_int(match.iloc[0]), _coerce_int(match.iloc[1]))
    number_match = pd.Series([text]).astype(str).str.extract(r"(\d+)").iloc[0, 0]
    return _coerce_int(number_match)


def _series_max_int(series: pd.Series | None) -> int:
    """Return the max integer in one series, or ``0`` when absent."""
    if series is None:
        return 0
    values = [_coerce_int(value) for value in series.tolist() if _coerce_int(value) >= 0]
    return max(values) if values else 0


def _series_has_non_empty_text(series: pd.Series | None) -> bool:
    """Check whether a series contains at least one non-empty value."""
    if series is None:
        return False
    return bool(series.fillna("").astype(str).str.strip().ne("").any())


def _build_student_summary_row(
    *,
    group_df: pd.DataFrame,
    weekly_mask: pd.Series,
    class_term_label: str,
) -> dict[str, Any]:
    """Summarize one student's CRM rows into the final automatic analysis fields."""
    sorted_group = group_df.sort_values(by=["_event_time", "class_time"], kind="stable", na_position="last")
    latest_row = sorted_group.iloc[-1]
    weekly_group = sorted_group.loc[weekly_mask.fillna(False)]
    if weekly_group.empty:
        weekly_group = sorted_group

    raw_attended_count = _series_max_int(sorted_group.get("_raw_attended_count"))
    raw_completed_count = _series_max_int(sorted_group.get("_raw_completed_count"))
    raw_target_count = _series_max_int(sorted_group.get("_raw_target_count"))
    has_overview_counts = raw_target_count > 0 or raw_attended_count > 0 or raw_completed_count > 0

    if has_overview_counts:
        absence_count = max(raw_target_count - raw_attended_count, 0) if raw_target_count > 0 else max(raw_completed_count - raw_attended_count, 0)
        latest_completed_count = raw_completed_count
        weekly_completed_count = raw_completed_count
        weekly_target_count = max(raw_target_count, 1)
        weekly_target_done = weekly_completed_count >= weekly_target_count
    else:
        absence_count = int((~sorted_group["is_attended"]).sum())
        latest_completed_count = int(bool(latest_row.get("is_completed", False)))
        weekly_completed_count = int(weekly_group["is_completed"].sum())
        weekly_target_count = max(int(len(weekly_group)), 1)
        weekly_target_done = weekly_completed_count >= weekly_target_count and bool(weekly_group["is_completed"].all())

    last_two = sorted_group.tail(2)
    if has_overview_counts and not _series_has_non_empty_text(sorted_group.get("attendance_status")):
        consecutive_absence = absence_count >= 2
        recent_exception = absence_count > 0 or weekly_completed_count < weekly_target_count
    else:
        consecutive_absence = len(last_two) >= 2 and bool((~last_two["is_attended"]).all())
        recent_exception = (not bool(latest_row.get("is_attended", False))) or (not bool(latest_row.get("is_completed", False)))
    any_leave = bool(sorted_group["is_leave"].any())
    any_self_study = bool(sorted_group["is_self_study"].any())
    incomplete_count = (
        max(raw_target_count - raw_completed_count, 0)
        if has_overview_counts and raw_target_count > 0
        else int((~sorted_group["is_completed"]).sum())
    )

    priority, risk_label, reason_parts = _resolve_priority(
        absence_count=absence_count,
        consecutive_absence=consecutive_absence,
        recent_exception=recent_exception,
        weekly_target_done=weekly_target_done,
        any_leave=any_leave,
        any_self_study=any_self_study,
        incomplete_count=incomplete_count,
    )
    touch_method = _resolve_touch_method(priority)

    return {
        "用户ID": str(latest_row.get("student_id", "")).strip() or str(latest_row.get("_group_key", "")).replace("name:", ""),
        "姓名": str(latest_row.get("student_name", "")).strip() or "-",
        "班级 / 课期": class_term_label,
        "上课时间": _join_unique_text(sorted_group.get("class_time", pd.Series(dtype="object"))) or "-",
        "缺课数": absence_count,
        "最新完课次数": latest_completed_count,
        "当周完课次数": weekly_completed_count,
        "是否完成本周目标": "是" if weekly_target_done else "否",
        "风险标签": risk_label,
        "跟进原因": "；".join(reason_parts),
        "触达方式": touch_method,
        "电话优先级": priority,
    }


def _resolve_priority(
    *,
    absence_count: int,
    consecutive_absence: bool,
    recent_exception: bool,
    weekly_target_done: bool,
    any_leave: bool,
    any_self_study: bool,
    incomplete_count: int,
) -> tuple[str, str, list[str]]:
    """Apply teacher-facing risk and priority rules."""
    reason_parts: list[str] = []
    if consecutive_absence:
        reason_parts.append("连续缺课")
    if absence_count >= 2:
        reason_parts.append("缺课数较高")
    elif absence_count == 1:
        reason_parts.append("近期有缺课")
    if not weekly_target_done:
        reason_parts.append("本周目标未完成")
    if recent_exception and incomplete_count > 0:
        reason_parts.append("最近有未完课")
    if any_self_study:
        reason_parts.append("存在自主学习记录")
    if any_leave:
        reason_parts.append("存在请假记录")

    if consecutive_absence or absence_count >= 2 or (not weekly_target_done and recent_exception):
        return "P1", "高风险", reason_parts or ["本周目标未完成"]
    if recent_exception or not weekly_target_done:
        return "P2", "中风险", reason_parts or ["近期状态异常"]
    if absence_count == 1 or incomplete_count > 0 or any_self_study:
        return "P3", "低风险", reason_parts or ["偶发学习问题"]
    return "P4", "稳定", reason_parts or ["状态稳定 / 已完成目标"]


def _resolve_touch_method(priority: str) -> str:
    """Map phone priority to the expected follow-up channel."""
    if priority == "P1":
        return "电话触达"
    if priority in {"P2", "P3"}:
        return "微信/私聊"
    return "暂不触达"


def _join_unique_text(series: pd.Series) -> str:
    """Join unique non-empty text values while preserving order."""
    values: list[str] = []
    seen: set[str] = set()
    for value in series.fillna("").astype(str).tolist():
        clean_value = value.strip()
        if not clean_value or clean_value.lower() == "nan" or clean_value in seen:
            continue
        seen.add(clean_value)
        values.append(clean_value)
    return " / ".join(values)
