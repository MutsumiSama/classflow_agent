"""CLI entry point for Classflow Agent."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from src.api_client import CRMApiClient
from src.exporter import ExcelExporter
from src.notifier_dingtalk import DingtalkNotifier
from src.parser import ExcelParser
from src.rules_realtime import VALID_REALTIME_TIMES, generate_realtime_outputs
from src.rules_t1 import generate_t1_outputs
from src.utils import (
    build_timestamp,
    deep_merge_dicts,
    ensure_directories,
    find_latest_file,
    get_project_root,
    load_config,
    setup_logging,
)

REALTIME_ALIAS_MAP = {
    "first": "19:05",
    "second": "19:20",
    "final": "19:40",
}

FOLLOWUP_ALIAS_MAP = {
    "now": "t1",
}

REALTIME_TIME_CHOICES = sorted(VALID_REALTIME_TIMES)


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    """Add shared CLI arguments to a parser."""
    parser.add_argument(
        "--config",
        default=str(get_project_root() / "config.yaml"),
        help="Path to config.yaml",
    )
    parser.add_argument(
        "--input-file",
        default=None,
        help="Use an existing local Excel file instead of downloading from CRM.",
    )
    parser.add_argument(
        "--download-only",
        action="store_true",
        help="Only download CRM Excel and stop before parsing and exporting.",
    )
    parser.add_argument(
        "--crm-file-name",
        default=None,
        help="Optional file name for the downloaded CRM Excel.",
    )
    parser.add_argument(
        "--payload-file",
        default=None,
        help="Optional JSON file containing a full or partial CRM payload override.",
    )
    parser.add_argument("--term-id", type=int, default=None, help="Override CRM payload term_id")
    parser.add_argument("--class-id", type=int, default=None, help="Override CRM payload class_id")
    parser.add_argument(
        "--course-ids",
        nargs="*",
        type=int,
        default=None,
        help="Override CRM payload course_ids",
    )


def build_common_argument_parser() -> argparse.ArgumentParser:
    """Create a parser that only knows shared optional arguments."""
    parser = argparse.ArgumentParser(add_help=False)
    add_common_arguments(parser)
    return parser


def build_argument_parser() -> argparse.ArgumentParser:
    """Create the mode parser."""
    parser = argparse.ArgumentParser(description="Classflow Agent CLI")
    subparsers = parser.add_subparsers(dest="mode", required=True)

    realtime_parser = subparsers.add_parser("realtime", help="Run realtime execution flow")
    realtime_parser.add_argument(
        "time_point",
        nargs="?",
        choices=REALTIME_TIME_CHOICES,
        help="Realtime checkpoint",
    )
    realtime_parser.add_argument(
        "--time",
        dest="time_option",
        choices=REALTIME_TIME_CHOICES,
        help="Realtime checkpoint",
    )

    subparsers.add_parser("t1", help="Run follow-up execution flow")
    subparsers.add_parser("now", help="Alias for the current follow-up flow")
    subparsers.add_parser("ui", help="Launch the local desktop UI")
    schedule_parser = subparsers.add_parser(
        "schedule",
        help="Run scheduled realtime checkpoints for the current day",
    )
    schedule_parser.add_argument(
        "--times",
        nargs="*",
        default=None,
        help="Optional realtime checkpoints, e.g. 15:05 15:20 15:40",
    )
    schedule_parser.add_argument(
        "--poll-seconds",
        type=int,
        default=None,
        help="Polling interval in seconds while waiting for the next checkpoint.",
    )
    subparsers.add_parser("first", help="Alias for `realtime 19:05`")
    subparsers.add_parser("second", help="Alias for `realtime 19:20`")
    subparsers.add_parser("final", help="Alias for `realtime 19:40`")
    return parser


def parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI args while allowing shared options before or after the mode."""
    argv = list(sys.argv[1:] if argv is None else argv)

    common_parser = build_common_argument_parser()
    common_args, remaining_args = common_parser.parse_known_args(argv)

    mode_parser = build_argument_parser()
    mode_args = mode_parser.parse_args(remaining_args)

    merged_args = argparse.Namespace(**vars(mode_args), **vars(common_args))
    if getattr(merged_args, "mode", None) in REALTIME_ALIAS_MAP:
        merged_args.time = REALTIME_ALIAS_MAP[merged_args.mode]
        merged_args.mode = "realtime"
    if getattr(merged_args, "mode", None) in FOLLOWUP_ALIAS_MAP:
        merged_args.mode = FOLLOWUP_ALIAS_MAP[merged_args.mode]
    if getattr(merged_args, "mode", None) == "realtime":
        merged_args.time = getattr(merged_args, "time", None) or merged_args.time_option or merged_args.time_point
        if not merged_args.time:
            mode_parser.error("realtime mode requires a time point, e.g. `realtime 19:40`.")
    for attribute_name in ["time_option", "time_point"]:
        if hasattr(merged_args, attribute_name):
            delattr(merged_args, attribute_name)
    return merged_args


