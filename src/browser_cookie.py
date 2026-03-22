"""Local Chromium cookie helpers for Windows Chrome and Edge."""

from __future__ import annotations

import base64
import ctypes
import json
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
from ctypes import POINTER, Structure, byref, c_char
from ctypes.wintypes import DWORD
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from Cryptodome.Cipher import AES
from shadowcopy import shadow_copy
import websocket


class DATA_BLOB(Structure):
    """Windows DATA_BLOB used by CryptUnprotectData."""

    _fields_ = [("cbData", DWORD), ("pbData", POINTER(c_char))]


BROWSER_USER_DATA_DIRS = {
    "chrome": Path.home() / "AppData/Local/Google/Chrome/User Data",
    "edge": Path.home() / "AppData/Local/Microsoft/Edge/User Data",
}

BROWSER_EXECUTABLES = {
    "chrome": [
        Path.home() / "AppData/Local/Google/Chrome/Application/chrome.exe",
        Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
        Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
    ],
    "edge": [
        Path("C:/Program Files/Microsoft/Edge/Application/msedge.exe"),
        Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
    ],
}

CLASS_SHIFT_POOL_URL = "https://codecamp-crm.codemao.cn/layout/class-shift-pool"


def get_user_data_dir(browser: str, user_data_dir: str | Path | None = None) -> Path:
    """Resolve the Chromium user data directory."""
    if user_data_dir:
        return Path(user_data_dir)

    browser_name = browser.strip().lower()
    if browser_name not in BROWSER_USER_DATA_DIRS:
        raise ValueError(f"Unsupported browser: {browser}")
    return BROWSER_USER_DATA_DIRS[browser_name]


def list_browser_profiles(browser: str, user_data_dir: str | Path | None = None) -> list[str]:
    """List available Chromium profiles that contain a cookie database."""
    root = get_user_data_dir(browser, user_data_dir)
    if not root.exists():
        return []

    profiles: list[str] = []
    for candidate in sorted(path for path in root.iterdir() if path.is_dir()):
        if _find_cookie_db(candidate) is not None:
            profiles.append(candidate.name)
    return profiles


def load_cookie_header(
    browser: str,
    domain_names: list[str],
    profile: str = "Default",
    user_data_dir: str | Path | None = None,
) -> str:
    """Load and decrypt browser cookies into a request Cookie header string."""
    root = get_user_data_dir(browser, user_data_dir)
    profile_dir = root / profile
    cookie_db_path = _find_cookie_db(profile_dir)
    if cookie_db_path is None:
        raise FileNotFoundError(f"Cookie DB not found for profile: {profile_dir}")

    local_state_path = root / "Local State"
    if not local_state_path.exists():
        raise FileNotFoundError(f"Chromium Local State not found: {local_state_path}")

    master_key = _load_chromium_master_key(local_state_path)
    cookies = _read_cookie_rows(cookie_db_path, domain_names)
    if not cookies:
        return ""

    cookie_pairs: list[str] = []
    seen_names: set[str] = set()
    for row in cookies:
        cookie_name = str(row["name"]).strip()
        if not cookie_name or cookie_name in seen_names:
            continue
        cookie_value = _extract_cookie_value(row=row, master_key=master_key)
        if not cookie_value:
            continue
        cookie_pairs.append(f"{cookie_name}={cookie_value}")
        seen_names.add(cookie_name)

    return "; ".join(cookie_pairs)


def load_cookie_header_from_debug_port(domain_names: list[str], port: int = 9222) -> str:
    """Load cookies from a Chromium remote debugging port."""
    websocket_url = _get_page_debugger_websocket_url(port, domain_names)
    connection = websocket.create_connection(websocket_url, timeout=5)
    try:
        _send_debug_command(connection, 1, "Network.enable")
        cookies = _send_debug_command(
            connection,
            2,
            "Network.getCookies",
            {"urls": [f"https://{domain_name.lstrip('.')}/" for domain_name in domain_names if domain_name]},
        ).get("cookies", [])
        if not cookies:
            cookies = _send_debug_command(connection, 3, "Storage.getCookies").get("cookies", [])
        return _filter_debug_cookies(cookies, domain_names)
    finally:
        connection.close()


