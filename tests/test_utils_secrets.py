"""Tests for config loading with optional secrets.yaml overrides."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.utils import load_config


class ConfigSecretsTests(unittest.TestCase):
    """Configuration loading behavior tests."""

    def test_load_config_merges_secrets_yaml(self) -> None:
        """secrets.yaml should override matching values from config.yaml."""
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            config_path = temp_path / "config.yaml"
            secrets_path = temp_path / "secrets.yaml"

            config_path.write_text(
                "crm:\n"
                "  cookie: \"REPLACE_WITH_YOUR_COOKIE\"\n"
                "  timeout_seconds: 60\n"
                "project:\n"
                "  name: classflow_agent\n",
                encoding="utf-8",
            )
            secrets_path.write_text(
                "crm:\n"
                "  cookie: \"secret_cookie_value\"\n",
                encoding="utf-8",
            )

            config = load_config(config_path)

        self.assertEqual(config["crm"]["cookie"], "secret_cookie_value")
        self.assertEqual(config["crm"]["timeout_seconds"], 60)
        self.assertEqual(config["project"]["name"], "classflow_agent")


if __name__ == "__main__":
    unittest.main()