def acquire_input_file(
    args: argparse.Namespace,
    config: dict[str, Any],
    paths: dict[str, Path],
    logger: logging.Logger,
) -> Path:
    """Resolve the input Excel file from local path or CRM download."""
    if args.input_file:
        input_path = Path(args.input_file)
        if not input_path.is_absolute():
            input_path = get_project_root() / input_path
        logger.info("Using local input file: %s", input_path)
        return input_path

    logger.info("No local input file provided, downloading from CRM")
    client = CRMApiClient(config=config, raw_dir=paths["raw_dir"])
    payload_override = resolve_payload_override(args=args, config=config)
    return client.download_export(
        term_id=args.term_id,
        class_id=args.class_id,
        course_ids=args.course_ids,
        file_name=args.crm_file_name,
        payload_override=payload_override,
    )


def resolve_payload_override(
    args: argparse.Namespace,
    config: dict[str, Any],
) -> dict[str, Any] | None:
    """Resolve config and file-based payload overrides for the current mode."""
    config_override = load_mode_payload_override(config=config, mode=args.mode)
    file_override = load_payload_override(args.payload_file)

    if config_override and file_override:
        return deep_merge_dicts(config_override, file_override)
    return file_override or config_override


def load_mode_payload_override(
    config: dict[str, Any],
    mode: str,
) -> dict[str, Any] | None:
    """Load a mode-specific CRM payload override from config when available."""
    crm_config = config.get("crm", {})
    if not isinstance(crm_config, dict):
        return None

    mode_overrides = crm_config.get("mode_payload_overrides", {})
    if not isinstance(mode_overrides, dict):
        return None

    candidate_keys = [mode]
    if mode == "t1":
        candidate_keys.append("now")

    resolved_override: dict[str, Any] = {}
    for candidate_key in candidate_keys:
        override_value = mode_overrides.get(candidate_key)
        if not isinstance(override_value, dict):
            continue
        resolved_override = deep_merge_dicts(resolved_override, override_value)

    return resolved_override or None


def load_payload_override(payload_file: str | None) -> dict[str, Any] | None:
    """Load optional payload override JSON from disk."""
    if not payload_file:
        return None

    target_path = Path(payload_file)
    if not target_path.is_absolute():
        target_path = get_project_root() / target_path
    if not target_path.exists():
        raise FileNotFoundError(f"Payload file not found: {target_path}")

    with target_path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Payload file must contain a JSON object.")

    return data


def build_output_path(
    mode: str,
    output_dir: Path,
    export_config: dict[str, Any],
    time_point: str | None = None,
) -> Path:
    """Build output workbook path for the current run."""
    prefix = export_config.get("output_prefix", "system_execution_list")
    timestamp = build_timestamp(export_config.get("datetime_format", "%Y%m%d_%H%M%S"))

    if mode == "realtime" and time_point:
        file_name = f"{prefix}_realtime_{time_point.replace(':', '')}_{timestamp}.xlsx"
    else:
        file_name = f"{prefix}_{mode}_{timestamp}.xlsx"

    return output_dir / file_name


