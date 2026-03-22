"""PySide6 desktop UI for Classflow Agent."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QEvent, QThread, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QAction, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from src.browser_cookie import (
    CLASS_SHIFT_POOL_URL,
    automate_shift_pool_import_from_debug_port,
    capture_export_context_from_debug_port,
    launch_browser_remote_debugging,
    list_browser_profiles,
    load_cookie_header,
    load_cookie_header_from_debug_port,
    wait_for_debug_port,
)
from src.study_sheet import (
    create_study_sheet_report,
    create_study_sheet_report_from_followup_csv,
    ensure_teacher_notes,
    get_latest_followup_import_file,
    get_teacher_notes_path,
    list_followup_teacher_names,
    load_followup_import_state,
)
from src.utils import (
    build_runtime_command,
    ensure_directories,
    get_project_root,
    load_config,
    load_yaml_mapping,
    save_yaml_mapping,
)

DEFAULT_START_URL = "https://codecamp-crm.codemao.cn/layout/my-class"
REALTIME_TIME_CHOICES = ["15:05", "15:20", "15:40", "19:05", "19:20", "19:40"]
REALTIME_STAGE_OPTIONS = [
    ("first", "第一轮提醒"),
    ("second", "第二轮提醒"),
    ("final", "电话跟进"),
]
QUICK_JUMP_TABS = [
    ("realtime", "课中执行"),
    ("schedule", "自动定时"),
    ("config", "登录配置"),
]
PAYLOAD_TARGETS = {"课中跟进": "realtime", "课后跟进": "now"}
DELIVERY_MODE_OPTIONS = {
    "本地打开": {"auto_open": True, "dingtalk_enabled": False},
    "推送到钉钉群": {"auto_open": False, "dingtalk_enabled": True},
    "本地打开 + 钉钉群": {"auto_open": True, "dingtalk_enabled": True},
}
STAGE_MESSAGE_TIME_POINTS = {
    "first": "19:05",
    "second": "19:20",
    "final": "19:40",
}


def _ensure_mapping(container: dict[str, Any], key: str) -> dict[str, Any]:
    """Ensure a nested mapping exists and return it."""
    value = container.get(key)
    if not isinstance(value, dict):
        value = {}
        container[key] = value
    return value


def _find_latest_panel(output_dir: Path, mode: str, time_point: str | None) -> Path | None:
    """Return the expected txt panel path when it exists."""
    if mode == "realtime" and time_point:
        candidate = output_dir / f"execution_panel_{time_point.replace(':', '_')}.txt"
        return candidate if candidate.exists() else None
    if mode == "t1":
        candidate = output_dir / "execution_panel_now.txt"
        return candidate if candidate.exists() else None
    return None


def _extract_student_ids_from_panel(panel_path: Path) -> list[str]:
    """Extract one-ID-per-line content from an execution panel file."""
    panel_text = panel_path.read_text(encoding="utf-8")
    lines = panel_text.splitlines()
    ids: list[str] = []
    in_id_block = False

    for line in lines:
        stripped = line.strip()
        if stripped == "【ID 列表】":
            in_id_block = True
            continue
        if in_id_block and stripped.startswith("【") and stripped.endswith("】"):
            break
        if in_id_block:
            if not stripped:
                if ids:
                    break
                continue
            ids.append(stripped)

    return ids


def _extract_message_from_panel(panel_path: Path) -> str:
    """Extract the message template block from an execution panel file."""
    panel_text = panel_path.read_text(encoding="utf-8")
    lines = panel_text.splitlines()
    message_lines: list[str] = []
    in_message_block = False

    for line in lines:
        stripped = line.strip()
        if stripped == "【群发文案】":
            in_message_block = True
            continue
        if in_message_block and stripped.startswith("【") and stripped.endswith("】"):
            break
        if in_message_block:
            if not stripped and message_lines:
                break
            if stripped:
                message_lines.append(stripped)

    return "\n".join(message_lines).strip()


def _summarize_payload(config: dict[str, Any], mode: str, label: str) -> str:
    """Build a compact payload summary for one mode."""
    crm_config = config.get("crm", {})
    if not isinstance(crm_config, dict):
        return f"{label}：未配置"

    mode_payloads = crm_config.get("mode_payload_overrides", {})
    if not isinstance(mode_payloads, dict):
        return f"{label}：未配置"

    payload = mode_payloads.get(mode)
    if not isinstance(payload, dict):
        return f"{label}：未配置"

    term_id = payload.get("term_id", "-")
    class_id = payload.get("class_id", "-")
    course_ids = payload.get("course_ids", [])
    return f"{label}：term_id={term_id}，class_id={class_id}，course_ids={course_ids}"


def _display_name_for_teacher(value: Any) -> str:
    """Return a clean teacher name for the window title."""
    teacher_name = str(value or "").strip()
    if not teacher_name:
        return "白藏"
    if any(char in teacher_name for char in ["�", "겜", "꾜"]):
        return "白藏"
    return teacher_name


def _get_stage_message_from_config(config: dict[str, Any], stage: str) -> str:
    """Read a teacher-facing stage message from realtime execution panel config."""
    time_point = STAGE_MESSAGE_TIME_POINTS.get(stage, "")
    if not time_point:
        return ""

    panel_config = config.get("execution_panel", {})
    if not isinstance(panel_config, dict):
        return ""

    time_configs = panel_config.get("time_configs", {})
    if not isinstance(time_configs, dict):
        return ""

    stage_config = time_configs.get(time_point, {})
    if not isinstance(stage_config, dict):
        return ""
    return str(stage_config.get("message", "")).strip()


def _infer_class_slot_from_title(class_page_title: str, config: dict[str, Any]) -> tuple[str, str]:
    """Infer a teacher-facing course slot and period text from the captured page title."""
    clean_title = str(class_page_title or "").strip()
    weekday_match = re.search(r"【(周[五六])】", clean_title)
    period_match = re.search(r"(\d{6}期【周[五六]】)", clean_title)

    weekday_text = weekday_match.group(1) if weekday_match else ""
    period_text = period_match.group(1) if period_match else ""

    if weekday_text == "周五":
        return "周五晚", period_text or "周五晚"

    if weekday_text == "周六":
        schedule_config = config.get("schedule", {})
        stage_times = schedule_config.get("ui_stage_times", {}) if isinstance(schedule_config, dict) else {}
        first_time = str(stage_times.get("first", "")).strip() if isinstance(stage_times, dict) else ""
        try:
            first_hour = int(first_time.split(":", 1)[0]) if first_time else 19
        except ValueError:
            first_hour = 19
        slot_text = "周六午" if first_hour < 17 else "周六晚"
        return slot_text, period_text or slot_text

    return "", period_text


def _build_ui_display_from_class_page_title(
    config: dict[str, Any],
    mode: str,
    class_page_title: str,
) -> dict[str, str]:
    """Build user-facing card content from the CRM class selector title."""
    clean_title = str(class_page_title or "").strip()
    if not clean_title:
        return {}

    class_match = re.search(r"\b(C\d{4,})\b", clean_title)
    class_name = class_match.group(1) if class_match else ""
    course_name, class_time = _infer_class_slot_from_title(clean_title, config)

    if not class_time:
        schedule_config = config.get("schedule", {})
        stage_times = schedule_config.get("ui_stage_times", {}) if isinstance(schedule_config, dict) else {}
        if mode == "realtime" and isinstance(stage_times, dict):
            class_time = str(stage_times.get("first", "")).strip()
        elif mode == "now":
            class_time = "课后查看"

    display: dict[str, str] = {"page_title": clean_title}
    if class_name:
        display["class_name"] = class_name
    if course_name:
        display["course_name"] = course_name
    if class_time:
        display["class_time"] = class_time
    return display


def _build_user_mode_summary(config: dict[str, Any], mode: str) -> dict[str, str]:
    """Build a user-facing summary for one mode without exposing raw payload fields."""
    defaults = {
        "class_name": "未设置班级名称",
        "course_name": "未设置课程名称",
        "class_time": "未设置上课时间",
    }

    crm_config = config.get("crm", {})
    if not isinstance(crm_config, dict):
        return defaults

    ui_display = crm_config.get("ui_display", {})
    mode_display = ui_display.get(mode, {}) if isinstance(ui_display, dict) else {}
    if not isinstance(mode_display, dict):
        mode_display = {}

    mode_payloads = crm_config.get("mode_payload_overrides", {})
    payload = mode_payloads.get(mode, {}) if isinstance(mode_payloads, dict) else {}
    if not isinstance(payload, dict):
        payload = {}

    class_id = str(payload.get("class_id", "")).strip()
    course_ids = payload.get("course_ids", [])
    if not isinstance(course_ids, list):
        course_ids = []

    schedule_config = config.get("schedule", {})
    stage_times = schedule_config.get("ui_stage_times", {}) if isinstance(schedule_config, dict) else {}
    if not isinstance(stage_times, dict):
        stage_times = {}

    if mode == "realtime":
        fallback_time = str(stage_times.get("first", defaults["class_time"])).strip() or defaults["class_time"]
    else:
        fallback_time = "课后查看"

    fallback_class_name = f"班级 ID {class_id}" if class_id else defaults["class_name"]
    if course_ids:
        if len(course_ids) == 1:
            fallback_course_name = f"课程 ID {course_ids[0]}"
        else:
            fallback_course_name = "课程 ID " + " / ".join(str(course_id) for course_id in course_ids)
    else:
        fallback_course_name = defaults["course_name"]

    return {
        "class_name": str(mode_display.get("class_name", fallback_class_name)).strip() or fallback_class_name,
        "course_name": str(mode_display.get("course_name", fallback_course_name)).strip() or fallback_course_name,
        "class_time": str(mode_display.get("class_time", fallback_time)).strip() or fallback_time,
    }


def _build_user_facing_command_error(output_lines: list[str], exit_code: int) -> str:
    """Convert raw command output into a teacher-friendly failure message."""
    full_output = "\n".join(output_lines)
    normalized = full_output.lower()

    expired_markers = [
        "expiredtokenresult",
        "tokenʧЧ",
        "token失效",
        "token expired",
    ]
    if any(marker in normalized or marker in full_output for marker in expired_markers):
        return "当前登录状态已失效，请先点击“更新登录状态”，再重新执行。"

    missing_config_markers = [
        "crm cookie is not configured",
        "crm default_payload is not configured",
        "crm export_url is not configured",
    ]
    if any(marker in normalized for marker in missing_config_markers):
        return "当前 CRM 配置还不完整，请先检查登录状态和班级设置。"

    return "\n".join(output_lines[-15:]) or f"命令执行失败，退出码 {exit_code}"


def _is_cookie_decryption_error(exc: Exception) -> bool:
    """Detect Chromium cookie decryption failures that need a different recovery path."""
    error_text = str(exc)
    lowered = error_text.lower()
    return "mac check failed" in lowered or "local cookie decryption failed" in lowered


def _build_cookie_read_failure_message(
    local_error: Exception | None,
    debug_error: Exception | None,
) -> str:
    """Build a teacher-friendly cookie read failure message."""
    if local_error and _is_cookie_decryption_error(local_error):
        return (
            "Chrome 本地登录态读取失败，通常是浏览器启用了受保护的 Cookie 格式。\n\n"
            "请先点击“配置浏览器”，在打开的浏览器里登录 CRM，"
            "然后再点一次“更新登录状态”。"
        )

    if debug_error and not local_error:
        return (
            "暂时没有从调试浏览器读取到登录状态。\n\n"
            "请先点击“配置浏览器”，确认新打开的浏览器里已经登录 CRM，"
            "然后再点一次“更新登录状态”。"
        )

    details: list[str] = []
    if local_error:
        details.append(f"本地读取失败：{local_error}")
    if debug_error:
        details.append(f"调试浏览器读取失败：{debug_error}")

    if details:
        return "读取登录状态失败。\n\n" + "\n".join(details)
    return "未读取到可用登录状态，请先确认浏览器已登录 CRM。"


class _BackgroundWorker(QObject):
    """Run one blocking UI action in a worker thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, task) -> None:
        super().__init__()
        self._task = task

    @Slot()
    def run(self) -> None:
        try:
            result = self._task()
        except Exception as exc:  # pragma: no cover - signal bridge
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class ClassflowQtWindow(QMainWindow):
    """Main Qt window."""

    def __init__(self) -> None:
        super().__init__()
        self.project_root = get_project_root()
        self.config_path = self.project_root / "config.yaml"
        self.secrets_path = self.project_root / "secrets.yaml"
        self.config = load_config(self.config_path)
        self.paths = ensure_directories(self.config)
        self.triggered_schedule_times: set[str] = set()
        self._active_threads: list[QThread] = []
        self._active_workers: dict[QThread, _BackgroundWorker] = {}
        self._background_busy = False
        self._background_error_title = "操作失败"
        self._payload_capture_running = False
        self._payload_capture_cancel_requested = False
        self._schedule_status_text = "自动定时未启动"
        self._header_status_ready = False
        self._header_status_blink_on = True
        self._active_toast: QWidget | None = None
        self._tray_icon: QSystemTrayIcon | None = None
        self._tray_exit_requested = False
        self._tray_notice_shown = False

        teacher_name = _display_name_for_teacher(self.config.get("project", {}).get("teacher_name"))
        self.setWindowTitle(f"Classflow Agent | {teacher_name}")
        self.resize(1280, 920)
        self.setMinimumSize(1080, 780)

        self.schedule_timer = QTimer(self)
        self.schedule_timer.setInterval(15000)
        self.schedule_timer.timeout.connect(self._check_schedule)
        self.header_status_blink_timer = QTimer(self)
        self.header_status_blink_timer.setInterval(420)
        self.header_status_blink_timer.timeout.connect(self._toggle_header_status_blink)
        self.active_tab_name = "realtime"

        self._build_ui()
        self._apply_styles()
        self._configure_scroll_behavior()
        self._load_state_from_config()
        self._refresh_profiles()
        self._refresh_status()
        self._refresh_realtime_button_text()
        self._apply_active_tab("realtime")
        self._setup_tray_icon()
        self.header_status_blink_timer.start()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("pageRoot")
        outer = QVBoxLayout(central)
        outer.setContentsMargins(24, 22, 24, 22)
        outer.setSpacing(20)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        self.hero_title = QLabel("Classflow Agent")
        self.hero_subtitle = QLabel("课中实时看进度，课后查看完课情况。")
        title_box.addWidget(self.hero_title)
        title_box.addWidget(self.hero_subtitle)
        header.addLayout(title_box)
        header.addStretch(1)
        self.header_status_dot = QLabel()
        self.header_status_dot.setFixedSize(12, 12)
        self.header_status_dot.setObjectName("statusDot")
        self.header_status_label = QLabel("准备状态：待检查")
        self.header_status_label.setObjectName("hintText")
        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        status_row.addWidget(self.header_status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        status_row.addWidget(self.header_status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(status_row)
        outer.addLayout(header)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)

        content = QWidget()
        content.setObjectName("scrollContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(20)

        self.quick_group = self._build_quick_group()
        self.quick_group.setObjectName("primaryPanel")
        self.schedule_group = self._build_schedule_group()
        self.schedule_group.setObjectName("secondaryPanel")
        self.login_group = self._build_login_group()
        self.login_group.setObjectName("tertiaryPanel")
        self.study_group = self._build_study_group()
        self.study_group.setObjectName("softPanel")
        self.log_group = self._build_log_group()
        self.log_group.setObjectName("softPanel")

        for group in [self.quick_group, self.schedule_group, self.login_group, self.study_group]:
            group.setMinimumWidth(520)
            group.setMaximumWidth(620)
        self.log_group.setMaximumWidth(1600)

        dashboard_widget = QWidget()
        dashboard_layout = QGridLayout(dashboard_widget)
        dashboard_layout.setContentsMargins(0, 0, 0, 0)
        dashboard_layout.setHorizontalSpacing(20)
        dashboard_layout.setVerticalSpacing(20)
        dashboard_layout.addWidget(self.schedule_group, 0, 0)
        dashboard_layout.addWidget(self.login_group, 0, 1)
        dashboard_layout.addWidget(self.quick_group, 1, 0)
        dashboard_layout.addWidget(self.study_group, 1, 1)
        dashboard_layout.setColumnStretch(0, 1)
        dashboard_layout.setColumnStretch(1, 1)

        dashboard_row = QHBoxLayout()
        dashboard_row.addStretch(1)
        dashboard_row.addWidget(dashboard_widget)
        dashboard_row.addStretch(1)

        body.addLayout(dashboard_row)
        body.addWidget(self.log_group)
        body.addSpacerItem(QSpacerItem(20, 20, QSizePolicy.Minimum, QSizePolicy.Expanding))

        self.scroll_area.setWidget(content)
        outer.addWidget(self.scroll_area)
        self.setCentralWidget(central)

    def _configure_scroll_behavior(self) -> None:
        """Keep page scrolling smooth even when the pointer is over form controls."""
        scrollbar = self.scroll_area.verticalScrollBar()
        scrollbar.setSingleStep(24)
        scrollbar.setPageStep(160)

        for child in self.findChildren(QWidget):
            if child is self.scroll_area or child is self.scroll_area.viewport():
                continue
            if child is self.log_view or self.log_view.isAncestorOf(child):
                continue
            if isinstance(child, (QComboBox, QLineEdit, QCheckBox, QPushButton, QLabel, QFrame, QGroupBox)):
                child.installEventFilter(self)

    def eventFilter(self, source, event):  # type: ignore[override]
        """Route wheel scrolling on dense controls back to the main page scroll area."""
        if event.type() == QEvent.Type.Wheel and isinstance(source, QWidget):
            if source is self.log_view or self.log_view.isAncestorOf(source):
                return super().eventFilter(source, event)

            delta = event.angleDelta().y()
            if delta:
                steps = delta / 120
                scrollbar = self.scroll_area.verticalScrollBar()
                scrollbar.setValue(scrollbar.value() - int(steps * scrollbar.singleStep()))
                return True

        return super().eventFilter(source, event)

    def _build_tabs(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        layout.setSpacing(10)
        self.tab_buttons: dict[str, QPushButton] = {}
        for tab_name, label in QUICK_JUMP_TABS:
            button = QPushButton(label)
            button.setProperty("role", "tab")
            button.clicked.connect(lambda _checked=False, name=tab_name: self._select_tab(name))
            self.tab_buttons[tab_name] = button
            layout.addWidget(button)
        return layout

    def _build_login_group(self) -> QGroupBox:
        group = QGroupBox("登录与配置")
        outer = QVBoxLayout(group)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        self.browser_combo = QComboBox()
        self.browser_combo.addItems(["chrome", "edge"])
        self.browser_combo.currentTextChanged.connect(self._refresh_profiles)
        self._compact_field(self.browser_combo)

        self.profile_combo = QComboBox()
        self._compact_field(self.profile_combo)
        self.prefer_auto_cookie_checkbox = QCheckBox("优先自动读取登录状态")
        self.prefer_auto_cookie_checkbox.setChecked(True)
        self.debug_port_input = QLineEdit("9222")
        self._compact_field(self.debug_port_input)
        self.debug_port_input.setMaximumWidth(130)
        self.start_url_input = QLineEdit(DEFAULT_START_URL)
        self._compact_field(self.start_url_input)
        self.start_url_input.setMaximumWidth(430)
        self.capture_target_combo = QComboBox()
        self.capture_target_combo.addItems(list(PAYLOAD_TARGETS.keys()))
        self._compact_field(self.capture_target_combo)
        self.capture_target_combo.setMaximumWidth(160)
        self.delivery_mode_combo = QComboBox()
        self.delivery_mode_combo.addItems(list(DELIVERY_MODE_OPTIONS.keys()))
        self._compact_field(self.delivery_mode_combo)
        self.delivery_mode_combo.setMaximumWidth(200)
        self.dingtalk_webhook_input = QLineEdit()
        self._compact_field(self.dingtalk_webhook_input)
        self.dingtalk_webhook_input.setMaximumWidth(320)
        self.dingtalk_webhook_input.setPlaceholderText("https://oapi.dingtalk.com/robot/send?access_token=...")
        self.browser_combo.setMaximumWidth(150)
        self.profile_combo.setMaximumWidth(220)

        self.realtime_summary_label = QLabel("课中参数：未配置")
        self.now_summary_label = QLabel("课后参数：未配置")
        self.cookie_status_label = QLabel("登录状态：尚未读取")

        summary_hint = QLabel("平时通常只需要更新登录状态或记录一次当前班级设置。")
        summary_hint.setObjectName("hintText")
        summary_hint.setWordWrap(True)
        outer.addWidget(summary_hint)

        steps_hint = QLabel("使用步骤：1. 配置浏览器并登录 CRM  2. 更新登录状态  3. 记录当前班级设置  4. 上课时执行提醒或一键群发。")
        steps_hint.setObjectName("hintText")
        steps_hint.setWordWrap(True)
        outer.addWidget(steps_hint)

        info_row = QHBoxLayout()
        info_row.setSpacing(10)
        self.realtime_info_card = self._build_mode_info_card("课中配置")
        self.now_info_card = self._build_mode_info_card("课后配置")
        info_row.addWidget(self.realtime_info_card["frame"])
        info_row.addWidget(self.now_info_card["frame"])
        outer.addLayout(info_row)

        self.tech_toggle_button = self._utility_button("▶ 技术参数", self._toggle_technical_details)
        outer.addWidget(self.tech_toggle_button)

        self.tech_details_panel = QWidget()
        tech_layout = QVBoxLayout(self.tech_details_panel)
        tech_layout.setContentsMargins(0, 0, 0, 0)
        tech_layout.setSpacing(10)
        self.technical_realtime_label = QLabel("课中参数：未配置")
        self.technical_now_label = QLabel("课后参数：未配置")
        self.technical_cookie_label = QLabel("登录状态：尚未读取")
        for label in [self.technical_realtime_label, self.technical_now_label, self.technical_cookie_label]:
            label.setObjectName("techText")
            label.setWordWrap(True)
            tech_layout.addWidget(label)

        message_panel = QFrame()
        message_panel.setObjectName("statusCard")
        message_layout = QGridLayout(message_panel)
        message_layout.setContentsMargins(14, 14, 14, 14)
        message_layout.setHorizontalSpacing(10)
        message_layout.setVerticalSpacing(8)

        message_title = QLabel("群发文案配置")
        message_title.setObjectName("infoCardTitle")
        message_layout.addWidget(message_title, 0, 0, 1, 2)

        self.first_message_input = QPlainTextEdit()
        self.second_message_input = QPlainTextEdit()
        self.final_message_input = QPlainTextEdit()
        for editor in [self.first_message_input, self.second_message_input, self.final_message_input]:
            editor.setPlaceholderText("可自定义群发文案")
            editor.setMaximumHeight(72)
            editor.setMinimumHeight(72)
            editor.setMaximumWidth(440)

        message_layout.addWidget(QLabel("第一轮文案"), 1, 0)
        message_layout.addWidget(self.first_message_input, 1, 1)
        message_layout.addWidget(QLabel("第二轮文案"), 2, 0)
        message_layout.addWidget(self.second_message_input, 2, 1)
        message_layout.addWidget(QLabel("电话跟进文案"), 3, 0)
        message_layout.addWidget(self.final_message_input, 3, 1)
        tech_layout.addWidget(message_panel)
        self.tech_details_panel.setVisible(False)
        outer.addWidget(self.tech_details_panel)

        form_panel = QWidget()
        layout = QGridLayout(form_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        row = 0
        layout.addWidget(QLabel("浏览器"), row, 0)
        layout.addWidget(self.browser_combo, row, 1)
        layout.addWidget(QLabel("配置文件"), row, 2)
        layout.addWidget(self.profile_combo, row, 3, 1, 3)

        row += 1
        layout.addWidget(self.prefer_auto_cookie_checkbox, row, 0, 1, 2)
        layout.addWidget(QLabel("调试端口"), row, 2)
        layout.addWidget(self.debug_port_input, row, 3)

        row += 1
        layout.addWidget(QLabel("班级页地址"), row, 0)
        layout.addWidget(self.start_url_input, row, 1, 1, 5)

        row += 1
        layout.addWidget(QLabel("保存到"), row, 0)
        layout.addWidget(self.capture_target_combo, row, 1)

        row += 1
        layout.addWidget(QLabel("结果处理"), row, 0)
        layout.addWidget(self.delivery_mode_combo, row, 1)
        layout.addWidget(QLabel("机器人地址"), row, 2)
        layout.addWidget(self.dingtalk_webhook_input, row, 3, 1, 3)

        outer.addWidget(form_panel)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.launch_browser_button = self._utility_button("配置浏览器", self._launch_debug_browser)
        self.read_cookie_button = self._utility_button("更新登录状态", self._read_cookie_and_save)
        self.capture_payload_button = self._utility_button("记录当前班级设置", self._capture_export_payload)
        buttons.addWidget(self.launch_browser_button)
        buttons.addWidget(self.read_cookie_button)
        buttons.addWidget(self.capture_payload_button)
        buttons.addStretch(1)
        outer.addLayout(buttons)

        return group

    def _build_quick_group(self) -> QGroupBox:
        group = QGroupBox("课中执行")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.realtime_time_combo = QComboBox()
        for stage_key, label in REALTIME_STAGE_OPTIONS:
            self.realtime_time_combo.addItem(label, stage_key)
        self._set_combo_value_by_data(self.realtime_time_combo, "first")
        self.realtime_time_combo.currentTextChanged.connect(self._refresh_realtime_button_text)
        self._compact_field(self.realtime_time_combo)
        self.realtime_time_combo.setMaximumWidth(170)
        self.realtime_custom_time_combo = QComboBox()
        self.realtime_custom_time_combo.setEditable(True)
        self._compact_field(self.realtime_custom_time_combo)
        self.realtime_custom_time_combo.setMaximumWidth(120)
        self._refresh_quick_time_choices()

        section_hint = QLabel("上课时优先使用这里，快速生成当前时间点的执行名单。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 5)

        layout.addWidget(QLabel("执行动作"), 1, 0)
        layout.addWidget(self.realtime_time_combo, 1, 1)
        self.realtime_execute_button = self._primary_button("▶ 执行第一轮提醒", self._run_realtime)
        layout.addWidget(self.realtime_execute_button, 1, 2)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        action_grid.addWidget(self._secondary_button("查看完课情况", self._run_now), 0, 0)
        action_grid.addWidget(self._secondary_button("仅下载 CRM", self._run_download_only), 0, 1)
        action_grid.addWidget(self._secondary_button("打开输出目录", self._open_output_dir), 0, 2)
        action_grid.addWidget(self._secondary_button("测试当前配置", self._test_current_config), 1, 0)
        action_grid.addWidget(self._secondary_button("一键群发", self._import_current_panel_to_shift_pool), 1, 1)
        action_grid.setColumnStretch(2, 1)
        layout.addLayout(action_grid, 2, 0, 1, 4)
        return group

    def _build_schedule_group(self) -> QGroupBox:
        group = QGroupBox("自动课堂流程")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.first_enabled_checkbox = QCheckBox("启用")
        self.second_enabled_checkbox = QCheckBox("启用")
        self.final_enabled_checkbox = QCheckBox("启用")
        for checkbox in [self.first_enabled_checkbox, self.second_enabled_checkbox, self.final_enabled_checkbox]:
            checkbox.setChecked(True)
        self.schedule_one_click_checkbox = QCheckBox("自动一键群发（需手动点击发送）")
        self.schedule_one_click_checkbox.setChecked(False)

        self.first_time_input = QLineEdit("19:05")
        self.second_time_input = QLineEdit("19:20")
        self.final_time_input = QLineEdit("19:40")
        self._compact_field(self.first_time_input)
        self._compact_field(self.second_time_input)
        self._compact_field(self.final_time_input)
        self.first_time_input.setMaximumWidth(180)
        self.second_time_input.setMaximumWidth(180)
        self.final_time_input.setMaximumWidth(180)
        self.first_time_input.setPlaceholderText("留空表示不启用")
        self.second_time_input.setPlaceholderText("留空表示不启用")
        self.final_time_input.setPlaceholderText("留空表示不启用")
        self.schedule_status_label = QLabel(self._schedule_status_text)
        self.schedule_status_label.setObjectName("techText")

        layout.addWidget(QLabel("第一轮提醒"), 0, 0)
        layout.addWidget(self.first_enabled_checkbox, 0, 1)
        layout.addWidget(self.first_time_input, 0, 2)
        layout.addWidget(QLabel("第二轮提醒"), 1, 0)
        layout.addWidget(self.second_enabled_checkbox, 1, 1)
        layout.addWidget(self.second_time_input, 1, 2)
        layout.addWidget(QLabel("电话跟进"), 2, 0)
        layout.addWidget(self.final_enabled_checkbox, 2, 1)
        layout.addWidget(self.final_time_input, 2, 2)
        layout.addWidget(self.schedule_one_click_checkbox, 3, 0, 1, 3)
        layout.addWidget(self._primary_button("启动定时", self._start_schedule), 4, 0, 1, 2)
        layout.addWidget(self._utility_button("停止定时", self._stop_schedule), 4, 2)
        layout.addWidget(self.schedule_status_label, 5, 0, 1, 3)
        return group

    def _build_mode_info_card(self, title: str) -> dict[str, Any]:
        """Create one user-facing mode info card."""
        frame = QFrame()
        frame.setObjectName("infoCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(6)

        title_label = QLabel(title)
        title_label.setObjectName("infoCardTitle")
        class_label = QLabel("班级：未设置班级名称")
        course_label = QLabel("课程：未设置课程名称")
        time_label = QLabel("时间：未设置上课时间")
        for label in [class_label, course_label, time_label]:
            label.setObjectName("infoCardText")
            label.setWordWrap(True)

        layout.addWidget(title_label)
        layout.addWidget(class_label)
        layout.addWidget(course_label)
        layout.addWidget(time_label)
        return {
            "frame": frame,
            "class_label": class_label,
            "course_label": course_label,
            "time_label": time_label,
        }

    def _build_study_group(self) -> QGroupBox:
        """Build the after-class study panel and keep the log area inside it."""
        group = QGroupBox("课后完课")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        section_hint = QLabel("课后在这里导入跟进表、导出学情表，并维护老师备注表。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint)

        action_row = QGridLayout()
        action_row.setHorizontalSpacing(8)
        action_row.setVerticalSpacing(8)

        self.followup_import_button = self._secondary_button("导入跟进表", self._import_followup_csv)
        self.study_sheet_export_button = self._primary_button("导出学情表", self._export_study_sheet_report)
        self.teacher_notes_button = self._secondary_button("打开备注表", self._open_teacher_notes)

        action_row.addWidget(self.followup_import_button, 0, 0)
        action_row.addWidget(self.study_sheet_export_button, 0, 1)
        action_row.addWidget(self.teacher_notes_button, 1, 0)
        action_row.setColumnStretch(2, 1)
        layout.addLayout(action_row)

        self.study_sheet_status_label = QLabel("课后学情：尚未导入跟进表")
        self.study_sheet_status_label.setObjectName("techText")
        self.study_sheet_status_label.setWordWrap(True)
        layout.addWidget(self.study_sheet_status_label)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(220)
        self.log_view.setMaximumHeight(320)
        layout.addWidget(self.log_view)
        return group

    def _build_log_group(self) -> QGroupBox:
        group = QGroupBox("运行日志")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        status_frame = QFrame()
        status_frame.setObjectName("statusCard")
        status_layout = QVBoxLayout(status_frame)
        status_layout.setContentsMargins(14, 14, 14, 14)
        status_layout.setSpacing(6)
        self.setup_summary_label = QLabel("准备状态：待检查")
        self.setup_detail_label = QLabel("")
        self.setup_detail_label.setWordWrap(True)
        self.setup_detail_label.setObjectName("techText")
        status_layout.addWidget(self.setup_summary_label)
        status_layout.addWidget(self.setup_detail_label)

        layout.addWidget(status_frame)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(260)
        self.log_view.setMaximumHeight(420)
        layout.addWidget(self.log_view)
        return group

    def _apply_styles(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setFont(QFont("Microsoft YaHei UI", 11))

        self.setStyleSheet(
            """
            QMainWindow {
                background: #f5f5f7;
                color: #111111;
            }
            QWidget#pageRoot, QWidget#scrollContent, QScrollArea {
                background: #f5f5f7;
                color: #111111;
            }
            QLabel, QCheckBox {
                background: transparent;
                color: #111111;
            }
            QLabel#hintText {
                color: #6e6e73;
                font-size: 13px;
            }
            QGroupBox {
                border: 1px solid #e5e7eb;
                border-radius: 22px;
                background: #ffffff;
                margin-top: 12px;
                font-weight: 600;
                font-size: 16px;
                padding-top: 12px;
            }
            QGroupBox#primaryPanel {
                border: 1px solid #cfe0ff;
                background: #ffffff;
            }
            QGroupBox#secondaryPanel {
                border: 1px solid #d9e3ef;
                background: #ffffff;
            }
            QGroupBox#tertiaryPanel, QGroupBox#softPanel {
                border: 1px solid #e5e7eb;
                background: #fbfbfd;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 18px;
                padding: 0 8px;
            }
            QLineEdit, QComboBox, QPlainTextEdit {
                border: 1px solid #d6d9de;
                border-radius: 10px;
                background: #ffffff;
                padding: 6px 10px;
                selection-background-color: #0071e3;
            }
            QLineEdit, QComboBox {
                min-height: 32px;
                max-height: 34px;
            }
            QPlainTextEdit {
                background: #fbfbfd;
            }
            QFrame#statusCard {
                border: 1px solid #e5e7eb;
                border-radius: 16px;
                background: #ffffff;
            }
            QFrame#infoCard {
                border: 1px solid #e5e7eb;
                border-radius: 14px;
                background: #fafafc;
            }
            QLabel#infoCardTitle {
                font-size: 14px;
                font-weight: 700;
            }
            QLabel#infoCardText {
                font-size: 14px;
                color: #374151;
            }
            QLabel#techText {
                color: #6e6e73;
                font-size: 12px;
            }
            QPushButton {
                border-radius: 10px;
                min-height: 38px;
                max-height: 42px;
                padding: 6px 14px;
                border: 1px solid #d6d9de;
                background: #ffffff;
                font-size: 14px;
            }
            QPushButton:hover {
                background: #f5f7fb;
            }
            QPushButton[role="primary"] {
                background: #0071e3;
                border: 1px solid #0071e3;
                color: #ffffff;
            }
            QPushButton[role="primary"]:hover {
                background: #005ec0;
            }
            QPushButton[role="secondary"] {
                background: #eef1f5;
                border: 1px solid #e0e5ec;
                color: #1f2937;
            }
            QPushButton[role="secondary"]:hover {
                background: #e6ebf2;
            }
            QPushButton[role="utility"] {
                background: transparent;
                border: 1px solid #d6d9de;
                color: #4b5563;
                font-size: 13px;
                min-height: 32px;
                max-height: 34px;
            }
            QPushButton[role="utility"]:hover {
                background: #f8fafc;
            }
            QPushButton[role="danger"] {
                background: #e5484d;
                border: 1px solid #e5484d;
                color: #ffffff;
                min-height: 32px;
                max-height: 34px;
            }
            QPushButton[role="danger"]:hover {
                background: #cf3f45;
            }
            QPushButton[role="tab"] {
                border: 1px solid transparent;
                border-radius: 14px;
                min-height: 30px;
                padding: 6px 14px;
                background: rgba(255, 255, 255, 0.72);
                color: #6e6e73;
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton[role="tab"][active="true"] {
                color: #111111;
                border: 1px solid #cfe0ff;
                background: #ffffff;
            }
            QPushButton[role="tab"]:hover {
                background: #ffffff;
                color: #111111;
            }
            """
        )

        self.hero_title.setStyleSheet("font-size: 26px; font-weight: 700;")
        self.hero_subtitle.setStyleSheet("color: #6e6e73; font-size: 13px;")

    def _primary_button(self, text: str, callback) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("role", "primary")
        button.setMinimumWidth(180)
        button.setMaximumWidth(240)
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(callback)
        return button

    def _secondary_button(self, text: str, callback) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("role", "secondary")
        button.setMinimumHeight(32)
        button.setMaximumHeight(34)
        button.setMaximumWidth(170)
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(callback)
        return button

    def _utility_button(self, text: str, callback) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("role", "utility")
        button.setMinimumHeight(32)
        button.setMaximumHeight(34)
        button.setMaximumWidth(170)
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(callback)
        return button

    def _compact_field(self, widget: QWidget) -> QWidget:
        """Force desktop-sized input controls."""
        widget.setFixedHeight(32)
        return widget

    def _append_log(self, message: str) -> None:
        self.log_view.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {message}")

    def _refresh_realtime_button_text(self) -> None:
        """Update the main realtime action label based on the selected time."""
        if hasattr(self, "realtime_execute_button"):
            label = self.realtime_time_combo.currentText().strip() or "第一轮提醒"
            self.realtime_execute_button.setText(f"▶ 执行{label}")

    def _refresh_schedule_preview_text(self) -> None:
        """Keep the schedule flow preview aligned with the entered times."""
        return

    def _toggle_technical_details(self) -> None:
        """Show or hide the technical parameter section."""
        visible = self.tech_details_panel.isVisible()
        self.tech_details_panel.setVisible(not visible)
        self.tech_toggle_button.setText("▼ 技术参数" if not visible else "▶ 技术参数")

    def _toggle_study_details(self) -> None:
        """Show or hide the after-class study parameter section."""
        visible = self.study_details_panel.isVisible()
        self.study_details_panel.setVisible(not visible)
        self.study_toggle_button.setText("▼ 学情参数配置" if not visible else "▶ 学情参数配置")

    def _serialize_class_term_anchors(self) -> str:
        """Convert configured anchor students into editor text."""
        study_config = self.config.get("study_sheet", {})
        if not isinstance(study_config, dict):
            return ""

        anchor_items = study_config.get("class_term_anchors", [])
        if not isinstance(anchor_items, list):
            return ""

        lines: list[str] = []
        for item in anchor_items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label", "")).strip()
            student_ids = item.get("student_ids") or item.get("student_id") or []
            if not isinstance(student_ids, list):
                student_ids = [student_ids]
            clean_ids = [str(value).strip() for value in student_ids if str(value).strip()]
            if label and clean_ids:
                lines.append(f"{label} = {', '.join(clean_ids)}")
        return "\n".join(lines)

    def _parse_class_term_anchors_text(self) -> list[dict[str, Any]]:
        """Parse one-line anchor config text into study sheet config entries."""
        lines = self.study_anchor_editor.toPlainText().splitlines()
        anchor_items: list[dict[str, Any]] = []
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            label_part, ids_part = line.split("=", 1)
            label = label_part.strip()
            student_ids = [value.strip() for value in ids_part.split(",") if value.strip()]
            if not label or not student_ids:
                continue
            anchor_items.append({"label": label, "student_ids": student_ids})
        return anchor_items

    def _select_tab(self, tab_name: str) -> None:
        """Switch the top tab highlight and scroll to the related section."""
        self._apply_active_tab(tab_name)
        target_map = {
            "realtime": self.quick_group,
            "schedule": self.schedule_group,
            "config": self.login_group,
        }
        target = target_map.get(tab_name)
        if target is not None:
            self.scroll_area.ensureWidgetVisible(target, 0, 24)

    def _apply_active_tab(self, tab_name: str) -> None:
        """Apply active state styling to the top tab bar."""
        self.active_tab_name = tab_name
        for name, button in self.tab_buttons.items():
            button.setProperty("active", "true" if name == tab_name else "false")
            style = button.style()
            style.unpolish(button)
            style.polish(button)

    def _set_combo_value(self, combo: QComboBox, value: str) -> None:
        index = combo.findText(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _set_combo_value_by_data(self, combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _get_selected_realtime_stage(self) -> str:
        """Return the selected teacher-facing realtime stage."""
        stage = self.realtime_time_combo.currentData()
        if isinstance(stage, str) and stage:
            return stage
        return "first"

    def _refresh_quick_time_choices(self) -> None:
        """Refresh the quick realtime time picker while preserving the current value."""
        if not hasattr(self, "realtime_custom_time_combo"):
            return

        current_text = self._normalize_time_text(self.realtime_custom_time_combo.currentText())
        choices = ["当前时间"]
        seen: set[str] = {"当前时间"}
        schedule_times = [
            self._normalize_time_text(self.first_time_input.text()) if hasattr(self, "first_time_input") else "",
            self._normalize_time_text(self.second_time_input.text()) if hasattr(self, "second_time_input") else "",
            self._normalize_time_text(self.final_time_input.text()) if hasattr(self, "final_time_input") else "",
        ]
        for value in schedule_times + REALTIME_TIME_CHOICES:
            if not value or value in seen:
                continue
            choices.append(value)
            seen.add(value)

        self.realtime_custom_time_combo.blockSignals(True)
        self.realtime_custom_time_combo.clear()
        self.realtime_custom_time_combo.addItems(choices)
        self.realtime_custom_time_combo.setCurrentText(current_text or "当前时间")
        self.realtime_custom_time_combo.blockSignals(False)

    def _normalize_time_text(self, value: str) -> str:
        """Normalize teacher-entered times like 1:09 to 01:09."""
        text = str(value).strip()
        if not text:
            return ""
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
        if not match:
            return text
        hour = int(match.group(1))
        minute = int(match.group(2))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
        return text

    def _get_selected_realtime_time_point(self, stage: str | None = None) -> str:
        """Return the realtime time chosen in the quick area."""
        selected_stage = stage or self._get_selected_realtime_stage()
        selected_text = ""
        if hasattr(self, "realtime_custom_time_combo"):
            selected_text = self._normalize_time_text(self.realtime_custom_time_combo.currentText())

        if not selected_text or selected_text == "当前时间":
            return time.strftime("%H:%M")
        if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", selected_text):
            return selected_text
        return self._resolve_stage_to_time_point(selected_stage)

    def _persist_runtime_realtime_time_config(self, stage: str, time_point: str) -> None:
        """Persist the selected stage message/target config to the actual runtime time."""
        secrets = self._load_or_create_secrets()
        execution_panel_config = _ensure_mapping(secrets, "execution_panel")
        time_configs = _ensure_mapping(execution_panel_config, "time_configs")

        default_time_point = STAGE_MESSAGE_TIME_POINTS.get(stage, "19:05")
        default_time_config = _ensure_mapping(time_configs, default_time_point)
        if "target_sheet" not in default_time_config:
            default_time_config["target_sheet"] = "phone_followup_19_40" if stage == "final" else "unattended"
        if "audience" not in default_time_config:
            default_time_config["audience"] = "电话跟进学生" if stage == "final" else "未到课学生"

        stage_messages = {
            "first": self.first_message_input.toPlainText().strip(),
            "second": self.second_message_input.toPlainText().strip(),
            "final": self.final_message_input.toPlainText().strip(),
        }
        default_time_config["message"] = stage_messages.get(stage, "")

        runtime_time_config = _ensure_mapping(time_configs, time_point)
        runtime_time_config["target_sheet"] = default_time_config.get("target_sheet", "unattended")
        runtime_time_config["audience"] = default_time_config.get("audience", "未到课学生")
        runtime_time_config["message"] = default_time_config.get("message", "")

        save_yaml_mapping(self.secrets_path, secrets)

    def _resolve_stage_to_time_point(self, stage: str) -> str:
        """Map a teacher-facing stage to the backend realtime checkpoint."""
        default_aliases = {"first": "19:05", "second": "19:20", "final": "19:40"}
        schedule_value_map = {
            "first": self.first_time_input.text().strip()
            if hasattr(self, "first_time_input") and self.first_enabled_checkbox.isChecked()
            else "",
            "second": self.second_time_input.text().strip()
            if hasattr(self, "second_time_input") and self.second_enabled_checkbox.isChecked()
            else "",
            "final": self.final_time_input.text().strip()
            if hasattr(self, "final_time_input") and self.final_enabled_checkbox.isChecked()
            else "",
        }

        trigger_time = schedule_value_map.get(stage, "")
        if trigger_time:
            return trigger_time
        return default_aliases.get(stage, "19:05")

    def _load_state_from_config(self) -> None:
        crm_config = self.config.get("crm", {})
        if not isinstance(crm_config, dict):
            crm_config = {}

        browser_cookie = crm_config.get("browser_cookie", {})
        if isinstance(browser_cookie, dict):
            self._set_combo_value(self.browser_combo, str(browser_cookie.get("browser", "chrome")))
            self.prefer_auto_cookie_checkbox.setChecked(bool(browser_cookie.get("enabled", True)))
            saved_profile = str(browser_cookie.get("profile", "Default")).strip() or "Default"
            self._refresh_profiles(preferred_profile=saved_profile)
            self.debug_port_input.setText(
                str(
                    browser_cookie.get(
                        "remote_debugging_port",
                        browser_cookie.get("debug_port", 9222),
                    )
                )
            )
            self.start_url_input.setText(str(browser_cookie.get("start_url", DEFAULT_START_URL)) or DEFAULT_START_URL)

        execution_panel_config = self.config.get("execution_panel", {})
        if not isinstance(execution_panel_config, dict):
            execution_panel_config = {}
        dingtalk_config = self.config.get("dingtalk", {})
        if not isinstance(dingtalk_config, dict):
            dingtalk_config = {}

        auto_open = bool(execution_panel_config.get("auto_open", True))
        dingtalk_enabled = bool(dingtalk_config.get("enabled", False))
        delivery_label = "本地打开"
        for option_label, option_config in DELIVERY_MODE_OPTIONS.items():
            if (
                bool(option_config["auto_open"]) == auto_open
                and bool(option_config["dingtalk_enabled"]) == dingtalk_enabled
            ):
                delivery_label = option_label
                break
        self._set_combo_value(self.delivery_mode_combo, delivery_label)
        self.dingtalk_webhook_input.setText(str(dingtalk_config.get("webhook", "")).strip())

        schedule_config = self.config.get("schedule", {})
        if isinstance(schedule_config, dict):
            stage_times = schedule_config.get("ui_stage_times", {})
            if isinstance(stage_times, dict):
                self.first_time_input.setText(str(stage_times.get("first", self.first_time_input.text())).strip())
                self.second_time_input.setText(str(stage_times.get("second", self.second_time_input.text())).strip())
                self.final_time_input.setText(str(stage_times.get("final", self.final_time_input.text())).strip())

            stage_enabled = schedule_config.get("ui_stage_enabled", {})
            if isinstance(stage_enabled, dict):
                self.first_enabled_checkbox.setChecked(bool(stage_enabled.get("first", True)))
                self.second_enabled_checkbox.setChecked(bool(stage_enabled.get("second", True)))
                self.final_enabled_checkbox.setChecked(bool(stage_enabled.get("final", True)))
            self.schedule_one_click_checkbox.setChecked(bool(schedule_config.get("ui_one_click_send", False)))

        self.first_message_input.setPlainText(_get_stage_message_from_config(self.config, "first"))
        self.second_message_input.setPlainText(_get_stage_message_from_config(self.config, "second"))
        self.final_message_input.setPlainText(_get_stage_message_from_config(self.config, "final"))
        self._refresh_quick_time_choices()
        if hasattr(self, "study_anchor_editor"):
            self.study_anchor_editor.setPlainText(self._serialize_class_term_anchors())

    def _refresh_profiles(self, preferred_profile: str | None = None) -> None:
        browser = self.browser_combo.currentText().strip() or "chrome"
        current_profile = preferred_profile or (self.profile_combo.currentText().strip() or "Default")
        self.profile_combo.clear()
        try:
            profiles = list_browser_profiles(browser)
        except Exception as exc:
            profiles = ["Default"]
            self._append_log(f"读取浏览器配置文件失败：{exc}")

        if not profiles:
            profiles = ["Default"]
        self.profile_combo.addItems(profiles)
        selected_profile = current_profile if current_profile in profiles else profiles[0]
        self._set_combo_value(self.profile_combo, selected_profile)
        self._append_log(f"已读取 {browser} 配置文件列表")

    def _refresh_status(self) -> None:
        realtime_summary = _summarize_payload(self.config, "realtime", "课中参数")
        now_summary = _summarize_payload(self.config, "now", "课后参数")
        self.realtime_summary_label.setText(realtime_summary)
        self.now_summary_label.setText(now_summary)
        self.technical_realtime_label.setText(realtime_summary)
        self.technical_now_label.setText(now_summary)

        crm_config = self.config.get("crm", {})
        browser_cookie = crm_config.get("browser_cookie", {}) if isinstance(crm_config, dict) else {}
        start_url = str(browser_cookie.get("start_url", "")).strip() if isinstance(browser_cookie, dict) else ""
        cookie_value = str(crm_config.get("cookie", "")).strip() if isinstance(crm_config, dict) else ""
        mode_overrides = crm_config.get("mode_payload_overrides", {}) if isinstance(crm_config, dict) else {}
        cookie_text = "登录状态：已准备" if cookie_value else "登录状态：尚未读取"
        self.cookie_status_label.setText(cookie_text)
        self.technical_cookie_label.setText(cookie_text)

        realtime_user = _build_user_mode_summary(self.config, "realtime")
        now_user = _build_user_mode_summary(self.config, "now")
        self.realtime_info_card["class_label"].setText(f"班级：{realtime_user['class_name']}")
        self.realtime_info_card["course_label"].setText(f"课程：{realtime_user['course_name']}")
        self.realtime_info_card["time_label"].setText(f"时间：{realtime_user['class_time']}")
        self.now_info_card["class_label"].setText(f"班级：{now_user['class_name']}")
        self.now_info_card["course_label"].setText(f"课程：{now_user['course_name']}")
        self.now_info_card["time_label"].setText(f"时间：{now_user['class_time']}")

        lines = [
            f"敏感配置：{'已找到' if self.secrets_path.exists() else '未找到'}",
            f"登录状态：{'已准备' if cookie_value else '未准备'}",
            f"课中参数：{'已准备' if isinstance(mode_overrides.get('realtime'), dict) else '未准备'}",
            f"课后参数：{'已准备' if isinstance(mode_overrides.get('now'), dict) else '未准备'}",
            f"班级页：{'已记录' if start_url else '未记录'}",
            f"输出目录：{'可写' if self.paths['output_dir'].exists() else '不可写'}",
        ]
        ready_count = sum(
            1
            for line in lines
            if any(token in line for token in ["已找到", "已准备", "已记录", "可写"])
        )
        self.setup_summary_label.setText(f"准备状态：{ready_count}/{len(lines)} 已就绪")
        self.setup_detail_label.setText("\n".join(lines))

    def _set_background_busy(self, busy: bool, message: str | None = None) -> None:
        """Reflect long-running UI tasks without freezing the window."""
        self._background_busy = busy
        for button in [
            getattr(self, "read_cookie_button", None),
            getattr(self, "capture_payload_button", None),
            getattr(self, "launch_browser_button", None),
            getattr(self, "followup_import_button", None),
            getattr(self, "study_sheet_export_button", None),
            getattr(self, "teacher_notes_button", None),
            getattr(self, "export_study_report_button", None),
        ]:
            if isinstance(button, QPushButton):
                if button is getattr(self, "capture_payload_button", None) and self._payload_capture_running:
                    button.setDisabled(False)
                    continue
                button.setDisabled(busy)
        if busy and message:
            self.schedule_status_label.setText(message)
        elif not busy:
            self.schedule_status_label.setText(self._schedule_status_text)

    def _set_capture_button_mode(self, capturing: bool) -> None:
        button = getattr(self, "capture_payload_button", None)
        if not isinstance(button, QPushButton):
            return

        button.setProperty("role", "danger" if capturing else "utility")
        button.setText("中止同步" if capturing else "同步当前班级")
        button.setDisabled(False)
        style = button.style()
        style.unpolish(button)
        style.polish(button)

    def _run_background_task(
        self,
        *,
        task,
        success_callback,
        error_title: str,
        busy_message: str,
    ) -> None:
        """Run one blocking action in a worker thread and keep the UI responsive."""
        if self._background_busy:
            QMessageBox.information(self, "处理中", "当前还有一个操作正在进行，请稍等。")
            return

        self._set_background_busy(True, busy_message)
        self._background_error_title = error_title
        thread = QThread(self)
        worker = _BackgroundWorker(task)
        worker.moveToThread(thread)

        worker.finished.connect(success_callback)
        worker.failed.connect(self._handle_background_task_failure)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.started.connect(worker.run)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._finalize_background_task)
        thread.finished.connect(thread.deleteLater)
        self._active_threads.append(thread)
        self._active_workers[thread] = worker
        thread.start()

    @Slot(str)
    def _handle_background_task_failure(self, message: str) -> None:
        """Show background task errors from the UI thread."""
        QMessageBox.critical(self, self._background_error_title, message)

    @Slot()
    def _finalize_background_task(self) -> None:
        """Clean up one finished worker thread without blocking the UI thread."""
        thread = self.sender()
        self._set_background_busy(False)
        if self._payload_capture_running or self._payload_capture_cancel_requested:
            self._payload_capture_running = False
            self._payload_capture_cancel_requested = False
            self._set_capture_button_mode(False)
        if isinstance(thread, QThread) and thread in self._active_threads:
            self._active_threads.remove(thread)
            self._active_workers.pop(thread, None)

    def _save_ui_preferences(self) -> None:
        """Persist browser and schedule preferences without touching business payloads."""
        secrets = self._load_or_create_secrets()
        crm_config = _ensure_mapping(secrets, "crm")
        browser_cookie = _ensure_mapping(crm_config, "browser_cookie")
        browser_cookie["enabled"] = self.prefer_auto_cookie_checkbox.isChecked()
        browser_cookie["browser"] = self.browser_combo.currentText().strip() or "chrome"
        browser_cookie["profile"] = self.profile_combo.currentText().strip() or "Default"
        browser_cookie["remote_debugging_port"] = int(self.debug_port_input.text().strip() or "9222")
        browser_cookie["debug_port"] = browser_cookie["remote_debugging_port"]
        browser_cookie["start_url"] = self.start_url_input.text().strip() or DEFAULT_START_URL
        browser_cookie["domain_name"] = "crm.codemao.cn"
        browser_cookie["fallback_domain_name"] = "codemao.cn"

        schedule_config = _ensure_mapping(secrets, "schedule")
        schedule_config["ui_stage_times"] = {
            "first": self.first_time_input.text().strip(),
            "second": self.second_time_input.text().strip(),
            "final": self.final_time_input.text().strip(),
        }
        schedule_config["ui_stage_enabled"] = {
            "first": self.first_enabled_checkbox.isChecked(),
            "second": self.second_enabled_checkbox.isChecked(),
            "final": self.final_enabled_checkbox.isChecked(),
        }
        schedule_config["ui_one_click_send"] = self.schedule_one_click_checkbox.isChecked()

        selected_delivery_mode = self.delivery_mode_combo.currentText().strip() or "本地打开"
        delivery_config = DELIVERY_MODE_OPTIONS.get(selected_delivery_mode, DELIVERY_MODE_OPTIONS["本地打开"])

        execution_panel_config = _ensure_mapping(secrets, "execution_panel")
        execution_panel_config["auto_open"] = bool(delivery_config["auto_open"])
        time_configs = _ensure_mapping(execution_panel_config, "time_configs")
        stage_messages = {
            "first": self.first_message_input.toPlainText().strip(),
            "second": self.second_message_input.toPlainText().strip(),
            "final": self.final_message_input.toPlainText().strip(),
        }
        for stage, message in stage_messages.items():
            default_time_point = STAGE_MESSAGE_TIME_POINTS[stage]
            default_time_config = _ensure_mapping(time_configs, default_time_point)
            if "target_sheet" not in default_time_config:
                default_time_config["target_sheet"] = "phone_followup_19_40" if stage == "final" else "unattended"
            if "audience" not in default_time_config:
                default_time_config["audience"] = "电话跟进学生" if stage == "final" else "未到课学生"
            default_time_config["message"] = message

            actual_time_point = self._resolve_stage_to_time_point(stage)
            actual_time_config = _ensure_mapping(time_configs, actual_time_point)
            for field_name in ["target_sheet", "audience"]:
                if field_name in default_time_config:
                    actual_time_config[field_name] = default_time_config[field_name]
            actual_time_config["message"] = message

        dingtalk_config = _ensure_mapping(secrets, "dingtalk")
        dingtalk_config["enabled"] = bool(delivery_config["dingtalk_enabled"])
        dingtalk_config["webhook"] = self.dingtalk_webhook_input.text().strip()
        if "keyword" not in dingtalk_config:
            dingtalk_config["keyword"] = "classflow"
        if "timeout_seconds" not in dingtalk_config:
            dingtalk_config["timeout_seconds"] = 10
        notify_modes = _ensure_mapping(dingtalk_config, "notify_modes")
        notify_modes["realtime"] = True
        notify_modes["t1"] = True

        study_sheet_config = _ensure_mapping(secrets, "study_sheet")
        study_sheet_config["class_term_anchors"] = self._parse_class_term_anchors_text()

        save_yaml_mapping(self.secrets_path, secrets)

    def _load_or_create_secrets(self) -> dict[str, Any]:
        if self.secrets_path.exists():
            return load_yaml_mapping(self.secrets_path)
        return {"crm": {}}

    def _refresh_from_disk(self) -> None:
        self.config = load_config(self.config_path)
        self._load_state_from_config()
        self._refresh_status()
        self._append_log("已从磁盘刷新配置。")

    def _run_command(
        self,
        cli_args: list[str],
        panel_mode: str,
        time_point: str | None = None,
        *,
        auto_run_one_click: bool = False,
    ) -> Path | None:
        self._save_ui_preferences()
        self.config = load_config(self.config_path)
        command = build_runtime_command(["-m", "src.main", *cli_args])
        self._append_log(f"执行命令：{' '.join(command)}")

        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(self.project_root),
            env={**os.environ, "CLASSFLOW_AGENT_SUPPRESS_AUTO_OPEN": "1"},
        )

        output_lines: list[str] = []
        assert process.stdout is not None
        for line in process.stdout:
            cleaned = line.rstrip()
            output_lines.append(cleaned)
            if cleaned:
                self._append_log(cleaned)
            QApplication.processEvents()

        exit_code = process.wait()
        if exit_code != 0:
            message = _build_user_facing_command_error(output_lines, exit_code)
            raise RuntimeError(message)

        panel_path = _find_latest_panel(self.paths["output_dir"], panel_mode, time_point)
        should_open_local = bool(self.config.get("execution_panel", {}).get("auto_open", False))
        if panel_path is not None and auto_run_one_click:
            self._run_one_click_send_for_panel(panel_path)
        elif panel_path is not None and should_open_local:
            self._show_panel_preview(
                panel_path,
                panel_mode=panel_mode,
                time_point=time_point,
                auto_run_one_click=auto_run_one_click,
            )
        return panel_path

    def _collect_cookie_task_result(
        self,
        *,
        browser: str,
        profile: str,
        port: int,
        prefer_auto_cookie: bool,
        start_url: str,
    ) -> dict[str, Any]:
        """Read and save cookie data without touching Qt widgets from the worker thread."""
        domains = ["codecamp-crm.codemao.cn", "crm.codemao.cn", "codemao.cn"]

        cookie_header = ""
        local_error: Exception | None = None
        debug_error: Exception | None = None
        logs: list[str] = []
        debug_browser_ready = False

        try:
            debug_browser_ready = wait_for_debug_port(port, timeout_seconds=1)
        except Exception:
            debug_browser_ready = False

        if debug_browser_ready or prefer_auto_cookie:
            try:
                cookie_header = load_cookie_header_from_debug_port(domains, port=port)
                if cookie_header:
                    logs.append("已通过调试浏览器读取登录态。")
            except Exception as exc:
                debug_error = exc
                logs.append(f"调试浏览器读取登录态失败：{exc}")

            if debug_browser_ready and not cookie_header:
                raise RuntimeError(_build_cookie_read_failure_message(None, debug_error))

            if prefer_auto_cookie and not debug_browser_ready and not cookie_header:
                raise RuntimeError(_build_cookie_read_failure_message(None, debug_error))

        if not cookie_header:
            try:
                cookie_header = load_cookie_header(browser, domains, profile=profile)
                if cookie_header:
                    logs.append(f"已从本地 {browser} 配置文件读取登录态。")
            except Exception as exc:
                local_error = exc
                logs.append(f"本地浏览器读取登录态失败：{exc}")

        if not cookie_header and local_error is not None and _is_cookie_decryption_error(local_error):
            try:
                cookie_header = load_cookie_header_from_debug_port(domains, port=port)
                if cookie_header:
                    logs.append("已通过调试浏览器读取登录态。")
            except Exception as exc:
                debug_error = exc
                logs.append(f"调试浏览器读取登录态失败：{exc}")

        if not cookie_header:
            raise RuntimeError(_build_cookie_read_failure_message(local_error, debug_error))

        secrets = self._load_or_create_secrets()
        crm_config = _ensure_mapping(secrets, "crm")
        crm_config["cookie"] = cookie_header

        browser_cookie = _ensure_mapping(crm_config, "browser_cookie")
        browser_cookie["enabled"] = prefer_auto_cookie
        browser_cookie["browser"] = browser
        browser_cookie["profile"] = profile
        browser_cookie["remote_debugging_port"] = port
        browser_cookie["debug_port"] = port
        browser_cookie["start_url"] = start_url or DEFAULT_START_URL

        save_yaml_mapping(self.secrets_path, secrets)
        return {
            "cookie_length": len(cookie_header),
            "logs": logs,
        }

    def _handle_cookie_task_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        for message in payload.get("logs", []):
            self._append_log(str(message))
        self.cookie_status_label.setText(f"登录状态：已保存，长度 {payload.get('cookie_length', 0)}")
        self._refresh_from_disk()
        self._append_log("登录状态更新完成。")

    def _read_cookie_and_save(self) -> None:
        browser = self.browser_combo.currentText().strip()
        profile = self.profile_combo.currentText().strip() or "Default"
        port = int(self.debug_port_input.text().strip() or "9222")
        prefer_auto_cookie = self.prefer_auto_cookie_checkbox.isChecked()
        start_url = self.start_url_input.text().strip() or DEFAULT_START_URL
        self._append_log("开始更新登录状态。")
        self._run_background_task(
            task=lambda: self._collect_cookie_task_result(
                browser=browser,
                profile=profile,
                port=port,
                prefer_auto_cookie=prefer_auto_cookie,
                start_url=start_url,
            ),
            success_callback=self._handle_cookie_task_success,
            error_title="读取登录态失败",
            busy_message="正在更新登录状态，请稍候…",
        )

    def _collect_payload_capture_result(
        self,
        *,
        port: int,
        mode: str,
        browser: str,
        profile: str,
    ) -> dict[str, Any]:
        """Capture export payload in the background and persist it."""
        domains = ["codecamp-crm.codemao.cn", "crm.codemao.cn", "codemao.cn"]

        context = capture_export_context_from_debug_port(
            domains,
            port=port,
            timeout_seconds=90,
            cancel_check=lambda: self._payload_capture_cancel_requested,
        )
        cookie_header = load_cookie_header_from_debug_port(domains, port=port)
        if not cookie_header:
            raise RuntimeError("????????????????????? CRM ?????????")


        secrets = self._load_or_create_secrets()
        crm_config = _ensure_mapping(secrets, "crm")
        crm_config["cookie"] = cookie_header
        mode_payloads = _ensure_mapping(crm_config, "mode_payload_overrides")
        mode_payloads[mode] = context["payload"]
        ui_display = _ensure_mapping(crm_config, "ui_display")

        class_page_title = str(context.get("class_page_title", "")).strip()
        display_summary = _build_ui_display_from_class_page_title(self.config, mode, class_page_title)
        if display_summary:
            ui_display[mode] = display_summary

        browser_cookie = _ensure_mapping(crm_config, "browser_cookie")
        browser_cookie["browser"] = browser
        browser_cookie["profile"] = profile
        browser_cookie["remote_debugging_port"] = port
        browser_cookie["debug_port"] = port
        page_url = str(context.get("page_url", "")).strip()
        if page_url:
            browser_cookie["start_url"] = page_url

        save_yaml_mapping(self.secrets_path, secrets)
        return {
            "mode": mode,
            "page_url": page_url,
            "class_page_title": class_page_title,
            "cookie_length": len(cookie_header),
        }

    def _handle_payload_capture_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        page_url = str(payload.get("page_url", "")).strip()
        mode = str(payload.get("mode", "")).strip()
        if page_url:
            self.start_url_input.setText(page_url)
            self._append_log(f"已自动更新班级页地址：{page_url}")
        if mode:
            self._append_log(f"已抓取并保存 {mode} 导出参数。")
        cookie_length = int(payload.get("cookie_length", 0) or 0)
        if cookie_length:
            self._append_log(f"???????????? {cookie_length}?")
        self._refresh_from_disk()
        self._append_log("班级设置记录完成。")
        QMessageBox.information(self, "抓取成功", "已保存当前导出参数，并自动记录班级页地址。")

    def _capture_export_payload(self) -> None:
        if self._payload_capture_running:
            self._payload_capture_cancel_requested = True
            self._append_log("已请求中止同步当前班级。")
            self.schedule_status_label.setText("正在中止同步当前班级，请稍候…")
            return

        port = int(self.debug_port_input.text().strip() or "9222")
        mode = PAYLOAD_TARGETS[self.capture_target_combo.currentText().strip()]
        browser = self.browser_combo.currentText().strip() or "chrome"
        profile = self.profile_combo.currentText().strip() or "Default"
        self._payload_capture_running = True
        self._payload_capture_cancel_requested = False
        self._set_capture_button_mode(True)
        self._append_log("等待页面触发导出，请回到调试浏览器点击一次导出。")
        self._run_background_task(
            task=lambda: self._collect_payload_capture_result(
                port=port,
                mode=mode,
                browser=browser,
                profile=profile,
            ),
            success_callback=self._handle_payload_capture_success,
            error_title="抓取失败",
            busy_message="正在等待导出请求，请在浏览器里点一次导出…",
        )

    def _launch_debug_browser(self) -> None:
        try:
            browser = self.browser_combo.currentText().strip()
            profile = self.profile_combo.currentText().strip() or "Default"
            port = int(self.debug_port_input.text().strip() or "9222")
            start_url = self.start_url_input.text().strip() or DEFAULT_START_URL
            self._save_ui_preferences()
            launch_browser_remote_debugging(browser=browser, profile=profile, port=port, start_url=start_url)
            if not wait_for_debug_port(port, timeout_seconds=10):
                raise RuntimeError("调试浏览器已启动，但调试端口未连接成功。")
            self._append_log(f"已启动调试浏览器：{browser} / {profile}")
        except Exception as exc:
            QMessageBox.critical(self, "启动失败", f"{exc}\n\n{traceback.format_exc()}")

    def _run_realtime(self, *, auto_run_one_click: bool = False) -> Path | None:
        try:
            stage = self._get_selected_realtime_stage()
            time_point = self._resolve_stage_to_time_point(stage)
            return self._run_command(
                ["realtime", time_point],
                "realtime",
                time_point,
                auto_run_one_click=auto_run_one_click,
            )
        except Exception as exc:
            QMessageBox.critical(self, "执行失败", str(exc))
            return None

    def _run_download_only(self) -> None:
        try:
            stage = self._get_selected_realtime_stage()
            time_point = self._resolve_stage_to_time_point(stage)
            self._run_command(["--download-only", "realtime", time_point], "realtime", None)
        except Exception as exc:
            QMessageBox.critical(self, "执行失败", str(exc))

    def _run_now(self) -> None:
        try:
            self._run_command(["now"], "t1", None)
        except Exception as exc:
            QMessageBox.critical(self, "执行失败", str(exc))

    def _select_followup_teacher_name(self, csv_path: Path) -> str | None:
        """Ask the user which teacher to filter when importing one follow-up CSV."""
        teacher_names = list_followup_teacher_names(csv_path)
        if not teacher_names:
            return None
        if len(teacher_names) == 1:
            return teacher_names[0]

        teacher_name, ok = QInputDialog.getItem(
            self,
            "选择老师",
            "请选择老师姓名：",
            teacher_names,
            0,
            False,
        )
        if not ok:
            raise RuntimeError("已取消导入跟进表。")
        return str(teacher_name).strip() or None

    def _handle_study_sheet_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        output_value = str(payload.get("output_path", "")).strip()
        source_value = str(payload.get("source_path", "")).strip()
        teacher_name = str(payload.get("teacher_name", "")).strip()
        output_path = Path(output_value) if output_value else None
        source_path = Path(source_value) if source_value else None

        if source_path:
            self._append_log(f"学情来源：{source_path.name}")
        if teacher_name:
            self._append_log(f"老师筛选：{teacher_name}")
        if output_path:
            self._append_log(f"学情表已生成：{output_path.name}")
            self.study_sheet_status_label.setText(f"课后学情：已生成 {output_path.name}")
            QMessageBox.information(self, "导出完成", f"学情表已生成：\n{output_path}")

    def _import_followup_csv(self) -> None:
        """Choose one follow-up CSV and build the study sheet workbook."""
        self._save_ui_preferences()
        self.config = load_config(self.config_path)

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择跟进表 CSV",
            str(self.project_root),
            "CSV Files (*.csv)",
        )
        if not file_path:
            return

        csv_path = Path(file_path)
        try:
            teacher_name = self._select_followup_teacher_name(csv_path)
        except Exception as exc:
            QMessageBox.information(self, "导入已取消", str(exc))
            return

        self._append_log(f"开始导入跟进表：{csv_path.name}")
        self.study_sheet_status_label.setText("课后学情：正在导入跟进表…")
        self._run_background_task(
            task=lambda: create_study_sheet_report_from_followup_csv(
                csv_file=csv_path,
                config=self.config,
                project_root=self.project_root,
                teacher_name=teacher_name,
            ),
            success_callback=self._handle_study_sheet_success,
            error_title="导入跟进表失败",
            busy_message="正在导入跟进表并生成学情表，请稍候…",
        )

    def _export_study_sheet_report(self) -> None:
        """Rebuild the final study sheet from the latest imported follow-up CSV."""
        self._save_ui_preferences()
        self.config = load_config(self.config_path)

        state = load_followup_import_state(self.project_root)
        source_path: Path | None = None
        teacher_name: str | None = None
        if state:
            state_source = Path(str(state.get("source_path", "")).strip())
            if state_source.exists():
                source_path = state_source
                teacher_name = str(state.get("teacher_name", "")).strip() or None
        if source_path is None:
            source_path = get_latest_followup_import_file(self.project_root)

        if source_path is None or not source_path.exists():
            QMessageBox.information(self, "缺少跟进表", "请先导入一份跟进表，再导出学情表。")
            return

        self._append_log(f"开始导出学情表：{source_path.name}")
        self.study_sheet_status_label.setText("课后学情：正在导出学情表…")
        self._run_background_task(
            task=lambda: create_study_sheet_report_from_followup_csv(
                csv_file=source_path,
                config=self.config,
                project_root=self.project_root,
                teacher_name=teacher_name,
            ),
            success_callback=self._handle_study_sheet_success,
            error_title="导出学情表失败",
            busy_message="正在导出学情表，请稍候…",
        )

    def _open_teacher_notes(self) -> None:
        """Ensure the teacher notes workbook exists and open it with the default program."""
        notes_path = get_teacher_notes_path(self.project_root)
        ensure_teacher_notes(notes_path)
        self._append_log(f"打开备注表：{notes_path.name}")
        self._open_path(notes_path)

    def _test_current_config(self) -> None:
        try:
            stage = self._get_selected_realtime_stage()
            realtime_point = self._resolve_stage_to_time_point(stage)
            self._run_command(["--download-only", "realtime", realtime_point], "realtime", None)
            self._run_command(["--download-only", "now"], "t1", None)
            QMessageBox.information(self, "测试完成", "实时跟进和完课情况下载测试都通过了。")
        except Exception as exc:
            QMessageBox.critical(self, "测试失败", str(exc))

    def _open_output_dir(self) -> None:
        self._open_path(self.paths["output_dir"])

    def _open_path(self, path: Path) -> None:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _copy_panel_ids(self, panel_path: Path) -> None:
        ids = _extract_student_ids_from_panel(panel_path)
        if not ids:
            QMessageBox.information(self, "没有可复制的 ID", f"{panel_path.name} 里没有找到学生 ID。")
            return
        QApplication.clipboard().setText("\n".join(ids))
        self._append_log(f"已复制 {len(ids)} 个学生 ID：{panel_path.name}")

    def _run_one_click_send_for_panel(self, panel_path: Path) -> None:
        try:
            port = int(self.debug_port_input.text().strip() or "9222")
            self._append_log(f"准备执行一键群发：{panel_path.name}")
            self._run_background_task(
                task=lambda: self._collect_shift_pool_import_result(port=port, panel_path=panel_path),
                success_callback=self._handle_shift_pool_import_success,
                error_title="一键群发失败",
                busy_message="正在打开分班池并执行群发准备，请稍候…",
            )
        except Exception as exc:
            QMessageBox.critical(self, "一键群发失败", str(exc))

    def _show_panel_preview(
        self,
        panel_path: Path,
        *,
        panel_mode: str,
        time_point: str | None = None,
        auto_run_one_click: bool = False,
    ) -> None:
        panel_text = panel_path.read_text(encoding="utf-8", errors="replace")

        dialog = QDialog(self)
        dialog.setModal(True)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        dialog.setWindowTitle("执行名单预览")
        dialog.resize(760, 680)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        title = QLabel("执行名单预览")
        title.setObjectName("infoCardTitle")
        layout.addWidget(title)

        if panel_mode == "realtime" and time_point:
            subtitle_text = f"{time_point} 执行名单"
        elif panel_mode == "t1":
            subtitle_text = "课后完课名单"
        else:
            subtitle_text = panel_path.name
        subtitle = QLabel(subtitle_text)
        subtitle.setObjectName("techText")
        layout.addWidget(subtitle)

        editor = QPlainTextEdit()
        editor.setReadOnly(True)
        editor.setPlainText(panel_text)
        layout.addWidget(editor, 1)

        button_row = QHBoxLayout()
        button_row.setSpacing(10)

        copy_button = self._secondary_button("复制ID", lambda: self._copy_panel_ids(panel_path))
        button_row.addWidget(copy_button)

        if panel_mode == "realtime":
            one_click_button = self._primary_button("一键群发", lambda: self._run_one_click_send_for_panel(panel_path))
            button_row.addWidget(one_click_button)

        button_row.addStretch(1)
        close_button = self._utility_button("关闭", dialog.accept)
        button_row.addWidget(close_button)
        layout.addLayout(button_row)

        QTimer.singleShot(0, dialog.raise_)
        QTimer.singleShot(0, dialog.activateWindow)
        if auto_run_one_click and panel_mode == "realtime":
            QTimer.singleShot(0, lambda: self._run_one_click_send_for_panel(panel_path))

        dialog.exec()

    def _resolve_panel_path_for_shift_pool(self) -> Path:
        """Resolve the most relevant panel file to use for one-click messaging."""
        stage = self._get_selected_realtime_stage()
        time_point = self._resolve_stage_to_time_point(stage)
        preferred_panel = _find_latest_panel(self.paths["output_dir"], "realtime", time_point)
        if preferred_panel is not None:
            return preferred_panel

        now_panel = self.paths["output_dir"] / "execution_panel_now.txt"
        realtime_panels = sorted(
            self.paths["output_dir"].glob("execution_panel_*.txt"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for candidate in realtime_panels:
            if candidate.is_file():
                return candidate
        if now_panel.exists():
            return now_panel
        raise FileNotFoundError("请先生成一份执行面板，再执行一键群发。")

    def _collect_shift_pool_import_result(self, *, port: int, panel_path: Path) -> dict[str, Any]:
        """Run the full one-click messaging flow on the class shift pool page."""
        ids = _extract_student_ids_from_panel(panel_path)
        if not ids:
            raise ValueError(f"执行面板里没有可群发的 ID：{panel_path.name}")
        message_text = _extract_message_from_panel(panel_path)

        result = automate_shift_pool_import_from_debug_port(
            ids=ids,
            message_text=message_text,
            port=port,
            target_url=CLASS_SHIFT_POOL_URL,
        )
        result["panel_path"] = str(panel_path)
        result["ids_count"] = len(ids)
        result["message_text"] = message_text
        return result

    def _handle_shift_pool_import_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        ids_count = int(payload.get("ids_count", 0))
        selected_count = int(payload.get("selected_count", 0))
        panel_path = str(payload.get("panel_path", "")).strip()
        qywx_clicked = bool(payload.get("qywx_clicked", False))
        message_filled = bool(payload.get("message_filled", False))
        message_text = str(payload.get("message_text", "")).strip()

        self._append_log(f"一键群发准备完成：已导入 {ids_count} 个 ID，当前勾选 {selected_count} 条。")
        if panel_path:
            self._append_log(f"导入来源：{panel_path}")

        if qywx_clicked:
            self._append_log("已点击企微群发。")
        if message_filled:
            self._append_log("已自动填入群发文案。")

        detail_lines = [
            f"已导入 {ids_count} 个 ID，并完成表格全选。",
            f"当前勾选数量：{selected_count}",
        ]
        if qywx_clicked:
            detail_lines.append("已点击企微群发。")
        if message_filled:
            detail_lines.append("已自动填入群发文案。")
        QMessageBox.information(
            self,
            "一键群发完成",
            "\n".join(detail_lines),
        )

    def _import_current_panel_to_shift_pool(self) -> None:
        try:
            port = int(self.debug_port_input.text().strip() or "9222")
            panel_path = self._resolve_panel_path_for_shift_pool()
            self._append_log(f"准备执行一键群发：{panel_path.name}")
            self._run_background_task(
                task=lambda: self._collect_shift_pool_import_result(port=port, panel_path=panel_path),
                success_callback=self._handle_shift_pool_import_success,
                error_title="一键群发失败",
                busy_message="正在打开分班池并执行群发准备，请稍候…",
            )
        except Exception as exc:
            QMessageBox.critical(self, "一键群发失败", str(exc))

    def _run_one_click_send(self) -> None:
        """Run the one-click messaging flow and keep the name teacher-friendly."""
        self._import_current_panel_to_shift_pool()

    def _build_schedule_alias(self, trigger_time: str, default_time: str) -> str:
        """Map custom trigger times back to a realtime stage label."""
        if trigger_time.startswith("15:"):
            return f"15:{default_time.split(':', 1)[1]}"
        if trigger_time.startswith("19:"):
            return f"19:{default_time.split(':', 1)[1]}"
        return default_time

    def _start_schedule(self) -> None:
        self.triggered_schedule_times.clear()
        self._save_ui_preferences()
        self.schedule_timer.start()
        self._schedule_status_text = "自动定时已启动"
        self.schedule_status_label.setText(self._schedule_status_text)
        self._append_log("自动定时已启动。")

    def _stop_schedule(self) -> None:
        self.schedule_timer.stop()
        self._schedule_status_text = "自动定时已停止"
        self.schedule_status_label.setText(self._schedule_status_text)
        self._append_log("自动定时已停止。")

    def _check_schedule(self) -> None:
        current_time = time.strftime("%H:%M")
        schedule_map = {
            "first": self._normalize_time_text(self.first_time_input.text()) if self.first_enabled_checkbox.isChecked() else "",
            "second": self._normalize_time_text(self.second_time_input.text()) if self.second_enabled_checkbox.isChecked() else "",
            "final": self._normalize_time_text(self.final_time_input.text()) if self.final_enabled_checkbox.isChecked() else "",
        }
        for stage, trigger_time in schedule_map.items():
            if not trigger_time or trigger_time != current_time or trigger_time in self.triggered_schedule_times:
                continue
            self.triggered_schedule_times.add(trigger_time)
            time_point = trigger_time
            self._set_combo_value_by_data(self.realtime_time_combo, stage)
            if hasattr(self, "realtime_custom_time_combo"):
                self.realtime_custom_time_combo.setCurrentText(trigger_time)
            self._append_log(f"定时触发：{stage} -> {time_point}")
            auto_one_click = self.schedule_one_click_checkbox.isChecked()
            if auto_one_click:
                self._append_log("定时触发后继续执行一键群发。")
            self._run_realtime(auto_run_one_click=auto_one_click)

    def _refresh_status(self) -> None:
        """Refresh user-facing config summaries and the follow-up import state."""
        realtime_summary = _summarize_payload(self.config, "realtime", "课中参数")
        now_summary = _summarize_payload(self.config, "now", "课后参数")
        self.realtime_summary_label.setText(realtime_summary)
        self.now_summary_label.setText(now_summary)
        self.technical_realtime_label.setText(realtime_summary)
        self.technical_now_label.setText(now_summary)

        crm_config = self.config.get("crm", {})
        cookie_value = str(crm_config.get("cookie", "")).strip() if isinstance(crm_config, dict) else ""
        cookie_text = "登录状态：已准备" if cookie_value else "登录状态：尚未读取"
        self.cookie_status_label.setText(cookie_text)
        self.technical_cookie_label.setText(cookie_text)

        realtime_user = _build_user_mode_summary(self.config, "realtime")
        now_user = _build_user_mode_summary(self.config, "now")
        self.realtime_info_card["class_label"].setText(f"班级：{realtime_user['class_name']}")
        self.realtime_info_card["course_label"].setText(f"课程：{realtime_user['course_name']}")
        self.realtime_info_card["time_label"].setText(f"时间：{realtime_user['class_time']}")
        self.now_info_card["class_label"].setText(f"班级：{now_user['class_name']}")
        self.now_info_card["course_label"].setText(f"课程：{now_user['course_name']}")
        self.now_info_card["time_label"].setText(f"时间：{now_user['class_time']}")

        if isinstance(getattr(self, "study_sheet_status_label", None), QLabel):
            followup_state = load_followup_import_state(self.project_root)
            if followup_state:
                source_name = Path(str(followup_state.get("source_path", "")).strip()).name
                updated_at = str(followup_state.get("updated_at", "")).strip()
                status_text = f"课后学情：最近导入 {source_name}" if source_name else "课后学情：已导入跟进表"
                if updated_at:
                    status_text += f"（{updated_at}）"
                self.study_sheet_status_label.setText(status_text)
            else:
                self.study_sheet_status_label.setText("课后学情：尚未导入跟进表")

    def _build_login_group(self) -> QGroupBox:
        group = QGroupBox("登录与配置")
        outer = QVBoxLayout(group)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        self.browser_combo = QComboBox()
        self.browser_combo.addItems(["chrome", "edge"])
        self.browser_combo.currentTextChanged.connect(self._refresh_profiles)
        self._compact_field(self.browser_combo)
        self.browser_combo.setMaximumWidth(150)

        self.profile_combo = QComboBox()
        self._compact_field(self.profile_combo)
        self.profile_combo.setMaximumWidth(220)

        self.prefer_auto_cookie_checkbox = QCheckBox("优先自动读取登录状态")
        self.prefer_auto_cookie_checkbox.setChecked(True)

        self.debug_port_input = QLineEdit("9222")
        self._compact_field(self.debug_port_input)
        self.debug_port_input.setMaximumWidth(130)

        self.start_url_input = QLineEdit(DEFAULT_START_URL)
        self._compact_field(self.start_url_input)
        self.start_url_input.setMaximumWidth(430)

        self.capture_target_combo = QComboBox()
        self.capture_target_combo.addItems(list(PAYLOAD_TARGETS.keys()))
        self._compact_field(self.capture_target_combo)
        self.capture_target_combo.setMaximumWidth(160)

        self.delivery_mode_combo = QComboBox()
        self.delivery_mode_combo.addItems(list(DELIVERY_MODE_OPTIONS.keys()))
        self._compact_field(self.delivery_mode_combo)
        self.delivery_mode_combo.setMaximumWidth(200)

        self.dingtalk_webhook_input = QLineEdit()
        self._compact_field(self.dingtalk_webhook_input)
        self.dingtalk_webhook_input.setMaximumWidth(320)
        self.dingtalk_webhook_input.setPlaceholderText("https://oapi.dingtalk.com/robot/send?access_token=...")

        self.realtime_summary_label = QLabel("课中参数：未配置")
        self.now_summary_label = QLabel("课后参数：未配置")
        self.cookie_status_label = QLabel("登录状态：尚未读取")

        summary_hint = QLabel("平时通常只需要同步一次当前班级配置。")
        summary_hint.setObjectName("hintText")
        summary_hint.setWordWrap(True)
        outer.addWidget(summary_hint)

        steps_hint = QLabel("使用步骤：1. 配置浏览器并登录 CRM  2. 同步当前班级  3. 上课时先生成名单，再执行一键群发。")
        steps_hint.setObjectName("hintText")
        steps_hint.setWordWrap(True)
        outer.addWidget(steps_hint)

        self.realtime_info_card = self._build_mode_info_card("当前配置")
        self.now_info_card = self._build_mode_info_card("当前配置")
        outer.addWidget(self.realtime_info_card["frame"])

        self.tech_toggle_button = self._utility_button("▸ 技术参数", self._toggle_technical_details)

        self.tech_details_panel = QWidget()
        tech_layout = QVBoxLayout(self.tech_details_panel)
        tech_layout.setContentsMargins(0, 0, 0, 0)
        tech_layout.setSpacing(10)
        self.technical_realtime_label = QLabel("课中参数：未配置")
        self.technical_now_label = QLabel("课后参数：未配置")
        self.technical_cookie_label = QLabel("登录状态：尚未读取")
        for label in [self.technical_realtime_label, self.technical_now_label, self.technical_cookie_label]:
            label.setObjectName("techText")
            label.setWordWrap(True)
            tech_layout.addWidget(label)

        form_panel = QWidget()
        form_layout = QGridLayout(form_panel)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setHorizontalSpacing(10)
        form_layout.setVerticalSpacing(10)

        row = 0
        form_layout.addWidget(QLabel("浏览器"), row, 0)
        form_layout.addWidget(self.browser_combo, row, 1)
        form_layout.addWidget(QLabel("配置文件"), row, 2)
        form_layout.addWidget(self.profile_combo, row, 3, 1, 3)

        row += 1
        form_layout.addWidget(self.prefer_auto_cookie_checkbox, row, 0, 1, 2)
        form_layout.addWidget(QLabel("调试端口"), row, 2)
        form_layout.addWidget(self.debug_port_input, row, 3)

        row += 1
        form_layout.addWidget(QLabel("班级页地址"), row, 0)
        form_layout.addWidget(self.start_url_input, row, 1, 1, 5)

        row += 1
        form_layout.addWidget(QLabel("保存到"), row, 0)
        form_layout.addWidget(self.capture_target_combo, row, 1)

        row += 1
        form_layout.addWidget(QLabel("结果处理"), row, 0)
        form_layout.addWidget(self.delivery_mode_combo, row, 1)
        form_layout.addWidget(QLabel("机器人地址"), row, 2)
        form_layout.addWidget(self.dingtalk_webhook_input, row, 3, 1, 3)
        tech_layout.addWidget(form_panel)
        self.tech_details_panel.setVisible(False)

        self.launch_browser_button = self._utility_button("配置浏览器", self._launch_debug_browser)
        self.capture_payload_button = self._utility_button("同步当前班级", self._capture_export_payload)

        controls_row = QHBoxLayout()
        controls_row.setSpacing(8)
        controls_row.addWidget(self.launch_browser_button)
        controls_row.addWidget(self.capture_payload_button)
        controls_row.addWidget(self.tech_toggle_button)
        controls_row.addStretch(1)
        outer.addLayout(controls_row)
        outer.addWidget(self.tech_details_panel)
        return group

    def _build_quick_group(self) -> QGroupBox:
        group = QGroupBox("课中执行")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.realtime_time_combo = QComboBox()
        for stage_key, label in REALTIME_STAGE_OPTIONS:
            self.realtime_time_combo.addItem(label, stage_key)
        self._set_combo_value_by_data(self.realtime_time_combo, "first")
        self.realtime_time_combo.currentTextChanged.connect(self._refresh_realtime_button_text)
        self._compact_field(self.realtime_time_combo)
        self.realtime_time_combo.setMaximumWidth(170)

        section_hint = QLabel("上课时先在这里生成名单，再在预览窗口里继续执行一键群发。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 4)

        layout.addWidget(QLabel("名单场景"), 1, 0)
        layout.addWidget(self.realtime_time_combo, 1, 1)
        self.realtime_execute_button = self._primary_button("生成名单", self._run_realtime)
        layout.addWidget(self.realtime_execute_button, 1, 2)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        action_grid.addWidget(self._secondary_button("仅下载 CRM", self._run_download_only), 0, 0)
        action_grid.addWidget(self._secondary_button("打开输出目录", self._open_output_dir), 0, 1)
        action_grid.addWidget(self._secondary_button("测试当前配置", self._test_current_config), 0, 2)
        layout.addLayout(action_grid, 2, 0, 1, 4)

        self.message_toggle_button = self._utility_button("▸ 群发文案配置", self._toggle_message_details)
        layout.addWidget(self.message_toggle_button, 3, 0, 1, 2)

        self.message_details_panel = QFrame()
        self.message_details_panel.setObjectName("statusCard")
        message_layout = QGridLayout(self.message_details_panel)
        message_layout.setContentsMargins(14, 14, 14, 14)
        message_layout.setHorizontalSpacing(10)
        message_layout.setVerticalSpacing(8)

        self.first_message_input = QPlainTextEdit()
        self.second_message_input = QPlainTextEdit()
        self.final_message_input = QPlainTextEdit()
        for editor in [self.first_message_input, self.second_message_input, self.final_message_input]:
            editor.setPlaceholderText("可自定义群发文案")
            editor.setMaximumHeight(72)
            editor.setMinimumHeight(72)

        message_layout.addWidget(QLabel("第一轮文案"), 0, 0)
        message_layout.addWidget(self.first_message_input, 0, 1)
        message_layout.addWidget(QLabel("第二轮文案"), 1, 0)
        message_layout.addWidget(self.second_message_input, 1, 1)
        message_layout.addWidget(QLabel("电话跟进文案"), 2, 0)
        message_layout.addWidget(self.final_message_input, 2, 1)
        self.message_details_panel.setVisible(False)
        layout.addWidget(self.message_details_panel, 4, 0, 1, 4)
        return group

    def _build_schedule_group(self) -> QGroupBox:
        group = QGroupBox("自动课堂流程")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.first_enabled_checkbox = QCheckBox("启用")
        self.second_enabled_checkbox = QCheckBox("启用")
        self.final_enabled_checkbox = QCheckBox("启用")
        for checkbox in [self.first_enabled_checkbox, self.second_enabled_checkbox, self.final_enabled_checkbox]:
            checkbox.setChecked(True)
        self.schedule_one_click_checkbox = QCheckBox("自动一键群发（需手动点击发送）")
        self.schedule_one_click_checkbox.setChecked(False)

        self.first_time_input = QLineEdit("19:05")
        self.second_time_input = QLineEdit("19:20")
        self.final_time_input = QLineEdit("19:40")
        self._compact_field(self.first_time_input)
        self._compact_field(self.second_time_input)
        self._compact_field(self.final_time_input)
        self.first_time_input.setMaximumWidth(180)
        self.second_time_input.setMaximumWidth(180)
        self.final_time_input.setMaximumWidth(180)
        self.schedule_status_label = QLabel(self._schedule_status_text)
        self.schedule_status_label.setObjectName("techText")

        layout.addWidget(QLabel("第一轮提醒"), 0, 0)
        layout.addWidget(self.first_enabled_checkbox, 0, 1)
        layout.addWidget(self.first_time_input, 0, 2)
        layout.addWidget(QLabel("第二轮提醒"), 1, 0)
        layout.addWidget(self.second_enabled_checkbox, 1, 1)
        layout.addWidget(self.second_time_input, 1, 2)
        layout.addWidget(QLabel("电话跟进"), 2, 0)
        layout.addWidget(self.final_enabled_checkbox, 2, 1)
        layout.addWidget(self.final_time_input, 2, 2)
        layout.addWidget(self.schedule_one_click_checkbox, 3, 0, 1, 3)
        layout.addWidget(self._primary_button("启动定时", self._start_schedule), 4, 0, 1, 2)
        layout.addWidget(self._utility_button("停止定时", self._stop_schedule), 4, 2)
        layout.addWidget(self.schedule_status_label, 5, 0, 1, 3)
        return group

    def _build_study_group(self) -> QGroupBox:
        group = QGroupBox("课后完课")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        section_hint = QLabel("下课后在这里查看完课情况，并继续补齐课后跟进能力。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 3)

        layout.addWidget(QLabel("课后动作"), 1, 0)
        self.study_sheet_export_button = self._primary_button("生成完课情况", self._run_now)
        layout.addWidget(self.study_sheet_export_button, 1, 1, 1, 2)

        self.followup_import_button = self._secondary_button("导入跟进表", self._import_followup_csv)
        self.export_study_report_button = self._secondary_button("Export Study Sheet", self._export_study_sheet_report)
        self.teacher_notes_button = self._secondary_button("打开备注表", self._open_teacher_notes)
        layout.addWidget(self.followup_import_button, 2, 0)
        layout.addWidget(self.export_study_report_button, 2, 1)
        layout.addWidget(self.teacher_notes_button, 2, 2)

        self.study_sheet_status_label = QLabel("课后学情：尚未导入跟进表")
        self.study_sheet_status_label.setObjectName("techText")
        self.study_sheet_status_label.setWordWrap(True)
        layout.addWidget(self.study_sheet_status_label, 3, 0, 1, 3)
        return group

    def _build_log_group(self) -> QGroupBox:
        group = QGroupBox("运行日志")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(220)
        self.log_view.setMaximumHeight(320)
        layout.addWidget(self.log_view)
        return group

    def _toggle_message_details(self) -> None:
        visible = self.message_details_panel.isVisible()
        self.message_details_panel.setVisible(not visible)
        self.message_toggle_button.setText("▾ 群发文案配置" if not visible else "▸ 群发文案配置")

    def _refresh_realtime_button_text(self) -> None:
        if hasattr(self, "realtime_execute_button"):
            self.realtime_execute_button.setText("生成名单")

    def _refresh_status(self) -> None:
        realtime_summary = _summarize_payload(self.config, "realtime", "课中参数")
        now_summary = _summarize_payload(self.config, "now", "课后参数")
        self.realtime_summary_label.setText(realtime_summary)
        self.now_summary_label.setText(now_summary)
        self.technical_realtime_label.setText(realtime_summary)
        self.technical_now_label.setText(now_summary)

        crm_config = self.config.get("crm", {})
        browser_cookie = crm_config.get("browser_cookie", {}) if isinstance(crm_config, dict) else {}
        start_url = str(browser_cookie.get("start_url", "")).strip() if isinstance(browser_cookie, dict) else ""
        cookie_value = str(crm_config.get("cookie", "")).strip() if isinstance(crm_config, dict) else ""
        mode_overrides = crm_config.get("mode_payload_overrides", {}) if isinstance(crm_config, dict) else {}
        cookie_text = "登录状态：已准备" if cookie_value else "登录状态：尚未读取"
        self.cookie_status_label.setText(cookie_text)
        self.technical_cookie_label.setText(cookie_text)

        current_user = _build_user_mode_summary(self.config, "realtime")
        self.realtime_info_card["class_label"].setText(f"班级：{current_user['class_name']}")
        self.realtime_info_card["course_label"].setText(f"课程：{current_user['course_name']}")
        self.realtime_info_card["time_label"].setText(f"时间：{current_user['class_time']}")

        lines = [
            f"敏感配置：{'已找到' if self.secrets_path.exists() else '未找到'}",
            f"登录状态：{'已准备' if cookie_value else '未准备'}",
            f"课中参数：{'已准备' if isinstance(mode_overrides.get('realtime'), dict) else '未准备'}",
            f"课后参数：{'已准备' if isinstance(mode_overrides.get('now'), dict) else '未准备'}",
            f"班级页：{'已记录' if start_url else '未记录'}",
        ]
        ready_count = sum(1 for line in lines if any(token in line for token in ["已找到", "已准备", "已记录"]))
        self.header_status_label.setText(f"准备状态：{ready_count}/{len(lines)} 已就绪")
        dot_color = "#22c55e" if ready_count == len(lines) else "#ef4444"
        self.header_status_dot.setStyleSheet(
            f"background:{dot_color}; border-radius:6px; min-width:12px; max-width:12px; min-height:12px; max-height:12px;"
        )
        self.header_status_label.setToolTip("\n".join(lines))

        if isinstance(getattr(self, "study_sheet_status_label", None), QLabel):
            followup_state = load_followup_import_state(self.project_root)
            if followup_state:
                source_name = Path(str(followup_state.get('source_path', '')).strip()).name
                updated_at = str(followup_state.get("updated_at", "")).strip()
                status_text = f"课后学情：最近导入 {source_name}" if source_name else "课后学情：已导入跟进表"
                if updated_at:
                    status_text += f"（{updated_at}）"
                self.study_sheet_status_label.setText(status_text)
            else:
                self.study_sheet_status_label.setText("课后学情：尚未导入跟进表")

    def _build_login_group(self) -> QGroupBox:
        group = QGroupBox("登录与配置")
        outer = QVBoxLayout(group)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        self.browser_combo = QComboBox()
        self.browser_combo.addItems(["chrome", "edge"])
        self.browser_combo.currentTextChanged.connect(self._refresh_profiles)
        self._compact_field(self.browser_combo)
        self.browser_combo.setMaximumWidth(150)

        self.profile_combo = QComboBox()
        self._compact_field(self.profile_combo)
        self.profile_combo.setMaximumWidth(220)

        self.prefer_auto_cookie_checkbox = QCheckBox("优先自动读取登录状态")
        self.prefer_auto_cookie_checkbox.setChecked(True)

        self.debug_port_input = QLineEdit("9222")
        self._compact_field(self.debug_port_input)
        self.debug_port_input.setMaximumWidth(130)

        self.start_url_input = QLineEdit(DEFAULT_START_URL)
        self._compact_field(self.start_url_input)
        self.start_url_input.setMaximumWidth(430)

        self.capture_target_combo = QComboBox()
        self.capture_target_combo.addItems(list(PAYLOAD_TARGETS.keys()))
        self._set_combo_value(self.capture_target_combo, "课中跟进")

        self.delivery_mode_combo = QComboBox()
        self.delivery_mode_combo.addItems(list(DELIVERY_MODE_OPTIONS.keys()))
        self._compact_field(self.delivery_mode_combo)
        self.delivery_mode_combo.setMaximumWidth(200)

        self.dingtalk_webhook_input = QLineEdit()
        self._compact_field(self.dingtalk_webhook_input)
        self.dingtalk_webhook_input.setMaximumWidth(320)
        self.dingtalk_webhook_input.setPlaceholderText("https://oapi.dingtalk.com/robot/send?access_token=...")

        self.realtime_summary_label = QLabel("课中参数：未配置")
        self.now_summary_label = QLabel("课后参数：未配置")
        self.cookie_status_label = QLabel("登录状态：尚未读取")

        summary_hint = QLabel("平时通常只需要同步一次当前班级配置。")
        summary_hint.setObjectName("hintText")
        summary_hint.setWordWrap(True)
        outer.addWidget(summary_hint)

        steps_hint = QLabel("使用步骤：1. 配置浏览器并登录 CRM  2. 同步当前班级  3. 上课时先生成名单，再执行一键群发。")
        steps_hint.setObjectName("hintText")
        steps_hint.setWordWrap(True)
        outer.addWidget(steps_hint)

        self.realtime_info_card = self._build_mode_info_card("当前配置")
        self.now_info_card = self.realtime_info_card
        outer.addWidget(self.realtime_info_card["frame"])

        self.tech_toggle_button = self._utility_button("▸ 技术参数", self._toggle_technical_details)

        self.tech_details_panel = QWidget()
        tech_layout = QVBoxLayout(self.tech_details_panel)
        tech_layout.setContentsMargins(0, 0, 0, 0)
        tech_layout.setSpacing(10)

        self.technical_realtime_label = QLabel("课中参数：未配置")
        self.technical_now_label = QLabel("课后参数：未配置")
        self.technical_cookie_label = QLabel("登录状态：尚未读取")
        for label in [self.technical_realtime_label, self.technical_now_label, self.technical_cookie_label]:
            label.setObjectName("techText")
            label.setWordWrap(True)
            tech_layout.addWidget(label)

        form_panel = QWidget()
        form_layout = QGridLayout(form_panel)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setHorizontalSpacing(10)
        form_layout.setVerticalSpacing(10)

        row = 0
        form_layout.addWidget(QLabel("浏览器"), row, 0)
        form_layout.addWidget(self.browser_combo, row, 1)
        form_layout.addWidget(QLabel("配置文件"), row, 2)
        form_layout.addWidget(self.profile_combo, row, 3, 1, 3)

        row += 1
        form_layout.addWidget(self.prefer_auto_cookie_checkbox, row, 0, 1, 2)
        form_layout.addWidget(QLabel("调试端口"), row, 2)
        form_layout.addWidget(self.debug_port_input, row, 3)

        row += 1
        form_layout.addWidget(QLabel("班级页地址"), row, 0)
        form_layout.addWidget(self.start_url_input, row, 1, 1, 5)

        row += 1
        form_layout.addWidget(QLabel("结果处理"), row, 0)
        form_layout.addWidget(self.delivery_mode_combo, row, 1)
        form_layout.addWidget(QLabel("机器人地址"), row, 2)
        form_layout.addWidget(self.dingtalk_webhook_input, row, 3, 1, 3)

        tech_layout.addWidget(form_panel)
        self.tech_details_panel.setVisible(False)

        self.launch_browser_button = self._utility_button("配置浏览器", self._launch_debug_browser)
        self.capture_payload_button = self._utility_button("同步当前班级", self._capture_export_payload)
        self._set_capture_button_mode(False)

        controls_row = QHBoxLayout()
        controls_row.setSpacing(8)
        controls_row.addWidget(self.launch_browser_button)
        controls_row.addWidget(self.capture_payload_button)
        controls_row.addWidget(self.tech_toggle_button)
        controls_row.addStretch(1)
        outer.addLayout(controls_row)
        outer.addWidget(self.tech_details_panel)
        return group

    def _build_quick_group(self) -> QGroupBox:
        group = QGroupBox("课中执行")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.realtime_time_combo = QComboBox()
        for stage_key, label in REALTIME_STAGE_OPTIONS:
            self.realtime_time_combo.addItem(label, stage_key)
        self._set_combo_value_by_data(self.realtime_time_combo, "first")
        self.realtime_time_combo.currentTextChanged.connect(self._refresh_realtime_button_text)
        self._compact_field(self.realtime_time_combo)
        self.realtime_time_combo.setMaximumWidth(170)

        section_hint = QLabel("上课时先在这里生成名单，再在预览窗口里继续执行一键群发。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 4)

        layout.addWidget(QLabel("名单场景"), 1, 0)
        layout.addWidget(self.realtime_time_combo, 1, 1)
        self.realtime_execute_button = self._primary_button("生成名单", self._run_realtime)
        layout.addWidget(self.realtime_execute_button, 1, 2)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        action_grid.addWidget(self._secondary_button("仅下载 CRM", self._run_download_only), 0, 0)
        action_grid.addWidget(self._secondary_button("打开输出目录", self._open_output_dir), 0, 1)
        action_grid.addWidget(self._secondary_button("测试当前配置", self._test_current_config), 0, 2)
        layout.addLayout(action_grid, 2, 0, 1, 4)

        self.message_toggle_button = self._utility_button("▸ 群发文案配置", self._toggle_message_details)
        layout.addWidget(self.message_toggle_button, 3, 0, 1, 2)

        self.message_details_panel = QFrame()
        self.message_details_panel.setObjectName("statusCard")
        message_layout = QGridLayout(self.message_details_panel)
        message_layout.setContentsMargins(14, 14, 14, 14)
        message_layout.setHorizontalSpacing(10)
        message_layout.setVerticalSpacing(8)

        self.first_message_input = QPlainTextEdit()
        self.second_message_input = QPlainTextEdit()
        self.final_message_input = QPlainTextEdit()
        for editor in [self.first_message_input, self.second_message_input, self.final_message_input]:
            editor.setPlaceholderText("可自定义群发文案")
            editor.setMaximumHeight(72)
            editor.setMinimumHeight(72)

        message_layout.addWidget(QLabel("第一轮文案"), 0, 0)
        message_layout.addWidget(self.first_message_input, 0, 1)
        message_layout.addWidget(QLabel("第二轮文案"), 1, 0)
        message_layout.addWidget(self.second_message_input, 1, 1)
        message_layout.addWidget(QLabel("电话跟进文案"), 2, 0)
        message_layout.addWidget(self.final_message_input, 2, 1)
        self.message_details_panel.setVisible(False)
        layout.addWidget(self.message_details_panel, 4, 0, 1, 4)
        return group

    def _build_schedule_group(self) -> QGroupBox:
        group = QGroupBox("自动课堂流程")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.first_enabled_checkbox = QCheckBox("启用")
        self.second_enabled_checkbox = QCheckBox("启用")
        self.final_enabled_checkbox = QCheckBox("启用")
        for checkbox in [self.first_enabled_checkbox, self.second_enabled_checkbox, self.final_enabled_checkbox]:
            checkbox.setChecked(True)

        self.schedule_one_click_checkbox = QCheckBox("自动一键群发（需手动点击发送）")
        self.schedule_one_click_checkbox.setChecked(False)

        self.first_time_input = QLineEdit("19:05")
        self.second_time_input = QLineEdit("19:20")
        self.final_time_input = QLineEdit("19:40")
        for field in [self.first_time_input, self.second_time_input, self.final_time_input]:
            self._compact_field(field)
            field.setMaximumWidth(180)

        self.schedule_status_label = QLabel(self._schedule_status_text)
        self.schedule_status_label.setObjectName("techText")

        layout.addWidget(QLabel("第一轮提醒"), 0, 0)
        layout.addWidget(self.first_enabled_checkbox, 0, 1)
        layout.addWidget(self.first_time_input, 0, 2)

        layout.addWidget(QLabel("第二轮提醒"), 1, 0)
        layout.addWidget(self.second_enabled_checkbox, 1, 1)
        layout.addWidget(self.second_time_input, 1, 2)

        layout.addWidget(QLabel("电话跟进"), 2, 0)
        layout.addWidget(self.final_enabled_checkbox, 2, 1)
        layout.addWidget(self.final_time_input, 2, 2)

        layout.addWidget(self.schedule_one_click_checkbox, 3, 0, 1, 3)

        self.start_schedule_button = self._primary_button("启动定时", self._start_schedule)
        self.stop_schedule_button = self._utility_button("停止定时", self._stop_schedule)
        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(10)
        buttons_row.addWidget(self.start_schedule_button)
        buttons_row.addWidget(self.stop_schedule_button)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row, 4, 0, 1, 3)
        layout.addWidget(self.schedule_status_label, 5, 0, 1, 3)
        return group

    def _build_study_group(self) -> QGroupBox:
        group = QGroupBox("课后完课")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        section_hint = QLabel("下课后在这里查看完课情况，并继续补齐课后跟进能力。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 3)

        layout.addWidget(QLabel("课后动作"), 1, 0)
        self.study_sheet_export_button = self._primary_button("生成完课情况", self._run_now)
        layout.addWidget(self.study_sheet_export_button, 1, 1, 1, 2)

        self.export_study_report_button = self._secondary_button("Export Study Sheet", self._export_study_sheet_report)
        self.export_study_report_button.setMaximumWidth(210)
        layout.addWidget(self.export_study_report_button, 2, 1, 1, 1, Qt.AlignmentFlag.AlignHCenter)

        self.teacher_notes_button = self._secondary_button("打开备注表", self._open_teacher_notes)
        self.teacher_notes_button.setVisible(False)
        self.study_sheet_status_label = QLabel("课后学情：尚未导出学情表")
        self.study_sheet_status_label.setObjectName("techText")
        self.study_sheet_status_label.setVisible(False)
        layout.addWidget(self.study_sheet_status_label, 3, 0, 1, 3)
        return group

    def _build_log_group(self) -> QGroupBox:
        group = QGroupBox("运行日志")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(220)
        self.log_view.setMaximumHeight(320)
        layout.addWidget(self.log_view)
        return group

    def _toggle_message_details(self) -> None:
        visible = self.message_details_panel.isVisible()
        self.message_details_panel.setVisible(not visible)
        self.message_toggle_button.setText("▾ 群发文案配置" if not visible else "▸ 群发文案配置")

    def _handle_study_sheet_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        output_value = str(payload.get("output_path", "")).strip()
        output_path = Path(output_value) if output_value else None
        source_paths = payload.get("source_paths", [])
        if isinstance(source_paths, (list, tuple)):
            source_names = [Path(str(path)).name for path in source_paths if str(path).strip()]
            if source_names:
                self._append_log(f"学情来源：{'、'.join(source_names)}")
        if output_path:
            self._append_log(f"学情表已生成：{output_path.name}")
            if isinstance(getattr(self, "study_sheet_status_label", None), QLabel):
                self.study_sheet_status_label.setText(f"课后学情：已生成 {output_path.name}")
            self._open_path(output_path)
            QMessageBox.information(self, "导出完成", f"学情表已生成：\n{output_path}")

    def _choose_study_sheet_export_files(self) -> list[Path]:
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "选择 3 份学情导出表",
            str(self.project_root),
            "Excel Files (*.xlsx *.xls)",
        )
        selected_paths = [Path(path) for path in file_paths if path]
        if not selected_paths:
            return []
        if len(selected_paths) != 3:
            QMessageBox.information(self, "选择数量不正确", "请一次选择 3 份导出表后再继续。")
            return []
        return selected_paths

    def _import_followup_csv(self) -> None:
        QMessageBox.information(self, "已调整", "课后学情已改为手动选择 3 份导出表，不再使用跟进表导入。")

    def _export_study_sheet_report(self) -> None:
        self._save_ui_preferences()
        self.config = load_config(self.config_path)

        export_files = self._choose_study_sheet_export_files()
        if not export_files:
            return

        selected_names = "、".join(path.name for path in export_files)
        self._append_log(f"开始导出学情表：{selected_names}")
        if isinstance(getattr(self, "study_sheet_status_label", None), QLabel):
            self.study_sheet_status_label.setText("课后学情：正在导出学情表…")
        self._run_background_task(
            task=lambda: create_study_sheet_report(
                export_files=export_files,
                config=self.config,
                project_root=self.project_root,
            ),
            success_callback=self._handle_study_sheet_success,
            error_title="导出学情表失败",
            busy_message="正在导出学情表，请稍候…",
        )

    def _open_teacher_notes(self) -> None:
        notes_path = get_teacher_notes_path(self.project_root)
        notes_df = ensure_teacher_notes(notes_path)
        if notes_df.empty:
            export_files = self._choose_study_sheet_export_files()
            if export_files:
                self.config = load_config(self.config_path)
                create_study_sheet_report(
                    export_files=export_files,
                    config=self.config,
                    project_root=self.project_root,
                )
        self._append_log(f"打开备注表：{notes_path.name}")
        self._open_path(notes_path)

    def _refresh_status(self) -> None:
        realtime_summary = _summarize_payload(self.config, "realtime", "课中参数")
        now_summary = _summarize_payload(self.config, "now", "课后参数")
        self.realtime_summary_label.setText(realtime_summary)
        self.now_summary_label.setText(now_summary)
        self.technical_realtime_label.setText(realtime_summary)
        self.technical_now_label.setText(now_summary)

        crm_config = self.config.get("crm", {})
        browser_cookie = crm_config.get("browser_cookie", {}) if isinstance(crm_config, dict) else {}
        start_url = str(browser_cookie.get("start_url", "")).strip() if isinstance(browser_cookie, dict) else ""
        cookie_value = str(crm_config.get("cookie", "")).strip() if isinstance(crm_config, dict) else ""
        mode_overrides = crm_config.get("mode_payload_overrides", {}) if isinstance(crm_config, dict) else {}
        cookie_text = "登录状态：已准备" if cookie_value else "登录状态：尚未读取"
        self.cookie_status_label.setText(cookie_text)
        self.technical_cookie_label.setText(cookie_text)

        current_user = _build_user_mode_summary(self.config, "realtime")
        self.realtime_info_card["class_label"].setText(f"班级：{current_user['class_name']}")
        self.realtime_info_card["course_label"].setText(f"课程：{current_user['course_name']}")
        self.realtime_info_card["time_label"].setText(f"时间：{current_user['class_time']}")

        lines = [
            f"敏感配置：{'已找到' if self.secrets_path.exists() else '未找到'}",
            f"登录状态：{'已准备' if cookie_value else '未准备'}",
            f"当前班级配置：{'已准备' if isinstance(mode_overrides.get('realtime'), dict) else '未准备'}",
            f"班级页：{'已记录' if start_url else '未记录'}",
            f"输出目录：{'可写' if self.paths['output_dir'].exists() else '不可写'}",
        ]
        ready_count = sum(1 for line in lines if any(token in line for token in ["已找到", "已准备", "已记录", "可写"]))
        self.header_status_label.setText(f"准备状态：{ready_count}/{len(lines)} 已就绪")
        dot_color = "#22c55e" if ready_count == len(lines) else "#ef4444"
        self.header_status_dot.setStyleSheet(
            f"background:{dot_color}; border-radius:6px; min-width:12px; max-width:12px; min-height:12px; max-height:12px;"
        )
        self.header_status_label.setToolTip("\n".join(lines))

    def _build_study_group(self) -> QGroupBox:
        group = QGroupBox("课后完课")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        section_hint = QLabel("下课后在这里查看完课情况，并继续补齐课后跟进能力。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 3)

        self.study_sheet_export_button = self._primary_button("生成完课情况", self._run_now)
        layout.addWidget(self.study_sheet_export_button, 1, 1, 1, 2)

        self.export_study_report_button = self._secondary_button("导出学情表", self._export_study_sheet_report)
        self.export_study_report_button.setMaximumWidth(140)
        layout.addWidget(self.export_study_report_button, 2, 1, 1, 1, Qt.AlignmentFlag.AlignHCenter)

        self.teacher_notes_button = self._secondary_button("打开备注表", self._open_teacher_notes)
        self.teacher_notes_button.setVisible(False)

        self.study_sheet_status_label = QLabel("课后学情：尚未导出学情表")
        self.study_sheet_status_label.setObjectName("techText")
        self.study_sheet_status_label.setVisible(False)
        layout.addWidget(self.study_sheet_status_label, 3, 0, 1, 3)
        return group

    def _build_login_group(self) -> QGroupBox:
        group = QGroupBox("登录与配置")
        outer = QVBoxLayout(group)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        summary_hint = QLabel("平时通常只需要同步一次当前班级配置。")
        summary_hint.setObjectName("hintText")
        summary_hint.setWordWrap(True)
        outer.addWidget(summary_hint)

        steps_hint = QLabel("使用步骤：1. 配置浏览器并登录 CRM  2. 同步当前班级  3. 上课时先生成名单，再执行一键群发。")
        steps_hint.setObjectName("hintText")
        steps_hint.setWordWrap(True)
        outer.addWidget(steps_hint)

        self.browser_combo = QComboBox()
        self.browser_combo.addItems(["chrome", "edge"])
        self.browser_combo.currentTextChanged.connect(self._refresh_profiles)
        self._compact_field(self.browser_combo)
        self.browser_combo.setMaximumWidth(150)

        self.profile_combo = QComboBox()
        self._compact_field(self.profile_combo)
        self.profile_combo.setMaximumWidth(220)

        self.prefer_auto_cookie_checkbox = QCheckBox("优先自动读取登录状态")
        self.prefer_auto_cookie_checkbox.setChecked(True)

        self.debug_port_input = QLineEdit("9222")
        self._compact_field(self.debug_port_input)
        self.debug_port_input.setMaximumWidth(130)

        self.start_url_input = QLineEdit(DEFAULT_START_URL)
        self._compact_field(self.start_url_input)
        self.start_url_input.setMaximumWidth(420)

        self.capture_target_combo = QComboBox()
        self.capture_target_combo.addItems(list(PAYLOAD_TARGETS.keys()))
        self._set_combo_value(self.capture_target_combo, "课中跟进")
        self._compact_field(self.capture_target_combo)
        self.capture_target_combo.setMaximumWidth(150)

        self.delivery_mode_combo = QComboBox()
        self.delivery_mode_combo.addItems(list(DELIVERY_MODE_OPTIONS.keys()))
        self._compact_field(self.delivery_mode_combo)
        self.delivery_mode_combo.setMaximumWidth(190)

        self.dingtalk_webhook_input = QLineEdit()
        self._compact_field(self.dingtalk_webhook_input)
        self.dingtalk_webhook_input.setMaximumWidth(300)
        self.dingtalk_webhook_input.setPlaceholderText("https://oapi.dingtalk.com/robot/send?access_token=...")

        self.realtime_summary_label = QLabel("课中参数：未配置")
        self.now_summary_label = QLabel("课后参数：未配置")
        self.cookie_status_label = QLabel("登录状态：尚未读取")

        self.realtime_info_card = self._build_mode_info_card("当前配置")
        self.now_info_card = self.realtime_info_card
        outer.addWidget(self.realtime_info_card["frame"])

        self.tech_toggle_button = self._utility_button("▸ 技术参数", self._toggle_technical_details)

        self.tech_details_panel = QWidget()
        tech_layout = QVBoxLayout(self.tech_details_panel)
        tech_layout.setContentsMargins(0, 0, 0, 0)
        tech_layout.setSpacing(10)

        self.technical_realtime_label = QLabel("课中参数：未配置")
        self.technical_now_label = QLabel("课后参数：未配置")
        self.technical_cookie_label = QLabel("登录状态：尚未读取")
        for label in [self.technical_realtime_label, self.technical_now_label, self.technical_cookie_label]:
            label.setObjectName("techText")
            label.setWordWrap(True)
            tech_layout.addWidget(label)

        form_panel = QWidget()
        form_layout = QGridLayout(form_panel)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setHorizontalSpacing(10)
        form_layout.setVerticalSpacing(10)

        row = 0
        form_layout.addWidget(QLabel("浏览器"), row, 0)
        form_layout.addWidget(self.browser_combo, row, 1)
        form_layout.addWidget(QLabel("配置文件"), row, 2)
        form_layout.addWidget(self.profile_combo, row, 3)

        row += 1
        form_layout.addWidget(self.prefer_auto_cookie_checkbox, row, 0, 1, 2)
        form_layout.addWidget(QLabel("调试端口"), row, 2)
        form_layout.addWidget(self.debug_port_input, row, 3)

        row += 1
        form_layout.addWidget(QLabel("班级页地址"), row, 0)
        form_layout.addWidget(self.start_url_input, row, 1, 1, 3)

        row += 1
        form_layout.addWidget(QLabel("结果处理"), row, 0)
        form_layout.addWidget(self.delivery_mode_combo, row, 1)
        form_layout.addWidget(QLabel("机器人地址"), row, 2)
        form_layout.addWidget(self.dingtalk_webhook_input, row, 3)

        tech_layout.addWidget(form_panel)
        self.tech_details_panel.setVisible(False)

        self.launch_browser_button = self._utility_button("配置浏览器", self._launch_debug_browser)
        self.capture_payload_button = self._utility_button("同步当前班级", self._capture_export_payload)
        self._set_capture_button_mode(False)

        controls_row = QHBoxLayout()
        controls_row.setSpacing(8)
        controls_row.addWidget(self.launch_browser_button)
        controls_row.addWidget(self.capture_payload_button)
        controls_row.addWidget(self.tech_toggle_button)
        controls_row.addStretch(1)

        outer.addLayout(controls_row)
        outer.addWidget(self.tech_details_panel)
        return group

    def _build_quick_group(self) -> QGroupBox:
        group = QGroupBox("课中执行")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.realtime_time_combo = QComboBox()
        for stage_key, label in REALTIME_STAGE_OPTIONS:
            self.realtime_time_combo.addItem(label, stage_key)
        self._set_combo_value_by_data(self.realtime_time_combo, "first")
        self.realtime_time_combo.currentTextChanged.connect(self._refresh_realtime_button_text)
        self._compact_field(self.realtime_time_combo)
        self.realtime_time_combo.setMaximumWidth(170)

        section_hint = QLabel("上课时先在这里生成名单，再在预览窗口里继续执行一键群发。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 4)

        layout.addWidget(QLabel("名单场景"), 1, 0)
        layout.addWidget(self.realtime_time_combo, 1, 1)
        self.realtime_execute_button = self._primary_button("生成名单", self._run_realtime)
        layout.addWidget(self.realtime_execute_button, 1, 2)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        action_grid.addWidget(self._secondary_button("仅下载 CRM", self._run_download_only), 0, 0)
        action_grid.addWidget(self._secondary_button("打开输出目录", self._open_output_dir), 0, 1)
        action_grid.addWidget(self._secondary_button("测试当前配置", self._test_current_config), 0, 2)
        layout.addLayout(action_grid, 2, 0, 1, 4)

        self.message_toggle_button = self._utility_button("▸ 群发文案配置", self._toggle_message_details)
        layout.addWidget(self.message_toggle_button, 3, 0, 1, 2)

        self.message_details_panel = QFrame()
        self.message_details_panel.setObjectName("statusCard")
        message_layout = QGridLayout(self.message_details_panel)
        message_layout.setContentsMargins(14, 14, 14, 14)
        message_layout.setHorizontalSpacing(10)
        message_layout.setVerticalSpacing(8)

        self.first_message_input = QPlainTextEdit()
        self.second_message_input = QPlainTextEdit()
        self.final_message_input = QPlainTextEdit()
        for editor in [self.first_message_input, self.second_message_input, self.final_message_input]:
            editor.setPlaceholderText("可自定义群发文案")
            editor.setMinimumHeight(72)
            editor.setMaximumHeight(72)

        message_layout.addWidget(QLabel("第一轮文案"), 0, 0)
        message_layout.addWidget(self.first_message_input, 0, 1)
        message_layout.addWidget(QLabel("第二轮文案"), 1, 0)
        message_layout.addWidget(self.second_message_input, 1, 1)
        message_layout.addWidget(QLabel("电话跟进文案"), 2, 0)
        message_layout.addWidget(self.final_message_input, 2, 1)
        self.message_details_panel.setVisible(False)
        layout.addWidget(self.message_details_panel, 4, 0, 1, 4)
        return group

    def _build_schedule_group(self) -> QGroupBox:
        group = QGroupBox("自动课堂流程")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.first_enabled_checkbox = QCheckBox("启用")
        self.second_enabled_checkbox = QCheckBox("启用")
        self.final_enabled_checkbox = QCheckBox("启用")
        for checkbox in [self.first_enabled_checkbox, self.second_enabled_checkbox, self.final_enabled_checkbox]:
            checkbox.setChecked(True)

        self.schedule_one_click_checkbox = QCheckBox("自动一键群发（需手动点击发送）")
        self.schedule_one_click_checkbox.setChecked(False)

        self.first_time_input = QLineEdit("19:05")
        self.second_time_input = QLineEdit("19:20")
        self.final_time_input = QLineEdit("19:40")
        for field in [self.first_time_input, self.second_time_input, self.final_time_input]:
            self._compact_field(field)
            field.setMaximumWidth(170)

        self.schedule_status_label = QLabel(self._schedule_status_text)
        self.schedule_status_label.setObjectName("techText")

        layout.addWidget(QLabel("第一轮提醒"), 0, 0)
        layout.addWidget(self.first_enabled_checkbox, 0, 1)
        layout.addWidget(self.first_time_input, 0, 2)

        layout.addWidget(QLabel("第二轮提醒"), 1, 0)
        layout.addWidget(self.second_enabled_checkbox, 1, 1)
        layout.addWidget(self.second_time_input, 1, 2)

        layout.addWidget(QLabel("电话跟进"), 2, 0)
        layout.addWidget(self.final_enabled_checkbox, 2, 1)
        layout.addWidget(self.final_time_input, 2, 2)

        layout.addWidget(self.schedule_one_click_checkbox, 3, 0, 1, 3)

        self.start_schedule_button = self._primary_button("启动定时", self._start_schedule)
        self.stop_schedule_button = self._utility_button("停止定时", self._stop_schedule)
        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(10)
        buttons_row.addWidget(self.start_schedule_button)
        buttons_row.addWidget(self.stop_schedule_button)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row, 4, 0, 1, 3)
        layout.addWidget(self.schedule_status_label, 5, 0, 1, 3)
        return group

    def _build_study_group(self) -> QGroupBox:
        group = QGroupBox("课后完课")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        section_hint = QLabel("下课后在这里查看完课情况，并继续补齐课后跟进能力。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 3)

        self.study_sheet_export_button = self._primary_button("生成完课情况", self._run_now)
        layout.addWidget(self.study_sheet_export_button, 1, 0, 1, 1)

        self.export_study_report_button = self._secondary_button("导出学情表", self._export_study_sheet_report)
        self.export_study_report_button.setMaximumWidth(160)
        layout.addWidget(self.export_study_report_button, 1, 1, 1, 1)

        self.teacher_notes_button = self._secondary_button("打开备注表", self._open_teacher_notes)
        layout.addWidget(self.teacher_notes_button, 1, 2, 1, 1)

        self.study_toggle_button = self._utility_button("▶ 学情参数配置", self._toggle_study_details)
        layout.addWidget(self.study_toggle_button, 2, 0, 1, 2)

        self.study_details_panel = QFrame()
        self.study_details_panel.setObjectName("statusCard")
        details_layout = QVBoxLayout(self.study_details_panel)
        details_layout.setContentsMargins(14, 14, 14, 14)
        details_layout.setSpacing(8)

        study_hint = QLabel("每行填写一条锚点学生：标签 = 学生ID1, 学生ID2")
        study_hint.setObjectName("hintText")
        study_hint.setWordWrap(True)
        details_layout.addWidget(study_hint)

        self.study_anchor_editor = QPlainTextEdit()
        self.study_anchor_editor.setPlaceholderText("例如：C03068 / 周五晚 = 2001, 2002")
        self.study_anchor_editor.setMinimumHeight(92)
        self.study_anchor_editor.setMaximumHeight(120)
        details_layout.addWidget(self.study_anchor_editor)
        self.study_details_panel.setVisible(False)
        layout.addWidget(self.study_details_panel, 3, 0, 1, 3)

        self.study_sheet_status_label = QLabel("课后学情：尚未导出学情表")
        self.study_sheet_status_label.setObjectName("techText")
        layout.addWidget(self.study_sheet_status_label, 4, 0, 1, 3)
        return group

    def _build_log_group(self) -> QGroupBox:
        group = QGroupBox("运行日志")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(220)
        self.log_view.setMaximumHeight(320)
        layout.addWidget(self.log_view)
        return group

    def _build_quick_group(self) -> QGroupBox:
        group = QGroupBox("课中执行")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.realtime_time_combo = QComboBox()
        for stage_key, label in REALTIME_STAGE_OPTIONS:
            self.realtime_time_combo.addItem(label, stage_key)
        self._set_combo_value_by_data(self.realtime_time_combo, "first")
        self.realtime_time_combo.currentTextChanged.connect(self._refresh_realtime_button_text)
        self._compact_field(self.realtime_time_combo)
        self.realtime_time_combo.setMaximumWidth(170)

        self.realtime_custom_time_combo = QComboBox()
        self.realtime_custom_time_combo.setEditable(True)
        self._compact_field(self.realtime_custom_time_combo)
        self.realtime_custom_time_combo.setMaximumWidth(120)
        self._refresh_quick_time_choices()

        section_hint = QLabel("上课时先在这里生成名单，再在预览窗口里继续执行一键群发。")
        section_hint.setObjectName("hintText")
        section_hint.setWordWrap(True)
        layout.addWidget(section_hint, 0, 0, 1, 5)

        layout.addWidget(QLabel("名单场景"), 1, 0)
        layout.addWidget(self.realtime_time_combo, 1, 1)
        layout.addWidget(QLabel("时间"), 1, 2)
        layout.addWidget(self.realtime_custom_time_combo, 1, 3)
        self.realtime_execute_button = self._primary_button("生成名单", self._run_realtime)
        layout.addWidget(self.realtime_execute_button, 1, 4)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        action_grid.addWidget(self._secondary_button("仅下载 CRM", self._run_download_only), 0, 0)
        action_grid.addWidget(self._secondary_button("打开输出目录", self._open_output_dir), 0, 1)
        action_grid.addWidget(self._secondary_button("测试当前配置", self._test_current_config), 0, 2)
        layout.addLayout(action_grid, 2, 0, 1, 5)

        self.message_toggle_button = self._utility_button("▸ 群发文案配置", self._toggle_message_details)
        layout.addWidget(self.message_toggle_button, 3, 0, 1, 2)

        self.message_details_panel = QFrame()
        self.message_details_panel.setObjectName("statusCard")
        message_layout = QGridLayout(self.message_details_panel)
        message_layout.setContentsMargins(14, 14, 14, 14)
        message_layout.setHorizontalSpacing(10)
        message_layout.setVerticalSpacing(8)

        self.first_message_input = QPlainTextEdit()
        self.second_message_input = QPlainTextEdit()
        self.final_message_input = QPlainTextEdit()
        for editor in [self.first_message_input, self.second_message_input, self.final_message_input]:
            editor.setPlaceholderText("可自定义群发文案")
            editor.setMinimumHeight(72)
            editor.setMaximumHeight(72)

        message_layout.addWidget(QLabel("第一轮文案"), 0, 0)
        message_layout.addWidget(self.first_message_input, 0, 1)
        message_layout.addWidget(QLabel("第二轮文案"), 1, 0)
        message_layout.addWidget(self.second_message_input, 1, 1)
        message_layout.addWidget(QLabel("电话跟进文案"), 2, 0)
        message_layout.addWidget(self.final_message_input, 2, 1)
        self.message_details_panel.setVisible(False)
        layout.addWidget(self.message_details_panel, 4, 0, 1, 5)
        return group

    def _build_schedule_group(self) -> QGroupBox:
        group = QGroupBox("自动课堂流程")
        layout = QGridLayout(group)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)

        self.first_enabled_checkbox = QCheckBox("启用")
        self.second_enabled_checkbox = QCheckBox("启用")
        self.final_enabled_checkbox = QCheckBox("启用")
        for checkbox in [self.first_enabled_checkbox, self.second_enabled_checkbox, self.final_enabled_checkbox]:
            checkbox.setChecked(True)

        self.schedule_one_click_checkbox = QCheckBox("自动一键群发（需手动点击发送）")
        self.schedule_one_click_checkbox.setChecked(False)

        self.first_time_input = QLineEdit("19:05")
        self.second_time_input = QLineEdit("19:20")
        self.final_time_input = QLineEdit("19:40")
        for field in [self.first_time_input, self.second_time_input, self.final_time_input]:
            self._compact_field(field)
            field.setMaximumWidth(170)
            field.textChanged.connect(self._refresh_quick_time_choices)

        self.schedule_status_label = QLabel(self._schedule_status_text)
        self.schedule_status_label.setObjectName("techText")

        layout.addWidget(QLabel("第一轮提醒"), 0, 0)
        layout.addWidget(self.first_enabled_checkbox, 0, 1)
        layout.addWidget(self.first_time_input, 0, 2)

        layout.addWidget(QLabel("第二轮提醒"), 1, 0)
        layout.addWidget(self.second_enabled_checkbox, 1, 1)
        layout.addWidget(self.second_time_input, 1, 2)

        layout.addWidget(QLabel("电话跟进"), 2, 0)
        layout.addWidget(self.final_enabled_checkbox, 2, 1)
        layout.addWidget(self.final_time_input, 2, 2)

        layout.addWidget(self.schedule_one_click_checkbox, 3, 0, 1, 3)

        self.start_schedule_button = self._primary_button("启动定时", self._start_schedule)
        self.stop_schedule_button = self._utility_button("停止定时", self._stop_schedule)
        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(10)
        buttons_row.addWidget(self.start_schedule_button)
        buttons_row.addWidget(self.stop_schedule_button)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row, 4, 0, 1, 3)
        layout.addWidget(self.schedule_status_label, 5, 0, 1, 3)
        self._refresh_quick_time_choices()
        return group

    def _run_realtime(self, *, auto_run_one_click: bool = False) -> Path | None:
        try:
            stage = self._get_selected_realtime_stage()
            time_point = self._get_selected_realtime_time_point(stage)
            self._persist_runtime_realtime_time_config(stage, time_point)
            return self._run_command(
                ["realtime", time_point],
                "realtime",
                time_point,
                auto_run_one_click=auto_run_one_click,
            )
        except Exception as exc:
            QMessageBox.critical(self, "执行失败", str(exc))
            return None

    def _run_download_only(self) -> None:
        try:
            stage = self._get_selected_realtime_stage()
            time_point = self._get_selected_realtime_time_point(stage)
            self._persist_runtime_realtime_time_config(stage, time_point)
            self._run_command(["--download-only", "realtime", time_point], "realtime", None)
        except Exception as exc:
            QMessageBox.critical(self, "执行失败", str(exc))

    def _resolve_panel_path_for_shift_pool(self) -> Path:
        """Resolve the most relevant panel file to use for one-click messaging."""
        stage = self._get_selected_realtime_stage()
        selected_text = ""
        if hasattr(self, "realtime_custom_time_combo"):
            selected_text = self.realtime_custom_time_combo.currentText().strip()

        preferred_time_point = (
            selected_text
            if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", selected_text)
            else self._resolve_stage_to_time_point(stage)
        )
        preferred_panel = _find_latest_panel(self.paths["output_dir"], "realtime", preferred_time_point)
        if preferred_panel is not None:
            return preferred_panel

        now_panel = self.paths["output_dir"] / "execution_panel_now.txt"
        realtime_panels = sorted(
            self.paths["output_dir"].glob("execution_panel_*.txt"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for candidate in realtime_panels:
            if candidate.is_file():
                return candidate
        if now_panel.exists():
            return now_panel
        raise FileNotFoundError("请先生成一份执行面板，再执行一键群发。")

    def _show_toast(self, title: str, message: str, timeout_ms: int = 3200) -> None:
        existing_toast = getattr(self, "_active_toast", None)
        if isinstance(existing_toast, QWidget):
            existing_toast.close()
            existing_toast.deleteLater()

        toast = QFrame(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        toast.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        toast.setObjectName("toastMessage")
        toast.setStyleSheet(
            """
            QFrame#toastMessage {
                background: rgba(17, 24, 39, 0.96);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 14px;
            }
            QLabel#toastTitle {
                color: #ffffff;
                font-size: 14px;
                font-weight: 700;
            }
            QLabel#toastText {
                color: #e5e7eb;
                font-size: 13px;
            }
            """
        )

        layout = QVBoxLayout(toast)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        title_label = QLabel(title)
        title_label.setObjectName("toastTitle")
        layout.addWidget(title_label)

        message_label = QLabel(message)
        message_label.setObjectName("toastText")
        message_label.setWordWrap(True)
        layout.addWidget(message_label)

        toast.adjustSize()
        toast.resize(max(toast.width(), 320), toast.height())

        screen = self.windowHandle().screen() if self.windowHandle() else QApplication.primaryScreen()
        available_geometry = screen.availableGeometry() if screen is not None else self.geometry()
        x = available_geometry.right() - toast.width() - 18
        y = available_geometry.bottom() - toast.height() - 18
        toast.move(x, y)
        toast.show()

        self._active_toast = toast

        def _close_toast() -> None:
            if self._active_toast is toast:
                self._active_toast = None
            toast.close()
            toast.deleteLater()

        QTimer.singleShot(timeout_ms, _close_toast)

    def _handle_payload_capture_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        page_url = str(payload.get("page_url", "")).strip()
        mode = str(payload.get("mode", "")).strip()
        if page_url:
            self.start_url_input.setText(page_url)
            self._append_log(f"已自动更新班级页地址：{page_url}")
        if mode:
            self._append_log(f"已抓取并保存 {mode} 导出参数。")
        cookie_length = int(payload.get("cookie_length", 0) or 0)
        if cookie_length:
            self._append_log(f"已同步当前登录状态，长度 {cookie_length}。")
        self._refresh_from_disk()
        self._append_log("班级设置记录完成。")
        self._show_toast("同步完成", "已保存当前导出参数，并自动记录班级页地址。")

    def _test_current_config(self) -> None:
        try:
            stage = self._get_selected_realtime_stage()
            realtime_point = self._resolve_stage_to_time_point(stage)
            self._run_command(["--download-only", "realtime", realtime_point], "realtime", None)
            self._run_command(["--download-only", "now"], "t1", None)
            self._show_toast("测试完成", "实时跟进和完课情况下载测试都通过了。")
        except Exception as exc:
            QMessageBox.critical(self, "测试失败", str(exc))

    def _handle_shift_pool_import_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        ids_count = int(payload.get("ids_count", 0))
        selected_count = int(payload.get("selected_count", 0))
        panel_path = str(payload.get("panel_path", "")).strip()
        qywx_clicked = bool(payload.get("qywx_clicked", False))
        message_filled = bool(payload.get("message_filled", False))

        self._append_log(f"一键群发准备完成：已导入 {ids_count} 个 ID，当前勾选 {selected_count} 条。")
        if panel_path:
            self._append_log(f"导入来源：{panel_path}")
        if qywx_clicked:
            self._append_log("已点击企微群发。")
        if message_filled:
            self._append_log("已自动填入群发文案。")

        detail_lines = [
            f"已导入 {ids_count} 个 ID，并完成表格全选。",
            f"当前勾选数量：{selected_count}",
        ]
        if qywx_clicked:
            detail_lines.append("已点击企微群发。")
        if message_filled:
            detail_lines.append("已自动填入群发文案。")
        self._show_toast("一键群发准备完成", "\n".join(detail_lines), timeout_ms=4200)

    def _handle_study_sheet_success(self, result: object) -> None:
        payload = result if isinstance(result, dict) else {}
        output_value = str(payload.get("output_path", "")).strip()
        output_path = Path(output_value) if output_value else None
        source_paths = payload.get("source_paths", [])
        if isinstance(source_paths, (list, tuple)):
            source_names = [Path(str(path)).name for path in source_paths if str(path).strip()]
            if source_names:
                self._append_log(f"学情来源：{'、'.join(source_names)}")
        if output_path:
            self._append_log(f"学情表已生成：{output_path.name}")
            if isinstance(getattr(self, "study_sheet_status_label", None), QLabel):
                self.study_sheet_status_label.setText(f"课后学情：已生成 {output_path.name}")
            self._open_path(output_path)
            self._show_toast("导出完成", f"学情表已生成：{output_path.name}")

    def _apply_header_status_indicator(self) -> None:
        if self._header_status_ready:
            color = "#16a34a" if self._header_status_blink_on else "#bbf7d0"
            border = "#15803d" if self._header_status_blink_on else "#4ade80"
            size = 12
        else:
            color = "#ef4444"
            border = "#dc2626"
            size = 12

        self.header_status_dot.setFixedSize(size, size)
        self.header_status_dot.setStyleSheet(
            "background:{color};"
            "border:2px solid {border};"
            "border-radius:{radius}px;"
            "min-width:{size}px; max-width:{size}px;"
            "min-height:{size}px; max-height:{size}px;"
            .format(color=color, border=border, radius=size // 2, size=size)
        )

    def _toggle_header_status_blink(self) -> None:
        if self._header_status_ready:
            self._header_status_blink_on = not self._header_status_blink_on
        else:
            self._header_status_blink_on = True
        self._apply_header_status_indicator()

    def _refresh_status(self) -> None:
        realtime_summary = _summarize_payload(self.config, "realtime", "课中参数")
        now_summary = _summarize_payload(self.config, "now", "课后参数")
        self.realtime_summary_label.setText(realtime_summary)
        self.now_summary_label.setText(now_summary)
        self.technical_realtime_label.setText(realtime_summary)
        self.technical_now_label.setText(now_summary)

        crm_config = self.config.get("crm", {})
        browser_cookie = crm_config.get("browser_cookie", {}) if isinstance(crm_config, dict) else {}
        start_url = str(browser_cookie.get("start_url", "")).strip() if isinstance(browser_cookie, dict) else ""
        cookie_value = str(crm_config.get("cookie", "")).strip() if isinstance(crm_config, dict) else ""
        mode_overrides = crm_config.get("mode_payload_overrides", {}) if isinstance(crm_config, dict) else {}
        cookie_text = "登录状态：已准备" if cookie_value else "登录状态：未准备"
        self.cookie_status_label.setText(cookie_text)
        self.technical_cookie_label.setText(cookie_text)

        current_user = _build_user_mode_summary(self.config, "realtime")
        self.realtime_info_card["class_label"].setText(f"班级：{current_user['class_name']}")
        self.realtime_info_card["course_label"].setText(f"课程：{current_user['course_name']}")
        self.realtime_info_card["time_label"].setText(f"时间：{current_user['class_time']}")

        lines = [
            f"敏感配置：{'已找到' if self.secrets_path.exists() else '未找到'}",
            f"登录状态：{'已准备' if cookie_value else '未准备'}",
            f"当前班级配置：{'已准备' if isinstance(mode_overrides.get('realtime'), dict) else '未准备'}",
            f"班级页：{'已记录' if start_url else '未记录'}",
            f"输出目录：{'可写' if self.paths['output_dir'].exists() else '不可写'}",
        ]
        ready_count = sum(1 for line in lines if any(token in line for token in ["已找到", "已准备", "已记录", "可写"]))
        self.header_status_label.setText(f"准备状态：{ready_count}/{len(lines)} 已就绪")
        self._header_status_ready = ready_count == len(lines)
        self._header_status_blink_on = True
        self._apply_header_status_indicator()
        self.header_status_label.setToolTip("\n".join(lines))

    def _apply_active_tab(self, tab_name: str) -> None:
        """Keep compatibility with the legacy tab API when the header tabs are hidden."""
        self.active_tab_name = tab_name
        tab_buttons = getattr(self, "tab_buttons", None)
        if not isinstance(tab_buttons, dict):
            return

        for name, button in tab_buttons.items():
            button.setProperty("active", "true" if name == tab_name else "false")
            style = button.style()
            style.unpolish(button)
            style.polish(button)

    def _setup_tray_icon(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        tray_icon = self.windowIcon()
        if tray_icon.isNull():
            tray_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)

        self._tray_icon = QSystemTrayIcon(tray_icon, self)
        self._tray_icon.setToolTip("Classflow Agent")

        tray_menu = QMenu(self)
        show_action = QAction("显示主窗口", self)
        hide_action = QAction("隐藏到托盘", self)
        exit_action = QAction("退出", self)

        show_action.triggered.connect(self._restore_from_tray)
        hide_action.triggered.connect(lambda: self._hide_to_tray(show_notice=False))
        exit_action.triggered.connect(self._quit_from_tray)

        tray_menu.addAction(show_action)
        tray_menu.addAction(hide_action)
        tray_menu.addSeparator()
        tray_menu.addAction(exit_action)

        self._tray_icon.setContextMenu(tray_menu)
        self._tray_icon.activated.connect(self._handle_tray_activated)
        self._tray_icon.show()

    def _handle_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            if self.isHidden():
                self._restore_from_tray()
            else:
                self._hide_to_tray(show_notice=False)

    def _hide_to_tray(self, *, show_notice: bool = True) -> None:
        if self._tray_icon is None:
            return
        self.hide()
        if show_notice and not self._tray_notice_shown:
            self._tray_icon.showMessage(
                "Classflow Agent",
                "已隐藏到系统托盘，双击右下角图标可恢复窗口。",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )
            self._tray_notice_shown = True

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_from_tray(self) -> None:
        self._tray_exit_requested = True
        if self._tray_icon is not None:
            self._tray_icon.hide()
        self.close()

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and self._tray_icon is not None:
            QTimer.singleShot(0, self._hide_to_tray)
        super().changeEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._tray_icon is not None and not self._tray_exit_requested:
            event.ignore()
            self._hide_to_tray(show_notice=True)
            return
        self.schedule_timer.stop()
        self.header_status_blink_timer.stop()
        if self._tray_icon is not None:
            self._tray_icon.hide()
        super().closeEvent(event)


def launch_ui() -> None:
    """Launch the PySide6 UI."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Classflow Agent")
    app.setQuitOnLastWindowClosed(False)

    window = ClassflowQtWindow()

    window.show()
    app.exec()


if __name__ == "__main__":
    launch_ui()
