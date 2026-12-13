import ctypes
import logging
import threading
from ctypes import wintypes as w

from .config import asset_path


logger = logging.getLogger(__name__)
user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
WM_TRAY = 0x8001
WM_UPDATE = 0x8002
WM_STOP = 0x8003
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_GRAYED, MF_SEPARATOR = 1, 0x800
TPM_RETURNCMD, TPM_RIGHTBUTTON = 0x100, 2
ERROR_ALREADY_EXISTS = 183


class WndClass(ctypes.Structure):
    _fields_ = [
        ("style", w.UINT), ("proc", WNDPROC),
        ("class_extra", ctypes.c_int), ("window_extra", ctypes.c_int),
        ("instance", w.HINSTANCE), ("icon", w.HANDLE), ("cursor", w.HANDLE),
        ("background", w.HANDLE), ("menu_name", w.LPCWSTR), ("class_name", w.LPCWSTR),
    ]


class NotifyIconData(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD), ("window", w.HWND), ("id", w.UINT),
        ("flags", w.UINT), ("callback", w.UINT), ("icon", w.HANDLE),
        ("tip", w.WCHAR * 128), ("state", w.DWORD), ("state_mask", w.DWORD),
        ("info", w.WCHAR * 256), ("version", w.UINT), ("info_title", w.WCHAR * 64),
        ("info_flags", w.DWORD), ("guid", ctypes.c_byte * 16), ("balloon_icon", w.HANDLE),
    ]


