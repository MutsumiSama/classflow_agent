"""Tests for realtime snapshot behavior based on first-lesson rows."""

from __future__ import annotations

import unittest

import pandas as pd

from src.rules_realtime import generate_realtime_outputs


class RealtimeSnapshotTests(unittest.TestCase):
    """Realtime snapshot rule tests."""

    def test_realtime_uses_first_lesson_and_checkpoint_time(self) -> None:
        """Realtime should only inspect the first lesson row per student at the given checkpoint."""
        df = pd.DataFrame(
            [
                {
                    "student_name": "Alice",
                    "student_id": "S001",
                    "course_progress": "1-1-第一节",
                    "attended_time": "2026-03-07 19:48",
                    "completed_time": None,
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
                {
                    "student_name": "Alice",
                    "student_id": "S001",
                    "course_progress": "2-2-第二节",
                    "attended_time": "2026-03-07 20:11",
                    "completed_time": None,
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
                {
                    "student_name": "Bob",
                    "student_id": "S002",
                    "course_progress": "1-1-第一节",
                    "attended_time": "2026-03-07 19:00",
                    "completed_time": None,
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
            ]
        )

        outputs = generate_realtime_outputs(df=df, time_point="19:05")

        self.assertEqual(outputs["unattended"]["student_name"].tolist(), ["Alice"])
        self.assertEqual(outputs["attended_not_completed"]["student_name"].tolist(), ["Bob"])

    def test_realtime_treats_later_lesson_attendance_as_attended(self) -> None:
        """Students who directly enter a later lesson should not remain in unattended."""
        df = pd.DataFrame(
            [
                {
                    "student_name": "Alice",
                    "student_id": "S001",
                    "course_progress": "3-3-第三节",
                    "attended_time": None,
                    "completed_time": None,
                    "is_attended": False,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
                {
                    "student_name": "Alice",
                    "student_id": "S001",
                    "course_progress": "4-4-第四节",
                    "attended_time": "2026-03-07 19:00",
                    "completed_time": None,
                    "is_attended": True,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
                {
                    "student_name": "Bob",
                    "student_id": "S002",
                    "course_progress": "3-3-第三节",
                    "attended_time": None,
                    "completed_time": None,
                    "is_attended": False,
                    "is_completed": False,
                    "is_leave": False,
                    "is_self_study": False,
                },
            ]
        )

        outputs = generate_realtime_outputs(df=df, time_point="19:05")

        self.assertEqual(outputs["unattended"]["student_name"].tolist(), ["Bob"])
        self.assertEqual(outputs["attended_not_completed"]["student_name"].tolist(), ["Alice"])


if __name__ == "__main__":
    unittest.main()