def run_realtime(
    df,
    args: argparse.Namespace,
    config: dict[str, Any],
    paths: dict[str, Path],
    logger: logging.Logger,
) -> Path:
    """Run realtime rules and export the workbook."""
    sheets = generate_realtime_outputs(df=df, time_point=args.time, config=config)
    output_path = build_output_path(
        mode="realtime",
        output_dir=paths["output_dir"],
        export_config=config.get("export", {}),
        time_point=args.time,
    )
    exporter = ExcelExporter()
    result_path = exporter.export_multi_sheet(sheets, output_path)
    panel_path = exporter.export_execution_panel(
        sheets=sheets,
        time_point=args.time,
        output_dir=paths["output_dir"],
        config=config,
    )
    maybe_send_dingtalk_notification(
        config=config,
        logger=logger,
        panel_path=panel_path,
        mode="realtime",
        time_point=args.time,
    )
    logger.info("Realtime workbook created: %s", result_path)
    logger.info("Realtime execution panel created: %s", panel_path)
    return result_path


def run_t1(
    df,
    config: dict[str, Any],
    paths: dict[str, Path],
    logger: logging.Logger,
) -> Path:
    """Run T+1 rules and export the workbook."""
    history_df = load_latest_history_snapshot(paths["history_dir"], logger)
    sheets = generate_t1_outputs(df=df, config=config, history_df=history_df)
    output_path = build_output_path(
        mode="t1",
        output_dir=paths["output_dir"],
        export_config=config.get("export", {}),
    )
    exporter = ExcelExporter()
    result_path = exporter.export_multi_sheet(sheets, output_path)
    panel_path = exporter.export_now_panel(
        sheets=sheets,
        output_dir=paths["output_dir"],
        config=config,
    )
    maybe_send_dingtalk_notification(
        config=config,
        logger=logger,
        panel_path=panel_path,
        mode="t1",
        time_point=None,
    )
    logger.info("T+1 workbook created: %s", result_path)
    logger.info("Now execution panel created: %s", panel_path)
    return result_path


def maybe_send_dingtalk_notification(
    *,
    config: dict[str, Any],
    logger: logging.Logger,
    panel_path: Path,
    mode: str,
    time_point: str | None,
) -> None:
    """Send a DingTalk message when the local configuration enables it."""
    notifier = DingtalkNotifier(config=config, logger=logger)
    if not notifier.should_notify(mode):
        return

    try:
        notifier.send_panel_file(panel_path=panel_path, mode=mode, time_point=time_point)
    except Exception:
        logger.exception("DingTalk notification failed: %s", panel_path)


def load_latest_history_snapshot(history_dir: Path, logger: logging.Logger):
    """Load the latest normalized history snapshot when one exists."""
    history_path = find_latest_file(history_dir, "normalized_snapshot_*.xlsx")
    if history_path is None:
        logger.info("No history snapshot found for T+1 consecutive tracking.")
        return None

    logger.info("Loading latest history snapshot: %s", history_path)
    return ExcelParser({"parser": {"sheet_name": "normalized"}}).read_excel(history_path)


def save_history_snapshot(
    df,
    mode: str,
    paths: dict[str, Path],
    config: dict[str, Any],
    logger: logging.Logger,
) -> Path:
    """Persist the normalized dataset as a history snapshot for later T+1 use."""
    timestamp = build_timestamp(config.get("export", {}).get("datetime_format", "%Y%m%d_%H%M%S"))
    snapshot_path = paths["history_dir"] / f"normalized_snapshot_{mode}_{timestamp}.xlsx"
    ExcelExporter().export_multi_sheet({"normalized": df}, snapshot_path)
    logger.info("History snapshot saved: %s", snapshot_path)
    return snapshot_path


def execute_single_run(
    args: argparse.Namespace,
    config: dict[str, Any],
    paths: dict[str, Path],
    logger: logging.Logger,
) -> Path | None:
    """Execute one mode run end-to-end."""
    input_file = acquire_input_file(args, config, paths, logger)
    if args.download_only:
        logger.info("Download-only mode completed: %s", input_file)
        return input_file

    parser_service = ExcelParser(config=config)
    normalized_df = parser_service.parse(input_file)

    if args.mode == "realtime":
        result_path = run_realtime(normalized_df, args, config, paths, logger)
    elif args.mode == "t1":
        result_path = run_t1(normalized_df, config, paths, logger)
    else:
        raise ValueError(f"Unsupported mode: {args.mode}")

    save_history_snapshot(normalized_df, args.mode, paths, config, logger)
    logger.info("Execution finished successfully: %s", result_path)
    return result_path