def signature(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


get_module = signature(kernel32, "GetModuleHandleW", w.HINSTANCE, w.LPCWSTR)
create_mutex = signature(kernel32, "CreateMutexW", w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)
close_handle = signature(kernel32, "CloseHandle", w.BOOL, w.HANDLE)
register_class = signature(user32, "RegisterClassW", w.ATOM, ctypes.POINTER(WndClass))
unregister_class = signature(user32, "UnregisterClassW", w.BOOL, w.LPCWSTR, w.HINSTANCE)
create_window = signature(user32, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR,
                          w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
destroy_window = signature(user32, "DestroyWindow", w.BOOL, w.HWND)
default_proc = signature(user32, "DefWindowProcW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
register_message = signature(user32, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
notify_icon = signature(shell32, "Shell_NotifyIconW", w.BOOL, w.DWORD, ctypes.POINTER(NotifyIconData))
load_icon = signature(user32, "LoadImageW", w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT,
                      ctypes.c_int, ctypes.c_int, w.UINT)
destroy_icon = signature(user32, "DestroyIcon", w.BOOL, w.HANDLE)
get_metrics = signature(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
create_menu = signature(user32, "CreatePopupMenu", w.HMENU)
append_menu = signature(user32, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR)
destroy_menu = signature(user32, "DestroyMenu", w.BOOL, w.HMENU)
cursor_pos = signature(user32, "GetCursorPos", w.BOOL, ctypes.POINTER(w.POINT))
foreground = signature(user32, "SetForegroundWindow", w.BOOL, w.HWND)
track_menu = signature(user32, "TrackPopupMenu", w.BOOL, w.HMENU, w.UINT, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, w.HWND, ctypes.POINTER(w.RECT))
post_message = signature(user32, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
get_message = signature(user32, "GetMessageW", w.BOOL, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
translate_message = signature(user32, "TranslateMessage", w.BOOL, ctypes.POINTER(w.MSG))
dispatch_message = signature(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(w.MSG))
post_quit_message = signature(user32, "PostQuitMessage", None, ctypes.c_int)
end_menu = signature(user32, "EndMenu", w.BOOL)
system_parameters = signature(user32, "SystemParametersInfoW", w.BOOL, w.UINT, w.UINT, w.LPVOID, w.UINT)


class SingleInstance:
    def __init__(self):
        ctypes.set_last_error(0)
        self.handle = create_mutex(None, False, "Local\\ParaskevaMissileAlert.Client")
        already_running = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self.already_running = already_running

    def close(self):
        if self.handle:
            close_handle(self.handle)
            self.handle = None


def work_area():
    area = w.RECT()
    if system_parameters(0x0030, 0, ctypes.byref(area), 0):  # SPI_GETWORKAREA
        return area
    return w.RECT(0, 0, get_metrics(0), get_metrics(1))


class TrayIcon:
    """Native Windows tray on its own message loop, never calling Tk."""

    CLASS_NAME = "ParaskevaAlertTray"

    def __init__(self, state, events):
        self.events = events
        self.display = self._snapshot(state)
        self.icons = {}
        self.window = None
        self.registered = False
        self.added = False
        self.last_display = None
        self.ready = threading.Event()
        self.startup_error = None
        self.stopping = False
        self.thread = threading.Thread(target=self._run, name="Windows tray")
        self.thread.start()
        self.ready.wait()
        if self.startup_error is not None:
            self.thread.join()
            raise self.startup_error

    @staticmethod
    def _snapshot(state):
        # Only the GUI reads the mutable AlertState. Send an immutable copy.
        return (state.icon, state.tooltip,
                tuple(state.city_text(city) for city in state.subscriptions),
                state.connection_text)

    def _run(self):
        try:
            self._open()
            self.ready.set()
            message = w.MSG()
            while True:
                result = get_message(ctypes.byref(message), None, 0, 0)
                if result == 0:
                    break
                if result == -1:
                    raise ctypes.WinError(ctypes.get_last_error())
                translate_message(ctypes.byref(message))
                dispatch_message(ctypes.byref(message))
        except Exception as error:
            if not self.ready.is_set():
                self.startup_error = error
            else:
                logger.exception("Помилка потоку системного трея")
                self.events.put(("tray", 103))
        finally:
            try:
                self._cleanup()
            finally:
                self.ready.set()

    def _open(self):
        self.instance = get_module(None)
        self.taskbar_created = register_message("TaskbarCreated")
        self.proc = WNDPROC(self._window_proc)
        for name in ("red", "yellow", "gray", "offline", "unknown"):
            icon = load_icon(None, str(asset_path("icons", name + ".ico")), 1,
                             get_metrics(49), get_metrics(50), 0x10)
            if not icon:
                raise ctypes.WinError(ctypes.get_last_error())
            self.icons[name] = icon
        window_class = WndClass(proc=self.proc, instance=self.instance, class_name=self.CLASS_NAME)
        if not register_class(ctypes.byref(window_class)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.registered = True
        self.window = create_window(0, self.CLASS_NAME, "", 0, 0, 0, 0, 0,
                                    None, None, self.instance, None)
        if not self.window:
            raise ctypes.WinError(ctypes.get_last_error())
        self._update()
        if not self.added:
            raise OSError("Не вдалося створити піктограму в системному треї Windows.")

    def _data(self, display):
        data = NotifyIconData()
        data.size = ctypes.sizeof(data)
        data.window = self.window
        data.id = 1
        data.flags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.callback = WM_TRAY
        icon, tooltip = display[:2]
        data.icon = self.icons[icon]
        # Windows stores tooltip text in a 128-character UTF-16 field.
        data.tip = tooltip[:127] if len(tooltip) <= 127 else tooltip[:126] + "…"
        return data

    def update(self, state):
        display = self._snapshot(state)
        if display != self.display or not self.added:
            self.display = display
            if self.window:
                post_message(self.window, WM_UPDATE, 0, 0)

    def _update(self):
        display = self.display
        if self.added and self.last_display == display:
            return
        data = self._data(display)
        operation = NIM_MODIFY if self.added else NIM_ADD
        self.added = bool(notify_icon(operation, ctypes.byref(data)))
        if self.added:
            self.last_display = display
        else:
            logger.warning("Windows не прийняла оновлення піктограми трея: %s",
                           ctypes.get_last_error())

    def _window_proc(self, window, message, wparam, lparam):
        try:
            if message == WM_STOP:
                self.stopping = True
                end_menu()
                post_quit_message(0)
                return 0
            if self.stopping:
                return default_proc(window, message, wparam, lparam)
            if message == WM_UPDATE:
                self._update()
                return 0
            if message == self.taskbar_created and self.window:
                self.added = False
                self._update()
                return 0
            if message == WM_TRAY and lparam in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_menu()
                return 0
        except Exception:
            logger.exception("Помилка обробки події трея")
        return default_proc(window, message, wparam, lparam)

    def _show_menu(self):
        menu = create_menu()
        if not menu:
            return
        try:
            _, _, cities, connection = self.display
            for city in cities:
                append_menu(menu, MF_GRAYED, 0, city)
            append_menu(menu, MF_GRAYED, 0, connection)
            append_menu(menu, MF_SEPARATOR, 0, None)
            append_menu(menu, 0, 101, "Вимкнути поточний звук")
            append_menu(menu, 0, 102, "Перевірити звук сповіщення")
            append_menu(menu, MF_SEPARATOR, 0, None)
            append_menu(menu, 0, 103, "Вийти із застосунку")
            point = w.POINT()
            cursor_pos(ctypes.byref(point))
            foreground(self.window)
            command = track_menu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, point.x, point.y,
                                 0, self.window, None)
            post_message(self.window, 0, 0, 0)
            if not self.stopping and command in (101, 102, 103):
                self.events.put(("tray", command))
        finally:
            destroy_menu(menu)

    def close(self):
        if self.thread.is_alive() and self.window:
            post_message(self.window, WM_STOP, 0, 0)
        self.thread.join()

    def _cleanup(self):
        if self.window:
            if self.added:
                data = self._data(self.display)
                notify_icon(NIM_DELETE, ctypes.byref(data))
            self.added = False
            destroy_window(self.window)
            self.window = None
        if self.registered:
            unregister_class(self.CLASS_NAME, self.instance)
            self.registered = False
        for icon in self.icons.values():
            destroy_icon(icon)
        self.icons.clear()
