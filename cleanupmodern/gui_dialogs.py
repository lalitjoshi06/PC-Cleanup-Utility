"""Themed modal dialogs for the CleanUp! Modern CustomTkinter GUI."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import customtkinter as ctk
from tkinter import filedialog

from . import APP_NAME, __version__, ORIGINAL_AUTHOR_CREDIT
from .config import Settings
from .sqlite_clean import clean_domain_list

# Shared palette
BG = "#0b1220"
PANEL = "#131c2e"
CARD = "#1a2538"
BORDER = "#26344d"
TEXT = "#e2e8f0"
MUTED = "#94a3b8"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
GREEN = "#10b981"
GREEN_HOVER = "#059669"
AMBER = "#f59e0b"
RED = "#ef4444"
RED_HOVER = "#dc2626"

FONT_UI = "Segoe UI"


class BaseDialog(ctk.CTkToplevel):
    def __init__(self, parent, title: str, width: int = 680, height: int = 560):
        super().__init__(parent)
        self.title(title)
        self.configure(fg_color=BG)
        self.resizable(True, True)
        self.minsize(min(width, 480), min(height, 360))

        # Center over parent
        self.update_idletasks()
        try:
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            x = max(0, px + (pw - width) // 2)
            y = max(0, py + (ph - height) // 2)
            self.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            self.geometry(f"{width}x{height}")

        self.transient(parent)
        self.after(50, self._safe_grab)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _safe_grab(self):
        try:
            self.grab_set()
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _on_close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    def _footer(self, parent):
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(side="bottom", fill="x", padx=20, pady=(10, 18))
        return f


class ConfirmDialog(BaseDialog):
    """Rich confirmation dialog returning a boolean (plus optional checkbox state)."""

    def __init__(
        self,
        parent,
        title: str,
        message: str,
        details: list[str] | None = None,
        confirm_text: str = "Continue",
        cancel_text: str = "Cancel",
        danger: bool = False,
        extra_checkbox_text: str | None = None,
        extra_checkbox_default: bool = False,
        on_result: Callable[[bool, bool], None] | None = None,
    ):
        super().__init__(parent, title, width=680, height=540 if details else 360)
        self.on_result = on_result
        self._done = False

        content = ctk.CTkFrame(self, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=22, pady=(20, 4))

        ctk.CTkLabel(
            content, text=title, font=ctk.CTkFont(family=FONT_UI, size=19, weight="bold"),
            text_color=(RED if danger else TEXT), anchor="w",
        ).pack(anchor="w", pady=(0, 10))

        ctk.CTkLabel(
            content, text=message, font=ctk.CTkFont(family=FONT_UI, size=13),
            text_color=TEXT, justify="left", wraplength=620, anchor="w",
        ).pack(anchor="w", fill="x", pady=(0, 10))

        self.extra_var = ctk.BooleanVar(value=extra_checkbox_default)
        if extra_checkbox_text:
            ctk.CTkCheckBox(
                content, text=extra_checkbox_text, variable=self.extra_var,
                font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT,
                fg_color=ACCENT, hover_color=ACCENT_HOVER,
            ).pack(anchor="w", pady=(2, 10))

        if details:
            box = ctk.CTkTextbox(content, fg_color=CARD, text_color=TEXT, border_color=BORDER, border_width=1,
                                font=ctk.CTkFont(family=FONT_UI, size=12), wrap="word")
            box.pack(fill="both", expand=True, pady=(4, 4))
            box.insert("end", "\n".join(details))
            box.configure(state="disabled")

        footer = self._footer(self)
        cancel_btn = ctk.CTkButton(
            footer, text=cancel_text, width=120, height=38,
            fg_color=CARD, hover_color=BORDER, text_color=TEXT, command=self._cancel,
        )
        cancel_btn.pack(side="right", padx=(8, 0))
        ok_btn = ctk.CTkButton(
            footer, text=confirm_text, width=190, height=38,
            fg_color=(RED if danger else ACCENT), hover_color=(RED_HOVER if danger else ACCENT_HOVER),
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), command=self._confirm,
        )
        ok_btn.pack(side="right")

    def _finish(self, ok: bool):
        if self._done:
            return
        self._done = True
        extra = bool(self.extra_var.get())
        cb = self.on_result
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()
        if cb:
            cb(ok, extra)

    def _cancel(self):
        self._finish(False)

    def _confirm(self):
        self._finish(True)

    def _on_close(self):
        self._cancel()


class CookieKeepDialog(BaseDialog):
    """Domain whitelist editor (like original CleanUp!'s 'Preserve cookies' list)."""

    def __init__(self, parent, current: list[str], on_save: Callable[[list[str]], None]):
        super().__init__(parent, "Cookie Keep-List — Domains to Preserve", width=640, height=560)
        self.on_save = on_save
        self.domains: list[str] = list(current)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=22, pady=(20, 8))
        ctk.CTkLabel(top, text="Cookie Keep-List", font=ctk.CTkFont(family=FONT_UI, size=19, weight="bold"), text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(
            top,
            text=(
                "When a Cookies cleanup task runs, cookies for domains below (including all their subdomains) "
                "are KEPT so you stay signed in. Example: 'google.com' also preserves 'mail.google.com'."
            ),
            font=ctk.CTkFont(family=FONT_UI, size=12), text_color=MUTED, wraplength=590, justify="left",
        ).pack(anchor="w", pady=(6, 8))

        add_row = ctk.CTkFrame(self, fg_color="transparent")
        add_row.pack(fill="x", padx=22, pady=(0, 8))
        self.entry = ctk.CTkEntry(
            add_row, placeholder_text="e.g. github.com, outlook.com (comma-separated allowed)",
            height=36, fg_color=CARD, border_color=BORDER, text_color=TEXT,
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry.bind("<Return>", lambda e: self._add())
        ctk.CTkButton(add_row, text="Add Domain", width=120, height=36, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._add).pack(side="left")

        self.list_frame = ctk.CTkScrollableFrame(self, fg_color=PANEL, border_color=BORDER, border_width=1)
        self.list_frame.pack(fill="both", expand=True, padx=22, pady=(0, 8))
        self._render_list()

        footer = self._footer(self)
        ctk.CTkButton(footer, text="Cancel", width=110, height=38, fg_color=CARD, hover_color=BORDER, command=self._on_close).pack(side="right", padx=(8, 0))
        ctk.CTkButton(footer, text="Save Keep-List", width=150, height=38, fg_color=GREEN, hover_color=GREEN_HOVER,
                      font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), command=self._save).pack(side="right")

    def _render_list(self):
        for w in self.list_frame.winfo_children():
            w.destroy()
        if not self.domains:
            ctk.CTkLabel(self.list_frame, text="Keep-list is empty. Cookie cleaning will remove all cookies (you will be signed out of sites).",
                         text_color=MUTED, wraplength=540, font=ctk.CTkFont(family=FONT_UI, size=12)).pack(pady=20, padx=12)
            return
        for d in self.domains:
            row = ctk.CTkFrame(self.list_frame, fg_color=CARD, corner_radius=6)
            row.pack(fill="x", pady=3, padx=2)
            ctk.CTkLabel(row, text=d, text_color=TEXT, font=ctk.CTkFont(family="Consolas", size=12), anchor="w").pack(side="left", padx=12, pady=7, fill="x", expand=True)
            ctk.CTkButton(row, text="Remove", width=76, height=26, fg_color="#3b1d24", hover_color="#5b2530",
                          text_color="#fca5a5", font=ctk.CTkFont(size=11),
                          command=lambda dom=d: self._remove(dom)).pack(side="right", padx=8, pady=5)

    def _add(self):
        raw = self.entry.get()
        parts = [p.strip() for chunk in raw.replace(";", ",").split(",") for p in chunk.split()]
        new = clean_domain_list(parts)
        added = 0
        for d in new:
            if d not in self.domains:
                self.domains.append(d)
                added += 1
        self.entry.delete(0, "end")
        self._render_list()

    def _remove(self, dom: str):
        self.domains = [d for d in self.domains if d != dom]
        self._render_list()

    def _save(self):
        self.on_save(list(self.domains))
        self._on_close()


class SettingsDialog(BaseDialog):
    def __init__(self, parent, settings: Settings, on_save: Callable[[Settings], None]):
        super().__init__(parent, "CleanUp! Modern — Settings", width=820, height=680)
        self.settings = settings
        self.on_save = on_save

        ctk.CTkLabel(
            self, text="Settings & Safety Options",
            font=ctk.CTkFont(family=FONT_UI, size=20, weight="bold"), text_color=TEXT,
        ).pack(anchor="w", padx=22, pady=(18, 8))

        tabs = ctk.CTkTabview(self, fg_color=PANEL, segmented_button_fg_color=CARD,
                             segmented_button_selected_color=ACCENT, segmented_button_selected_hover_color=ACCENT_HOVER,
                             text_color=TEXT)
        tabs.pack(fill="both", expand=True, padx=20, pady=(0, 8))
        t_general = tabs.add("Safety & Cleaning")
        t_custom = tabs.add("Custom Files & Registry")
        t_logs = tabs.add("Reports & Logs")

        # --- Tab 1: Safety & Cleaning ---
        sf = ctk.CTkScrollableFrame(t_general, fg_color="transparent")
        sf.pack(fill="both", expand=True, padx=8, pady=8)

        ctk.CTkLabel(sf, text="Minimum file age (minutes)", font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT).pack(anchor="w", pady=(4, 2))
        ctk.CTkLabel(sf, text="Skip files modified more recently than this (protects active temp files). 0 = include all files.",
                     font=ctk.CTkFont(size=11), text_color=MUTED).pack(anchor="w")
        self.min_age_entry = ctk.CTkEntry(sf, width=120, fg_color=CARD, border_color=BORDER)
        self.min_age_entry.insert(0, str(settings.min_age_minutes))
        self.min_age_entry.pack(anchor="w", pady=(4, 12))

        self.defer_var = ctk.BooleanVar(value=settings.defer_reboot)
        ctk.CTkSwitch(
            sf, text="Schedule locked files for deletion on next restart (MoveFileEx, admin)", variable=self.defer_var,
            font=ctk.CTkFont(size=12), text_color=TEXT, progress_color=ACCENT,
        ).pack(anchor="w", pady=(4, 2))
        ctk.CTkLabel(sf, text="Modern, reliable replacement for old RunOnce deletion tricks. Windows Session Manager deletes them before drivers load.",
                     font=ctk.CTkFont(size=11), text_color=MUTED, wraplength=680, justify="left").pack(anchor="w", pady=(0, 12))

        self.reboot_rm_var = ctk.BooleanVar(value=settings.include_removable_recycle)
        ctk.CTkSwitch(sf, text="Also empty Recycle Bins on removable drives (USB sticks, etc.)", variable=self.reboot_rm_var,
                      font=ctk.CTkFont(size=12), text_color=TEXT, progress_color=ACCENT).pack(anchor="w", pady=(2, 12))

        ctk.CTkLabel(sf, text="Secure overwrite before deleting (best-effort on HDDs; SSDs wear-level anyway)",
                     font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT).pack(anchor="w", pady=(4, 4))
        wipe_row = ctk.CTkFrame(sf, fg_color="transparent")
        wipe_row.pack(anchor="w", fill="x")
        self.wipe_menu = ctk.CTkOptionMenu(wipe_row, values=["Off (normal delete)", "1 pass (random data)", "3 passes (random data)"],
                                          fg_color=CARD, button_color=ACCENT, button_hover_color=ACCENT_HOVER, width=230)
        self.wipe_menu.set({0: "Off (normal delete)", 1: "1 pass (random data)", 3: "3 passes (random data)"}.get(settings.wipe_passes, "Off (normal delete)"))
        self.wipe_menu.pack(side="left", padx=(0, 14))
        ctk.CTkLabel(wipe_row, text="Only files up to (MB):", text_color=MUTED, font=ctk.CTkFont(size=12)).pack(side="left")
        self.wipe_max_entry = ctk.CTkEntry(wipe_row, width=70, fg_color=CARD, border_color=BORDER)
        self.wipe_max_entry.insert(0, str(settings.wipe_max_mb))
        self.wipe_max_entry.pack(side="left", padx=(6, 0))

        self.sound_var = ctk.BooleanVar(value=settings.sound_on_finish)
        ctk.CTkSwitch(sf, text="Play sound when a real cleanup finishes", variable=self.sound_var,
                      font=ctk.CTkFont(size=12), text_color=TEXT, progress_color=ACCENT).pack(anchor="w", pady=(16, 4))

        # --- Tab 2: Custom paths & registry ---
        csf = ctk.CTkScrollableFrame(t_custom, fg_color="transparent")
        csf.pack(fill="both", expand=True, padx=8, pady=8)

        self.cdir_var = ctk.BooleanVar(value=settings.custom_dirs_enabled)
        ctk.CTkSwitch(csf, text="Enable custom folders & file patterns in cleanup", variable=self.cdir_var,
                      font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT, progress_color=ACCENT).pack(anchor="w", pady=(4, 4))
        ctk.CTkLabel(
            csf,
            text="One path per line. Folder paths clean their CONTENTS (the folder itself is kept). Wildcards match files (e.g. D:\\Logs\\*.log). Junctions/symlinks are never followed.",
            font=ctk.CTkFont(size=11), text_color=MUTED, wraplength=680, justify="left",
        ).pack(anchor="w", pady=(0, 6))
        self.cdir_text = ctk.CTkTextbox(csf, height=130, fg_color=CARD, text_color=TEXT, border_color=BORDER, border_width=1)
        self.cdir_text.pack(fill="x", pady=(0, 16))
        self.cdir_text.insert("end", "\n".join(settings.custom_dirs))

        self.creg_var = ctk.BooleanVar(value=settings.custom_registry_enabled)
        ctk.CTkSwitch(csf, text="Enable custom registry key value clearing (ADVANCED)", variable=self.creg_var,
                      font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT, progress_color=ACCENT).pack(anchor="w", pady=(4, 4))
        ctk.CTkLabel(
            csf,
            text="One full registry path per line (HKCU\\... or HKLM\\...). WARNING: deletes all values directly under that key (not subkeys). Only use keys that store cache/MRU lists.",
            font=ctk.CTkFont(size=11), text_color=AMBER, wraplength=680, justify="left",
        ).pack(anchor="w", pady=(0, 6))
        self.creg_text = ctk.CTkTextbox(csf, height=110, fg_color=CARD, text_color=TEXT, border_color=BORDER, border_width=1)
        self.creg_text.pack(fill="x", pady=(0, 12))
        self.creg_text.insert("end", "\n".join(settings.custom_registry_keys))

        # --- Tab 3: Reports & Logs ---
        lsf = ctk.CTkScrollableFrame(t_logs, fg_color="transparent")
        lsf.pack(fill="both", expand=True, padx=8, pady=8)
        self.report_var = ctk.BooleanVar(value=settings.write_report)
        ctk.CTkSwitch(lsf, text="Write a detailed report file after every preview or cleanup", variable=self.report_var,
                      font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT, progress_color=ACCENT).pack(anchor="w", pady=(4, 12))

        ctk.CTkLabel(lsf, text="Report format", font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT).pack(anchor="w")
        self.fmt_menu = ctk.CTkOptionMenu(lsf, values=["html", "txt", "csv", "json"], fg_color=CARD,
                                         button_color=ACCENT, button_hover_color=ACCENT_HOVER, width=160)
        self.fmt_menu.set(settings.report_format)
        self.fmt_menu.pack(anchor="w", pady=(6, 16))

        ctk.CTkLabel(lsf, text="Report folder (leave blank for default: %LOCALAPPDATA%\\CleanUpModern\\Logs)",
                     font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT).pack(anchor="w")
        rrow = ctk.CTkFrame(lsf, fg_color="transparent")
        rrow.pack(fill="x", pady=(6, 12))
        self.logdir_entry = ctk.CTkEntry(rrow, fg_color=CARD, border_color=BORDER, placeholder_text="Default log folder")
        self.logdir_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.logdir_entry.insert(0, settings.log_dir)
        ctk.CTkButton(rrow, text="Browse...", width=90, fg_color=CARD, hover_color=BORDER, command=self._browse_logdir).pack(side="left")

        lpath = Path(os.environ.get("LOCALAPPDATA", "")) / "CleanUpModern" / "Logs"
        ctk.CTkLabel(lsf, text=f"Current default folder: {lpath}", font=ctk.CTkFont(size=11), text_color=MUTED).pack(anchor="w", pady=(4, 4))

        # Footer
        footer = self._footer(self)
        ctk.CTkButton(footer, text="Cancel", width=110, height=38, fg_color=CARD, hover_color=BORDER, command=self._on_close).pack(side="right", padx=(8, 0))
        ctk.CTkButton(footer, text="Save Settings", width=150, height=38, fg_color=GREEN, hover_color=GREEN_HOVER,
                      font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), command=self._save).pack(side="right")
        self.error_label = ctk.CTkLabel(footer, text="", text_color=AMBER, font=ctk.CTkFont(size=12))
        self.error_label.pack(side="left", padx=8)

    def _browse_logdir(self):
        p = filedialog.askdirectory(parent=self, title="Choose report folder")
        if p:
            self.logdir_entry.delete(0, "end")
            self.logdir_entry.insert(0, p)

    def _save(self):
        try:
            min_age = int(self.min_age_entry.get().strip() or "0")
            wipe_max = int(self.wipe_max_entry.get().strip() or "64")
            if min_age < 0 or wipe_max < 1:
                raise ValueError("Numbers must be non-negative (wipe size >= 1).")
        except ValueError as exc:
            self.error_label.configure(text=f"Invalid number: {exc}")
            return

        s = self.settings
        s.min_age_minutes = min_age
        s.defer_reboot = bool(self.defer_var.get())
        s.include_removable_recycle = bool(self.reboot_rm_var.get())
        s.wipe_passes = {"Off (normal delete)": 0, "1 pass (random data)": 1, "3 passes (random data)": 3}[self.wipe_menu.get()]
        s.wipe_max_mb = wipe_max
        s.sound_on_finish = bool(self.sound_var.get())
        s.custom_dirs_enabled = bool(self.cdir_var.get())
        s.custom_dirs = [ln.strip() for ln in self.cdir_text.get("1.0", "end").splitlines() if ln.strip()]
        s.custom_registry_enabled = bool(self.creg_var.get())
        s.custom_registry_keys = [ln.strip() for ln in self.creg_text.get("1.0", "end").splitlines() if ln.strip()]
        s.write_report = bool(self.report_var.get())
        s.report_format = self.fmt_menu.get()
        s.log_dir = self.logdir_entry.get().strip()

        self.on_save(s)
        self._on_close()


