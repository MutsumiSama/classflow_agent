"""CRM API client for downloading Excel exports."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, unquote_plus

import requests

from src.browser_cookie import load_cookie_header, load_cookie_header_from_debug_port
from src.utils import build_timestamp


class CRMApiClient:
    """Handle CRM export requests and persist returned Excel files."""

    COOKIE_HEADER_MAP = {
        "admin-authorization": "admin-authorization",
        "internal_account_token": "internal-account-token",
    }
    PAYLOAD_SHORTCUT_FIELDS = ("term_id", "class_id", "course_ids")
    COURSE_LIST_KEYS = (
        "liveCourseList",
        "openCourseList",
        "sendFeedbackList",
        "weekTestList",
        "workLevelList",
        "workStateList",
    )

    def __init__(self, config: dict[str, Any], raw_dir: Path) -> None:
        self.logger = logging.getLogger(self.__class__.__name__)
        self.raw_dir = raw_dir

        crm_config = config.get("crm", {})
        self.export_url = str(crm_config.get("export_url", "")).strip()
        self.timeout_seconds = int(crm_config.get("timeout_seconds", 60))
        self.verify_ssl = bool(crm_config.get("verify_ssl", True))
        self.max_retries = max(1, int(crm_config.get("max_retries", 3)))
        self.retry_backoff_seconds = max(0, int(crm_config.get("retry_backoff_seconds", 2)))
        self.request_content_type = str(crm_config.get("request_content_type", "json")).lower()
        self.cookie_env_var = str(crm_config.get("cookie_env_var", "")).strip()
        self.browser_cookie_config = crm_config.get("browser_cookie", {})
        self.cookie = self._resolve_cookie(crm_config)
        self.headers = crm_config.get("headers", {})
        self.default_payload = crm_config.get("default_payload", {})
        self.config_payload_override = crm_config.get("payload_override", {})
        self.payload_shortcuts = {
            field_name: crm_config.get(field_name)
            for field_name in self.PAYLOAD_SHORTCUT_FIELDS
        }
        self.response_validation = crm_config.get("response_validation", {})

    def build_headers(self) -> dict[str, str]:
        """Build request headers including cookie and auth headers when available."""
        headers = {str(key): str(value) for key, value in self.headers.items()}
        if self.cookie:
            headers["Cookie"] = self.cookie

        cookie_items = self.parse_cookie_header(self.cookie)
        for cookie_name, header_name in self.COOKIE_HEADER_MAP.items():
            if header_name not in headers and cookie_name in cookie_items:
                headers[header_name] = cookie_items[cookie_name]

        return headers

    def build_payload(
        self,
        term_id: int | None = None,
        class_id: int | None = None,
        course_ids: list[int] | None = None,
        payload_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Merge caller inputs with default payload config."""
        payload = self._deep_merge_dicts({}, self.default_payload)
        if isinstance(self.config_payload_override, dict) and self.config_payload_override:
            payload = self._deep_merge_dicts(payload, self.config_payload_override)
        if payload_override:
            payload = self._deep_merge_dicts(payload, payload_override)

        self._apply_shortcut_overrides(payload)

        if term_id is not None:
            payload["term_id"] = term_id
        if class_id is not None:
            payload["class_id"] = class_id
        if course_ids is not None:
            payload["course_ids"] = course_ids

        self._sync_course_dependent_payload(payload)
        return payload

    def validate_runtime_config(self) -> None:
        """Check whether the minimum CRM runtime configuration is present."""
        if not self.export_url:
            raise ValueError("CRM export_url is not configured.")
        if not self.cookie or self.cookie == "REPLACE_WITH_YOUR_COOKIE":
            raise ValueError("CRM cookie is not configured.")
        if not isinstance(self.default_payload, dict) or not self.default_payload:
            raise ValueError("CRM default_payload is not configured.")

    def download_export(
        self,
        term_id: int | None = None,
        class_id: int | None = None,
        course_ids: list[int] | None = None,
        file_name: str | None = None,
        payload_override: dict[str, Any] | None = None,
    ) -> Path:
        """Call CRM export endpoint and save the returned Excel locally."""
        self.validate_runtime_config()

        payload = self.build_payload(
            term_id=term_id,
            class_id=class_id,
            course_ids=course_ids,
            payload_override=payload_override,
        )
        headers = self.build_headers()
        response = self._send_export_request(payload=payload, headers=headers)

        self._validate_excel_response(response)

        target_name = self._build_target_name(response=response, file_name=file_name)
        target_path = self.raw_dir / target_name

        with target_path.open("wb") as file:
            file.write(response.content)

        self.logger.info("CRM export saved: %s", target_path)
        return target_path

    def _send_export_request(
        self,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> requests.Response:
        """Send CRM export request with basic retry handling."""
        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            self.logger.info(
                "Requesting CRM export, attempt %s/%s",
                attempt,
                self.max_retries,
            )
            try:
                response = requests.post(
                    self.export_url,
                    headers=headers,
                    timeout=self.timeout_seconds,
                    verify=self.verify_ssl,
                    **self._build_request_body(payload),
                )
                response.raise_for_status()
                return response
            except requests.RequestException as exc:
                last_error = exc
                response = getattr(exc, "response", None)
                if response is not None:
                    response_preview = response.text[:300].replace("\n", " ")
                    self.logger.warning(
                        "CRM export request failed on attempt %s: status=%s preview=%s",
                        attempt,
                        response.status_code,
                        response_preview,
                    )
                else:
                    self.logger.warning("CRM export request failed on attempt %s: %s", attempt, exc)
                if attempt < self.max_retries:
                    time.sleep(self.retry_backoff_seconds * attempt)

        raise RuntimeError("Failed to download CRM export after retries.") from last_error

    def _build_request_body(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Select the request body style according to config."""
        if self.request_content_type == "form":
            return {"data": payload}
        return {"json": payload}

    def _validate_excel_response(self, response: requests.Response) -> None:
        """Validate that the response likely contains an Excel file."""
        content = response.content or b""
        min_file_size = int(self.response_validation.get("min_file_size_bytes", 256))
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        allowed_content_types = {
            str(item).lower()
            for item in self.response_validation.get("allowed_content_types", [])
        }

        if len(content) < min_file_size:
            raise RuntimeError(
                f"CRM export response is too small to be a valid Excel file: {len(content)} bytes."
            )

        if allowed_content_types and content_type and content_type not in allowed_content_types:
            self.logger.warning("Unexpected CRM content type: %s", content_type)

        if not self._is_excel_bytes(content):
            preview = content[:120].decode("utf-8", errors="ignore")
            raise RuntimeError(f"CRM export response is not a valid Excel file. Preview: {preview}")

    def _build_target_name(
        self,
        response: requests.Response,
        file_name: str | None = None,
    ) -> str:
        """Build a stable output file name from caller input or response headers."""
        if file_name:
            return self._ensure_excel_extension(file_name)

        content_disposition = response.headers.get("Content-Disposition", "")
        if "filename=" in content_disposition:
            candidate = content_disposition.split("filename=", maxsplit=1)[1].strip().strip('"')
            candidate = unquote(candidate)
            if candidate:
                return self._ensure_excel_extension(candidate)

        extension = ".xlsx" if self._is_xlsx_bytes(response.content) else ".xls"
        return f"crm_export_{build_timestamp()}{extension}"

    def _ensure_excel_extension(self, file_name: str) -> str:
        """Append a default Excel extension when caller input omits it."""
        suffix = Path(file_name).suffix.lower()
        if suffix in {".xlsx", ".xls"}:
            return file_name
        return f"{file_name}.xlsx"

    def _is_excel_bytes(self, content: bytes) -> bool:
        """Detect whether bytes look like XLSX or legacy XLS data."""
        return self._is_xlsx_bytes(content) or content.startswith(b"\xd0\xcf\x11\xe0")

    def _is_xlsx_bytes(self, content: bytes) -> bool:
        """Detect the ZIP signature used by XLSX files."""
        return content.startswith(b"PK")

    def _resolve_cookie(self, crm_config: dict[str, Any]) -> str:
        """Load cookie from browser/config/env according to configured preference."""
        browser_cookie = self._resolve_cookie_from_browser()
        if browser_cookie:
            return browser_cookie

        config_cookie = str(crm_config.get("cookie", "")).strip()
        if config_cookie and config_cookie != "REPLACE_WITH_YOUR_COOKIE":
            return config_cookie

        if self.cookie_env_var:
            env_cookie = os.getenv(self.cookie_env_var, "").strip()
            if env_cookie:
                return env_cookie
        return config_cookie

    def _resolve_cookie_from_browser(self) -> str:
        """Optionally load cookie from a local Edge/Chrome profile on Windows."""
        if not isinstance(self.browser_cookie_config, dict):
            return ""
        if not bool(self.browser_cookie_config.get("enabled", False)):
            return ""

        browser_name = str(self.browser_cookie_config.get("browser", "edge")).strip().lower()
        domain_name = str(self.browser_cookie_config.get("domain_name", "crm.codemao.cn")).strip()
        fallback_domain_name = str(
            self.browser_cookie_config.get("fallback_domain_name", "codemao.cn")
        ).strip()
        profile = str(self.browser_cookie_config.get("profile", "Default")).strip() or "Default"
        user_data_dir = str(self.browser_cookie_config.get("user_data_dir", "")).strip() or None
        remote_debugging_port = int(self.browser_cookie_config.get("remote_debugging_port", 9222))

        for candidate_domain in [domain_name, fallback_domain_name]:
            if not candidate_domain:
                continue
            if remote_debugging_port > 0:
                try:
                    cookie_header = load_cookie_header_from_debug_port(
                        domain_names=[candidate_domain],
                        port=remote_debugging_port,
                    )
                except Exception as exc:
                    self.logger.info(
                        "Remote debugging cookie read skipped for %s on port %s: %s",
                        candidate_domain,
                        remote_debugging_port,
                        exc,
                    )
                else:
                    if cookie_header:
                        self.logger.info(
                            "Loaded CRM cookie from %s remote debugging port %s for domain %s",
                            browser_name,
                            remote_debugging_port,
                            candidate_domain,
                        )
                        return cookie_header
            try:
                cookie_header = load_cookie_header(
                    browser=browser_name,
                    domain_names=[candidate_domain],
                    profile=profile,
                    user_data_dir=user_data_dir,
                )
            except Exception as exc:
                self.logger.warning(
                    "Failed to read %s browser cookies for domain %s: %s",
                    browser_name,
                    candidate_domain,
                    exc,
                )
                continue

            if cookie_header:
                self.logger.info(
                    "Loaded CRM cookie from %s browser profile %s for domain %s",
                    browser_name,
                    profile,
                    candidate_domain,
                )
                return cookie_header

        self.logger.warning(
            "No browser cookie found for %s under domains %s / %s; falling back.",
            browser_name,
            domain_name,
            fallback_domain_name,
        )
        return ""

    def parse_cookie_header(self, cookie_header: str) -> dict[str, str]:
        """Parse a raw Cookie header string into a dict."""
        items: dict[str, str] = {}
        for part in cookie_header.split(";"):
            if "=" not in part:
                continue
            key, value = part.split("=", 1)
            key = key.strip()
            value = unquote_plus(value.strip())
            if key:
                items[key] = value
        return items

    def _deep_merge_dicts(
        self,
        base: dict[str, Any],
        override: dict[str, Any],
    ) -> dict[str, Any]:
        """Recursively merge override into base."""
        merged = dict(base)
        for key, value in override.items():
            if (
                key in merged
                and isinstance(merged[key], dict)
                and isinstance(value, dict)
            ):
                merged[key] = self._deep_merge_dicts(merged[key], value)
            else:
                merged[key] = value
        return merged

    def _apply_shortcut_overrides(self, payload: dict[str, Any]) -> None:
        """Allow secrets/config to override common CRM payload fields directly."""
        for field_name in self.PAYLOAD_SHORTCUT_FIELDS:
            value = self.payload_shortcuts.get(field_name)
            if value is None:
                continue
            payload[field_name] = value

    def _sync_course_dependent_payload(self, payload: dict[str, Any]) -> None:
        """Keep course-specific payload blocks aligned with the selected course IDs."""
        raw_course_ids = payload.get("course_ids", [])
        normalized_course_ids = [int(course_id) for course_id in raw_course_ids]
        payload["course_ids"] = normalized_course_ids

        for list_key in self.COURSE_LIST_KEYS:
            raw_items = payload.get(list_key)
            if not isinstance(raw_items, list) or not raw_items:
                continue
            payload[list_key] = self._sync_course_list_items(raw_items, normalized_course_ids)

    def _sync_course_list_items(
        self,
        items: list[dict[str, Any]],
        course_ids: list[int],
    ) -> list[dict[str, Any]]:
        """Rebuild a course list so every selected course ID has a matching item."""
        normalized_items = [dict(item) for item in items if isinstance(item, dict)]
        if not normalized_items:
            return []

        existing_by_course_id = {
            int(item["courseId"]): item
            for item in normalized_items
            if "courseId" in item
        }
        template_item = dict(normalized_items[0])

        synced_items: list[dict[str, Any]] = []
        for course_id in course_ids:
            current_item = dict(existing_by_course_id.get(course_id, template_item))
            current_item["courseId"] = course_id
            synced_items.append(current_item)

        return synced_items
