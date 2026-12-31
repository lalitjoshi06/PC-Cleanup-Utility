"""Dark modern CustomTkinter GUI for CleanUp! Modern."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

import customtkinter as ctk

from . import APP_NAME, APP_SLUG, __version__
from .config import Settings, load_settings, save_settings, load_stats, data_dir
from .engine import CleanEngine, format_bytes
from .models import Task, TaskResult, RunSummary, CATEGORY_ORDER
from .safety import (
    is_admin,
    elevate_current_process,
    close_processes_gracefully,
    get_process_names_running,
    resource_path,
)
from .tasks import build_all_tasks, select_task_ids_for_preset
from .maintenance import (
    DEFAULT_TASK_NAME,
    dism_component_cleanup,
    flush_dns,
    launch_disk_cleanup,
    restart_explorer,
    get_autorun_state,
    set_autorun,
    manage_scheduled_task,
    run_command_streaming,
)
from .gui_dialogs import (
    BG, PANEL, CARD, BORDER, TEXT, MUTED, ACCENT, ACCENT_HOVER, GREEN, GREEN_HOVER,
    AMBER, RED, RED_HOVER, FONT_UI,
    ConfirmDialog, CookieKeepDialog, SettingsDialog, TextInfoDialog, build_help_text,
)

RISK_COLORS = {
    "Safe": "#34d399",
    "Cache rebuild": "#60a5fa",
    "Privacy": "#c084fc",
    "Re-sign-in": "#fbbf24",
    "Heavy": "#f87171",
}

EXPLORER_REFRESH_TASKS = {
    "priv.run_mru", "priv.typed_paths", "priv.search_history", "priv.comdlg32_mru",
    "priv.jump_lists", "win.thumb_icon_cache",
}


class CleanUpModernApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")

        self.settings: Settings = load_settings()
        self.title(f"{APP_NAME} {__version__} — Windows 10/11 Cleaner")
        w = max(1080, int(self.settings.window_width))
        h = max(740, int(self.settings.window_height))
        self.geometry(f"{w}x{h}")
        self.minsize(1040, 720)
        self.configure(fg_color=BG)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self._apply_icon()

        self.tasks: list[Task] = []
        self.task_by_id: dict[str, Task] = {}
        self.task_rows: dict[str, dict] = {}
        self.category_sections: list[dict] = []
        self.category_badges: dict[str, ctk.CTkLabel] = {}

        self.engine: CleanEngine | None = None
        self.worker: threading.Thread | None = None
        self.maint_thread: threading.Thread | None = None
        self.maint_cancel = threading.Event()
        self.q: queue.Queue[tuple] = queue.Queue()
        self._running_kind: str = ""          # "preview" | "clean" | "maint"
        self._closing = False

        self.last_preview: RunSummary | None = None
        self.last_summary: RunSummary | None = None
        self.last_report_path: str = ""
        self.task_results_latest: dict[str, TaskResult] = {}

        self._load_initial_tasks()
        self._build_header()
        self._build_summary_cards()
        self._build_preset_bar()
        self._build_main_tabs()
        self._build_status_area()
        self._build_action_bar()

        # Restore preset & saved custom selection into checkboxes
        self._apply_preset(self.settings.preset, save=False)
        self._refresh_autorun_switch()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(80, self._poll_queue)
        self._log_line("Welcome to CleanUp! Modern. Nothing is deleted until you click 'Clean Up Now' and confirm.")
        self._log_line("Tip: Click 'Preview / Scan' first to see exactly how much space each item will reclaim.")

    # ------------------------------------------------------------------
    # Initialisation helpers
    # ------------------------------------------------------------------
    def _apply_icon(self):
        ico = resource_path(os.path.join("assets", "icon.ico"))
        png = resource_path(os.path.join("assets", "icon.png"))
        self._icon_photo = None
        if os.path.exists(png):
            try:
                from PIL import ImageTk, Image
                self._tk_icon_img = ImageTk.PhotoImage(Image.open(png))
                self.iconphoto(True, self._tk_icon_img)
            except Exception:
                pass
        if os.path.exists(ico):
            try:
                self.iconbitmap(ico)
                self.after(300, lambda: self._safe_icon(ico))
            except Exception:
                pass

    def _safe_icon(self, ico: str):
        try:
            self.iconbitmap(ico)
        except Exception:
            pass

    def _load_initial_tasks(self):
        self.tasks = build_all_tasks(self.settings)
        self.task_by_id = {t.id: t for t in self.tasks}

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_header(self):
        hdr = ctk.CTkFrame(self, fg_color=BG)
        hdr.grid(row=0, column=0, sticky="ew", padx=22, pady=(16, 6))
        hdr.grid_columnconfigure(0, weight=1)

        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w")
        title_row = ctk.CTkFrame(left, fg_color="transparent")
        title_row.pack(anchor="w")
        ctk.CTkLabel(
            title_row, text="CleanUp! Modern",
            font=ctk.CTkFont(family=FONT_UI, size=27, weight="bold"), text_color=TEXT,
        ).pack(side="left")
        ctk.CTkLabel(
            title_row, text="Windows 10 / 11 Edition",
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color="#93c5fd",
            fg_color="#172554", corner_radius=6, padx=8, pady=3,
        ).pack(side="left", padx=(12, 0), pady=(6, 0))
        ctk.CTkLabel(
            left,
            text="A modern re-imagining of Windows CleanUp! — safe caches, modern apps, developer tools & privacy traces.",
            font=ctk.CTkFont(family=FONT_UI, size=12), text_color=MUTED,
        ).pack(anchor="w", pady=(2, 0))

        right = ctk.CTkFrame(hdr, fg_color="transparent")
        right.grid(row=0, column=1, sticky="e")

        if is_admin():
            ctk.CTkLabel(
                right, text="● Administrator", text_color="#34d399", fg_color="#052e1b",
                font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), corner_radius=6, padx=9, pady=4,
            ).pack(side="left", padx=(0, 8))
        else:
            ctk.CTkLabel(
                right, text="● Standard User", text_color="#fcd34d", fg_color="#2b2105",
                font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), corner_radius=6, padx=9, pady=4,
            ).pack(side="left", padx=(0, 6))
            self.admin_btn = ctk.CTkButton(
                right, text="Run as Admin", width=98, height=32, font=ctk.CTkFont(size=12),
                fg_color="#78350f", hover_color="#92400e", text_color="#fde68a", command=self._elevate_self,
            )
            self.admin_btn.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            right, text="Cookie Keep-List", width=126, height=34, fg_color=CARD, hover_color=BORDER,
            font=ctk.CTkFont(size=12), command=self._open_cookie_keep,
        ).pack(side="left", padx=4)
        ctk.CTkButton(
            right, text="Settings", width=90, height=34, fg_color=CARD, hover_color=BORDER,
            font=ctk.CTkFont(size=12), command=self._open_settings,
        ).pack(side="left", padx=4)
        ctk.CTkButton(
            right, text="Help", width=64, height=34, fg_color=CARD, hover_color=BORDER,
            font=ctk.CTkFont(size=12), command=self._open_help,
        ).pack(side="left", padx=(4, 0))

    def _make_stat_card(self, parent, col: int, label: str, value: str, sub: str, accent: str) -> tuple[ctk.CTkLabel, ctk.CTkLabel]:
        card = ctk.CTkFrame(parent, fg_color=PANEL, border_color=BORDER, border_width=1, corner_radius=12)
        card.grid(row=0, column=col, sticky="ew", padx=5)
        ctk.CTkLabel(card, text=label, font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=MUTED, anchor="w").pack(anchor="w", padx=16, pady=(12, 0))
        val_lbl = ctk.CTkLabel(card, text=value, font=ctk.CTkFont(family=FONT_UI, size=28, weight="bold"), text_color=accent, anchor="w")
        val_lbl.pack(anchor="w", padx=16, pady=(2, 0))
        sub_lbl = ctk.CTkLabel(card, text=sub, font=ctk.CTkFont(family=FONT_UI, size=11), text_color=MUTED, anchor="w")
        sub_lbl.pack(anchor="w", padx=16, pady=(0, 11))
        return val_lbl, sub_lbl

    def _build_summary_cards(self):
        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.grid(row=1, column=0, sticky="ew", padx=17, pady=(2, 6))
        for i in range(4):
            wrap.grid_columnconfigure(i, weight=1, uniform="stats")

        self.card1_val, self.card1_sub = self._make_stat_card(wrap, 0, "SPACE RECLAIMABLE", "—", "Run Preview to measure", ACCENT)
        self.card2_val, self.card2_sub = self._make_stat_card(wrap, 1, "FILES FOUND", "—", "0 files scanned yet", TEXT)
        self.card3_val, self.card3_sub = self._make_stat_card(wrap, 2, "LOCKED / SKIPPED", "—", "In-use files left untouched", AMBER)
        st = load_stats()
        self.card4_val, self.card4_sub = self._make_stat_card(
            wrap, 3, "LIFETIME RECOVERED", format_bytes(st.total_bytes_recovered),
            f"Across {st.run_count:,} clean run(s) · {st.total_files_deleted:,} files", GREEN,
        )

    def _build_preset_bar(self):
        bar = ctk.CTkFrame(self, fg_color=PANEL, border_color=BORDER, border_width=1, corner_radius=10)
        bar.grid(row=2, column=0, sticky="ew", padx=22, pady=(0, 10))

        ctk.CTkLabel(bar, text="Preset:", font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT).pack(side="left", padx=(14, 8), pady=10)
        self.preset_seg = ctk.CTkSegmentedButton(
            bar, values=["Basic", "Standard", "Thorough", "Custom"],
            command=self._on_preset_segmented,
            fg_color=CARD, selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
            unselected_color=CARD, unselected_hover_color=BORDER,
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), height=32,
        )
        self.preset_seg.pack(side="left", padx=(0, 14))

        self.preset_desc = ctk.CTkLabel(bar, text="", font=ctk.CTkFont(size=12), text_color=MUTED)
        self.preset_desc.pack(side="left", padx=4)

        right = ctk.CTkFrame(bar, fg_color="transparent")
        right.pack(side="right", padx=12)
        ctk.CTkButton(right, text="Select All", width=82, height=28, fg_color=CARD, hover_color=BORDER,
                      font=ctk.CTkFont(size=11), command=lambda: self._set_all_checks(True)).pack(side="left", padx=3)
        ctk.CTkButton(right, text="Clear All", width=78, height=28, fg_color=CARD, hover_color=BORDER,
                      font=ctk.CTkFont(size=11), command=lambda: self._set_all_checks(False)).pack(side="left", padx=3)
        self.selected_count_lbl = ctk.CTkLabel(right, text="0 selected", font=ctk.CTkFont(size=12, weight="bold"), text_color="#93c5fd")
        self.selected_count_lbl.pack(side="left", padx=(10, 4))

    def _build_main_tabs(self):
        self.tabs = ctk.CTkTabview(
            self, fg_color=PANEL, border_color=BORDER, border_width=1,
            segmented_button_fg_color=CARD, segmented_button_selected_color=ACCENT,
            segmented_button_selected_hover_color=ACCENT_HOVER, segmented_button_unselected_color=CARD,
            segmented_button_unselected_hover_color=BORDER, text_color=TEXT,
        )
        self.tabs.grid(row=3, column=0, sticky="nsew", padx=22, pady=(0, 8))
        self.tab_items = self.tabs.add("Cleanup Items")
        self.tab_log = self.tabs.add("Activity Log")
        self.tab_maint = self.tabs.add("Maintenance & Automation")

        self._build_items_tab(self.tab_items)
        self._build_log_tab(self.tab_log)
        self._build_maint_tab(self.tab_maint)

    def _build_items_tab(self, tab):
        tab.grid_rowconfigure(1, weight=1)
        tab.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(tab, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=6, pady=(4, 6))
        top.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(top, text="Filter:", text_color=MUTED, font=ctk.CTkFont(size=12)).grid(row=0, column=0, padx=(4, 6))
        self.filter_var = ctk.StringVar()
        self.filter_entry = ctk.CTkEntry(
            top, textvariable=self.filter_var, placeholder_text="Type to filter items (e.g. Edge, temp, npm, cookies)...",
            fg_color=CARD, border_color=BORDER, text_color=TEXT, height=32,
        )
        self.filter_entry.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        self.filter_entry.bind("<KeyRelease>", lambda e: self._apply_filter())

        ctk.CTkButton(top, text="Expand Info Mode", width=130, height=32, fg_color=CARD, hover_color=BORDER,
                      font=ctk.CTkFont(size=11), command=self._show_all_descriptions_hint).grid(row=0, column=2, padx=(0, 4))

        self.items_scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent", scrollbar_button_color=BORDER)
        self.items_scroll.grid(row=1, column=0, sticky="nsew", padx=2, pady=(0, 2))

        self._populate_task_widgets()

    def _show_all_descriptions_hint(self):
        ConfirmDialog(
            self,
            "Item Details & Risk Levels",
            "Click any item's name label (or its 'i' button) to read exactly which folders/databases it cleans and what risk it carries.",
            details=[
                "Risk badges explained:",
                "  • Safe (green) — pure temp files, logs, download caches. Zero impact on your settings.",
                "  • Cache rebuild (blue) — regenerates automatically; first visit/app launch may reload or compile shaders.",
                "  • Privacy (purple) — browsing history, download lists, Explorer MRU lists.",
                "  • Re-sign-in (amber) — cookies; signs you out of sites NOT on your Cookie Keep-List.",
                "  • Heavy (red) — IndexedDB (offline web app data like WhatsApp Web / OneDrive cache) or Spotify offline cache. Opt-in only.",
                "",
                "[ADMIN] badge means Administrator rights are needed to read/clean protected Windows folders.",
            ],
            confirm_text="Got it",
            cancel_text="Close",
            on_result=lambda ok, ex: None,
        )

    def _populate_task_widgets(self):
        for w in self.items_scroll.winfo_children():
            w.destroy()
        self.task_rows.clear()
        self.category_sections.clear()
        self.category_badges.clear()

        tasks_by_cat: dict[str, list[Task]] = {c: [] for c in CATEGORY_ORDER}
        for t in self.tasks:
            tasks_by_cat.setdefault(t.category, []).append(t)

        for cat in CATEGORY_ORDER:
            cat_tasks = tasks_by_cat.get(cat, [])
            if not cat_tasks:
                continue

            sec = ctk.CTkFrame(self.items_scroll, fg_color="transparent")
            sec.pack(fill="x", pady=(4, 8), padx=2)

            hdr = ctk.CTkFrame(sec, fg_color=CARD, corner_radius=8)
            hdr.pack(fill="x", pady=(0, 4))
            ctk.CTkLabel(
                hdr, text=cat.upper(), font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
                text_color="#93c5fd", anchor="w",
            ).pack(side="left", padx=(12, 10), pady=7)

            badge = ctk.CTkLabel(hdr, text="", font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), text_color=GREEN)
            badge.pack(side="left", padx=4)
            self.category_badges[cat] = badge

            ctk.CTkButton(hdr, text="None", width=48, height=24, fg_color=PANEL, hover_color=BORDER,
                          font=ctk.CTkFont(size=11), command=lambda c=cat: self._set_category_checks(c, False)).pack(side="right", padx=(4, 10), pady=5)
            ctk.CTkButton(hdr, text="All", width=42, height=24, fg_color=PANEL, hover_color=BORDER,
                          font=ctk.CTkFont(size=11), command=lambda c=cat: self._set_category_checks(c, True)).pack(side="right", padx=2, pady=5)

            ids_in_sec: list[str] = []
            for t in cat_tasks:
                row = ctk.CTkFrame(sec, fg_color="#101827", corner_radius=8, border_color=BORDER, border_width=1)
                # Pack managed via _apply_filter to preserve order

                left = ctk.CTkFrame(row, fg_color="transparent")
                left.pack(side="left", fill="x", expand=True, padx=12, pady=(8, 7))

                name_row = ctk.CTkFrame(left, fg_color="transparent")
                name_row.pack(anchor="w", fill="x")
                var = ctk.BooleanVar(value=False)
                cb = ctk.CTkCheckBox(
                    name_row, text=t.name, variable=var, command=lambda tid=t.id: self._on_task_toggled(tid),
                    font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT,
                    fg_color=ACCENT, hover_color=ACCENT_HOVER, checkbox_width=20, checkbox_height=20,
                )
                cb.pack(side="left")

                risk_col = RISK_COLORS.get(t.risk, MUTED)
                ctk.CTkLabel(
                    name_row, text=t.risk, text_color=risk_col, font=ctk.CTkFont(family=FONT_UI, size=10, weight="bold"),
                ).pack(side="left", padx=(12, 0))

                if t.requires_admin:
                    ctk.CTkLabel(name_row, text="ADMIN", text_color="#fcd34d", fg_color="#422006",
                                 font=ctk.CTkFont(size=9, weight="bold"), corner_radius=4, padx=5, pady=1).pack(side="left", padx=(8, 0))

                # Sub-line: short description + info button
                sub_row = ctk.CTkFrame(left, fg_color="transparent")
                sub_row.pack(anchor="w", fill="x", pady=(2, 0), padx=(30, 0))
                short_desc = t.description if len(t.description) <= 135 else t.description[:132].rstrip() + "..."
                ctk.CTkLabel(
                    sub_row, text=short_desc, font=ctk.CTkFont(family=FONT_UI, size=11),
                    text_color=MUTED, anchor="w", justify="left",
                ).pack(side="left")

                right = ctk.CTkFrame(row, fg_color="transparent")
                right.pack(side="right", padx=12)
                badge_lbl = ctk.CTkLabel(
                    right, text="—", font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"),
                    text_color=MUTED, width=140, anchor="e",
                )
                badge_lbl.pack(side="left")
                info_btn = ctk.CTkButton(
                    right, text="i", width=26, height=26, fg_color=CARD, hover_color=BORDER,
                    font=ctk.CTkFont(size=12, weight="bold"), command=lambda task=t: self._show_task_info(task),
                )
                info_btn.pack(side="left", padx=(8, 0))

                self.task_rows[t.id] = {
                    "var": var, "cb": cb, "badge": badge_lbl, "frame": row, "task": t,
                }
                ids_in_sec.append(t.id)

            self.category_sections.append({
                "cat": cat, "sec": sec, "hdr": hdr, "ids": ids_in_sec,
            })

        self._apply_filter()

    def _build_log_tab(self, tab):
        tab.grid_rowconfigure(1, weight=1)
        tab.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(tab, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=4, pady=(4, 6))
        ctk.CTkButton(top, text="Open Last Report", width=140, height=30, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      font=ctk.CTkFont(size=12), command=self._open_last_report).pack(side="left", padx=(4, 6))
        ctk.CTkButton(top, text="Open Logs Folder", width=130, height=30, fg_color=CARD, hover_color=BORDER,
                      font=ctk.CTkFont(size=12), command=self._open_logs_folder).pack(side="left", padx=4)
        ctk.CTkButton(top, text="Clear Log View", width=115, height=30, fg_color=CARD, hover_color=BORDER,
                      font=ctk.CTkFont(size=12), command=self._clear_log_view).pack(side="left", padx=4)

        self.log_box = ctk.CTkTextbox(
            tab, fg_color="#0d1524", text_color="#cbd5e1", border_color=BORDER, border_width=1,
            font=ctk.CTkFont(family="Consolas", size=12), wrap="word",
        )
        self.log_box.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
        self.log_box.configure(state="disabled")

    def _build_maint_tab(self, tab):
        tab.grid_rowconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=0)
        tab.grid_columnconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.grid(row=0, column=0, sticky="nsew", padx=4, pady=(4, 4))
        scroll.grid_columnconfigure(0, weight=1, uniform="m")
        scroll.grid_columnconfigure(1, weight=1, uniform="m")

        def mcard(col: int, row: int, title: str, desc: str, btn_text: str, cmd, accent: bool = False, colspan: int = 1):
            card = ctk.CTkFrame(scroll, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=10)
            card.grid(row=row, column=col, columnspan=colspan, sticky="nsew", padx=6, pady=6)
            ctk.CTkLabel(card, text=title, font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=TEXT, anchor="w").pack(anchor="w", padx=14, pady=(12, 4))
            ctk.CTkLabel(card, text=desc, font=ctk.CTkFont(size=11), text_color=MUTED, wraplength=410 if colspan == 1 else 860, justify="left", anchor="nw").pack(anchor="w", padx=14, fill="x")
            btn = ctk.CTkButton(
                card, text=btn_text, height=32, width=210,
                fg_color=(ACCENT if accent else PANEL), hover_color=(ACCENT_HOVER if accent else BORDER),
                font=ctk.CTkFont(size=12, weight="bold"), command=cmd,
            )
            btn.pack(anchor="w", padx=14, pady=(10, 12))
            return btn

        self.btn_dism = mcard(
            0, 0, "Windows Component Store (WinSxS)",
            "Runs 'DISM /Online /Cleanup-Image /StartComponentCleanup' to safely remove superseded Windows Update components. "
            "Keeps updates uninstallable (no /ResetBase). Can free several GB; takes 5-20 min. Requires Administrator.",
            "Run DISM Component Cleanup", self._maint_dism, accent=True,
        )
        mcard(
            1, 0, "Windows Update & Windows.old",
            "Launches Windows' own Disk Cleanup (cleanmgr) with system-file cleanup so you can safely remove 'Previous Windows "
            "installation(s)' (Windows.old) and Windows Update Cleanup through Microsoft's official tool.",
            "Open System Disk Cleanup", self._maint_cleanmgr,
        )
        mcard(
            0, 1, "Flush DNS Resolver Cache",
            "Runs 'ipconfig /flushdns' to clear cached DNS lookups. Helpful after network or VPN changes. Does not affect browsing history.",
            "Flush DNS Cache", self._maint_dns,
        )
        mcard(
            1, 1, "Restart Windows Explorer",
            "Restarts the Explorer shell (taskbar & desktop) so cleared RunMRU, address bar history, jump lists and thumbnails take "
            "effect immediately instead of being rewritten from memory. Open File Explorer windows close.",
            "Restart Explorer Now", self._maint_restart_explorer,
        )

        # Automation card spanning both columns
        auto_card = ctk.CTkFrame(scroll, fg_color=CARD, border_color=BORDER, border_width=1, corner_radius=10)
        auto_card.grid(row=2, column=0, columnspan=2, sticky="ew", padx=6, pady=6)
        ctk.CTkLabel(auto_card, text="Scheduled & Automatic Cleanup (like original CleanUp! -AutoRun)",
                     font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=TEXT).pack(anchor="w", padx=14, pady=(12, 4))
        ctk.CTkLabel(
            auto_card,
            text="Auto-clean runs with --auto (uses your saved preset/checkboxes and writes a report; never asks questions). Note: cookies/history tasks only run if their browser is closed.",
            font=ctk.CTkFont(size=11), text_color=MUTED, wraplength=880, justify="left",
        ).pack(anchor="w", padx=14)

        row1 = ctk.CTkFrame(auto_card, fg_color="transparent")
        row1.pack(fill="x", padx=14, pady=(10, 4))
        self.autorun_var = ctk.BooleanVar(value=False)
        self.autorun_sw = ctk.CTkSwitch(
            row1, text="Run automatic cleanup silently at every Windows logon (registry Run key)",
            variable=self.autorun_var, command=self._toggle_autorun,
            font=ctk.CTkFont(size=12, weight="bold"), text_color=TEXT, progress_color=ACCENT,
        )
        self.autorun_sw.pack(side="left")

        row2 = ctk.CTkFrame(auto_card, fg_color="transparent")
        row2.pack(fill="x", padx=14, pady=(6, 12))
        ctk.CTkLabel(row2, text="Scheduled Task:", font=ctk.CTkFont(size=12, weight="bold"), text_color=TEXT).pack(side="left")
        self.sched_freq = ctk.CTkOptionMenu(row2, values=["daily", "weekly"], width=100, height=30, fg_color=PANEL, button_color=ACCENT)
        self.sched_freq.pack(side="left", padx=(8, 8))
        self.sched_time_entry = ctk.CTkEntry(row2, width=70, height=30, fg_color=PANEL, border_color=BORDER)
        self.sched_time_entry.insert(0, "03:30")
        self.sched_time_entry.pack(side="left", padx=(0, 10))
        ctk.CTkButton(row2, text="Create / Update", width=125, height=30, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      font=ctk.CTkFont(size=11, weight="bold"), command=self._create_schedule).pack(side="left", padx=4)
        ctk.CTkButton(row2, text="Remove Task", width=105, height=30, fg_color=PANEL, hover_color=BORDER,
                      font=ctk.CTkFont(size=11), command=self._remove_schedule).pack(side="left", padx=4)

        # Maintenance console
        self.maint_box = ctk.CTkTextbox(
            tab, height=145, fg_color="#0d1524", text_color="#a5f3fc", border_color=BORDER, border_width=1,
            font=ctk.CTkFont(family="Consolas", size=11), wrap="word",
        )
        self.maint_box.grid(row=1, column=0, sticky="ew", padx=4, pady=(2, 4))
        self._maint_log("Maintenance console ready. Actions here run only when you click their buttons.")
        self.maint_box.configure(state="disabled")

    def _build_status_area(self):
        wrap = ctk.CTkFrame(self, fg_color=BG)
        wrap.grid(row=4, column=0, sticky="ew", padx=22, pady=(0, 4))
        wrap.grid_columnconfigure(0, weight=1)

        self.status_lbl = ctk.CTkLabel(
            wrap, text="Ready — Preview mode recommended first. Nothing has been deleted yet.",
            font=ctk.CTkFont(family=FONT_UI, size=12), text_color=MUTED, anchor="w",
        )
        self.status_lbl.grid(row=0, column=0, sticky="w")

        self.progress = ctk.CTkProgressBar(wrap, height=8, fg_color=CARD, progress_color=ACCENT)
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(5, 0))

    def _build_action_bar(self):
        bar = ctk.CTkFrame(self, fg_color=BG)
        bar.grid(row=5, column=0, sticky="ew", padx=22, pady=(4, 16))

        self.report_btn = ctk.CTkButton(
            bar, text="Open Report", width=120, height=42, fg_color=CARD, hover_color=BORDER,
            font=ctk.CTkFont(size=12, weight="bold"), state="disabled", command=self._open_last_report,
        )
        self.report_btn.pack(side="left", padx=(0, 6))

        self.cancel_btn = ctk.CTkButton(
            bar, text="Cancel", width=96, height=42, fg_color="#3b1d24", hover_color="#5b2530",
            text_color="#fca5a5", font=ctk.CTkFont(size=12, weight="bold"), state="disabled", command=self._cancel_run,
        )
        self.cancel_btn.pack(side="right", padx=(6, 0))

        self.pause_btn = ctk.CTkButton(
            bar, text="Pause", width=96, height=42, fg_color=CARD, hover_color=BORDER,
            font=ctk.CTkFont(size=12, weight="bold"), state="disabled", command=self._toggle_pause,
        )
        self.pause_btn.pack(side="right", padx=(6, 0))

        self.clean_btn = ctk.CTkButton(
            bar, text="Clean Up Now", width=180, height=44,
            fg_color=GREEN, hover_color=GREEN_HOVER, text_color="#ffffff",
            font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"), command=self._start_clean_flow,
        )
        self.clean_btn.pack(side="right", padx=(10, 0))

        self.preview_btn = ctk.CTkButton(
            bar, text="Preview / Scan (Demo)", width=215, height=44,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff",
            font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), command=self._start_preview,
        )
        self.preview_btn.pack(side="right")

    # ------------------------------------------------------------------
    # Task selection & preset logic
    # ------------------------------------------------------------------
    def _apply_preset(self, preset: str, save: bool = True):
        preset = preset.lower()
        self.preset_seg.set(preset.title())
        if preset == "custom":
            remembered = set(self.settings.custom_selected_ids or self.settings.selected_task_ids)
            if not remembered:
                remembered = set(select_task_ids_for_preset(self.tasks, self.settings, "standard"))
            selected = [t.id for t in self.tasks if t.id in remembered]
        else:
            selected = select_task_ids_for_preset(self.tasks, self.settings, preset)
        sel_set = set(selected)
        for tid, row in self.task_rows.items():
            row["var"].set(tid in sel_set)

        desc_map = {
            "basic": "Pure caches & user Temp only. Zero settings touched.",
            "standard": "Recommended balance: caches, Recycle Bin, temp, app caches, pip/npm.",
            "thorough": "Deep system clean: adds Windows Update cache, shader caches, system logs.",
            "custom": "Your custom checkbox selection (saved automatically).",
        }
        self.preset_desc.configure(text=desc_map.get(preset, ""))
        self.settings.preset = preset
        self._sync_selection_from_checkboxes(save=save)

    def _on_preset_segmented(self, value: str):
        if self._is_busy():
            return
        self._apply_preset(value.lower(), save=True)
        # Reset badges that belonged to other tasks? Keep preview badges for reference until next scan.
        self._log_line(f"Preset changed to '{value}'.")

    def _on_task_toggled(self, tid: str):
        self.settings.preset = "custom"
        self.preset_seg.set("Custom")
        self.preset_desc.configure(text="Your custom checkbox selection (saved automatically).")
        self._sync_selection_from_checkboxes(save=True)

    def _sync_selection_from_checkboxes(self, save: bool = True):
        checked = [tid for tid, row in self.task_rows.items() if row["var"].get()]
        self.settings.selected_task_ids = checked
        if self.settings.preset == "custom":
            self.settings.custom_selected_ids = list(checked)
        # Keep custom toggle flags in sync with whether custom tasks are currently selected
        self.settings.custom_dirs_enabled = "custom.dirs" in checked and bool(self.settings.custom_dirs)
        self.settings.custom_registry_enabled = "custom.registry" in checked and bool(self.settings.custom_registry_keys)
        self.selected_count_lbl.configure(text=f"{len(checked)} of {len(self.tasks)} selected")
        if save:
            try:
                save_settings(self.settings)
            except OSError:
                pass

    def _set_all_checks(self, value: bool):
        if self._is_busy():
            return
        for row in self.task_rows.values():
            row["var"].set(bool(value))
        self._on_task_toggled("")

    def _set_category_checks(self, cat: str, value: bool):
        if self._is_busy():
            return
        for row in self.task_rows.values():
            if row["task"].category == cat:
                row["var"].set(bool(value))
        self._on_task_toggled("")

    def _apply_filter(self):
        term = self.filter_var.get().strip().lower() if hasattr(self, "filter_var") else ""
        for sec in self.category_sections:
            hdr = sec["hdr"]
            sec_frame = sec["sec"]
            # Forget all children then re-pack in canonical order
            hdr.pack_forget()
            for tid in sec["ids"]:
                self.task_rows[tid]["frame"].pack_forget()

            visible_any = False
            hdr.pack(fill="x", pady=(0, 4))
            for tid in sec["ids"]:
                t = self.task_rows[tid]["task"]
                hay = f"{t.name} {t.category} {t.description} {t.id}".lower()
                if not term or term in hay:
                    self.task_rows[tid]["frame"].pack(fill="x", pady=2)
                    visible_any = True
            if not visible_any and term:
                sec_frame.pack_forget()
            else:
                sec_frame.pack(fill="x", pady=(4, 8), padx=2)

    def _get_selected_tasks(self) -> list[Task]:
        checked = {tid for tid, row in self.task_rows.items() if row["var"].get()}
        # Ensure tasks exist even if filter hid them
        return [t for t in self.tasks if t.id in checked]

    def _show_task_info(self, t: Task):
        lines = [
            f"Category: {t.category}",
            f"Preset level: { {1: 'Basic', 2: 'Standard', 3: 'Thorough', 4: 'Opt-in only (never auto-selected)'}[t.level] }",
            f"Risk class: {t.risk}",
            f"Requires Administrator: {'Yes' if t.requires_admin else 'No'}",
        ]
        if t.processes:
            lines.append(f"Associated running apps (checked for locks): {', '.join(t.processes)}")
        if t.dirs:
            lines.append("")
            lines.append("Target cache/data folders (contents cleaned, root folders preserved; wildcards expanded live):")
            for d in t.dirs[:40]:
                lines.append(f"  • {os.path.expandvars(d)}")
            if len(t.dirs) > 40:
                lines.append(f"  ... and {len(t.dirs) - 40} more (per-profile folders)")
        if t.files:
            lines.append("")
            lines.append("Target files / patterns:")
            for f in t.files:
                lines.append(f"  • {os.path.expandvars(f)}")
        body = t.description + "\n\n" + "\n".join(lines)
        TextInfoDialog(self, "Cleanup Item Details", t.name, body, width=780, height=600)

    # ------------------------------------------------------------------
    # Dialogs & navigation
    # ------------------------------------------------------------------
    def _elevate_self(self):
        if is_admin():
            return
        ConfirmDialog(
            self,
            "Restart with Administrator Rights?",
            "Administrator rights allow cleaning Windows\\Temp, Windows Update cache, Delivery Optimization and system WER folders. "
            "A UAC prompt will appear. This window will close and a new elevated window will open.",
            confirm_text="Restart as Admin",
            on_result=self._do_elevate,
        )

    def _do_elevate(self, ok: bool, extra: bool):
        if not ok:
            return
        self.settings.window_width = self.winfo_width()
        self.settings.window_height = self.winfo_height()
        try:
            save_settings(self.settings)
        except OSError:
            pass
        if elevate_current_process():
            self._closing = True
            self.destroy()
        else:
            self._log_line("Elevation cancelled or failed.")

    def _open_cookie_keep(self):
        def _save(domains: list[str]):
            self.settings.keep_cookie_domains = domains
            save_settings(self.settings)
            self._log_line(f"Cookie Keep-List updated: {len(domains)} domain(s) will be preserved ({', '.join(domains[:6])}{'...' if len(domains) > 6 else ''}).")
        CookieKeepDialog(self, self.settings.keep_cookie_domains, _save)

    def _open_settings(self):
        def _save(new_settings: Settings):
            old_custom_dirs = list(self.settings.custom_dirs)
            old_custom_reg = list(self.settings.custom_registry_keys)
            old_keep = list(self.settings.keep_cookie_domains)
            self.settings = new_settings
            self.settings.keep_cookie_domains = old_keep  # managed via Cookie Keep-List dialog
            save_settings(self.settings)
            # Rebuild task catalog (custom tasks depend on custom_dirs/custom_registry_keys)
            current_ids = {tid for tid, row in self.task_rows.items() if row["var"].get()}
            self.tasks = build_all_tasks(self.settings)
            self.task_by_id = {t.id: t for t in self.tasks}
            self._populate_task_widgets()
            for tid in current_ids:
                if tid in self.task_rows:
                    self.task_rows[tid]["var"].set(True)
            # If custom tasks newly created and enabled, tick them
            if self.settings.custom_dirs_enabled and "custom.dirs" in self.task_rows:
                self.task_rows["custom.dirs"]["var"].set(True)
            if self.settings.custom_registry_enabled and "custom.registry" in self.task_rows:
                self.task_rows["custom.registry"]["var"].set(True)
            self._sync_selection_from_checkboxes(save=True)
            self._log_line("Settings saved.")
        SettingsDialog(self, self.settings, _save)

    def _open_help(self):
        TextInfoDialog(self, f"About & Help — {APP_NAME}", f"{APP_NAME} v{__version__}", build_help_text(len(self.tasks)), width=840, height=680)

    def _open_last_report(self):
        p = self.last_report_path
        if not p or not os.path.exists(p):
            # Look for newest report in log folder
            folder = self.settings.effective_log_dir()
            try:
                candidates = sorted(folder.glob("CleanUpModern_*.*"), key=lambda f: f.stat().st_mtime, reverse=True)
                if candidates:
                    p = str(candidates[0])
            except OSError:
                pass
        if p and os.path.exists(p):
            try:
                os.startfile(p)  # type: ignore[attr-defined]
            except OSError as exc:
                self._log_line(f"Could not open report: {exc}")
        else:
            self._log_line("No report found yet. Run Preview or Clean first (with report writing enabled).")

    def _open_logs_folder(self):
        folder = self.settings.effective_log_dir()
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except OSError as exc:
            self._log_line(f"Could not open log folder: {exc}")

    # ------------------------------------------------------------------
    # Logging helpers (thread-safe via queue for worker messages)
    # ------------------------------------------------------------------
    def _log_line(self, text: str):
        ts = time.strftime("%H:%M:%S")
        try:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", f"[{ts}] {text}\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        except Exception:
            pass

    def _clear_log_view(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _maint_log(self, text: str):
        ts = time.strftime("%H:%M:%S")
        try:
            self.maint_box.configure(state="normal")
            for line in str(text).splitlines() or [""]:
                self.maint_box.insert("end", f"[{ts}] {line}\n")
            self.maint_box.see("end")
            self.maint_box.configure(state="disabled")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Preview & Clean execution
    # ------------------------------------------------------------------
    def _is_busy(self) -> bool:
        return (self.worker is not None and self.worker.is_alive()) or (self.maint_thread is not None and self.maint_thread.is_alive())

    def _selected_or_warn(self) -> list[Task] | None:
        chosen = self._get_selected_tasks()
        if not chosen:
            ConfirmDialog(self, "Nothing Selected", "Please tick at least one cleanup item, or choose a preset such as Standard.", confirm_text="OK", cancel_text="Close", on_result=lambda o, e: None)
            return None
        return chosen

    def _start_preview(self):
        if self._is_busy():
            return
        chosen = self._selected_or_warn()
        if not chosen:
            return
        self._sync_selection_from_checkboxes(save=True)
        self._begin_run(chosen, dry_run=True)

    def _start_clean_flow(self):
        if self._is_busy():
            return
        chosen = self._selected_or_warn()
        if not chosen:
            return
        self._sync_selection_from_checkboxes(save=True)

        details: list[str] = []
        # Summarize what kind of items are selected
        n_opt_in = sum(1 for t in chosen if t.level >= 4)
        details.append(f"Selected items: {len(chosen)} (including {n_opt_in} opt-in item(s))")
        details.append(f"Preset: {self.settings.preset} | Minimum file age: {self.settings.min_age_minutes} min | Secure overwrite: {self.settings.wipe_passes} pass(es)")
        details.append(f"Administrator rights: {'Yes' if is_admin() else 'No (protected Windows folders may skip some files)'}")

        if self.last_preview is not None:
            chosen_ids = {t.id for t in chosen}
            est = sum(r.found_bytes for r in self.last_preview.results if r.task_id in chosen_ids and not r.skipped_reason)
            details.append(f"Estimated reclaimable from last preview (matching selection): {format_bytes(est)}")
        else:
            details.append("Tip: Running 'Preview / Scan' first shows exact reclaimable space per item.")

        # Explicit warnings for sensitive opt-in tasks
        warnings: list[str] = []
        cookies_sel = [t for t in chosen if t.special in ("chromium_cookies", "firefox_cookies")]
        if cookies_sel:
            keep_txt = ", ".join(self.settings.keep_cookie_domains) if self.settings.keep_cookie_domains else "(none — you will be signed out of ALL sites in these browsers)"
            warnings.append(f"COOKIES ({len(cookies_sel)} task(s)): You will be signed out of websites. Keep-list domains preserved: {keep_txt}")

        history_sel = [t for t in chosen if t.special in ("chromium_history", "firefox_history", "chromium_downloads")]
        if history_sel:
            warnings.append(f"HISTORY PRIVACY ({len(history_sel)} task(s)): Browsing/download lists will be cleared. Bookmarks and passwords are NOT touched.")

        heavy_sel = [t for t in chosen if t.risk == "Heavy"]
        if heavy_sel:
            names = ", ".join(t.name for t in heavy_sel[:4])
            warnings.append(f"HEAVY OFFLINE DATA ({len(heavy_sel)} task(s)): {names} — offline web-app data (IndexedDB) or offline media may need re-syncing.")

        if warnings:
            details.append("")
            details.append("IMPORTANT — OPT-IN ITEMS YOU TICKED:")
            details.extend("  ⚠ " + w for w in warnings)

        details.append("")
        details.append("Files locked by running programs are skipped automatically. Bookmarks & saved passwords are NEVER deleted.")

        # Check running processes that matter
        procs: set[str] = set()
        for t in chosen:
            procs.update(t.processes)
        running = get_process_names_running(sorted(procs)) if procs else []

        extra_text = None
        extra_default = False
        if running:
            details.append("")
            details.append(f"Currently running apps that use selected items: {', '.join(running)}")
            details.append("Browser processes (like msedge.exe) often keep running in the background. Cookie/history cleaning requires the browser to be fully closed.")
            extra_text = "Gracefully close these running apps first (sends normal close message; unsaved browser tabs reopen via session restore)"
            extra_default = bool(cookies_sel or heavy_sel)

        ConfirmDialog(
            self,
            title="Confirm Real Cleanup",
            message="This will PERMANENTLY delete the files found by the selected cleanup items. Continue?",
            details=details,
            confirm_text="Yes, Clean Now",
            danger=True,
            extra_checkbox_text=extra_text,
            extra_checkbox_default=extra_default,
            on_result=lambda ok, close_apps: self._after_clean_confirm(ok, close_apps, chosen, sorted(procs) if close_apps else []),
        )

    def _after_clean_confirm(self, ok: bool, close_apps: bool, chosen: list[Task], procs_to_close: list[str]):
        if not ok:
            return
        self._begin_run(chosen, dry_run=False, procs_to_close=procs_to_close if close_apps else [])

    def _begin_run(self, chosen: list[Task], dry_run: bool, procs_to_close: list[str] | None = None):
        self._save_window_geometry()
        # Use a fresh Settings copy so mid-run UI changes don't affect safety params
        rt = Settings.from_dict(self.settings.to_dict())
        self.engine = CleanEngine(rt)
        self._running_kind = "preview" if dry_run else "clean"

        self.preview_btn.configure(state="disabled")
        self.clean_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.pause_btn.configure(state="normal", text="Pause")
        self.preset_seg.configure(state="disabled")

        self.progress.stop()
        self.progress.configure(progress_color=(ACCENT if dry_run else GREEN))
        self.progress.set(0.0)
        self.tabs.set("Cleanup Items")

        self._log_line("=" * 70)
        self._log_line(("Starting PREVIEW (Demo) — nothing will be deleted." if dry_run else "Starting REAL CLEANUP — deleting selected items."))

        self.worker = threading.Thread(
            target=self._worker_main,
            args=(chosen, dry_run, rt, list(procs_to_close or [])),
            daemon=True,
        )
        self.worker.start()

    def _worker_main(self, chosen: list[Task], dry_run: bool, rt: Settings, procs_to_close: list[str]):
        q = self.q
        try:
            if procs_to_close:
                q.put(("log", f"Sending graceful close requests to: {', '.join(procs_to_close)} ..."))
                still, _ = close_processes_gracefully(procs_to_close, timeout_sec=15.0)
                if still:
                    q.put(("log", f"Note: some processes are still running ({', '.join(still[:8])}). Their locked files will be skipped safely."))
                else:
                    q.put(("log", "Apps closed gracefully. Proceeding with cleanup."))

            engine = self.engine
            assert engine is not None
            last_fine_emit = [0.0]

            def on_start(i, n, task):
                q.put(("task_start", i, n, task))

            def on_done(i, n, task, res):
                q.put(("task_done", i, n, task, res))

            def on_fine(i, n, task, res):
                now = time.time()
                if now - last_fine_emit[0] >= 0.15:
                    last_fine_emit[0] = now
                    q.put(("task_fine", i, n, task, res))

            engine.on_fine_progress = on_fine
            summary = engine.run(
                chosen,
                dry_run=dry_run,
                preset_name=rt.preset,
                on_task_start=on_start,
                on_task_done=on_done,
                write_report=self.settings.write_report,
                report_format=self.settings.report_format,
            )
            q.put(("run_complete", summary, dry_run))
        except Exception as exc:
            q.put(("log", f"Fatal worker error: {exc}"))
            q.put(("run_error", str(exc), dry_run))

    def _cancel_run(self):
        if self.engine and self._running_kind in ("preview", "clean"):
            self.engine.cancel()
            self.status_lbl.configure(text="Cancelling... finishing current file safely.", text_color=AMBER)
        self.maint_cancel.set()

    def _toggle_pause(self):
        if not self.engine:
            return
        if self.engine.is_paused:
            self.engine.resume()
            self.pause_btn.configure(text="Pause")
            self.status_lbl.configure(text="Resuming...", text_color=TEXT)
        else:
            self.engine.pause()
            self.pause_btn.configure(text="Resume")
            self.status_lbl.configure(text="Paused — click Resume to continue.", text_color=AMBER)

    def _poll_queue(self):
        if self._closing:
            return
        try:
            # Process up to a bounded batch per tick to stay responsive
            processed = 0
            while processed < 200:
                try:
                    msg = self.q.get_nowait()
                except queue.Empty:
                    break
                processed += 1
                self._handle_queue_msg(msg)
        finally:
            if not self._closing:
                self.after(80, self._poll_queue)

    def _handle_queue_msg(self, msg: tuple):
        kind = msg[0]
        if kind == "log":
            self._log_line(msg[1])
        elif kind == "maint_log":
            self._maint_log(msg[1])
        elif kind == "maint_done":
            rc, label = msg[1], msg[2]
            self._running_kind = ""
            self.progress.stop()
            self.progress.set(1.0 if rc == 0 else 0.0)
            self.status_lbl.configure(text=f"Maintenance finished: {label}.", text_color=(GREEN if rc == 0 else AMBER))
            self._set_busy_buttons(False)
            if rc == 0:
                self._maint_log(f"{label}: completed successfully (exit code 0).")
            elif rc == -2:
                self._maint_log(f"{label}: cancelled.")
            else:
                self._maint_log(f"{label}: finished with exit code {rc}. See output above.")
        elif kind == "task_start":
            i, n, task = msg[1], msg[2], msg[3]
            pct = i / max(1, n)
            self.progress.set(pct)
            verb = "Scanning" if self._running_kind == "preview" else "Cleaning"
            self.status_lbl.configure(text=f"{verb} ({i + 1}/{n}): {task.name}", text_color=TEXT)
        elif kind == "task_fine":
            i, n, task, res = msg[1], msg[2], msg[3], msg[4]
            b = res.found_bytes if res.dry_run else res.deleted_bytes
            cnt = res.found_files if res.dry_run else res.deleted_files
            self.status_lbl.configure(
                text=f"({i + 1}/{n}) {task.name}  —  found so far: {format_bytes(b)} ({cnt:,} items)"
            )
        elif kind == "task_done":
            i, n, task, res = msg[1], msg[2], msg[3], msg[4]
            assert isinstance(res, TaskResult)
            self.progress.set((i + 1) / max(1, n))
            self.task_results_latest[task.id] = res
            self._update_task_badge(task.id, res)
            self._log_task_result(res, i, n)
        elif kind == "run_complete":
            summary: RunSummary = msg[1]
            dry_run: bool = msg[2]
            self._on_run_complete(summary, dry_run)
        elif kind == "run_error":
            self._running_kind = ""
            self._set_busy_buttons(False)
            self.status_lbl.configure(text=f"Stopped due to an error: {msg[1]}", text_color=RED)
            self.progress.stop()

    def _log_task_result(self, res: TaskResult, i: int, n: int):
        b = res.found_bytes if res.dry_run else res.deleted_bytes
        cnt = res.found_files if res.dry_run else res.deleted_files
        records = res.records_found if res.dry_run else res.records_removed
        if res.skipped_reason:
            self._log_line(f"  ↳ {res.name}: SKIPPED ({res.skipped_reason})")
        elif b > 0 or cnt > 0 or res.registry_items > 0 or records > 0:
            if res.registry_items and not b and not records:
                summary = f"{res.registry_items:,} registry/list values"
            elif records and not b:
                summary = f"{records:,} records"
            elif records:
                summary = f"{format_bytes(b)} ({cnt:,} files, {records:,} records)"
            else:
                summary = f"{format_bytes(b)} ({cnt:,} files)"
            self._log_line(f"  • {res.name}: {summary}")
        elif res.access_denied:
            self._log_line(f"  • {res.name}: needs Administrator for full access")
        for note in res.notes[:3]:
            if len(note) < 220:
                self._log_line(f"      note: {note}")

    def _update_task_badge(self, tid: str, res: TaskResult):
        row = self.task_rows.get(tid)
        if not row:
            return
        lbl = row["badge"]
        if res.skipped_reason:
            lbl.configure(text=res.skipped_reason[:22], text_color=AMBER)
            return
        records = res.records_found if res.dry_run else res.records_removed
        is_reg = res.registry_items > 0 and res.found_bytes == 0 and res.deleted_bytes == 0 and records == 0
        if records > 0:
            lbl.configure(text=f"{records:,} records", text_color=(ACCENT if res.dry_run else GREEN))
        elif res.dry_run:
            if is_reg:
                lbl.configure(text=f"{res.registry_items:,} entries", text_color=ACCENT)
            else:
                lbl.configure(text=format_bytes(res.found_bytes), text_color="#60a5fa")
        else:
            if res.registry_items > 0 and res.deleted_bytes == 0 and res.deleted_files == 0:
                lbl.configure(text=f"{res.registry_items:,} entries", text_color=GREEN)
            else:
                lbl.configure(text=format_bytes(res.deleted_bytes), text_color=GREEN)

    def _on_run_complete(self, summary: RunSummary, dry_run: bool):
        self._running_kind = ""
        self._set_busy_buttons(False)
        self.progress.stop()
        self.progress.set(0.0 if summary.cancelled else 1.0)

        if dry_run:
            self.last_preview = summary
            self.card1_val.configure(text=format_bytes(summary.total_bytes), text_color=ACCENT)
            # Relabel card 1 back to reclaimable
            self.card1_val.master.winfo_children()[0].configure(text="SPACE RECLAIMABLE")
            self.card1_sub.configure(text="Preview complete — nothing deleted yet")
            self.card2_val.configure(text=f"{summary.total_files:,}")
            self.card2_sub.configure(text="Files/records found in selected items")

            # Category badges
            cat_totals: dict[str, int] = {}
            for r in summary.results:
                if not r.skipped_reason:
                    cat_totals[r.category] = cat_totals.get(r.category, 0) + r.found_bytes
            for cat, lbl in self.category_badges.items():
                tot = cat_totals.get(cat, 0)
                lbl.configure(text=f"({format_bytes(tot)})" if tot else "")
        else:
            self.last_summary = summary
            self.card1_val.configure(text=format_bytes(summary.total_bytes), text_color=GREEN)
            self.card1_val.master.winfo_children()[0].configure(text="SPACE RECOVERED")
            self.card1_sub.configure(text=f"Cleaned in {summary.duration_sec:.1f}s" + (" (cancelled)" if summary.cancelled else ""))
            self.card2_val.configure(text=f"{summary.total_files:,}")
            self.card2_sub.configure(text="Files deleted (locked files skipped)")
            for cat, lbl in self.category_badges.items():
                lbl.configure(text="")

        self.card3_val.configure(text=f"{summary.total_locked + summary.total_deferred:,}")
        self.card3_sub.configure(text=f"{summary.total_locked:,} skipped in use · {summary.total_deferred:,} set for restart")

        st = load_stats()
        self.card4_val.configure(text=format_bytes(st.total_bytes_recovered))
        self.card4_sub.configure(text=f"Across {st.run_count:,} clean run(s) · {st.total_files_deleted:,} files")

        if summary.report_path:
            self.last_report_path = summary.report_path
            self.report_btn.configure(state="normal")
            self._log_line(f"Report written: {summary.report_path}")

        if summary.cancelled:
            self.status_lbl.configure(text=f"Cancelled by user. Partial result: {format_bytes(summary.total_bytes)} {'reclaimable' if dry_run else 'recovered'}.", text_color=AMBER)
        else:
            self.status_lbl.configure(
                text=(f"Preview complete: {format_bytes(summary.total_bytes)} reclaimable. Click 'Clean Up Now' when ready."
                      if dry_run else f"Cleanup finished! Recovered {format_bytes(summary.total_bytes)} in {summary.duration_sec:.1f}s."),
                text_color=(ACCENT if dry_run else GREEN),
            )
        self._log_line("-" * 70)
        self._log_line(
            ("PREVIEW FINISHED: would free " if dry_run else "CLEANUP FINISHED: recovered ") +
            f"{format_bytes(summary.total_bytes)} across {summary.total_files:,} items in {summary.duration_sec:.1f}s."
        )

        # Offer Explorer restart if MRU/thumbnail items actually changed
        if not dry_run and not summary.cancelled:
            touched_explorer = any(
                r.task_id in EXPLORER_REFRESH_TASKS and (r.deleted_files > 0 or r.records_removed > 0 or r.registry_items > 0)
                for r in summary.results
            )
            if touched_explorer:
                ConfirmDialog(
                    self,
                    "Restart Explorer to Finish Refreshing?",
                    "You cleaned Explorer MRU lists, jump lists or thumbnail caches. Explorer holds these in memory and can rewrite them on exit. "
                    "Restart Explorer now so the changes take full effect? (Open File Explorer windows will close; taskbar reloads in a few seconds.)",
                    confirm_text="Restart Explorer",
                    on_result=lambda ok, ex: self._maint_restart_explorer_confirmed() if ok else None,
                )

    def _set_busy_buttons(self, busy: bool):
        self.preview_btn.configure(state=("disabled" if busy else "normal"))
        self.clean_btn.configure(state=("disabled" if busy else "normal"))
        self.preset_seg.configure(state=("disabled" if busy else "normal"))
        self.cancel_btn.configure(state=("normal" if busy else "disabled"))
        self.pause_btn.configure(state=("normal" if busy and self._running_kind in ("preview", "clean") else "disabled"))

    def _save_window_geometry(self):
        try:
            self.settings.window_width = self.winfo_width()
            self.settings.window_height = self.winfo_height()
            save_settings(self.settings)
        except Exception:
            pass

    def _on_close(self):
        if self._is_busy():
            ConfirmDialog(
                self, "Operation Still Running",
                "A scan/cleanup or maintenance task is still running. Cancel it and exit?",
                confirm_text="Cancel & Exit", danger=True,
                on_result=lambda ok, ex: self._force_close() if ok else None,
            )
            return
        self._force_close()

    def _force_close(self):
        self._save_window_geometry()
        if self.engine:
            self.engine.cancel()
        self.maint_cancel.set()
        self._closing = True
        try:
            self.destroy()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Maintenance & automation actions
    # ------------------------------------------------------------------
    def _run_maint_bg(self, label: str, fn):
        if self._is_busy():
            self._maint_log("Please wait — another task is already running.")
            return
        self._running_kind = "maint"
        self.maint_cancel.clear()
        self._set_busy_buttons(True)
        self.progress.configure(progress_color=ACCENT)
        self.progress.set(0)
        self.progress.start()
        self.status_lbl.configure(text=f"Maintenance running: {label}...", text_color=ACCENT)
        self._maint_log(f"=== Starting: {label} ===")

        def worker():
            try:
                rc, _ = fn()
                self.q.put(("maint_done", rc, label))
            except Exception as exc:
                self.q.put(("maint_log", f"Error: {exc}"))
                self.q.put(("maint_done", -1, label))

        self.maint_thread = threading.Thread(target=worker, daemon=True)
        self.maint_thread.start()

    def _maint_dism(self):
        def go(ok: bool, extra: bool):
            if not ok:
                return
            if not is_admin():
                self._maint_log("DISM needs Administrator rights. Restart CleanUp! Modern as Administrator first (top-right 'Run as Admin').")
                self._log_line("DISM skipped: Administrator rights required.")
                return
            self._run_maint_bg(
                "DISM component store cleanup",
                lambda: dism_component_cleanup(on_line=lambda line: self.q.put(("maint_log", line)), cancel_check=self.maint_cancel.is_set),
            )
        ConfirmDialog(
            self,
            "Run DISM Component Cleanup?",
            "This removes superseded Windows Update components from WinSxS. It is Microsoft's official maintenance command, "
            "but can take 5–20 minutes and uses high CPU/disk during that time. You can cancel it from this window.",
            details=["Command: dism.exe /Online /Cleanup-Image /StartComponentCleanup", "(Does NOT use /ResetBase, so installed updates remain uninstallable.)"],
            confirm_text="Run DISM Now",
            on_result=go,
        )

    def _maint_cleanmgr(self):
        ok, msg = launch_disk_cleanup(system_files=True)
        self._maint_log(msg)
        self._log_line(msg)

    def _maint_dns(self):
        self._run_maint_bg("DNS flush", lambda: flush_dns(on_line=lambda line: self.q.put(("maint_log", line))))

    def _maint_restart_explorer(self):
        ConfirmDialog(
            self,
            "Restart Windows Explorer?",
            "The taskbar and desktop will briefly disappear and reload, and open File Explorer windows will close. "
            "Other applications (browsers, documents) are not affected.",
            confirm_text="Restart Explorer",
            on_result=lambda ok, ex: self._maint_restart_explorer_confirmed() if ok else None,
        )

    def _maint_restart_explorer_confirmed(self):
        ok, msg = restart_explorer()
        self._maint_log(msg)
        self._log_line(msg)

    def _refresh_autorun_switch(self):
        enabled, _ = get_autorun_state()
        if enabled:
            self.autorun_var.set(True)
        else:
            self.autorun_var.set(False)

    def _toggle_autorun(self):
        want = bool(self.autorun_var.get())
        self._sync_selection_from_checkboxes(save=True)
        ok, msg = set_autorun(want)
        self._maint_log(msg)
        self._log_line(msg)
        if not ok:
            self.autorun_var.set(not want)

    def _create_schedule(self):
        t = self.sched_time_entry.get().strip()
        parts = t.split(":")
        if len(parts) != 2 or not all(p.isdigit() for p in parts) or not (0 <= int(parts[0]) <= 23 and 0 <= int(parts[1]) <= 59):
            self._maint_log("Invalid time. Use HH:MM 24-hour format, e.g. 03:30 or 18:45.")
            return
        self._sync_selection_from_checkboxes(save=True)
        ok, msg = manage_scheduled_task(True, DEFAULT_TASK_NAME, f"{int(parts[0]):02d}:{int(parts[1]):02d}", self.sched_freq.get())
        self._maint_log(msg)
        self._log_line(msg)

    def _remove_schedule(self):
        ok, msg = manage_scheduled_task(False, DEFAULT_TASK_NAME)
        self._maint_log(msg)
        self._log_line(msg)


def is_sqlite_like(tid: str) -> bool:
    return tid.endswith((".cookies", ".history", ".dl_history"))


def run_gui() -> int:
    app = CleanUpModernApp()
    try:
        app.mainloop()
    except KeyboardInterrupt:
        pass
    return 0