def resolve_schedule_settings(
    args: argparse.Namespace,
    config: dict[str, Any],
) -> tuple[list[str], int]:
    """Resolve scheduled realtime checkpoints and polling interval."""
    schedule_config = config.get("schedule", {})
    configured_times = args.times or schedule_config.get("realtime_times", ["19:05", "19:20", "19:40"])
    normalized_times = normalize_realtime_times(configured_times)

    poll_seconds = args.poll_seconds
    if poll_seconds is None:
        poll_seconds = int(schedule_config.get("poll_seconds", 30))
    if poll_seconds <= 0:
        raise ValueError("schedule poll_seconds must be greater than 0.")

    return normalized_times, poll_seconds


def normalize_realtime_times(time_points: list[str] | tuple[str, ...]) -> list[str]:
    """Validate realtime checkpoints and return sorted unique values."""
    invalid_times = [time_point for time_point in time_points if time_point not in VALID_REALTIME_TIMES]
    if invalid_times:
        raise ValueError(
            f"Unsupported realtime schedule times: {invalid_times}. "
            f"Allowed values: {sorted(VALID_REALTIME_TIMES)}"
        )

    return sorted(set(time_points), key=lambda item: int(item.replace(":", "")))


def build_pending_schedule_plan(
    time_points: list[str],
    now: datetime | None = None,
) -> list[tuple[str, datetime]]:
    """Return pending checkpoints for the current day."""
    current_time = now or datetime.now()
    pending_plan: list[tuple[str, datetime]] = []

    for time_point in time_points:
        hour, minute = (int(part) for part in time_point.split(":", maxsplit=1))
        target_time = current_time.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target_time >= current_time:
            pending_plan.append((time_point, target_time))

    return pending_plan


def wait_until(target_time: datetime, poll_seconds: int) -> None:
    """Sleep until the target time using a bounded polling interval."""
    while True:
        remaining_seconds = (target_time - datetime.now()).total_seconds()
        if remaining_seconds <= 0:
            return
        time.sleep(min(poll_seconds, max(1, int(remaining_seconds))))


def run_schedule(
    args: argparse.Namespace,
    config: dict[str, Any],
    paths: dict[str, Path],
    logger: logging.Logger,
) -> Path | None:
    """Run configured realtime checkpoints automatically for the current day."""
    schedule_times, poll_seconds = resolve_schedule_settings(args, config)
    pending_plan = build_pending_schedule_plan(schedule_times)

    if not pending_plan:
        logger.info("No pending schedule checkpoints remaining today: %s", schedule_times)
        return None

    last_result_path: Path | None = None
    for time_point, target_time in pending_plan:
        logger.info("Waiting for scheduled realtime checkpoint %s at %s", time_point, target_time)
        wait_until(target_time, poll_seconds)

        scheduled_args = argparse.Namespace(**vars(args))
        scheduled_args.mode = "realtime"
        scheduled_args.time = time_point
        logger.info("Running scheduled realtime checkpoint: %s", time_point)

        try:
            last_result_path = execute_single_run(scheduled_args, config, paths, logger)
        except Exception:
            logger.exception("Scheduled realtime checkpoint failed: %s", time_point)

    return last_result_path


def main() -> None:
    """Program entry point."""
    args = parse_cli_args()

    if args.mode == "ui":
        try:
            from src.ui_qt import launch_ui
        except ImportError:
            from src.ui import launch_ui

        launch_ui()
        return

    config = load_config(args.config)
    paths = ensure_directories(config)
    logger = setup_logging(config, paths["log_dir"])

    logger.info("Starting Classflow Agent in mode: %s", args.mode)

    try:
        if args.mode == "schedule":
            run_schedule(args, config, paths, logger)
        else:
            execute_single_run(args, config, paths, logger)
    except Exception as exc:
        logger.exception("Execution failed")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