class TextInfoDialog(BaseDialog):
    """Scrollable rich/plain text dialog for Help, About and item details."""

    def __init__(self, parent, title: str, heading: str, body: str, mono: bool = False, width: int = 780, height: int = 620):
        super().__init__(parent, title, width=width, height=height)
        ctk.CTkLabel(
            self, text=heading, font=ctk.CTkFont(family=FONT_UI, size=19, weight="bold"),
            text_color=TEXT, wraplength=width - 50, justify="left",
        ).pack(anchor="w", padx=22, pady=(20, 10))
        tb = ctk.CTkTextbox(
            self, fg_color=PANEL, text_color=TEXT, border_color=BORDER, border_width=1,
            font=ctk.CTkFont(family=("Consolas" if mono else FONT_UI), size=12), wrap="word",
        )
        tb.pack(fill="both", expand=True, padx=22, pady=(0, 8))
        tb.insert("end", body)
        tb.configure(state="disabled")

        footer = self._footer(self)
        ctk.CTkButton(footer, text="Close", width=120, height=38, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._on_close).pack(side="right")


def build_help_text(task_count: int) -> str:
    return f"""ABOUT {APP_NAME.upper()} v{__version__}
{ORIGINAL_AUTHOR_CREDIT}

WHY A MODERN REMAKE?
CleanUp! 4.5.2 (last released June 2006) cleaned Internet Explorer, old Windows XP temp paths and legacy registry MRUs. CleanUp! Modern rebuilds the same idea for Windows 10 and Windows 11: modern Chromium/Firefox browsers, WebView2 apps like New Teams and Discord, package-manager caches (pip, npm, NuGet, Yarn), GPU shader caches, Windows Update/Delivery Optimization caches, WER crash dumps, and Explorer MRU/privacy traces.

PRESETS
• Basic: Pure, zero-risk caches (browser HTTP/JS/GPU caches, user Temp, WinINet cache).
• Standard (recommended): Basic plus site Service Worker caches, Recycle Bin, thumbnail cache, Store app temp, crash dumps, Teams/Discord caches, pip & npm caches.
• Thorough: Standard plus Windows Update download cache, Delivery Optimization, GPU shader caches, system logs, WER system reports and app caches (VS Code, OneDrive logs). Run as Administrator to include protected Windows folders.
• Custom: Any combination of checkboxes you tick. Opt-in items (cookies, history, IndexedDB, Prefetch, NuGet packages, etc.) are NEVER ticked automatically by a preset — you must explicitly opt in.

SAFETY GUARANTEES
1. Preview mode never deletes a single byte — it measures what a real run would clean.
2. Pure browser cache cleaning NEVER touches Bookmarks, Passwords, Cookies, Login Data, Local Storage or Sessions.
3. Cookies & history cleaning (opt-in) uses surgical SQLite row deletion on a temporary copy followed by integrity check and atomic file swap. Firefox bookmarks are explicitly protected inside places.sqlite.
4. NTFS junctions and symlinks are NEVER followed, preventing accidental deletion outside target folders.
5. Extended-length (\\\\?\\) paths support deep cache trees beyond 260 characters.
6. Locked/in-use files are skipped safely; optionally scheduled for deletion at next boot.
7. pnpm store is NEVER raw-deleted (it uses hardlinks) — only 'pnpm store prune' is used.

BROWSERS RUNNING?
Pure caches can be partially locked while a browser runs. Cookies/history tasks refuse to touch databases while their browser is running. Click 'Close Apps Gracefully' in the prompt before cleaning for best results.

EXPLORER MRUs & THUMBNAILS
Explorer caches RunMRU, TypedPaths, jump lists and thumbnails in memory. After cleaning Privacy or Thumbnail items, click Maintenance → Restart Windows Explorer so changes appear immediately and aren't rewritten on logoff.

COMMAND LINE & AUTOMATION (like original -demo, -AutoRun, -help)
Run CleanUpModernCLI.exe --help for full options. Common uses:
  CleanUpModernCLI.exe --list                       Show all task IDs
  CleanUpModernCLI.exe --dry-run --preset standard  Preview only (or -demo)
  CleanUpModernCLI.exe --yes --preset thorough      Clean immediately
  CleanUpModernCLI.exe --auto                       Silent clean using saved GUI selection (or -AutoRun)
  CleanUpModernCLI.exe --enable browser.edge.cookies --yes   Include opt-in tasks

Currently {task_count} cleanup tasks are loaded on this PC (tasks are dynamically discovered from your installed browsers and configured custom lists).
"""
