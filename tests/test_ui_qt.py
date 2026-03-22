"""Regression tests for the PySide6 desktop UI helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

from src import ui_qt


class UiQtTests(unittest.TestCase):
    """Cover Qt-specific config loading and friendly error messages."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_build_user_facing_command_error_handles_expired_token(self) -> None:
        message = ui_qt._build_user_facing_command_error(
            [
                "Requesting CRM export, attempt 1/3",
                'preview={"error_name":"ExpiredTokenResult","error_message":"token失效"}',
            ],
            1,
        )

        self.assertIn("登录状态已失效", message)
        self.assertIn("更新登录状态", message)

    def test_build_user_mode_summary_falls_back_to_payload_values(self) -> None:
        summary = ui_qt._build_user_mode_summary(
            {
                "crm": {
                    "mode_payload_overrides": {
                        "realtime": {
                            "class_id": 122510,
                            "course_ids": [9336],
                        }
                    }
                },
                "schedule": {
                    "ui_stage_times": {
                        "first": "19:05",
                    }
                },
            },
            "realtime",
        )

        self.assertEqual(summary["class_name"], "班级 ID 122510")
        self.assertEqual(summary["course_name"], "课程 ID 9336")
        self.assertEqual(summary["class_time"], "19:05")

    def test_load_state_from_config_reads_profile_and_remote_debugging_port(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default", "Profile 2"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)
            window.config = {
                "crm": {
                    "browser_cookie": {
                        "browser": "edge",
                        "enabled": False,
                        "profile": "Profile 2",
                        "remote_debugging_port": 9333,
                        "start_url": "https://example.com/class",
                    }
                },
                "execution_panel": {
                    "auto_open": False,
                    "time_configs": {
                        "19:05": {"message": "第一轮文案"},
                        "19:20": {"message": "第二轮文案"},
                        "19:40": {"message": "电话文案"},
                    },
                },
                "dingtalk": {
                    "enabled": True,
                    "webhook": "https://example.com/webhook",
                },
                "schedule": {
                    "ui_one_click_send": True,
                },
            }

            window._load_state_from_config()

            self.assertEqual(window.browser_combo.currentText(), "edge")
            self.assertEqual(window.profile_combo.currentText(), "Profile 2")
            self.assertEqual(window.debug_port_input.text(), "9333")
            self.assertEqual(window.start_url_input.text(), "https://example.com/class")
            self.assertEqual(window.delivery_mode_combo.currentText(), "推送到钉钉群")
            self.assertEqual(window.dingtalk_webhook_input.text(), "https://example.com/webhook")
            self.assertEqual(window.first_message_input.toPlainText(), "第一轮文案")
            self.assertEqual(window.second_message_input.toPlainText(), "第二轮文案")
            self.assertEqual(window.final_message_input.toPlainText(), "电话文案")
            self.assertTrue(window.schedule_one_click_checkbox.isChecked())

    def test_save_ui_preferences_persists_stage_messages(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        saved_payload: dict[str, object] = {}

        def fake_save(_path, payload):
            saved_payload.clear()
            saved_payload.update(payload)

        with (
            patch.object(window, "_load_or_create_secrets", return_value={"crm": {}, "execution_panel": {}}),
            patch("src.ui_qt.save_yaml_mapping", side_effect=fake_save),
        ):
            window.first_message_input.setPlainText("第一轮自定义文案")
            window.second_message_input.setPlainText("第二轮自定义文案")
            window.final_message_input.setPlainText("电话跟进自定义文案")
            window.schedule_one_click_checkbox.setChecked(True)
            window._save_ui_preferences()

        time_configs = saved_payload["execution_panel"]["time_configs"]
        self.assertEqual(time_configs["19:05"]["message"], "第一轮自定义文案")
        self.assertEqual(time_configs["19:20"]["message"], "第二轮自定义文案")
        self.assertEqual(time_configs["19:40"]["message"], "电话跟进自定义文案")
        self.assertTrue(saved_payload["schedule"]["ui_one_click_send"])

    def test_build_ui_display_from_class_page_title_parses_teacher_view(self) -> None:
        display = ui_qt._build_ui_display_from_class_page_title(
            {
                "schedule": {
                    "ui_stage_times": {
                        "first": "19:05",
                    }
                }
            },
            "realtime",
            "开课中 / 260306期【周五】 / C03068",
        )

        self.assertEqual(display["class_name"], "C03068")
        self.assertEqual(display["course_name"], "周五晚")
        self.assertEqual(display["class_time"], "260306期【周五】")

    def test_build_ui_display_from_class_page_title_infers_saturday_noon(self) -> None:
        display = ui_qt._build_ui_display_from_class_page_title(
            {
                "schedule": {
                    "ui_stage_times": {
                        "first": "15:05",
                    }
                }
            },
            "realtime",
            "开课中 / 260306期【周六】 / C03088",
        )

        self.assertEqual(display["course_name"], "周六午")

    def test_refresh_profiles_preserves_selected_profile(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default", "Profile 1", "Profile 2"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

            window._refresh_profiles(preferred_profile="Profile 2")

            self.assertEqual(window.profile_combo.currentText(), "Profile 2")

    def test_realtime_stage_selector_uses_teacher_facing_actions(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        self.assertEqual(window.realtime_time_combo.currentText(), "第一轮提醒")
        window.first_enabled_checkbox.setChecked(True)
        window.first_time_input.setText("19:05")
        self.assertEqual(window._resolve_stage_to_time_point("first"), "19:05")
        window.first_time_input.setText("15:05")
        self.assertEqual(window._resolve_stage_to_time_point("first"), "15:05")

    def test_build_cookie_read_failure_message_for_mac_check(self) -> None:
        message = ui_qt._build_cookie_read_failure_message(
            RuntimeError("MAC check failed"),
            None,
        )

        self.assertIn("受保护的 Cookie", message)
        self.assertIn("配置浏览器", message)

    def test_read_cookie_and_save_falls_back_to_debug_port_after_mac_check(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        captured_messages: list[tuple[str, str]] = []

        def fake_critical(_parent, title: str, message: str) -> None:
            captured_messages.append((title, message))

        with (
            patch("src.ui_qt.load_cookie_header", side_effect=RuntimeError("MAC check failed")),
            patch("src.ui_qt.load_cookie_header_from_debug_port", return_value="cookie=debug"),
            patch("src.ui_qt.save_yaml_mapping"),
            patch("src.ui_qt.QMessageBox.critical", side_effect=fake_critical),
        ):
            window.prefer_auto_cookie_checkbox.setChecked(False)
            window._read_cookie_and_save()

        self.assertFalse(captured_messages)
        self.assertIn("已准备", window.cookie_status_label.text())

    def test_cookie_read_prefers_debug_browser_when_port_is_ready(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        with (
            patch("src.ui_qt.wait_for_debug_port", return_value=True),
            patch("src.ui_qt.load_cookie_header_from_debug_port", return_value="cookie=debug"),
            patch("src.ui_qt.load_cookie_header") as local_loader,
            patch("src.ui_qt.save_yaml_mapping"),
        ):
            result = window._collect_cookie_task_result(
                browser="chrome",
                profile="Default",
                port=9222,
                prefer_auto_cookie=False,
                start_url="https://codecamp-crm.codemao.cn/layout/my-class",
            )

        local_loader.assert_not_called()
        self.assertEqual(result["cookie_length"], len("cookie=debug"))

    def test_cookie_and_payload_actions_use_background_runner(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        calls: list[tuple[str, str]] = []

        def fake_runner(**kwargs):
            calls.append((kwargs["error_title"], kwargs["busy_message"]))

        window._run_background_task = fake_runner  # type: ignore[method-assign]

        window._read_cookie_and_save()
        window._capture_export_payload()

        self.assertEqual(
            calls,
            [
                ("读取登录态失败", "正在更新登录状态，请稍候…"),
                ("抓取失败", "正在等待导出请求，请在浏览器里点一次导出…"),
            ],
        )


    def test_collect_payload_capture_result_saves_ui_display_summary(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        window.config = {
            "schedule": {
                "ui_stage_times": {
                    "first": "19:05",
                }
            }
        }

        saved_payload: dict[str, object] = {}

        def fake_save(_path, payload):
            saved_payload.clear()
            saved_payload.update(payload)

        with (
            patch(
                "src.ui_qt.capture_export_context_from_debug_port",
                return_value={
                    "payload": {"term_id": 1, "class_id": 2, "course_ids": [3]},
                    "page_url": "https://codecamp-crm.codemao.cn/layout/my-class?id=1",
                    "class_page_title": "开课中 / 260306期【周五】 / C03068",
                },
            ),
            patch("src.ui_qt.load_cookie_header_from_debug_port", return_value="foo=bar"),
            patch.object(window, "_load_or_create_secrets", return_value={"crm": {}}),
            patch("src.ui_qt.save_yaml_mapping", side_effect=fake_save),
        ):
            result = window._collect_payload_capture_result(
                port=9222,
                mode="realtime",
                browser="chrome",
                profile="Default",
            )

        self.assertEqual(result["class_page_title"], "开课中 / 260306期【周五】 / C03068")
        crm_config = saved_payload["crm"]
        self.assertEqual(crm_config["cookie"], "foo=bar")
        self.assertEqual(crm_config["ui_display"]["realtime"]["class_name"], "C03068")
        self.assertEqual(crm_config["ui_display"]["realtime"]["course_name"], "周五晚")


    def test_save_ui_preferences_persists_stage_messages_to_custom_schedule_times(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        saved_payload: dict[str, object] = {}

        def fake_save(_path, payload):
            saved_payload.clear()
            saved_payload.update(payload)

        with (
            patch.object(window, "_load_or_create_secrets", return_value={"crm": {}, "execution_panel": {}}),
            patch("src.ui_qt.save_yaml_mapping", side_effect=fake_save),
        ):
            window.first_time_input.setText("20:00")
            window.first_message_input.setPlainText("first message")
            window._save_ui_preferences()

        time_configs = saved_payload["execution_panel"]["time_configs"]
        self.assertEqual(time_configs["20:00"]["message"], "first message")
        self.assertEqual(time_configs["20:00"]["target_sheet"], "unattended")
        self.assertEqual(time_configs["20:00"]["audience"], "未到课学生")


    def test_save_ui_preferences_persists_delivery_mode_and_webhook(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        saved_payload: dict[str, object] = {}

        def fake_save(_path, payload):
            saved_payload.clear()
            saved_payload.update(payload)

        with (
            patch.object(window, "_load_or_create_secrets", return_value={"crm": {}}),
            patch("src.ui_qt.save_yaml_mapping", side_effect=fake_save),
        ):
            window.delivery_mode_combo.setCurrentText("推送到钉钉群")
            window.dingtalk_webhook_input.setText("https://example.com/webhook")
            window._save_ui_preferences()

        self.assertEqual(saved_payload["execution_panel"]["auto_open"], False)
        self.assertEqual(saved_payload["dingtalk"]["enabled"], True)
        self.assertEqual(saved_payload["dingtalk"]["webhook"], "https://example.com/webhook")

    def test_extract_student_ids_from_panel_reads_one_per_line(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            panel_path = Path(temp_dir) / "execution_panel_19_05.txt"
            panel_path.write_text(
                "【执行时间】\n19:05\n\n【ID 列表】\n12345\n23456\n\n【群发文案】\nhello\n",
                encoding="utf-8",
            )

            ids = ui_qt._extract_student_ids_from_panel(panel_path)

        self.assertEqual(ids, ["12345", "23456"])

    def test_import_current_panel_to_shift_pool_uses_background_runner(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        calls: list[tuple[str, str]] = []

        def fake_runner(**kwargs):
            calls.append((kwargs["error_title"], kwargs["busy_message"]))

        window._run_background_task = fake_runner  # type: ignore[method-assign]

        with patch.object(
            window,
            "_resolve_panel_path_for_shift_pool",
            return_value=Path("E:/Codemao/classflow_agent/data/output/execution_panel_19_05.txt"),
        ):
            window._import_current_panel_to_shift_pool()

        self.assertEqual(
            calls,
            [("一键群发失败", "正在打开分班池并执行群发准备，请稍候…")],
        )


    def test_get_selected_realtime_time_point_uses_current_time_by_default(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        with patch("src.ui_qt.time.strftime", return_value="20:00"):
            window.realtime_custom_time_combo.setCurrentText("当前时间")
            self.assertEqual(window._get_selected_realtime_time_point("first"), "20:00")

    def test_get_selected_realtime_time_point_respects_manual_override(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        window.realtime_custom_time_combo.setCurrentText("20:15")
        self.assertEqual(window._get_selected_realtime_time_point("first"), "20:15")

    def test_normalize_time_text_accepts_single_digit_hour(self) -> None:
        with patch("src.ui_qt.list_browser_profiles", return_value=["Default"]):
            window = ui_qt.ClassflowQtWindow()
            self.addCleanup(window.close)

        self.assertEqual(window._normalize_time_text("1:09"), "01:09")


if __name__ == "__main__":
    unittest.main()
