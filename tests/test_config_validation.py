"""Tests for config validation error messages."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.utils import load_config


class ConfigValidationTests(unittest.TestCase):
    """Configuration validation behavior tests."""

    def test_invalid_crm_section_raises_clear_error(self) -> None:
        """A malformed crm section should raise a readable validation error."""
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            config_path = temp_path / "config.yaml"
            secrets_path = temp_path / "secrets.yaml"

            config_path.write_text(
                "project:\n"
                "  name: classflow_agent\n"
                "crm:\n"
                "  export_url: 'https://example.com'\n"
                "parser: {}\n"
                "paths: {}\n"
                "export: {}\n"
                "logging: {}\n",
                encoding="utf-8",
            )
            secrets_path.write_text(
                "crm: 'cookie:bad_value'\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "Config section `crm` must be a mapping"):
                load_config(config_path)


if __name__ == "__main__":
    unittest.main()
