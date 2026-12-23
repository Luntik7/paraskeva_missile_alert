import gc
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from client.app import Application
from client.config import Config, DuckingConfig, load_config, load_server_url
from client.ducking import AudioDucker
from client.sound import SoundPlayer
from client.state import AlertState
from client.tray import SingleInstance, WM_TRAY, WM_RBUTTONUP, post_message


ROOT = Path(__file__).resolve().parents[2]


class ConfigTests(unittest.TestCase):
    def test_separate_endpoint_and_explicit_legacy_config(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            config = directory / "client_config.json"
            config.write_text(json.dumps({"cities": {"Львів": ["Y", "R"]}, "sound": True}), encoding="utf-8")
            connection = directory / "server_config.json"
            connection.write_text(json.dumps({"host": "alerts.medcentr.local", "port": 8000}), encoding="utf-8")
            with patch("client.config.INSTALL_DIR", directory):
                self.assertEqual(load_config().server_url, "http://alerts.medcentr.local:8000")
                connection.write_text(json.dumps({"host": "192.168.1.100", "port": 8080, "scheme": "https"}), encoding="utf-8")
                self.assertEqual(load_config().server_url, "https://192.168.1.100:8080")
                test = ROOT / "testing_server" / "client_config.test.json"
                self.assertEqual(load_config(test).server_url, "http://127.0.0.1:8001")

    def test_audio_ducking_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "client_config.json"
            data = {"server_url": "http://127.0.0.1:8001", "cities": {"Львів": ["R"]}}
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(load_config(path).audio_ducking, DuckingConfig())
            data["audio_ducking"] = {"enabled": False, "remaining_percent": 20, "minimum_percent": 5}
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(load_config(path).audio_ducking, DuckingConfig(False, 20, 5))
            for invalid in (None, {"enabled": 1}, {"remaining_percent": True}, {"minimum_percent": 101}):
                data["audio_ducking"] = invalid
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_config(path)

    def test_invalid_endpoint_and_ipv6(self):
        with tempfile.TemporaryDirectory() as directory:
            connection = Path(directory) / "server_config.json"
            for host, port in (("http://alerts.local", 8000), ("alerts.local", 65536), ("alerts.local", True)):
                connection.write_text(json.dumps({"host": host, "port": port}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_server_url(connection)
            connection.write_text(json.dumps({"host": "::1", "port": 8000}), encoding="utf-8")
            self.assertEqual(load_server_url(connection), "http://[::1]:8000")


class StateTests(unittest.TestCase):
    def test_startup_active_and_duplicate(self):
        state = AlertState({"Львів": ["Y", "R"], "Київ": ["R"]})
        snapshot = {"source": "ok", "cities": {"Львів": "R", "Київ": "Y"}}
        self.assertEqual([(n.city, n.code) for n in state.apply(snapshot)], [("Львів", "R")])
        self.assertEqual(state.icon, "red")
        self.assertEqual(state.apply(snapshot), [])
        state.disconnect()
        self.assertEqual(state.icon, "offline")
        self.assertEqual(state.previous["Львів"], "R")
        self.assertEqual(state.apply(snapshot), [])
        self.assertEqual(state.icon, "red")

    def test_space_and_n_both_mean_clear(self):
        state = AlertState({"Львів": ["Y", "R"]})
        self.assertEqual(state.apply({"source": "ok", "cities": {"Львів": " "}}), [])
        self.assertEqual(state.icon, "gray")
        self.assertEqual(state.city_text("Львів"), "Львів: Тривоги немає")

        state.apply({"source": "ok", "cities": {"Львів": "R"}})
        self.assertEqual(state.apply({"source": "stale", "cities": {"Львів": " "}}), [])
        self.assertEqual(state.previous["Львів"], "R")
        cleared = state.apply({"source": "ok", "cities": {"Львів": " "}})
        self.assertEqual([(n.city, n.code) for n in cleared], [("Львів", "N")])
        self.assertEqual(state.icon, "gray")
        self.assertEqual(state.apply({"source": "ok", "cities": {"Львів": "N"}}), [])

    def test_unknown_and_stale_do_not_clear(self):
        state = AlertState({"Львів": ["Y", "R"]})
        state.apply({"source": "ok", "cities": {"Львів": "R"}})
        for code in ("?", "", "X"):
            self.assertEqual(state.apply({"source": "ok", "cities": {"Львів": code}}), [])
            self.assertEqual(state.icon, "unknown")
            self.assertTrue(state.connected)
            self.assertEqual(state.connection_text, "Підключено")
            self.assertIn("Невідомий тип тривоги", state.city_text("Львів"))
            self.assertIn("Червона тривога", state.city_text("Львів"))
            self.assertEqual(state.previous["Львів"], "R")
        self.assertEqual(state.apply({"source": "stale", "cities": {"Львів": "N"}}), [])
        self.assertEqual(state.icon, "offline")
        self.assertEqual(state.previous["Львів"], "R")
        self.assertEqual(len(state.apply({"source": "ok", "cities": {"Львів": "N"}})), 1)
        self.assertEqual(state.icon, "gray")

    def test_unknown_city_does_not_hide_confirmed_alert(self):
        state = AlertState({"Львів": ["Y", "R"], "Київ": ["Y", "R"]})
        snapshot = {"source": "ok", "cities": {"Львів": "", "Київ": "R"}}
        self.assertEqual([(n.city, n.code) for n in state.apply(snapshot)], [("Київ", "R")])
        self.assertEqual(state.icon, "red")
        self.assertEqual(state.city_text("Львів"), "Львів: Невідомий тип тривоги")
        self.assertEqual(state.connection_text, "Підключено")

    def test_single_instance(self):
        first = SingleInstance()
        try:
            second = SingleInstance()
            try:
                self.assertTrue(second.already_running)
            finally:
                second.close()
        finally:
            first.close()

    def test_wave_files_and_async_sound(self):
        with patch("client.sound.winsound.PlaySound") as play:
            player = SoundPlayer(True)
            for code, filename in (("Y", "yellow.wav"), ("R", "red.wav"), ("N", "clear.wav")):
                self.assertGreater(player.play(code), 1000)
                self.assertTrue(play.call_args.args[0].endswith(filename))
                self.assertTrue(play.call_args.args[1] & 1)  # SND_ASYNC
            player.stop()
            self.assertEqual(play.call_args.args, (None, 0))


class MixerVolume:
    def __init__(self, level, muted=False):
        self.level = level
        self.muted = muted

    def GetMasterVolume(self):
        return self.level

    def GetMute(self):
        return self.muted

    def SetMasterVolume(self, level, context):
        self.level = level


class DuckingTests(unittest.TestCase):
    def test_floor_quiet_muted_new_and_manually_adjusted_sessions(self):
        loud = MixerVolume(.8)
        medium = MixerVolume(.5)
        quiet = MixerVolume(.05)
        muted = MixerVolume(.7, muted=True)
        late = MixerVolume(.7)
        sessions = [("loud", loud), ("medium", medium), ("quiet", quiet), ("muted", muted)]
        root = Mock()
        ducking = AudioDucker(root, DuckingConfig())
        with patch("client.ducking.playing_sessions", return_value=sessions):
            ducking.start()
            self.assertAlmostEqual(loud.level, .12)
            self.assertAlmostEqual(medium.level, .1)
            self.assertAlmostEqual(quiet.level, .05)
            self.assertAlmostEqual(muted.level, .7)
            medium.level = .4
            sessions.append(("late", late))
            root.after.call_args.args[1]()
            self.assertAlmostEqual(late.level, .105)
            self.assertAlmostEqual(loud.level, .12)
            ducking.stop()
        self.assertAlmostEqual(loud.level, .8)
        self.assertAlmostEqual(late.level, .7)
        self.assertAlmostEqual(medium.level, .4)
        root.after_cancel.assert_called_once()

    def test_only_successful_playback_starts_ducking(self):
        ducking = Mock()
        player = SoundPlayer(False, ducking)
        with patch("client.sound.winsound.PlaySound") as playback:
            player.play("Y")
            player.play_scheduled("assets/sounds/metronome.wav")
            ducking.start.assert_not_called()
            playback.side_effect = lambda path, _: self.fail_playback(path)
            with self.assertLogs("client.sound", "ERROR"):
                player.play("Y", force=True)
            ducking.start.assert_not_called()
            playback.side_effect = None
            player.play("Y", force=True)
            ducking.start.assert_called_once()

    @staticmethod
    def fail_playback(path):
        if path is not None:
            raise RuntimeError("audio output unavailable")


@unittest.skipUnless(os.name == "nt", "Windows desktop required")
class TestingServerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.file = Path(self.directory.name) / "status.json"
        self.schedule_file = Path(self.directory.name) / "events.json"
        self.schedule_file.write_text('{"timezone": "Europe/Kyiv", "events": []}', encoding="utf-8")
        self.process = None
        self.root = tk.Tk()
        self.root.withdraw()
        self.application = None
        audio_patch = patch("client.sound.winsound.PlaySound")
        self.audio = audio_patch.start()
        self.addCleanup(audio_patch.stop)
        self.mixer_volume = MixerVolume(.8)
        mixer_patch = patch("client.ducking.playing_sessions", return_value=[("music", self.mixer_volume)])
        mixer_patch.start()
        self.addCleanup(mixer_patch.stop)
        # Explorer's notification-area API may be unavailable to an isolated test
        # process. The native window and icons still load.
        tray_patch = patch("client.tray.notify_icon", return_value=True)
        self.tray_api = tray_patch.start()
        self.addCleanup(tray_patch.stop)
        self.addCleanup(self.cleanup)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]

    def cleanup(self):
        if self.application is not None:
            self.application.close()
            self.application.worker.thread.join(5)
        try:
            self.root.destroy()
        finally:
            self.stop_server()
            self.directory.cleanup()
            # Release Tk callback cycles on the GUI thread before starting another worker.
            self.application = self.app = self.root = None
            gc.collect()

    def stop_server(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                self.process.wait(timeout=5)
            self.process = None

    def start_server(self):
        program = (
            "import sys, uvicorn; from pathlib import Path; import server; "
            "from testing_server import server as test; "
            "test.STATUS_FILE = Path(sys.argv[1]); test.EVENTS_FILE = Path(sys.argv[2]); server.HEARTBEAT_SECONDS = .2; "
            "uvicorn.run(test.app, host='127.0.0.1', port=int(sys.argv[3]), log_level='error')"
        )
        self.process = subprocess.Popen(
            [sys.executable, "-c", program, str(self.file), str(self.schedule_file), str(self.port)], cwd=ROOT,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def write(self, code, source="ok"):
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(json.dumps(
            {"source": source, "cities": {"Львів": code, "Київ": "N"}}
        ), encoding="utf-8")
        temporary.replace(self.file)

    def start_client(self):
        config = Config(f"http://127.0.0.1:{self.port}", {"Львів": ["Y", "R"]}, True)
        self.application = Application(self.root, config)
        self.app = self.application

    def wait(self, condition, timeout=10):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            self.root.update()
            if condition():
                return
            time.sleep(.025)
        self.fail(f"Timed out: {self.app.state.tooltip}")

    def settle(self, seconds=.6):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.root.update()
            time.sleep(.025)

    def transition(self, code, icon):
        self.write(code)
        self.wait(lambda: self.app.state.previous.get("Львів") == code
                  and self.app.state.icon == icon)

    def assert_popup(self, code):
        self.assertEqual([n.code for n in self.app.popup.notifications], [code])
        self.assertIsNotNone(self.app.popup.window)
        self.assertTrue(self.app.popup.window.attributes("-topmost"))
        self.assertTrue(self.app.popup.window.overrideredirect())

    def test_all_transitions_mute_and_reconnect(self):
        self.write("N")
        self.start_server()
        self.start_client()
        self.wait(lambda: self.app.state.icon == "gray")
        self.assertIsNone(self.app.popup.window)

        self.transition("Y", "yellow")
        self.assert_popup("Y")
        self.assertAlmostEqual(self.mixer_volume.level, .12)
        self.assertTrue(self.tray_api.called)
        previous_window = self.app.popup.window
        self.settle()
        self.assertIs(self.app.popup.window, previous_window)
        # Invoke the actual button and check that duplicate snapshots stay quiet.
        def walk(widget):
            for child in widget.winfo_children():
                yield child
                yield from walk(child)
        next(widget for widget in walk(previous_window) if isinstance(widget, tk.Button)).invoke()
        self.assertAlmostEqual(self.mixer_volume.level, .8)
        self.assertEqual(self.audio.call_args.args, (None, 0))
        self.assertEqual(self.app.state.previous["Львів"], "Y")
        self.settle()
        self.assertIsNone(self.app.popup.window)

        self.transition("R", "red")
        self.assert_popup("R")
        previous_window = self.app.popup.window
        self.transition("Y", "yellow")
        self.assert_popup("Y")
        self.assertFalse(previous_window.winfo_exists())
        self.write(" ")
        self.wait(lambda: self.app.state.icon == "gray")
        self.assert_popup("N")
        self.transition("R", "red")
        self.assert_popup("R")
        # Execute the close-window protocol through Tk.
        window = self.app.popup.window
        window.tk.eval(window.protocol("WM_DELETE_WINDOW"))
        self.assertIsNone(self.app.popup.window)
        self.assertEqual(self.audio.call_args.args, (None, 0))

        self.write("N", "stale")
        self.wait(lambda: self.app.state.source == "stale")
        self.assertEqual(self.app.state.previous["Львів"], "R")
        self.assertEqual(self.app.state.icon, "offline")
        self.assertIsNone(self.app.popup.window)
        self.write("R")
        self.wait(lambda: self.app.state.icon == "red")
        self.assertIsNone(self.app.popup.window)

        self.stop_server()
        self.wait(lambda: not self.app.state.connected)
        self.assertEqual(self.app.state.previous["Львів"], "R")
        self.assertEqual(self.app.state.icon, "offline")
        self.start_server()
        self.wait(lambda: self.app.state.icon == "red")
        self.settle()
        self.assertIsNone(self.app.popup.window)
        self.transition("N", "gray")
        self.assert_popup("N")
        self.app.close()
        self.app.worker.thread.join(5)
        self.assertFalse(self.app.worker.thread.is_alive())

    def test_initial_red_alert(self):
        self.write("R")
        self.start_server()
        self.start_client()
        self.wait(lambda: self.app.state.icon == "red")
        self.assert_popup("R")

    def test_playback_completion_restores_volume(self):
        self.write("N")
        self.start_server()
        self.start_client()
        self.wait(lambda: self.app.state.icon == "gray")
        self.app.test_sound()
        self.assertAlmostEqual(self.mixer_volume.level, .12)
        # The full soundtrack is unnecessary here. Run its normal completion callback sooner.
        popup = self.app.popup
        self.root.after_cancel(popup.timer)
        popup.timer = self.root.after(30, popup._finished)
        self.wait(lambda: popup.window is None)
        self.assertAlmostEqual(self.mixer_volume.level, .8)

    def test_scheduled_event_reconnect_mute_and_alert_priority(self):
        self.write("N")
        self.start_server()
        self.start_client()
        self.wait(lambda: self.app.state.icon == "gray")
        start = datetime.now(ZoneInfo("Europe/Kyiv")) + timedelta(seconds=1)
        event = {"id": "test", "title": "Хвилина мовчання", "start": start.strftime("%H:%M:%S"),
                 "weekdays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "duration_seconds": 30,
                 "sound_path": "assets/sounds/clear.wav"}
        self.schedule_file.write_text(json.dumps({"timezone": "Europe/Kyiv", "events": [event]}), encoding="utf-8")
        self.wait(lambda: self.app.scheduled_popup.window is not None)
        window = self.app.scheduled_popup.window
        self.assertTrue(window.overrideredirect())
        self.assertTrue(window.attributes("-topmost"))
        self.assertTrue(self.audio.call_args.args[0].endswith("clear.wav"))
        self.assertTrue(self.audio.call_args.args[1] & 8)  # SND_LOOP
        self.assertAlmostEqual(self.mixer_volume.level, .12)
        deadline = self.app.scheduled_popup.event.deadline
        self.settle()
        self.assertIs(self.app.scheduled_popup.window, window)
        self.stop_server()
        self.wait(lambda: not self.app.state.connected)
        self.start_server()
        self.wait(lambda: self.app.state.connected)
        self.assertIs(self.app.scheduled_popup.window, window)
        self.assertLessEqual(self.app.scheduled_popup.event.deadline, deadline)
        self.app.dismiss_current()
        self.settle()
        self.assertIsNone(self.app.scheduled_popup.window)
        self.assertEqual(self.audio.call_args.args, (None, 0))

        self.assertAlmostEqual(self.mixer_volume.level, .8)

        event["id"] = "second"
        event["sound_path"] = "assets/sounds/metronome.wav"
        self.schedule_file.write_text(json.dumps({"timezone": "Europe/Kyiv", "events": [event]}), encoding="utf-8")
        self.wait(lambda: self.app.scheduled_popup.window is not None)
        self.assertTrue(self.audio.call_args.args[0].endswith("metronome.wav"))
        self.transition("R", "red")
        self.assertIsNone(self.app.scheduled_popup.window)
        self.assert_popup("R")
        self.assertTrue(self.audio.call_args.args[0].endswith("red.wav"))
        self.app.dismiss_current()
        self.settle()
        self.assertIsNone(self.app.scheduled_popup.window)

    def test_unknown_code_keeps_sse_connected(self):
        # Start with the exact payload that previously made the test source stale.
        self.write("")
        self.start_server()
        self.start_client()
        self.wait(lambda: self.app.state.icon == "unknown")
        self.assertEqual(self.app.state.source, "ok")
        self.assertTrue(self.app.state.connected)
        self.assertEqual(self.app.state.connection_text, "Підключено")
        self.assertEqual(self.app.state.city_text("Львів"), "Львів: Невідомий тип тривоги")
        self.assertIsNone(self.app.popup.window)

        self.transition("R", "red")
        self.assert_popup("R")
        self.app.popup.dismiss()
        self.write("X")
        self.wait(lambda: self.app.state.icon == "unknown")
        self.assertEqual(self.app.state.source, "ok")
        self.assertEqual(self.app.state.previous["Львів"], "R")
        self.assertIsNone(self.app.popup.window)
        self.transition("R", "red")
        self.assertIsNone(self.app.popup.window)
        self.transition("N", "gray")
        self.assert_popup("N")

    def test_native_tray_menu_commands_and_shutdown(self):
        self.write("R")
        self.start_server()
        self.start_client()
        self.wait(lambda: self.app.state.icon == "red")
        self.assert_popup("R")
        menu_threads = []
        gui_thread = threading.get_ident()
        tray_thread = self.app.tray.thread.ident
        self.assertNotEqual(gui_thread, tray_thread)

        def select(command):
            def track(*args):
                menu_threads.append(threading.get_ident())
                return command
            return patch("client.tray.track_menu", side_effect=track)

        def open_menu():
            self.assertTrue(post_message(self.app.tray.window, WM_TRAY, 0, WM_RBUTTONUP))

        # Real Win32 messages reach the tray's callback; only the physical
        # menu selection is simulated. GUI actions execute via the queue.
        with select(101):
            open_menu()
            self.wait(lambda: self.app.popup.window is None)
        self.assertEqual(self.audio.call_args.args, (None, 0))

        with select(102):
            open_menu()
            self.wait(lambda: self.app.popup.testing)

        with select(103):
            watchdog = self.root.after(5000, self.root.quit)
            open_menu()
            self.root.mainloop()
            self.root.after_cancel(watchdog)
        self.assertTrue(self.app.closing)
        self.assertFalse(self.app.worker.thread.is_alive())
        self.assertFalse(self.app.tray.thread.is_alive())
        self.assertIsNone(self.app.popup.window)
        self.assertEqual(self.audio.call_args.args, (None, 0))
        self.assertEqual(menu_threads, [tray_thread] * 3)
        self.assertAlmostEqual(self.mixer_volume.level, .8)


if __name__ == "__main__":
    unittest.main()
