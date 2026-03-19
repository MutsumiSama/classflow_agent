"""Common utilities for configuration, logging and path handling."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime
import shutil
import sys
from typing import Any

import yaml


def get_project_root() -> Path:
    """Return the project root directory based on the current file location."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_embedded_resource_root() -> Path | None:
    """Return the embedded resource directory used by a frozen build, if any."""
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return None
    return Path(meipass).resolve()


def resolve_default_config_path(config_path: str | Path | None = None) -> Path:
    """Resolve the most appropriate config path for source and frozen modes."""
    if config_path:
        target_path = Path(config_path)
        if target_path.exists():
            return target_path

        if getattr(sys, "frozen", False):
            embedded_root = get_embedded_resource_root()
            if embedded_root:
                embedded_path = embedded_root / target_path.name
                if embedded_path.exists():
                    return embedded_path
        return target_path

    external_path = get_project_root() / "config.yaml"
    if external_path.exists():
        return external_path

    embedded_root = get_embedded_resource_root()
    if embedded_root:
        embedded_path = embedded_root / "config.yaml"
        if embedded_path.exists():
            return embedded_path

    return external_path


def get_external_config_path() -> Path:
    """Return the user-editable config.yaml path next to the project or executable."""
    return get_project_root() / "config.yaml"


def ensure_packaged_config_files() -> None:
    """Copy packaged config/docs next to the executable when running a frozen build."""
    if not getattr(sys, "frozen", False):
        return

    embedded_root = get_embedded_resource_root()
    if not embedded_root:
        return

    external_root = get_project_root()
    for file_name in ["config.yaml", "README.md", "USER_GUIDE.md"]:
        source_path = embedded_root / file_name
        target_path = external_root / file_name
        if source_path.exists() and not target_path.exists():
            shutil.copy2(source_path, target_path)


def build_runtime_command(args: list[str]) -> list[str]:
    """Build a subprocess command that works in source and frozen modes."""
    if getattr(sys, "frozen", False):
        normalized_args = list(args)
        if normalized_args[:2] == ["-m", "src.main"]:
            normalized_args = normalized_args[2:]
        return [str(Path(sys.executable).resolve()), *normalized_args]
    return [sys.executable, *args]


def load_yaml_mapping(file_path: Path) -> dict[str, Any]:
    """Load a YAML file and ensure the top-level value is a mapping."""
    with file_path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file) or {}

    if not isinstance(data, dict):
        raise ValueError(f"YAML content must be a mapping: {file_path}")

    return data


def save_yaml_mapping(file_path: Path, data: dict[str, Any]) -> None:
    """Save a YAML mapping with stable formatting."""
    with file_path.open("w", encoding="utf-8") as file:
        yaml.safe_dump(
            data,
            file,
            allow_unicode=True,
            sort_keys=False,
        )


def deep_merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override values into base."""
    merged = dict(base)
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge_dicts(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load config.yaml and merge secrets.yaml when present."""
    ensure_packaged_config_files()
    target_path = resolve_default_config_path(config_path)
    if not target_path.exists():
        raise FileNotFoundError(f"Config file not found: {target_path}")

    config = load_yaml_mapping(target_path)

    if getattr(sys, "frozen", False):
        secrets_path = get_project_root() / "secrets.yaml"
    else:
        secrets_path = target_path.parent / "secrets.yaml"
    if secrets_path.exists():
        secrets_config = load_yaml_mapping(secrets_path)
        config = deep_merge_dicts(config, secrets_config)

    validate_config_shape(config)

    return config


def validate_config_shape(config: dict[str, Any]) -> None:
    """Validate that key config sections remain mappings after merge."""
    for section_name in ["project", "crm", "parser", "paths", "export", "logging", "dingtalk"]:
        section_value = config.get(section_name, {})
        if not isinstance(section_value, dict):
            raise ValueError(
                f"Config section `{section_name}` must be a mapping, "
                f"but got {type(section_value).__name__}. "
                f"Please check config.yaml or secrets.yaml formatting."
            )


def ensure_directories(config: dict[str, Any]) -> dict[str, Path]:
    """Create directories declared in config and return absolute path mapping."""
    root = get_project_root()
    paths_config = config.get("paths", {})

    resolved_paths = {
        "raw_dir": root / paths_config.get("raw_dir", "data/raw"),
        "output_dir": root / paths_config.get("output_dir", "data/output"),
        "history_dir": root / paths_config.get("history_dir", "data/history"),
        "log_dir": root / paths_config.get("log_dir", "logs"),
    }

    for path in resolved_paths.values():
        path.mkdir(parents=True, exist_ok=True)

    return resolved_paths


def build_timestamp(fmt: str = "%Y%m%d_%H%M%S") -> str:
    """Return a formatted timestamp string."""
    return datetime.now().strftime(fmt)


def find_latest_file(directory: Path, pattern: str) -> Path | None:
    """Return the newest file matching a glob pattern inside a directory."""
    candidates = [path for path in directory.glob(pattern) if path.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def setup_logging(config: dict[str, Any], log_dir: Path) -> logging.Logger:
    """Initialize root logging with console and rotating file handlers."""
    logging_config = config.get("logging", {})
    level_name = str(logging_config.get("level", "INFO")).upper()
    log_level = getattr(logging, level_name, logging.INFO)
    log_format = logging_config.get(
        "format",
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    file_name = logging_config.get("file_name", "app.log")
    log_file = log_dir / file_name

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)

    if root_logger.handlers:
        root_logger.handlers.clear()

    formatter = logging.Formatter(log_format)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)
    console_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(formatter)

    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    return logging.getLogger("classflow_agent")