def capture_export_payload_from_debug_port(
    domain_names: list[str],
    port: int = 9222,
    timeout_seconds: int = 60,
) -> dict[str, Any]:
    """Capture the next CRM export payload from the active debug browser page."""
    context = capture_export_context_from_debug_port(
        domain_names=domain_names,
        port=port,
        timeout_seconds=timeout_seconds,
    )
    return context["payload"]


def capture_export_context_from_debug_port(
    domain_names: list[str],
    port: int = 9222,
    timeout_seconds: int = 60,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Capture the next CRM export payload together with page context."""
    websocket_url = _get_page_debugger_websocket_url(port, domain_names)
    connection = websocket.create_connection(websocket_url, timeout=5)
    try:
        _send_debug_command(connection, 1, "Runtime.enable")
        _install_export_capture_hooks(connection)

        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if cancel_check and cancel_check():
                raise RuntimeError("Export capture cancelled.")
            result = _evaluate_debug_expression(
                connection,
                "window.__classflowCapturedExportPayload || null",
            )
            normalized_payload = normalize_captured_payload(result)
            if normalized_payload:
                page_url = _evaluate_debug_expression(
                    connection,
                    "window.location.href",
                    request_id=51,
                )
                class_page_title = _evaluate_debug_expression(
                    connection,
                    """
                    (() => {
                      const currentSelector = document.querySelector("#classInfo");
                      if (currentSelector) {
                        const container = currentSelector.closest(".ant-select-selector");
                        const currentItem = container ? container.querySelector(".ant-select-selection-item") : null;
                        const currentTitle = currentItem ? (currentItem.getAttribute("title") || currentItem.textContent || "") : "";
                        if (currentTitle) {
                          return currentTitle.trim();
                        }
                      }

                      const allTitles = Array.from(
                        document.querySelectorAll(".ant-select-selection-item[title]")
                      ).map((node) => (node.getAttribute("title") || node.textContent || "").trim());

                      const matchedTitle = allTitles.find((text) => /C\\d{4,}/.test(text) && /周[五六]/.test(text));
                      if (matchedTitle) {
                        return matchedTitle;
                      }
                      return allTitles.find(Boolean) || "";
                    })()
                    """,
                    request_id=52,
                )
                _evaluate_debug_expression(
                    connection,
                    "window.__classflowCapturedExportPayload = null",
                )
                return {
                    "payload": normalized_payload,
                    "page_url": str(page_url).strip() if page_url else "",
                    "class_page_title": str(class_page_title).strip() if class_page_title else "",
                }
            time.sleep(1)
    finally:
        connection.close()

    raise TimeoutError("Timed out waiting for the CRM export request on the debug browser page.")


def automate_shift_pool_import_from_debug_port(
    ids: list[str],
    message_text: str = "",
    port: int = 9222,
    target_url: str = CLASS_SHIFT_POOL_URL,
) -> dict[str, Any]:
    """Open the class shift pool page and import/select IDs on the current debug browser page."""
    clean_ids = [str(student_id).strip() for student_id in ids if str(student_id).strip()]
    if not clean_ids:
        raise ValueError("No valid student IDs were provided for shift-pool import.")

    websocket_url = _create_page_target_websocket_url(port=port, target_url=target_url)
    connection = websocket.create_connection(websocket_url, timeout=5)
    try:
        _send_debug_command(connection, 1, "Runtime.enable")
        _send_debug_command(connection, 2, "Page.enable")
        _send_debug_command(connection, 3, "Page.navigate", {"url": target_url})

        deadline = time.time() + 15
        while time.time() < deadline:
            current_url = str(_evaluate_debug_expression(connection, "window.location.href", request_id=21) or "")
            ready_state = str(_evaluate_debug_expression(connection, "document.readyState", request_id=22) or "")
            if "class-shift-pool" in current_url and ready_state == "complete":
                break
            time.sleep(0.5)
        else:
            raise TimeoutError("Timed out waiting for the class shift pool page to finish loading.")

        import_script = f"""
        (async () => {{
          const ids = {json.dumps(clean_ids, ensure_ascii=False)};
          const messageText = {json.dumps(message_text, ensure_ascii=False)};
          const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
          const normalizeText = (text) => String(text || "").replace(/\\s+/g, "");
          const isVisible = (node) => !!(node && node.isConnected && node.offsetParent !== null);
          const clickNode = (node) => {{
            if (!node) {{
              return false;
            }}
            const target = node.closest("button,[role='button'],label,.ant-checkbox-wrapper") || node;
            target.dispatchEvent(new MouseEvent("mouseover", {{ bubbles: true }}));
            target.dispatchEvent(new MouseEvent("mousedown", {{ bubbles: true }}));
            target.click();
            target.dispatchEvent(new MouseEvent("mouseup", {{ bubbles: true }}));
            return true;
          }};
          const setNativeValue = (element, value) => {{
            const descriptor = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value");
            if (descriptor && descriptor.set) {{
              descriptor.set.call(element, value);
            }} else {{
              element.value = value;
            }}
            element.dispatchEvent(new Event("input", {{ bubbles: true }}));
            element.dispatchEvent(new Event("change", {{ bubbles: true }}));
          }};
          const waitFor = async (resolver, timeout = 8000, interval = 200) => {{
            const deadline = Date.now() + timeout;
            while (Date.now() < deadline) {{
              const value = resolver();
              if (value) {{
                return value;
              }}
              await sleep(interval);
            }}
            return null;
          }};

          const findImportTrigger = () => {{
            const imageTrigger = Array.from(document.querySelectorAll('img[width="16"], img[src^="data:image/png;base64,"]'))
              .find((node) => isVisible(node));
            if (imageTrigger) {{
              return imageTrigger;
            }}

            const directButton = Array.from(document.querySelectorAll("button,.ant-btn,[role='button'],span,a"))
              .find((node) => {{
                const text = normalizeText(node.textContent);
                const title = normalizeText(node.getAttribute?.("title") || "");
                const aria = normalizeText(node.getAttribute?.("aria-label") || "");
                return isVisible(node) && (
                  text.includes("批量导入") ||
                  title.includes("批量导入") ||
                  aria.includes("批量导入") ||
                  title === "导入" ||
                  aria === "导入"
                );
              }});
            if (directButton) {{
              return directButton;
            }}

            const userIdLabel = Array.from(document.querySelectorAll("label,span,div"))
              .find((node) => normalizeText(node.textContent).startsWith("用户ID"));
            if (!userIdLabel) {{
              return null;
            }}
            const searchArea =
              userIdLabel.closest(".ant-form,.ant-row,.ant-col,.search-condition")?.parentElement ||
              userIdLabel.parentElement ||
              document.body;
            return Array.from(searchArea.querySelectorAll("button,.ant-btn,[role='button'],span,a"))
              .find((node) => {{
                if (!isVisible(node)) {{
                  return false;
                }}
                const text = normalizeText(node.textContent);
                const title = normalizeText(node.getAttribute?.("title") || "");
                const aria = normalizeText(node.getAttribute?.("aria-label") || "");
                return (
                  text.includes("导入") ||
                  title.includes("导入") ||
                  aria.includes("导入") ||
                  (!!node.querySelector?.("svg") && !text && !normalizeText(userIdLabel.textContent).includes(normalizeText(node.textContent)))
                );
              }}) || null;
          }};

          const importTrigger = await waitFor(findImportTrigger, 8000, 300);
          if (!importTrigger) {{
            return {{ ok: false, step: "open_import", message: "未找到批量导入入口" }};
          }}
          clickNode(importTrigger);

          const modal = await waitFor(
            () => Array.from(document.querySelectorAll(".ant-modal,.ant-modal-root,[role='dialog']"))
              .find((node) => isVisible(node) && normalizeText(node.textContent).includes("批量导入")),
            8000,
            200,
          );
          if (!modal) {{
            return {{ ok: false, step: "modal", message: "未打开批量导入弹窗" }};
          }}

          const textarea =
            modal.querySelector('textarea.ant-input[placeholder*="请输入用户ID"]') ||
            modal.querySelector('textarea[placeholder*="请输入用户ID"]') ||
            modal.querySelector("textarea");
          if (!textarea) {{
            return {{ ok: false, step: "textarea", message: "未找到批量导入输入框" }};
          }}
          setNativeValue(textarea, ids.join("\\n"));

          const importButton = Array.from(modal.querySelectorAll("button,.ant-btn,span"))
            .find((node) => {{
              const text = normalizeText(node.textContent);
              return text === "导入" || text.includes("导入");
            }});
          if (!importButton) {{
            return {{ ok: false, step: "submit", message: "未找到导入按钮" }};
          }}
          clickNode(importButton);

          await sleep(1800);

          const selectAllInput = await waitFor(
            () => document.querySelector("thead .ant-checkbox-input, .ant-table-thead .ant-checkbox-input"),
            8000,
            300,
          );
          if (!selectAllInput) {{
            return {{ ok: false, step: "select_all", message: "未找到全选按钮" }};
          }}
          if (!selectAllInput.checked) {{
            clickNode(selectAllInput);
            await sleep(500);
          }}

          const selectedCount = Array.from(document.querySelectorAll("tbody .ant-checkbox-input"))
            .filter((node) => node.checked).length;

          let qywxClicked = false;
          let messageFilled = false;
          if (messageText.trim()) {{
            const qywxTrigger = await waitFor(
              () => Array.from(document.querySelectorAll("button,.ant-btn,span,a"))
                .find((node) => {{
                  const text = normalizeText(node.textContent);
                  return isVisible(node) && text.includes("企微群发");
                }}),
              6000,
              300,
            );
            if (qywxTrigger) {{
              clickNode(qywxTrigger);
              qywxClicked = true;
              await sleep(1200);

              const messageBox = await waitFor(
                () =>
                  document.querySelector('textarea.textarea-box__RWaJ1[placeholder*="请输入要发送的内容"]') ||
                  document.querySelector('textarea[placeholder*="请输入要发送的内容"]') ||
                  document.querySelector('textarea.ant-input-borderless[placeholder*="发送"]'),
                8000,
                300,
              );
              if (messageBox) {{
                setNativeValue(messageBox, messageText);
                messageFilled = true;
              }}
            }}
          }}

          return {{
            ok: true,
            imported_count: ids.length,
            selected_count: selectedCount,
            qywx_clicked: qywxClicked,
            message_filled: messageFilled,
            current_url: window.location.href,
          }};
        }})()
        """
        result = _evaluate_debug_expression(connection, import_script, request_id=23)
        _send_debug_command(connection, 24, "Page.bringToFront")
    finally:
        connection.close()

    if not isinstance(result, dict):
        raise RuntimeError("Unexpected class shift pool import result from debug browser.")
    return dict(result)




def launch_browser_remote_debugging(
    browser: str,
    profile: str = "Default",
    port: int = 9222,
    start_url: str = "https://codecamp-crm.codemao.cn/layout/my-class",
) -> subprocess.Popen[Any]:
    """Launch Chrome or Edge with a remote debugging port enabled."""
    executable = find_browser_executable(browser)
    debug_user_data_dir = _build_debug_user_data_dir(browser)
    debug_user_data_dir.mkdir(parents=True, exist_ok=True)
    _sync_debug_browser_bookmarks(browser=browser, profile=profile, debug_user_data_dir=debug_user_data_dir)
    command = [
        str(executable),
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        f"--user-data-dir={debug_user_data_dir}",
        f"--profile-directory={profile}",
        "--new-window",
        "--no-first-run",
        "--no-default-browser-check",
        start_url,
    ]
    return subprocess.Popen(command)


def wait_for_debug_port(port: int, timeout_seconds: int = 8) -> bool:
    """Wait until the Chromium remote debugging endpoint becomes reachable."""
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            _get_debugger_websocket_url(port)
            return True
        except Exception:
            time.sleep(0.5)
    return False


def open_url_in_debug_browser(port: int, target_url: str, timeout_seconds: int = 10) -> str:
    """Open one CRM URL in the active debug browser and wait until it finishes loading."""
    websocket_url = _create_page_target_websocket_url(port=port, target_url=target_url)
    connection = websocket.create_connection(websocket_url, timeout=5)
    expected = urlparse(target_url)
    expected_id = parse_qs(expected.query).get("id", [""])[0]
    try:
        _send_debug_command(connection, 1, "Runtime.enable")
        _send_debug_command(connection, 2, "Page.enable")

        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            current_url = str(_evaluate_debug_expression(connection, "window.location.href", request_id=21) or "")
            ready_state = str(_evaluate_debug_expression(connection, "document.readyState", request_id=22) or "")
            if ready_state == "complete" and _matches_debug_target_url(
                current_url=current_url,
                expected_path=expected.path,
                expected_id=expected_id,
            ):
                return current_url
            time.sleep(0.3)
        return target_url
    finally:
        connection.close()


def navigate_current_debug_page(
    domain_names: list[str],
    *,
    port: int,
    target_url: str,
    timeout_seconds: int = 10,
) -> str:
    """Navigate the current live CRM page in the debug browser to the target URL."""
    websocket_url = _get_page_debugger_websocket_url(port, domain_names)
    connection = websocket.create_connection(websocket_url, timeout=5)
    expected = urlparse(target_url)
    expected_id = parse_qs(expected.query).get("id", [""])[0]
    try:
        _send_debug_command(connection, 1, "Runtime.enable")
        _send_debug_command(connection, 2, "Page.enable")
        _send_debug_command(connection, 3, "Page.bringToFront")
        _send_debug_command(connection, 4, "Page.navigate", {"url": target_url})

        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            current_url = str(_evaluate_debug_expression(connection, "window.location.href", request_id=21) or "")
            ready_state = str(_evaluate_debug_expression(connection, "document.readyState", request_id=22) or "")
            if ready_state == "complete" and _matches_debug_target_url(
                current_url=current_url,
                expected_path=expected.path,
                expected_id=expected_id,
            ):
                return current_url
            time.sleep(0.3)
        return target_url
    finally:
        connection.close()


def _find_cookie_db(profile_dir: Path) -> Path | None:
    """Locate the Chromium cookie SQLite database for a profile."""
    candidates = [
        profile_dir / "Network" / "Cookies",
        profile_dir / "Cookies",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _build_debug_user_data_dir(browser: str) -> Path:
    """Return a dedicated user-data-dir for remote debugging sessions."""
    base_dir = Path(tempfile.gettempdir()) / "classflow_agent_browser_debug"
    return base_dir / browser.strip().lower()


def _sync_debug_browser_bookmarks(
    browser: str,
    profile: str,
    debug_user_data_dir: Path,
    user_data_dir: str | Path | None = None,
) -> None:
    """Copy bookmark files from the regular Chromium profile into the debug profile."""
    source_root = get_user_data_dir(browser, user_data_dir)
    source_profile_dir = source_root / profile
    target_profile_dir = debug_user_data_dir / profile
    target_profile_dir.mkdir(parents=True, exist_ok=True)

    for file_name in ["Bookmarks", "Bookmarks.bak"]:
        source_file = source_profile_dir / file_name
        if not source_file.exists():
            continue
        shutil.copy2(source_file, target_profile_dir / file_name)


def find_browser_executable(browser: str) -> Path:
    """Resolve the browser executable path."""
    browser_name = browser.strip().lower()
    candidates = BROWSER_EXECUTABLES.get(browser_name, [])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Browser executable not found for: {browser}")


def _load_chromium_master_key(local_state_path: Path) -> bytes:
    """Read and decrypt Chromium's AES key from Local State."""
    with local_state_path.open("r", encoding="utf-8") as file:
        local_state = json.load(file)

    encrypted_key_b64 = local_state["os_crypt"]["encrypted_key"]
    encrypted_key = base64.b64decode(encrypted_key_b64)
    if encrypted_key.startswith(b"DPAPI"):
        encrypted_key = encrypted_key[5:]
    return _crypt_unprotect_data(encrypted_key)


def _read_cookie_rows(cookie_db_path: Path, domain_names: list[str]) -> list[dict[str, Any]]:
    """Copy the cookie DB and read rows matching the target domains."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="classflow_cookie_"))
    copied_db = tmp_dir / "Cookies"
    _copy_cookie_db(cookie_db_path, copied_db)

    try:
        connection = sqlite3.connect(copied_db)
        connection.row_factory = sqlite3.Row
        cursor = connection.cursor()

        rows: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        for domain_name in domain_names:
            cursor.execute(
                """
                SELECT host_key, name, value, encrypted_value
                FROM cookies
                WHERE host_key = ? OR host_key LIKE ?
                ORDER BY LENGTH(host_key) DESC, name ASC
                """,
                (domain_name, f"%.{domain_name}"),
            )
            for row in cursor.fetchall():
                row_key = (str(row["host_key"]), str(row["name"]))
                if row_key in seen_keys:
                    continue
                rows.append(dict(row))
                seen_keys.add(row_key)
        return rows
    finally:
        try:
            connection.close()
        except Exception:
            pass
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _copy_cookie_db(source: Path, destination: Path) -> None:
    """Copy a locked Chromium cookie DB using normal copy or shadow copy fallback."""
    try:
        shutil.copy2(source, destination)
        return
    except PermissionError:
        pass

    shadow_copy(source, destination)


def _get_debugger_websocket_url(port: int) -> str:
    """Resolve the browser websocket debugger URL from the local JSON endpoint."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return str(payload["webSocketDebuggerUrl"])


def _create_page_target_websocket_url(port: int, target_url: str) -> str:
    """Create a dedicated page target and return its websocket URL."""
    browser_websocket_url = _get_debugger_websocket_url(port)
    connection = websocket.create_connection(browser_websocket_url, timeout=5)
    try:
        target_result = _send_debug_command(
            connection,
            901,
            "Target.createTarget",
            {"url": target_url},
        )
        target_id = str(target_result.get("targetId", "")).strip()
        if not target_id:
            raise RuntimeError("Failed to create a dedicated browser page target.")
    finally:
        connection.close()

    deadline = time.time() + 10
    while time.time() < deadline:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as response:
            targets = json.loads(response.read().decode("utf-8"))
        for target in targets:
            if str(target.get("id", "")).strip() != target_id:
                continue
            websocket_url = str(target.get("webSocketDebuggerUrl", "")).strip()
            if websocket_url:
                return websocket_url
        time.sleep(0.3)

    raise TimeoutError("Timed out waiting for the dedicated class shift pool page target.")


def _matches_debug_target_url(*, current_url: str, expected_path: str, expected_id: str) -> bool:
    """Check whether a debug page has navigated to the expected CRM path."""
    if not current_url:
        return False
    parsed = urlparse(current_url)
    if expected_path and parsed.path != expected_path:
        return False
    if not expected_id:
        return True
    current_id = parse_qs(parsed.query).get("id", [""])[0]
    return current_id == expected_id


def _get_page_debugger_websocket_url(port: int, domain_names: list[str]) -> str:
    """Prefer a live codemao page target over the generic browser target."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as response:
        targets = json.loads(response.read().decode("utf-8"))

    normalized_domains = [domain_name.lstrip(".") for domain_name in domain_names if domain_name]
    for target in targets:
        if str(target.get("type", "")) != "page":
            continue
        url = str(target.get("url", ""))
        if any(domain_name in url for domain_name in normalized_domains):
            websocket_url = str(target.get("webSocketDebuggerUrl", "")).strip()
            if websocket_url:
                return websocket_url

    for target in targets:
        if str(target.get("type", "")) != "page":
            continue
        websocket_url = str(target.get("webSocketDebuggerUrl", "")).strip()
        if websocket_url:
            return websocket_url

    return _get_debugger_websocket_url(port)


def _install_export_capture_hooks(connection: websocket.WebSocket) -> None:
    """Install one-time request hooks on the current CRM page."""
    expression = """
    (() => {
      const targetPatterns = [
        "/annual/class/course-detail/export",
        "/annual/class/overview/export",
        "/annual/class/export",
        "/export",
      ];
      const matchesTarget = (url) => targetPatterns.some((pattern) => String(url || "").includes(pattern));
      const normalizeBody = (body) => {
        if (body === undefined || body === null) {
          return null;
        }
        if (typeof body === "string") {
          return body;
        }
        if (typeof body === "object") {
          try {
            return JSON.parse(JSON.stringify(body));
          } catch (error) {
            return String(body);
          }
        }
        return String(body);
      };
      const storePayload = (body) => {
        const normalized = normalizeBody(body);
        if (normalized !== null) {
          window.__classflowCapturedExportPayload = normalized;
        }
      };
      if (!window.__classflowExportCaptureInstalled) {
        window.__classflowCapturedExportPayload = null;
        window.__classflowExportCaptureInstalled = true;

        const originalFetch = window.fetch;
        window.fetch = function(input, init) {
          const url = typeof input === "string" ? input : (input && input.url) || "";
          if (matchesTarget(url) && init && Object.prototype.hasOwnProperty.call(init, "body")) {
            storePayload(init.body);
          }
          return originalFetch.apply(this, arguments);
        };

        const originalOpen = XMLHttpRequest.prototype.open;
        const originalSend = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.open = function(method, url) {
          this.__classflowUrl = url;
          return originalOpen.apply(this, arguments);
        };
        XMLHttpRequest.prototype.send = function(body) {
          if (matchesTarget(this.__classflowUrl)) {
            storePayload(body);
          }
          return originalSend.apply(this, arguments);
        };
      }
      return "installed";
    })()
    """
    _evaluate_debug_expression(connection, expression)


def _evaluate_debug_expression(
    connection: websocket.WebSocket,
    expression: str,
    request_id: int = 50,
) -> Any:
    """Evaluate a JavaScript expression on the connected page and return its value."""
    result = _send_debug_command(
        connection,
        request_id,
        "Runtime.evaluate",
        {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        },
    )
    result_payload = result.get("result", {})
    return result_payload.get("value")


def _send_debug_command(
    connection: websocket.WebSocket,
    request_id: int,
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send one Chrome DevTools command and return its result payload."""
    payload: dict[str, Any] = {"id": request_id, "method": method}
    if params:
        payload["params"] = params
    connection.send(json.dumps(payload))

    while True:
        response = json.loads(connection.recv())
        if response.get("id") != request_id:
            continue
        if "error" in response:
            raise RuntimeError(str(response["error"]))
        return dict(response.get("result", {}))


def normalize_captured_payload(raw_value: Any) -> dict[str, Any] | None:
    """Normalize a captured request body into a payload dictionary."""
    if raw_value is None:
        return None
    if isinstance(raw_value, dict):
        return raw_value
    if isinstance(raw_value, str):
        text = raw_value.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _filter_debug_cookies(cookies: list[dict[str, Any]], domain_names: list[str]) -> str:
    """Filter and serialize cookies returned by the Chrome DevTools protocol."""
    pairs: list[str] = []
    seen_names: set[str] = set()
    normalized_domains = [domain_name.lstrip(".") for domain_name in domain_names if domain_name]

    for cookie in cookies:
        cookie_domain = str(cookie.get("domain", "")).lstrip(".")
        if not any(cookie_domain == domain or cookie_domain.endswith(f".{domain}") for domain in normalized_domains):
            continue
        cookie_name = str(cookie.get("name", "")).strip()
        if not cookie_name or cookie_name in seen_names:
            continue
        cookie_value = str(cookie.get("value", "")).strip()
        pairs.append(f"{cookie_name}={cookie_value}")
        seen_names.add(cookie_name)

    return "; ".join(pairs)


def _extract_cookie_value(row: dict[str, Any], master_key: bytes) -> str:
    """Return the plain-text cookie value for one SQLite row."""
    value = row.get("value")
    if value:
        return str(value)

    encrypted_value = row.get("encrypted_value") or b""
    if not encrypted_value:
        return ""

    if isinstance(encrypted_value, memoryview):
        encrypted_value = encrypted_value.tobytes()

    if encrypted_value.startswith((b"v10", b"v11", b"v20")):
        nonce = encrypted_value[3:15]
        ciphertext = encrypted_value[15:-16]
        tag = encrypted_value[-16:]
        cipher = AES.new(master_key, AES.MODE_GCM, nonce=nonce)
        decrypted = cipher.decrypt_and_verify(ciphertext, tag)
        return decrypted.decode("utf-8")

    decrypted = _crypt_unprotect_data(encrypted_value)
    return decrypted.decode("utf-8")


def _crypt_unprotect_data(encrypted_bytes: bytes) -> bytes:
    """Decrypt bytes with Windows DPAPI."""
    if not encrypted_bytes:
        return b""

    in_blob = DATA_BLOB(len(encrypted_bytes), ctypes.cast(ctypes.create_string_buffer(encrypted_bytes), POINTER(c_char)))
    out_blob = DATA_BLOB()

    if not ctypes.windll.crypt32.CryptUnprotectData(
        byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        byref(out_blob),
    ):
        raise ctypes.WinError()

    pointer = ctypes.cast(out_blob.pbData, ctypes.POINTER(ctypes.c_ubyte))
    data = bytes(pointer[i] for i in range(out_blob.cbData))
    ctypes.windll.kernel32.LocalFree(out_blob.pbData)
    return data
