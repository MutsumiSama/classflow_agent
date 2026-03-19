"""DingTalk robot notification helpers."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import requests


class DingtalkNotifier:
    """Send execution panel content to a DingTalk custom robot."""

    def __init__(self, config: dict[str, Any], logger: logging.Logger | None = None) -> None:
        dingtalk_config = config.get("dingtalk", {})
        if not isinstance(dingtalk_config, dict):
            dingtalk_config = {}

        self.enabled = bool(dingtalk_config.get("enabled", False))
        self.webhook = str(dingtalk_config.get("webhook", "")).strip()
        self.keyword = str(dingtalk_config.get("keyword", "")).strip()
        self.timeout_seconds = int(dingtalk_config.get("timeout_seconds", 10))

        notify_modes = dingtalk_config.get("notify_modes", {})
        if not isinstance(notify_modes, dict):
            notify_modes = {}
        self.notify_modes = notify_modes

        self.logger = logger or logging.getLogger(self.__class__.__name__)

    def should_notify(self, mode: str) -> bool:
        """Return whether the current mode should send a DingTalk message."""
        if not self.enabled or not self.webhook:
            return False
        return bool(self.notify_modes.get(mode, False))

    def send_panel_file(self, panel_path: str | Path, mode: str, time_point: str | None = None) -> None:
        """Read one panel file and send it as a DingTalk markdown message."""
        if not self.should_notify(mode):
            return

        target_path = Path(panel_path)
        panel_text = target_path.read_text(encoding="utf-8")
        title = self._build_title(mode=mode, time_point=time_point)
        markdown_text = self._build_markdown_text(panel_text=panel_text, title=title)
        self.send_markdown(title=title, markdown_text=markdown_text)

    def send_markdown(self, title: str, markdown_text: str) -> None:
        """Send one markdown message to DingTalk."""
        if not self.enabled:
            self.logger.info("DingTalk notifier disabled, skip sending.")
            return
        if not self.webhook:
            raise ValueError("DingTalk webhook is not configured.")

        response = requests.post(
            self.webhook,
            json={
                "msgtype": "markdown",
                "markdown": {
                    "title": title,
                    "text": markdown_text,
                },
            },
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()

        try:
            payload = response.json()
        except ValueError as exc:  # pragma: no cover - defensive
            raise RuntimeError("DingTalk response is not valid JSON.") from exc

        if int(payload.get("errcode", -1)) != 0:
            raise RuntimeError(f"DingTalk send failed: {payload}")

        self.logger.info("DingTalk markdown sent successfully: %s", title)

    def _build_title(self, mode: str, time_point: str | None = None) -> str:
        """Build a short DingTalk title."""
        prefix = self.keyword or "Classflow"
        if mode == "realtime":
            checkpoint = time_point or "课中"
            return f"{prefix} 课中跟进 {checkpoint}"
        if mode == "t1":
            return f"{prefix} 完课情况"
        return f"{prefix} 通知"

    def _build_markdown_text(self, panel_text: str, title: str) -> str:
        """Convert txt panel content into a DingTalk-friendly markdown body."""
        lines = [line.rstrip() for line in panel_text.splitlines()]
        markdown_lines = [f"## {title}", "", f"> {self.keyword or 'classflow'}", ""]
        in_id_block = False

        for line in lines:
            stripped = line.strip()
            if not stripped:
                if in_id_block:
                    markdown_lines.append("```")
                    markdown_lines.append("")
                    in_id_block = False
                else:
                    markdown_lines.append("")
                continue

            if stripped.startswith("【") and stripped.endswith("】"):
                if in_id_block:
                    markdown_lines.append("```")
                    markdown_lines.append("")
                    in_id_block = False
                heading = stripped.removeprefix("【").removesuffix("】")
                markdown_lines.append(f"### {heading}")
                markdown_lines.append("")
                if heading == "ID 列表":
                    markdown_lines.append("```")
                    in_id_block = True
                continue

            markdown_lines.append(stripped)

        if in_id_block:
            markdown_lines.append("```")

        return "\n".join(markdown_lines).strip() + "\n"
