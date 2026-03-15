"""Tests for frozen-mode runtime helpers."""

from __future__ import annotations

from pathlib import Path
import tempfile
from unittest import mock
import unittest

import src.utils as utils


class PackagingSupportTests(unittest.TestCase):
    """Packaging behavior tests."""

    def test_build_runtime_command_uses_python_in_source_mode(self) -> None:
        with mock.patch.object(utils.sys, "frozen", new=False, create=True):
            command = utils.build_runtime_command(["-m", "src.main", "ui"])

        self.assertEqual(command[1:], ["-m", "src.main", "ui"])

    def test_build_runtime_command_uses_executable_in_frozen_mode(self) -> None:
        with mock.patch.object(utils.sys, "frozen", new=True, create=True):
            with mock.patch.object(utils.sys, "executable", str(Path("C:/dist/classflow_agent.exe"))):
                command = utils.build_runtime_command(["now"])

        self.assertEqual(command, [str(Path("C:/dist/classflow_agent.exe")), "now"])

    def test_build_runtime_command_strips_module_prefix_in_frozen_mode(self) -> None:
        with mock.patch.object(utils.sys, "frozen", new=True, create=True):
            with mock.patch.object(utils.sys, "executable", str(Path("C:/dist/classflow_agent.exe"))):
                command = utils.build_runtime_command(["-m", "src.main", "realtime", "19:05"])

        self.assertEqual(
            command,
            [str(Path("C:/dist/classflow_agent.exe")), "realtime", "19:05"],
        )

    def test_resolve_default_config_path_falls_back_to_embedded_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            dist_root = Path(temp_dir) / "dist"
            embedded_root = dist_root / "_internal"
            embedded_root.mkdir(parents=True)
            embedded_config = embedded_root / "config.yaml"
            embedded_config.write_text("project: {}\ncrm: {}\nparser: {}\npaths: {}\nexport: {}\nlogging: {}\n", encoding="utf-8")

            with mock.patch.object(utils.sys, "frozen", new=True, create=True):
                with mock.patch.object(utils.sys, "executable", str(dist_root / "classflow_agent.exe")):
                    with mock.patch.object(utils.sys, "_MEIPASS", str(embedded_root), create=True):
                        resolved = utils.resolve_default_config_path()

        self.assertEqual(resolved, embedded_config)


if __name__ == "__main__":
    unittest.main()
