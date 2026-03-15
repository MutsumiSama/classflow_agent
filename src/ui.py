"""Local Tkinter UI for Classflow Agent."""

from __future__ import annotations

from datetime import datetime
import os
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Any

from src.api_client import CRMApiClient
from src.browser_cookie import (
    capture_export_context_from_debug_port,
    launch_browser_remote_debugging,
    list_browser_profiles,
    load_cookie_header,
    load_cookie_header_from_debug_port,
    wait_for_debug_port,
)
from src.utils import (
    build_timestamp,
    build_runtime_command,
    ensure_directories,
    get_project_root,
    load_config,
    load_yaml_mapping,
    save_yaml_mapping,
)

UI_STAGE_MAP = {
    "first": "19:05",
    "second": "19:20",
    "final": "19:40",
}

PAYLOAD_TARGET_LABEL_TO_MODE = {
    "实时跟进": "realtime",
    "完课情况": "now",
}
PAYLOAD_TARGET_MODE_TO_LABEL = {
    mode: label for label, mode in PAYLOAD_TARGET_LABEL_TO_MODE.items()
}
DEFAULT_CLASS_PAGE_URL = "https://codecamp-crm.codemao.cn/layout/my-class"


def create_rounded_rect(
    canvas: tk.Canvas,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    radius: int,
    **kwargs: Any,
) -> int:
    """Draw a rounded rectangle on a canvas."""
    points = [
        x1 + radius,
        y1,
        x2 - radius,
        y1,
        x2,
        y1,
        x2,
        y1 + radius,
        x2,
        y2 - radius,
        x2,
        y2,
        x2 - radius,
        y2,
        x1 + radius,
        y2,
        x1,
        y2,
        x1,
        y2 - radius,
        x1,
        y1 + radius,
        x1,
        y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


class RoundedPanel(tk.Frame):
    """Rounded card with title and body."""

    def __init__(self, parent: tk.Widget, title: str, theme: dict[str, str]) -> None:
        super().__init__(parent, bg=theme["page_bg"])
        self.theme = theme

        self.canvas = tk.Canvas(self, bg=theme["page_bg"], highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self.inner = tk.Frame(self.canvas, bg=theme["card_bg"])
        self.window_id = self.canvas.create_window(0, 0, anchor="nw", window=self.inner)

        self.title_label = tk.Label(
            self.inner,
            text=title,
            bg=theme["card_bg"],
            fg=theme["text"],
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        self.title_label.pack(anchor="w", padx=16, pady=(14, 0))

        self.body = tk.Frame(self.inner, bg=theme["card_bg"])
        self.body.pack(fill="both", expand=True, padx=16, pady=(12, 16))

        self.canvas.bind("<Configure>", self._redraw)
        self.inner.bind("<Configure>", self._redraw)

    def _redraw(self, _event: tk.Event[tk.Misc] | None = None) -> None:
        width = max(self.canvas.winfo_width(), self.inner.winfo_reqwidth() + 2)
        height = max(self.inner.winfo_reqheight() + 2, 10)

        self.canvas.configure(height=height)
        self.canvas.coords(self.window_id, 1, 1)
        self.canvas.itemconfigure(self.window_id, width=width - 2)
        self.canvas.delete("card")
        create_rounded_rect(
            self.canvas,
            1,
            1,
            width - 1,
            height - 1,
            radius=20,
            fill=self.theme["card_bg"],
            outline=self.theme["card_line"],
            width=1,
            tags="card",
        )
        self.canvas.tag_lower("card")


class ClassflowApp:
    """Desktop UI for the teacher workflow."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.project_root = get_project_root()
        self.config_path = self.project_root / "config.yaml"
        self.secrets_path = self.project_root / "secrets.yaml"
        self.config = load_config(self.config_path)
        self.log_queue: queue.Queue[str] = queue.Queue()

        self.browser_var = tk.StringVar(value="chrome")
        self.profile_var = tk.StringVar(value="Default")
        self.auto_cookie_var = tk.BooleanVar(value=True)
        self.cookie_status_var = tk.StringVar(value="尚未读取浏览器登录态")
        self.payload_capture_target_var = tk.StringVar(value="实时跟进")
        self.realtime_payload_summary_var = tk.StringVar(value="实时参数：未配置")
        self.now_payload_summary_var = tk.StringVar(value="完课参数：未配置")
        self.setup_summary_var = tk.StringVar(value="准备状态：待检查")
        self.setup_detail_vars = {
            "secrets": tk.StringVar(value="敏感配置：待检查"),
            "cookie": tk.StringVar(value="登录态：待检查"),
            "realtime": tk.StringVar(value="实时参数：待检查"),
            "now": tk.StringVar(value="完课参数：待检查"),
            "page": tk.StringVar(value="班级页：待检查"),
            "output": tk.StringVar(value="输出目录：待检查"),
        }
        self.mode_time_var = tk.StringVar(value="19:05")
        self.debug_port_var = tk.StringVar(value="9222")
        self.start_url_var = tk.StringVar(value="https://codecamp-crm.codemao.cn/layout/my-class")
        self.schedule_status_var = tk.StringVar(value="自动定时未启动")
        self.schedule_time_vars = {
            "first": tk.StringVar(value="19:05"),
            "second": tk.StringVar(value="19:20"),
            "final": tk.StringVar(value="19:40"),
        }
        self.schedule_thread: threading.Thread | None = None
        self.schedule_stop_event = threading.Event()
        self.scheduled_stage_ids: set[str] = set()

        self.theme = {
            "page_bg": "#f5f5f7",
            "card_bg": "#ffffff",
            "card_line": "#e5e7eb",
            "soft_bg": "#f8f8fa",
            "text": "#111111",
            "muted": "#6e6e73",
            "accent": "#0071e3",
            "accent_hover": "#005ec0",
            "log_bg": "#fafafc",
            "log_fg": "#1f2937",
        }

        teacher_name = str(self.config.get("project", {}).get("teacher_name", "老师"))
        self.root.title(f"Classflow Agent | {teacher_name}")
        self.root.geometry("1040x760")
        self.root.minsize(920, 680)

        self._configure_styles()
        self._build_layout()
        self._load_state_from_config()
        self._refresh_profiles()
        self._poll_log_queue()

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        self.root.configure(bg=self.theme["page_bg"])
        style.configure("App.TFrame", background=self.theme["page_bg"])
        style.configure("Card.TFrame", background=self.theme["card_bg"])
        style.configure(
            "HeroTitle.TLabel",
            background=self.theme["page_bg"],
            foreground=self.theme["text"],
            font=("Microsoft YaHei UI", 22, "bold"),
        )
        style.configure(
            "HeroSub.TLabel",
            background=self.theme["page_bg"],
            foreground=self.theme["muted"],
            font=("Microsoft YaHei UI", 9),
        )
        style.configure(
            "Hint.TLabel",
            background=self.theme["card_bg"],
            foreground=self.theme["muted"],
            font=("Microsoft YaHei UI", 9),
        )
        style.configure(
            "Status.TLabel",
            background=self.theme["card_bg"],
            foreground=self.theme["accent"],
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.configure(
            "TLabel",
            background=self.theme["card_bg"],
            foreground=self.theme["text"],
            font=("Microsoft YaHei UI", 9),
        )
        style.configure(
            "TButton",
            font=("Microsoft YaHei UI", 9),
            padding=(12, 7),
            background="#ffffff",
            foreground=self.theme["text"],
            borderwidth=1,
            relief="flat",
            lightcolor="#ffffff",
            darkcolor="#d6d6db",
            bordercolor="#d9d9de",
        )
        style.map(
            "TButton",
            background=[("active", "#f3f4f6"), ("pressed", "#eef0f3")],
            foreground=[("active", self.theme["text"])],
        )
        style.configure(
            "Primary.TButton",
            font=("Microsoft YaHei UI", 9, "bold"),
            padding=(14, 7),
            background=self.theme["accent"],
            foreground="#ffffff",
            borderwidth=1,
            relief="flat",
            lightcolor="#2b87ea",
            darkcolor="#0059b8",
            bordercolor="#005fc7",
        )
        style.map(
            "Primary.TButton",
            background=[("active", self.theme["accent_hover"]), ("pressed", self.theme["accent_hover"])],
            foreground=[("active", "#ffffff")],
        )
        style.configure("TEntry", padding=(8, 6), fieldbackground="#ffffff")
        style.configure("TCombobox", padding=(6, 5), fieldbackground="#ffffff")
        style.configure("TCheckbutton", background=self.theme["card_bg"], foreground=self.theme["text"])

    def _build_layout(self) -> None:
        shell = tk.Frame(self.root, bg=self.theme["page_bg"])
        shell.pack(fill="both", expand=True)

        scrollbar = ttk.Scrollbar(shell, orient="vertical")
        scrollbar.pack(side="right", fill="y")

        canvas = tk.Canvas(
            shell,
            bg=self.theme["page_bg"],
            highlightthickness=0,
            bd=0,
            yscrollcommand=scrollbar.set,
        )
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=canvas.yview)

        page = ttk.Frame(canvas, padding=16, style="App.TFrame")
        page_window = canvas.create_window((0, 0), window=page, anchor="nw")

        def sync_scroll_region(_event: tk.Event[tk.Misc] | None = None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def sync_page_width(event: tk.Event[tk.Misc]) -> None:
            canvas.itemconfigure(page_window, width=event.width)

        page.bind("<Configure>", sync_scroll_region)
        canvas.bind("<Configure>", sync_page_width)
        canvas.bind_all("<MouseWheel>", lambda event: canvas.yview_scroll(int(-event.delta / 120), "units"))

        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        self._build_header(page)

        main = ttk.Frame(page, style="App.TFrame")
        main.grid(row=1, column=0, sticky="nsew", pady=(14, 0))
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)

        self._build_browser_panel(main)
        self._build_run_panel(main)
        self._build_schedule_panel(main)
        self._build_log_panel(main)

    def _create_button(
        self,
        parent: tk.Widget,
        text: str,
        command: Any,
        *,
        primary: bool = False,
    ) -> tk.Button:
        """Create a visible bordered button that renders consistently on Windows."""
        if primary:
            return tk.Button(
                parent,
                text=text,
                command=command,
                font=("Microsoft YaHei UI", 9, "bold"),
                bg=self.theme["accent"],
                fg="#ffffff",
                activebackground=self.theme["accent_hover"],
                activeforeground="#ffffff",
                relief="raised",
                bd=1,
                padx=14,
                pady=7,
                highlightthickness=0,
                cursor="hand2",
            )
        return tk.Button(
            parent,
            text=text,
            command=command,
            font=("Microsoft YaHei UI", 9),
            bg="#ffffff",
            fg=self.theme["text"],
            activebackground="#f3f4f6",
            activeforeground=self.theme["text"],
            relief="solid",
            bd=1,
            padx=12,
            pady=7,
            highlightthickness=0,
            cursor="hand2",
        )

    def _build_header(self, parent: ttk.Frame) -> None:
        teacher_name = str(self.config.get("project", {}).get("teacher_name", "老师"))
        header = ttk.Frame(parent, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)

        ttk.Label(header, text="Classflow Agent", style="HeroTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text=f"{teacher_name}的课堂执行台。课中看实时，课后看完课情况。",
            style="HeroSub.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        metrics = ttk.Frame(header, style="App.TFrame")
        metrics.grid(row=0, column=1, rowspan=2, sticky="e")
        self._build_metric(metrics, "Realtime", "课中跟进")
        self._build_metric(metrics, "Complete", "完课情况")
        self._build_metric(metrics, "Local", "本地执行")

    def _build_metric(self, parent: ttk.Frame, title: str, subtitle: str) -> None:
        shell = tk.Canvas(parent, bg=self.theme["page_bg"], highlightthickness=0, bd=0, width=118, height=58)
        shell.pack(side="left", padx=(10, 0))
        create_rounded_rect(
            shell,
            1,
            1,
            117,
            57,
            radius=16,
            fill=self.theme["card_bg"],
            outline=self.theme["card_line"],
            width=1,
        )
        shell.create_text(16, 20, anchor="w", text=title, fill=self.theme["text"], font=("Microsoft YaHei UI", 10, "bold"))
        shell.create_text(16, 38, anchor="w", text=subtitle, fill=self.theme["muted"], font=("Microsoft YaHei UI", 8))

    def _build_browser_panel(self, parent: ttk.Frame) -> None:
        box = RoundedPanel(parent, "登录态与班级页", self.theme)
        box.grid(row=0, column=0, columnspan=2, sticky="ew")
        body = box.body
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(3, weight=1)

        ttk.Label(body, text="读取浏览器登录态，或打开调试浏览器进入当前班级页。", style="Hint.TLabel").grid(
            row=0,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(0, 8),
        )
        ttk.Label(body, text="抓取导出参数成功后，会自动记住当前班级页地址。", style="Hint.TLabel").grid(
            row=1,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(0, 10),
        )
        ttk.Label(body, text="浏览器").grid(row=2, column=0, sticky="w")
        browser_combo = ttk.Combobox(body, textvariable=self.browser_var, values=["chrome", "edge"], state="readonly", width=12)
        browser_combo.grid(row=2, column=1, sticky="w", padx=(8, 20))
        browser_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_profiles())

        ttk.Label(body, text="配置文件").grid(row=2, column=2, sticky="w")
        self.profile_combo = ttk.Combobox(body, textvariable=self.profile_var, values=["Default"], state="readonly", width=18)
        self.profile_combo.grid(row=2, column=3, sticky="ew", padx=(8, 0))
        self.profile_combo.bind("<<ComboboxSelected>>", lambda _event: self._save_browser_settings())

        ttk.Checkbutton(body, text="优先自动读取登录态", variable=self.auto_cookie_var, command=self._save_browser_settings).grid(
            row=3,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(10, 0),
        )

        ttk.Label(body, text="调试端口").grid(row=4, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(body, textvariable=self.debug_port_var, width=12).grid(row=4, column=1, sticky="w", padx=(8, 20), pady=(10, 0))
        ttk.Label(body, text="班级页地址").grid(row=5, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(body, textvariable=self.start_url_var, width=48).grid(
            row=5,
            column=1,
            columnspan=3,
            sticky="ew",
            padx=(8, 0),
            pady=(10, 0),
        )

        ttk.Label(body, text="抓取保存到").grid(row=6, column=0, sticky="w", pady=(10, 0))
        ttk.Combobox(
            body,
            textvariable=self.payload_capture_target_var,
            values=list(PAYLOAD_TARGET_LABEL_TO_MODE.keys()),
            state="readonly",
            width=12,
        ).grid(
            row=6,
            column=1,
            sticky="w",
            padx=(8, 20),
            pady=(10, 0),
        )

        ttk.Label(body, textvariable=self.realtime_payload_summary_var, style="Hint.TLabel").grid(
            row=7,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(10, 0),
        )
        ttk.Label(body, textvariable=self.now_payload_summary_var, style="Hint.TLabel").grid(
            row=8,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(6, 0),
        )

        ttk.Label(body, textvariable=self.setup_summary_var, style="Status.TLabel").grid(
            row=9,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(10, 0),
        )

        setup_frame = ttk.Frame(body, style="Card.TFrame")
        setup_frame.grid(row=10, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        setup_frame.columnconfigure(0, weight=1)
        setup_frame.columnconfigure(1, weight=1)
        ttk.Label(setup_frame, textvariable=self.setup_detail_vars["secrets"], style="Hint.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(setup_frame, textvariable=self.setup_detail_vars["cookie"], style="Hint.TLabel").grid(row=0, column=1, sticky="w", padx=(12, 0))
        ttk.Label(setup_frame, textvariable=self.setup_detail_vars["realtime"], style="Hint.TLabel").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Label(setup_frame, textvariable=self.setup_detail_vars["now"], style="Hint.TLabel").grid(row=1, column=1, sticky="w", padx=(12, 0), pady=(4, 0))
        ttk.Label(setup_frame, textvariable=self.setup_detail_vars["page"], style="Hint.TLabel").grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Label(setup_frame, textvariable=self.setup_detail_vars["output"], style="Hint.TLabel").grid(row=2, column=1, sticky="w", padx=(12, 0), pady=(4, 0))

        actions = ttk.Frame(body, style="Card.TFrame")
        actions.grid(row=11, column=0, columnspan=4, sticky="w", pady=(12, 0))
        self._create_button(actions, "刷新配置文件", self._refresh_profiles).pack(side="left")
        self._create_button(actions, "测试当前配置", self._run_configuration_check).pack(side="left", padx=(8, 0))
        self._create_button(actions, "读取并保存登录态", self._fetch_cookie_from_browser).pack(side="left", padx=(8, 0))
        self._create_button(actions, "抓取当前导出参数", self._capture_current_export_payload).pack(side="left", padx=(8, 0))
        self._create_button(actions, "启动调试浏览器", self._launch_debug_browser, primary=True).pack(side="left", padx=(8, 0))

        ttk.Label(body, textvariable=self.cookie_status_var, style="Status.TLabel").grid(
            row=12,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(10, 0),
        )

    def _build_run_panel(self, parent: ttk.Frame) -> None:
        box = RoundedPanel(parent, "快速执行", self.theme)
        box.grid(row=1, column=0, sticky="nsew", pady=(14, 0), padx=(0, 8))
        body = box.body
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(3, weight=1)

        ttk.Label(body, text="实时用于课中，查看完课情况用于课后拉取未完课学生。", style="Hint.TLabel").grid(
            row=0,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(0, 10),
        )
        ttk.Label(body, text="实时阶段").grid(row=1, column=0, sticky="w")
        ttk.Combobox(body, textvariable=self.mode_time_var, values=["15:05", "15:20", "15:40", "19:05", "19:20", "19:40"], state="readonly", width=12).grid(
            row=1,
            column=1,
            sticky="w",
            padx=(8, 20),
        )
        action_row_one = ttk.Frame(body, style="Card.TFrame")
        action_row_one.grid(row=1, column=2, columnspan=2, sticky="w")
        self._create_button(action_row_one, "执行实时跟进", self._run_realtime, primary=True).pack(side="left")
        self._create_button(action_row_one, "仅下载 CRM", self._run_download_only).pack(side="left", padx=(8, 0))

        action_row_two = ttk.Frame(body, style="Card.TFrame")
        action_row_two.grid(row=2, column=0, columnspan=4, sticky="w", pady=(12, 0))
        self._create_button(action_row_two, "查看完课情况", self._run_t1, primary=True).pack(side="left")
        self._create_button(action_row_two, "打开输出目录", self._open_output_dir).pack(side="left", padx=(8, 0))

    def _build_schedule_panel(self, parent: ttk.Frame) -> None:
        box = RoundedPanel(parent, "自动定时", self.theme)
        box.grid(row=1, column=1, sticky="nsew", pady=(14, 0), padx=(8, 0))
        body = box.body
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(3, weight=1)

        ttk.Label(body, text="你定义真实时间，系统按第一轮、第二轮、电话跟进三个阶段执行。", style="Hint.TLabel").grid(
            row=0,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(0, 10),
        )
        ttk.Label(body, text="第一轮").grid(row=1, column=0, sticky="w")
        ttk.Entry(body, textvariable=self.schedule_time_vars["first"], width=10).grid(row=1, column=1, sticky="w", padx=(8, 18))
        ttk.Label(body, text="第二轮").grid(row=1, column=2, sticky="w")
        ttk.Entry(body, textvariable=self.schedule_time_vars["second"], width=10).grid(row=1, column=3, sticky="w", padx=(8, 0))
        ttk.Label(body, text="电话跟进").grid(row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(body, textvariable=self.schedule_time_vars["final"], width=10).grid(row=2, column=1, sticky="w", padx=(8, 18), pady=(10, 0))
        schedule_actions = ttk.Frame(body, style="Card.TFrame")
        schedule_actions.grid(row=3, column=0, columnspan=4, sticky="w", pady=(12, 0))
        self._create_button(schedule_actions, "启动定时", self._start_schedule, primary=True).pack(side="left")
        self._create_button(schedule_actions, "停止定时", self._stop_schedule).pack(side="left", padx=(8, 0))
        ttk.Label(body, textvariable=self.schedule_status_var, style="Status.TLabel").grid(
            row=4,
            column=0,
            columnspan=4,
            sticky="w",
            pady=(10, 0),
        )

    def _build_log_panel(self, parent: ttk.Frame) -> None:
        box = RoundedPanel(parent, "运行日志", self.theme)
        box.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        box.body.grid_rowconfigure(1, weight=1)
        box.body.grid_columnconfigure(0, weight=1)

        ttk.Label(box.body, text="这里显示命令输出、下载错误、规则结果和定时触发记录。", style="Hint.TLabel").grid(
            row=0,
            column=0,
            sticky="w",
            pady=(0, 8),
        )
        self.log_text = scrolledtext.ScrolledText(
            box.body,
            wrap="word",
            height=5,
            font=("Consolas", 10),
            bg=self.theme["log_bg"],
            fg=self.theme["log_fg"],
            insertbackground=self.theme["text"],
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=self.theme["card_line"],
        )
        self.log_text.grid(row=1, column=0, sticky="ew")

    def _load_state_from_config(self) -> None:
        self.config = load_config(self.config_path)
        browser_cookie_config = self.config.get("crm", {}).get("browser_cookie", {})
        if isinstance(browser_cookie_config, dict):
            self.browser_var.set(str(browser_cookie_config.get("browser", "chrome")))
            self.profile_var.set(str(browser_cookie_config.get("profile", "Default")))
            self.auto_cookie_var.set(bool(browser_cookie_config.get("enabled", False)))
            self.debug_port_var.set(str(browser_cookie_config.get("remote_debugging_port", 9222)))
            self.start_url_var.set(str(browser_cookie_config.get("start_url", "https://codecamp-crm.codemao.cn/layout/my-class")))

        schedule_config = self.config.get("schedule", {})
        if isinstance(schedule_config, dict):
            stage_times = schedule_config.get("ui_stage_times", {})
            if isinstance(stage_times, dict):
                for stage_id, variable in self.schedule_time_vars.items():
                    variable.set(str(stage_times.get(stage_id, variable.get())))
        self._refresh_payload_summary_vars()
        self._refresh_setup_status()

    def _refresh_profiles(self) -> None:
        browser_name = self.browser_var.get().strip().lower()
        try:
            profiles = list_browser_profiles(browser_name)
            self.cookie_status_var.set(f"已读取 {browser_name} 配置文件列表")
        except Exception as exc:
            profiles = ["Default"]
            self.cookie_status_var.set(f"读取配置文件失败：{exc}")
        if not profiles:
            profiles = ["Default"]
        self.profile_combo["values"] = profiles
        if self.profile_var.get() not in profiles:
            self.profile_var.set(profiles[0])
        self._save_browser_settings()

    def _load_secrets(self) -> dict[str, Any]:
        if self.secrets_path.exists():
            return load_yaml_mapping(self.secrets_path)
        return {}

    def _save_browser_settings(self) -> None:
        secrets = self._load_secrets()
        crm_config = secrets.setdefault("crm", {})
        if not isinstance(crm_config, dict):
            crm_config = {}
            secrets["crm"] = crm_config

        crm_config["browser_cookie"] = {
            "enabled": self.auto_cookie_var.get(),
            "browser": self.browser_var.get().strip().lower(),
            "profile": self.profile_var.get().strip() or "Default",
            "remote_debugging_port": self._get_debug_port(),
            "start_url": self.start_url_var.get().strip() or "https://codecamp-crm.codemao.cn/layout/my-class",
            "domain_name": "crm.codemao.cn",
            "fallback_domain_name": "codemao.cn",
        }
        secrets["schedule"] = {
            "ui_stage_times": {stage_id: variable.get().strip() for stage_id, variable in self.schedule_time_vars.items()}
        }
        save_yaml_mapping(self.secrets_path, secrets)
        self.config = load_config(self.config_path)
        self._refresh_setup_status()

    def _fetch_cookie_from_browser(self) -> None:
        browser_name = self.browser_var.get().strip().lower()
        profile = self.profile_var.get().strip() or "Default"
        debug_port = self._get_debug_port()
        debug_cookie_error: Exception | None = None

        try:
            cookie_header = ""
            if debug_port > 0:
                try:
                    cookie_header = load_cookie_header_from_debug_port(
                        domain_names=["crm.codemao.cn", "codemao.cn"],
                        port=debug_port,
                    )
                except Exception as exc:
                    debug_cookie_error = exc
                    cookie_header = ""
                else:
                    if not cookie_header:
                        debug_cookie_error = RuntimeError("connected, but no codemao cookie was found on the debug browser page")
            if not cookie_header:
                try:
                    cookie_header = load_cookie_header(
                        browser=browser_name,
                        domain_names=["crm.codemao.cn", "codemao.cn"],
                        profile=profile,
                    )
                except Exception as exc:
                    raise RuntimeError(
                        self._build_cookie_read_error_message(browser_name, profile, debug_port, exc, debug_cookie_error)
                    ) from exc
        except Exception as exc:
            self.cookie_status_var.set("读取登录态失败")
            messagebox.showerror("读取登录态失败", str(exc))
            return

        if not cookie_header:
            self.cookie_status_var.set("未找到登录态")
            messagebox.showwarning("未找到登录态", "在当前浏览器配置文件里没有找到 codemao 登录态。")
            return

        secrets = self._load_secrets()
        crm_config = secrets.setdefault("crm", {})
        if not isinstance(crm_config, dict):
            crm_config = {}
            secrets["crm"] = crm_config

        crm_config["cookie"] = cookie_header
        crm_config["browser_cookie"] = {
            "enabled": self.auto_cookie_var.get(),
            "browser": browser_name,
            "profile": profile,
            "remote_debugging_port": debug_port,
            "start_url": self.start_url_var.get().strip() or "https://codecamp-crm.codemao.cn/layout/my-class",
            "domain_name": "crm.codemao.cn",
            "fallback_domain_name": "codemao.cn",
        }
        save_yaml_mapping(self.secrets_path, secrets)
        self.config = load_config(self.config_path)
        self.cookie_status_var.set(f"已保存 {browser_name}/{profile} 登录态")
        self._append_log("已从浏览器读取登录态并写入 secrets.yaml。")
        self._refresh_setup_status()

    def _save_mode_payload_override(self, target_mode: str, payload: dict[str, Any]) -> None:
        secrets = self._load_secrets()
        crm_config = secrets.setdefault("crm", {})
        if not isinstance(crm_config, dict):
            crm_config = {}
            secrets["crm"] = crm_config

        mode_overrides = crm_config.setdefault("mode_payload_overrides", {})
        if not isinstance(mode_overrides, dict):
            mode_overrides = {}
            crm_config["mode_payload_overrides"] = mode_overrides

        mode_overrides[target_mode] = payload
        save_yaml_mapping(self.secrets_path, secrets)
        self.config = load_config(self.config_path)
        self._refresh_payload_summary_vars()
        self._refresh_setup_status()

    def _save_start_url(self, page_url: str) -> None:
        """Persist the last successful class page URL for future debug launches."""
        clean_url = page_url.strip()
        if not clean_url:
            return

        self.start_url_var.set(clean_url)
        secrets = self._load_secrets()
        crm_config = secrets.setdefault("crm", {})
        if not isinstance(crm_config, dict):
            crm_config = {}
            secrets["crm"] = crm_config

        browser_cookie_config = crm_config.setdefault("browser_cookie", {})
        if not isinstance(browser_cookie_config, dict):
            browser_cookie_config = {}
            crm_config["browser_cookie"] = browser_cookie_config

        browser_cookie_config["enabled"] = self.auto_cookie_var.get()
        browser_cookie_config["browser"] = self.browser_var.get().strip().lower()
        browser_cookie_config["profile"] = self.profile_var.get().strip() or "Default"
        browser_cookie_config["remote_debugging_port"] = self._get_debug_port()
        browser_cookie_config["start_url"] = clean_url
        browser_cookie_config["domain_name"] = "crm.codemao.cn"
        browser_cookie_config["fallback_domain_name"] = "codemao.cn"
        save_yaml_mapping(self.secrets_path, secrets)
        self.config = load_config(self.config_path)
        self._refresh_setup_status()

    def _refresh_setup_status(self) -> None:
        """Refresh first-run readiness summary in the UI."""
        try:
            ensure_directories(self.config)
            output_ready = True
        except Exception:
            output_ready = False

        snapshot = build_setup_status_snapshot(
            config=self.config,
            secrets_exists=self.secrets_path.exists(),
            output_ready=output_ready,
        )
        ready_count = sum(1 for ready, _ in snapshot.values() if ready)
        total_count = len(snapshot)
        self.setup_summary_var.set(f"准备状态：{ready_count}/{total_count} 已就绪")

        labels = {
            "secrets": "敏感配置",
            "cookie": "登录态",
            "realtime": "实时参数",
            "now": "完课参数",
            "page": "班级页",
            "output": "输出目录",
        }
        for key, variable in self.setup_detail_vars.items():
            variable.set(f"{labels[key]}：{snapshot[key][1]}")

    def _run_configuration_check(self) -> None:
        """Run a real download check for the current shared setup."""
        self._save_browser_settings()
        self.cookie_status_var.set("正在测试当前配置")
        self._append_log("开始测试当前配置。")

        def worker() -> None:
            cleanup_paths: list[Path] = []
            try:
                config = load_config(self.config_path)
                paths = ensure_directories(config)
                client = CRMApiClient(config=config, raw_dir=paths["raw_dir"])
                client.validate_runtime_config()

                crm_config = config.get("crm", {})
                mode_overrides = crm_config.get("mode_payload_overrides", {}) if isinstance(crm_config, dict) else {}
                check_items = [
                    ("实时跟进", "realtime", mode_overrides.get("realtime")),
                    ("完课情况", "now", mode_overrides.get("now")),
                ]

                messages: list[str] = []
                for label, mode_key, payload in check_items:
                    if not isinstance(payload, dict) or not payload:
                        messages.append(f"{label}：未配置，跳过下载测试")
                        continue

                    target_path = client.download_export(
                        file_name=f"config_check_{mode_key}_{build_timestamp()}",
                        payload_override=payload,
                    )
                    cleanup_paths.append(target_path)
                    messages.append(f"{label}：下载成功")

                for message in messages:
                    self.log_queue.put(message)

                self.root.after(0, lambda: self.cookie_status_var.set("当前配置测试通过"))
                self.root.after(0, self._refresh_setup_status)
                self.root.after(0, lambda: messagebox.showinfo("测试完成", "\n".join(messages)))
            except Exception as exc:
                self.log_queue.put(f"[config-check-error] {exc}")
                self.root.after(0, lambda: self.cookie_status_var.set("当前配置测试失败"))
                self.root.after(0, lambda: messagebox.showerror("测试失败", str(exc)))
            finally:
                for target_path in cleanup_paths:
                    try:
                        target_path.unlink(missing_ok=True)
                    except OSError:
                        pass

        threading.Thread(target=worker, daemon=True).start()

    def _describe_payload_target(self, target_mode: str) -> str:
        """Return a teacher-facing label for a saved payload target."""
        return PAYLOAD_TARGET_MODE_TO_LABEL.get(target_mode, target_mode)

    def _resolve_payload_target_mode(self) -> str:
        """Map the UI payload target choice back to an internal mode key."""
        label = self.payload_capture_target_var.get().strip()
        return PAYLOAD_TARGET_LABEL_TO_MODE.get(label, "realtime")

    def _format_payload_summary(self, target_mode: str, payload: dict[str, Any]) -> str:
        """Render a compact human-readable payload summary for logs and UI."""
        course_ids = payload.get("course_ids", [])
        course_text = ", ".join(str(item) for item in course_ids) if course_ids else "-"
        return (
            f"{self._describe_payload_target(target_mode)}: "
            f"term_id={payload.get('term_id', '-')}, "
            f"class_id={payload.get('class_id', '-')}, "
            f"course_ids=[{course_text}]"
        )

    def _refresh_payload_summary_vars(self) -> None:
        """Refresh the UI summary of saved realtime/now payloads."""
        crm_config = self.config.get("crm", {})
        mode_overrides = crm_config.get("mode_payload_overrides", {}) if isinstance(crm_config, dict) else {}

        realtime_payload = mode_overrides.get("realtime", {}) if isinstance(mode_overrides, dict) else {}
        now_payload = mode_overrides.get("now", {}) if isinstance(mode_overrides, dict) else {}

        if isinstance(realtime_payload, dict) and realtime_payload:
            self.realtime_payload_summary_var.set("实时参数：" + self._format_payload_summary("realtime", realtime_payload))
        else:
            self.realtime_payload_summary_var.set("实时参数：未配置")

        if isinstance(now_payload, dict) and now_payload:
            self.now_payload_summary_var.set("完课参数：" + self._format_payload_summary("now", now_payload))
        else:
            self.now_payload_summary_var.set("完课参数：未配置")

    def _capture_current_export_payload(self) -> None:
        target_mode = self._resolve_payload_target_mode()
        target_label = self._describe_payload_target(target_mode)
        debug_port = self._get_debug_port()

        self._save_browser_settings()
        self._append_log(f"等待抓取{target_label}导出参数，请在调试浏览器里点击一次导出。")
        self.cookie_status_var.set(f"等待抓取{target_label}导出参数")

        def worker() -> None:
            try:
                capture_result = capture_export_context_from_debug_port(
                    domain_names=["codecamp-crm.codemao.cn", "crm.codemao.cn", "codemao.cn"],
                    port=debug_port,
                    timeout_seconds=60,
                )
                payload = capture_result["payload"]
                page_url = str(capture_result.get("page_url", "")).strip()
                self._save_mode_payload_override(target_mode, payload)
                if page_url:
                    self.root.after(0, lambda url=page_url: self._save_start_url(url))
                summary = self._format_payload_summary(target_mode, payload)
                self.log_queue.put(summary)
                if page_url:
                    self.log_queue.put(f"已自动更新班级页地址：{page_url}")
                self.root.after(0, lambda: self.cookie_status_var.set(f"已保存{target_label}导出参数"))
                self.root.after(0, lambda: messagebox.showinfo("抓取成功", summary))
            except Exception as exc:
                self.log_queue.put(f"[payload-capture-error] {exc}")
                self.root.after(0, lambda: self.cookie_status_var.set("抓取导出参数失败"))
                self.root.after(
                    0,
                    lambda: messagebox.showerror(
                        "抓取失败",
                        "没有抓到当前页面的导出请求。\n\n"
                        "请确认：\n"
                        "1. 你操作的是调试浏览器窗口\n"
                        "2. 当前已经选好课次和筛选条件\n"
                        "3. 点击的是页面里的导出按钮\n"
                        "4. 操作发生在 60 秒内\n\n"
                        f"错误：{exc}",
                    ),
                )

        threading.Thread(target=worker, daemon=True).start()

    def _launch_debug_browser(self) -> None:
        browser_name = self.browser_var.get().strip().lower()
        profile = self.profile_var.get().strip() or "Default"
        debug_port = self._get_debug_port()
        start_url = self.start_url_var.get().strip() or "https://codecamp-crm.codemao.cn/layout/my-class"

        self._save_browser_settings()
        try:
            launch_browser_remote_debugging(browser=browser_name, profile=profile, port=debug_port, start_url=start_url)
        except Exception as exc:
            messagebox.showerror("启动失败", str(exc))
            return

        if wait_for_debug_port(debug_port, timeout_seconds=8):
            self.cookie_status_var.set(f"调试浏览器已就绪，端口 {debug_port}")
            self._append_log("调试浏览器已启动，请在新浏览器里登录 CRM，然后点击“读取并保存登录态”。")
            return

        self.cookie_status_var.set("调试端口未就绪")
        messagebox.showwarning("调试端口未就绪", "浏览器已尝试启动，但远程调试端口没有打开。请关闭所有 Chrome 窗口后重试。")

    def _run_realtime(self) -> None:
        self._run_command(["-m", "src.main", "realtime", self.mode_time_var.get()])

    def _run_download_only(self) -> None:
        self._run_command(["-m", "src.main", "--download-only", "realtime", self.mode_time_var.get()])

    def _run_t1(self) -> None:
        self._run_command(["-m", "src.main", "now"])

    def _open_output_dir(self) -> None:
        output_dir = self.project_root / "data" / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(output_dir)
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc))

    def _run_command(self, args: list[str]) -> None:
        self._save_browser_settings()
        command = build_runtime_command(args)
        self._append_log(f"> {' '.join(command)}")
        expected_panel_path = get_expected_panel_path(self.project_root, args)

        def worker() -> None:
            process = subprocess.run(command, cwd=self.project_root, capture_output=True, text=True, encoding="utf-8")
            if process.stdout.strip():
                self.log_queue.put(process.stdout.strip())
            if process.stderr.strip():
                self.log_queue.put(process.stderr.strip())
            self.log_queue.put(f"[exit={process.returncode}]")
            if process.returncode == 0 and expected_panel_path is not None and expected_panel_path.exists():
                self.root.after(0, lambda path=expected_panel_path: self._open_generated_panel(path))

        threading.Thread(target=worker, daemon=True).start()

    def _open_generated_panel(self, panel_path: Path) -> None:
        """Open a generated execution panel from the UI process."""
        try:
            os.startfile(panel_path)
            self._append_log(f"已打开执行面板：{panel_path.name}")
        except OSError as exc:
            self._append_log(f"[panel-open-error] {exc}")

    def _start_schedule(self) -> None:
        try:
            planned_items = build_ui_schedule_items(
                {stage_id: variable.get().strip() for stage_id, variable in self.schedule_time_vars.items()}
            )
        except ValueError as exc:
            messagebox.showerror("定时配置无效", str(exc))
            return

        self._save_browser_settings()
        self.schedule_stop_event.clear()
        self.scheduled_stage_ids = set()
        self.schedule_status_var.set("自动定时运行中")
        self._append_log("已启动定时：" + ", ".join(f"{label} -> {run_at}" for label, run_at in planned_items))

        def worker() -> None:
            while not self.schedule_stop_event.is_set():
                now = datetime.now()
                due_items = resolve_due_ui_schedule_items(planned_items, now, self.scheduled_stage_ids)
                for stage_id, actual_time in due_items:
                    self.scheduled_stage_ids.add(stage_id)
                    self._append_log(f"定时触发：{stage_id} at {actual_time}")
                    self._run_command(["-m", "src.main", "realtime", UI_STAGE_MAP[stage_id]])
                if len(self.scheduled_stage_ids) == len(planned_items):
                    self.schedule_status_var.set("今日定时已完成")
                    self._append_log("今日定时已全部执行。")
                    return
                self.schedule_stop_event.wait(15)

            self.schedule_status_var.set("自动定时已停止")
            self._append_log("自动定时已停止。")

        self.schedule_thread = threading.Thread(target=worker, daemon=True)
        self.schedule_thread.start()

    def _stop_schedule(self) -> None:
        self.schedule_stop_event.set()

    def _append_log(self, message: str) -> None:
        self.log_text.insert("end", f"{message}\n")
        self.log_text.see("end")

    def _get_debug_port(self) -> int:
        try:
            return max(0, int(self.debug_port_var.get().strip()))
        except ValueError:
            return 9222

    def _build_cookie_read_error_message(
        self,
        browser_name: str,
        profile: str,
        debug_port: int,
        local_error: Exception,
        debug_error: Exception | None,
    ) -> str:
        local_message = str(local_error)
        debug_message = str(debug_error) if debug_error else ""
        if "MAC check failed" in local_message:
            return (
                "Chrome 本地 Cookie 解密失败。\n\n"
                "这通常说明 Chrome 使用了新的受保护 Cookie 格式。\n"
                "请改用远程调试方式：\n"
                "1. 关闭所有 Chrome 窗口。\n"
                f"2. 保持 浏览器={browser_name}，配置文件={profile}。\n"
                f"3. 点击“启动调试浏览器”，在端口 {debug_port} 启动 Chrome。\n"
                "4. 在新打开的浏览器中登录 CRM。\n"
                "5. 再点击“读取并保存登录态”。\n\n"
                f"远程调试状态：{debug_message or 'not connected'}"
            )
        return (
            f"读取 {browser_name}/{profile} 登录态失败。\n\n"
            f"远程调试状态：{debug_message or 'not connected'}\n"
            f"本地读取错误：{local_message}"
        )

    def _poll_log_queue(self) -> None:
        while True:
            try:
                message = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(message)
        self.root.after(200, self._poll_log_queue)


def launch_ui() -> None:
    root = tk.Tk()
    ClassflowApp(root)
    root.mainloop()


def build_setup_status_snapshot(
    config: dict[str, Any],
    secrets_exists: bool,
    output_ready: bool,
) -> dict[str, tuple[bool, str]]:
    """Build a compact readiness snapshot for first-time setup."""
    crm_config = config.get("crm", {}) if isinstance(config.get("crm", {}), dict) else {}
    browser_cookie_config = crm_config.get("browser_cookie", {}) if isinstance(crm_config.get("browser_cookie", {}), dict) else {}
    cookie_value = str(crm_config.get("cookie", "")).strip()
    cookie_ready = bool(cookie_value and cookie_value != "REPLACE_WITH_YOUR_COOKIE") or bool(browser_cookie_config.get("enabled", False))

    mode_overrides = crm_config.get("mode_payload_overrides", {}) if isinstance(crm_config.get("mode_payload_overrides", {}), dict) else {}
    realtime_ready = isinstance(mode_overrides.get("realtime"), dict) and bool(mode_overrides.get("realtime"))
    now_ready = isinstance(mode_overrides.get("now"), dict) and bool(mode_overrides.get("now"))

    saved_url = str(browser_cookie_config.get("start_url", DEFAULT_CLASS_PAGE_URL)).strip()
    page_ready = bool(saved_url and saved_url != DEFAULT_CLASS_PAGE_URL)

    return {
        "secrets": (secrets_exists, "已创建" if secrets_exists else "未创建"),
        "cookie": (cookie_ready, "已就绪" if cookie_ready else "未配置"),
        "realtime": (realtime_ready, "已配置" if realtime_ready else "未配置"),
        "now": (now_ready, "已配置" if now_ready else "未配置"),
        "page": (page_ready, "已记住" if page_ready else "未记住"),
        "output": (output_ready, "可写入" if output_ready else "不可写"),
    }


def build_ui_schedule_items(stage_times: dict[str, str]) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for stage_id in ["first", "second", "final"]:
        value = stage_times.get(stage_id, "").strip()
        if not value:
            continue
        try:
            datetime.strptime(value, "%H:%M")
        except ValueError as exc:
            raise ValueError(f"Invalid time for {stage_id}: {value}. Use HH:MM.") from exc
        items.append((stage_id, value))
    if not items:
        raise ValueError("At least one schedule time is required.")
    return items


def get_expected_panel_path(project_root: Path, args: list[str]) -> Path | None:
    """Infer the expected txt execution panel path for a UI-triggered command."""
    if "--download-only" in args:
        return None

    if len(args) >= 4 and args[:3] == ["-m", "src.main", "realtime"]:
        time_point = args[3].strip()
        if time_point:
            return project_root / "data" / "output" / f"execution_panel_{time_point.replace(':', '_')}.txt"

    if args[:3] == ["-m", "src.main", "now"] or args[:3] == ["-m", "src.main", "t1"]:
        return project_root / "data" / "output" / "execution_panel_now.txt"

    return None


def resolve_due_ui_schedule_items(
    planned_items: list[tuple[str, str]],
    now: datetime,
    triggered_stage_ids: set[str],
) -> list[tuple[str, str]]:
    current_hhmm = now.strftime("%H:%M")
    return [
        (stage_id, run_at)
        for stage_id, run_at in planned_items
        if stage_id not in triggered_stage_ids and run_at <= current_hhmm
    ]


if __name__ == "__main__":
    launch_ui()
