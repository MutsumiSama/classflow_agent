"""Tests for CRM payload shortcut overrides."""

from __future__ import annotations

from pathlib import Path
import unittest

from src.api_client import CRMApiClient
from src.main import load_mode_payload_override


class CRMApiClientPayloadTests(unittest.TestCase):
    """Verify CRM payload shortcut fields sync nested course lists."""

    def test_shortcut_fields_override_default_payload(self) -> None:
        config = {
            "crm": {
                "export_url": "https://example.com/export",
                "cookie": "cookie=value",
                "default_payload": {
                    "term_id": 1,
                    "class_id": 2,
                    "course_ids": [1001, 1002],
                    "openCourseList": [
                        {"courseId": 1001, "paramValue": [0, 1], "isAllSelect": True},
                        {"courseId": 1002, "paramValue": [0, 1], "isAllSelect": True},
                    ],
                    "workStateList": [
                        {
                            "courseId": 1001,
                            "paramValue": ["NOT_SUBMIT", "PASS"],
                            "isAllSelect": True,
                        },
                        {
                            "courseId": 1002,
                            "paramValue": ["NOT_SUBMIT", "PASS"],
                            "isAllSelect": True,
                        },
                    ],
                },
                "term_id": 9,
                "class_id": 10,
                "course_ids": [2001, 2002],
            }
        }

        client = CRMApiClient(config=config, raw_dir=Path("."))
        payload = client.build_payload()

        self.assertEqual(payload["term_id"], 9)
        self.assertEqual(payload["class_id"], 10)
        self.assertEqual(payload["course_ids"], [2001, 2002])
        self.assertEqual(
            [item["courseId"] for item in payload["openCourseList"]],
            [2001, 2002],
        )
        self.assertEqual(
            [item["courseId"] for item in payload["workStateList"]],
            [2001, 2002],
        )

    def test_explicit_cli_overrides_take_priority(self) -> None:
        config = {
            "crm": {
                "export_url": "https://example.com/export",
                "cookie": "cookie=value",
                "default_payload": {
                    "term_id": 1,
                    "class_id": 2,
                    "course_ids": [1001],
                    "weekTestList": [
                        {"courseId": 1001, "paramValue": [0, 1], "isAllSelect": True},
                    ],
                },
                "term_id": 9,
                "class_id": 10,
                "course_ids": [2001],
            }
        }

        client = CRMApiClient(config=config, raw_dir=Path("."))
        payload = client.build_payload(term_id=11, class_id=12, course_ids=[3001, 3002])

        self.assertEqual(payload["term_id"], 11)
        self.assertEqual(payload["class_id"], 12)
        self.assertEqual(payload["course_ids"], [3001, 3002])
        self.assertEqual(
            [item["courseId"] for item in payload["weekTestList"]],
            [3001, 3002],
        )

    def test_config_payload_override_can_hold_full_copy_object(self) -> None:
        config = {
            "crm": {
                "export_url": "https://example.com/export",
                "cookie": "cookie=value",
                "default_payload": {
                    "term_id": 1,
                    "class_id": 2,
                    "course_ids": [1001, 1002],
                    "openCourseList": [
                        {"courseId": 1001, "paramValue": [0, 1], "isAllSelect": True},
                        {"courseId": 1002, "paramValue": [0, 1], "isAllSelect": True},
                    ],
                },
                "payload_override": {
                    "term_id": 17077,
                    "class_id": 122508,
                    "course_ids": [9337, 9338],
                    "openCourseList": [
                        {"courseId": 9337, "paramValue": [0, 1], "isAllSelect": True},
                        {"courseId": 9338, "paramValue": [0, 1], "isAllSelect": True},
                    ],
                },
            }
        }

        client = CRMApiClient(config=config, raw_dir=Path("."))
        payload = client.build_payload()

        self.assertEqual(payload["term_id"], 17077)
        self.assertEqual(payload["class_id"], 122508)
        self.assertEqual(payload["course_ids"], [9337, 9338])
        self.assertEqual(
            [item["courseId"] for item in payload["openCourseList"]],
            [9337, 9338],
        )

    def test_mode_payload_override_supports_realtime_and_now(self) -> None:
        config = {
            "crm": {
                "mode_payload_overrides": {
                    "realtime": {
                        "term_id": 17077,
                        "class_id": 122508,
                        "course_ids": [9337],
                    },
                    "now": {
                        "term_id": 17077,
                        "class_id": 122508,
                        "course_ids": [9337, 9338],
                    },
                }
            }
        }

        realtime_override = load_mode_payload_override(config=config, mode="realtime")
        now_override = load_mode_payload_override(config=config, mode="t1")

        self.assertEqual(realtime_override["course_ids"], [9337])
        self.assertEqual(now_override["course_ids"], [9337, 9338])

    def test_export_url_keeps_course_detail_path(self) -> None:
        config = {
            "crm": {
                "export_url": "https://api-codecamp-crm.codemao.cn/annual/class/course-detail/export",
                "cookie": "cookie=value",
                "default_payload": {"term_id": 1, "class_id": 2, "course_ids": [3]},
            }
        }

        client = CRMApiClient(config=config, raw_dir=Path("."))

        self.assertEqual(
            client.export_url,
            "https://api-codecamp-crm.codemao.cn/annual/class/course-detail/export",
        )


if __name__ == "__main__":
    unittest.main()
