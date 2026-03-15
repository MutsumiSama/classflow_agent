"""Tests for schedule mode and realtime aliases."""

from __future__ import annotations

import unittest
from datetime import datetime

from src.main import build_pending_schedule_plan, parse_cli_args, resolve_schedule_settings
from src.ui import PAYLOAD_TARGET_LABEL_TO_MODE


class RealtimeAliasTests(unittest.TestCase):
    """CLI alias behavior tests."""

    def test_first_alias_maps_to_realtime_1905(self) -> None:
        """The `first` alias should map to realtime 19:05."""
        args = parse_cli_args(["first"])
        self.assertEqual(args.mode, "realtime")
        self.assertEqual(args.time, "19:05")

    def test_final_alias_preserves_common_arguments(self) -> None:
        """Aliases should still allow shared CLI options."""
        args = parse_cli_args(["--download-only", "final"])
        self.assertEqual(args.mode, "realtime")
        self.assertEqual(args.time, "19:40")
        self.assertTrue(args.download_only)

    def test_ui_mode_is_supported(self) -> None:
        """The ui mode should be parsed as a standalone entry."""
        args = parse_cli_args(["ui"])
        self.assertEqual(args.mode, "ui")

    def test_realtime_accepts_afternoon_stage(self) -> None:
        """Realtime should also accept 15:xx checkpoints."""
        args = parse_cli_args(["realtime", "15:40"])
        self.assertEqual(args.mode, "realtime")
        self.assertEqual(args.time, "15:40")

    def test_now_alias_maps_to_followup_mode(self) -> None:
        """The `now` alias should map to the follow-up flow."""
        args = parse_cli_args(["now"])
        self.assertEqual(args.mode, "t1")


class ScheduleModeTests(unittest.TestCase):
    """Schedule mode helper tests."""

    def test_schedule_mode_parses_times_and_poll_seconds(self) -> None:
        """Schedule mode should accept explicit times and poll interval."""
        args = parse_cli_args(["schedule", "--times", "19:05", "19:40", "--poll-seconds", "15"])
        self.assertEqual(args.mode, "schedule")
        self.assertEqual(args.times, ["19:05", "19:40"])
        self.assertEqual(args.poll_seconds, 15)

    def test_resolve_schedule_settings_uses_config_defaults(self) -> None:
        """Config defaults should be used when CLI schedule args are omitted."""
        args = parse_cli_args(["schedule"])
        config = {
            "schedule": {
                "realtime_times": ["19:20", "19:40"],
                "poll_seconds": 12,
            }
        }

        schedule_times, poll_seconds = resolve_schedule_settings(args, config)

        self.assertEqual(schedule_times, ["19:20", "19:40"])
        self.assertEqual(poll_seconds, 12)

    def test_build_pending_schedule_plan_skips_past_times(self) -> None:
        """Only the remaining checkpoints for today should be scheduled."""
        now = datetime(2026, 3, 13, 19, 10, 0)
        plan = build_pending_schedule_plan(["19:05", "19:20", "19:40"], now=now)

        self.assertEqual([item[0] for item in plan], ["19:20", "19:40"])


class UiLabelTests(unittest.TestCase):
    """UI wording helper tests."""

    def test_payload_target_labels_map_to_internal_modes(self) -> None:
        """Teacher-facing payload labels should still map to internal mode keys."""
        self.assertEqual(PAYLOAD_TARGET_LABEL_TO_MODE["实时跟进"], "realtime")
        self.assertEqual(PAYLOAD_TARGET_LABEL_TO_MODE["完课情况"], "now")


if __name__ == "__main__":
    unittest.main()
