import argparse
import logging
import os
import queue
import tkinter as tk
from contextlib import suppress
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tkinter import messagebox

from .config import ACTIVE_CODES, load_config
from .ducking import AudioDucker
from .gui import APP_NAME, AlertPopup, ScheduledPopup
from .network import SSEWorker
from .scheduled import ScheduledEvents
from .sound import SoundPlayer
from .state import AlertState
from .tray import SingleInstance, TrayIcon


logger = logging.getLogger(__name__)


def setup_logging():
    directory = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ParaskevaAlert"
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(directory / "client.log", maxBytes=1024 * 1024,
                                  backupCount=2, encoding="utf-8")
    logging.basicConfig(
        handlers=[handler], level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


class Application:
    def __init__(self, root, config):
        self.root = root
        self.state = AlertState(config.cities)
        self.events = queue.SimpleQueue()
        self.worker = SSEWorker(config.server_url, self.events)
        self.sound = SoundPlayer(config.sound, AudioDucker(root, config.audio_ducking))
        self.popup = AlertPopup(root, self.sound)
        self.schedules = ScheduledEvents()
        self.scheduled_popup = ScheduledPopup(root, self.sound, self.schedules.dismiss)
        self.closing = False
        self.timer = None
        self.tray = TrayIcon(self.state, self.events)
        self.tray_actions = {101: self.dismiss_current, 102: self.test_sound, 103: self.quit}
        try:
            self.worker.start()
            self.timer = root.after(100, self.consume_events)
        except Exception:
            self.close()
            raise

    def consume_events(self):
        self.timer = None
        if self.closing:
            return
        try:
            while not self.closing:
                kind, snapshot = self.events.get_nowait()
                if kind == "tray":
                    self.tray_actions[snapshot]()
                    continue
                elif kind == "disconnect":
                    self.state.disconnect()
                else:
                    notifications = self.state.apply(snapshot)
                    self.schedules.apply(snapshot, snapshot.get("_received_monotonic"))
                    # Stop the metronome before starting an alarm, not after it.
                    if notifications or self.active_alert():
                        self.scheduled_popup.hide()
                    for notification in notifications:
                        logger.info("%s — %s", notification.city, notification.code)
                    self.popup.apply(self.state, notifications)
                self.tray.update(self.state)
        except queue.Empty:
            pass
        finally:
            if not self.closing:
                self.refresh_scheduled()
                self.timer = self.root.after(100, self.consume_events)

    def active_alert(self):
        # Keep a known active alert in priority even if the data become uncertain.
        return any(code in ACTIVE_CODES for code in self.state.previous.values())

    def refresh_scheduled(self):
        if self.active_alert() or self.popup.window is not None:
            self.scheduled_popup.hide()
        else:
            self.scheduled_popup.present(self.schedules.current())

    def dismiss_current(self):
        if self.scheduled_popup.window is not None:
            self.scheduled_popup.dismiss()
        else:
            self.popup.dismiss()

    def test_sound(self):
        self.scheduled_popup.hide()
        self.popup.test()

    def quit(self):
        self.close()
        self.wait_for_worker()

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.worker.stop()
        self.scheduled_popup.hide()
        self.popup.dismiss()
        self.tray.close()

    def wait_for_worker(self):
        if self.worker.thread.is_alive():
            self.root.after(50, self.wait_for_worker)
        else:
            self.root.quit()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    root = None
    instance = None
    application = None
    try:
        setup_logging()
        instance = SingleInstance()
        root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = lambda exc, value, trace: logger.error(
            "Помилка GUI", exc_info=(exc, value, trace)
        )
        if instance.already_running:
            messagebox.showinfo(APP_NAME, "Застосунок уже запущено.", parent=root)
            return
        config = load_config(args.config)
        logger.info("Клієнт запущено")
        application = Application(root, config)
        root.mainloop()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        logger.exception("Помилка запуску або роботи клієнта")
        if root is not None:
            messagebox.showerror(APP_NAME, str(error), parent=root)
        else:
            # Display startup errors even when running with pythonw.exe.
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(error), APP_NAME, 0x10)
    finally:
        if application is not None:
            application.close()
            if application.worker.thread.ident is not None:
                application.worker.thread.join()
        if root is not None:
            with suppress(tk.TclError):
                root.destroy()
        if instance is not None:
            instance.close()
        logger.info("Клієнт завершено")
