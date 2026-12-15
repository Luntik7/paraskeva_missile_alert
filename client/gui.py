import tkinter as tk
import math
import time
from tkinter import font

from .state import LABELS, PRIORITY, Notification
from .tray import work_area


APP_NAME = "Параскева · Сповіщення"
PALETTE = {
    "R": ("#DC2626", "#FEE2E2", "#991B1B"),
    "Y": ("#EAB308", "#FEF3C7", "#854D0E"),
    "P": ("#EAB308", "#FEF3C7", "#854D0E"),
    "N": ("#64748B", "#F1F5F9", "#334155"),
}


class AlertPopup:
    def __init__(self, root, sound):
        self.root = root
        self.sound = sound
        self.window = None
        self.timer = None
        self.notifications = []
        self.testing = False

    def dismiss(self):
        self.sound.stop()
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.window is not None:
            self.window.destroy()
            self.window = None
        self.notifications = []
        self.testing = False

    def _finished(self):
        self.timer = None
        self.dismiss()

    def show(self, notifications, *, testing=False):
        self.dismiss()
        self.notifications = list(notifications)
        self.testing = testing
        primary = max(notifications, key=lambda n: PRIORITY[n.code])
        accent, _, _ = PALETTE[primary.code]

        window = self.window = tk.Toplevel(self.root)
        window.withdraw()
        window.title(APP_NAME)
        # A compact, borderless notification without Windows caption buttons.
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.resizable(False, False)
        window.configure(bg="#FFFFFF")
        window.protocol("WM_DELETE_WINDOW", self.dismiss)
        window.bind("<Escape>", lambda event: self.dismiss())

        family = "Segoe UI"
        title_font = font.Font(window, family=family, size=18, weight="bold")
        tk.Frame(window, bg=accent, height=6).pack(fill="x")
        body = tk.Frame(window, bg="#FFFFFF", padx=22, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=APP_NAME, fg="#64748B", bg="#FFFFFF",
                 font=(family, 10)).pack(anchor="w")
        tk.Label(body, text="Перевірка звуку" if testing else LABELS[primary.code],
                 bg="#FFFFFF", fg="#172033", font=title_font,
                 wraplength=340, justify="left").pack(anchor="w", pady=(7, 13))

        for notification in notifications:
            _, city_light, city_dark = PALETTE[notification.code]
            row = tk.Frame(body, bg=city_light, padx=12, pady=9)
            row.pack(fill="x", pady=(0, 7))
            tk.Label(row, text=notification.city, bg=city_light, fg=city_dark,
                     font=(family, 11, "bold"), anchor="w", wraplength=320).pack(fill="x")
            tk.Label(row, text=LABELS[notification.code], bg=city_light, fg=city_dark,
                     font=(family, 10), anchor="w", wraplength=320).pack(fill="x")

        tk.Button(body, text="Вимкнути звук", command=self.dismiss, cursor="hand2",
                  bg="#172033", fg="#FFFFFF", activebackground="#334155",
                  activeforeground="#FFFFFF", relief="flat", borderwidth=0,
                  font=(family, 11, "bold"), padx=18, pady=10).pack(fill="x", pady=(13, 0))
        window.update_idletasks()
        width = max(360, window.winfo_reqwidth())
        height = window.winfo_reqheight()
        area = work_area()
        x = max(area.left, area.right - width - 22)
        y = max(area.top, area.bottom - height - 22)
        window.geometry(f"{width}x{height}+{x}+{y}")
        window.deiconify()
        window.lift()
        duration = self.sound.play(primary.code, force=testing)
        self.timer = self.root.after(duration, self._finished)

    def test(self):
        self.show([Notification("Тестове сповіщення", "Y")], testing=True)

    def apply(self, state, notifications):
        if notifications:
            self.show(notifications)
        elif self.notifications and not self.testing and state.source == "ok" and any(
            state.previous.get(item.city) != item.code for item in self.notifications
        ):
            self.dismiss()


class ScheduledPopup:
    """One borderless countdown window; the alarm popup always takes priority."""

    def __init__(self, root, sound, on_dismiss):
        self.root = root
        self.sound = sound
        self.on_dismiss = on_dismiss
        self.window = None
        self.event = None
        self.timer = None

    def hide(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.window is not None:
            self.sound.stop()
            self.window.destroy()
            self.window = None
        self.event = None

    def dismiss(self):
        if self.event is not None:
            self.on_dismiss(self.event.occurrence_id)
        self.hide()

    def present(self, event):
        if event is None or event.deadline <= time.monotonic():
            self.hide()
            return
        if self.event is not None and self.event.occurrence_id == event.occurrence_id:
            self.event = event
            return
        self.hide()
        self.event = event
        window = self.window = tk.Toplevel(self.root)
        window.withdraw()
        window.title(APP_NAME)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.resizable(False, False)
        window.configure(bg="#FFFFFF")
        window.protocol("WM_DELETE_WINDOW", self.dismiss)
        window.bind("<Escape>", lambda _: self.dismiss())
        tk.Frame(window, bg="#334155", height=6).pack(fill="x")
        body = tk.Frame(window, bg="#FFFFFF", padx=22, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=APP_NAME, fg="#64748B", bg="#FFFFFF", font=("Segoe UI", 10)).pack(anchor="w")
        tk.Label(body, text=event.title, fg="#172033", bg="#FFFFFF", font=("Segoe UI", 18, "bold"),
                 wraplength=320, justify="left").pack(anchor="w", pady=(8, 12))
        self.counter = tk.Label(body, text="00:00", fg="#172033", bg="#F1F5F9",
                                font=("Segoe UI", 34, "bold"), pady=10)
        self.counter.pack(fill="x")
        tk.Button(body, text="Вимкнути звук", command=self.dismiss, cursor="hand2",
                  bg="#172033", fg="#FFFFFF", activebackground="#334155", activeforeground="#FFFFFF",
                  relief="flat", borderwidth=0, font=("Segoe UI", 11, "bold"), padx=18, pady=10).pack(fill="x", pady=(13, 0))
        window.update_idletasks()
        width, height = max(360, window.winfo_reqwidth()), window.winfo_reqheight()
        area = work_area()
        x = max(area.left, area.right - width - 22)
        y = max(area.top, area.bottom - height - 22)
        window.geometry(f"{width}x{height}+{x}+{y}")
        window.deiconify()
        window.lift()
        self.sound.play_scheduled(event.sound_path)
        self._tick()

    def _tick(self):
        self.timer = None
        if self.event is None:
            return
        remaining = self.event.deadline - time.monotonic()
        if remaining <= 0:
            self.hide()
            return
        seconds = math.ceil(remaining)
        minutes, seconds = divmod(seconds, 60)
        self.counter.configure(text=f"{minutes:02d}:{seconds:02d}")
        self.timer = self.root.after(max(1, min(100, math.ceil(remaining * 1000))), self._tick)
