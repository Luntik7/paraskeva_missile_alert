import logging
import os
from _ctypes import COMError
from math import isclose


logger = logging.getLogger(__name__)
SESSION_SCAN_MS = 500


def playing_sessions():
    """Yield other processes' active sessions on every active playback device."""
    from comtypes import CLSCTX_ALL
    from pycaw.api.audioclient import ISimpleAudioVolume
    from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
    from pycaw.constants import DEVICE_STATE, EDataFlow
    from pycaw.pycaw import AudioUtilities

    enumerator = AudioUtilities.GetDeviceEnumerator()
    devices = enumerator.EnumAudioEndpoints(EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
    for device_index in range(devices.GetCount()):
        try:
            device = devices.Item(device_index)
            manager = device.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None)
            sessions = manager.QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
            session_count = sessions.GetCount()
        except COMError:
            logger.debug("Не вдалося прочитати аудіовихід", exc_info=True)
            continue

        for session_index in range(session_count):
            try:
                control = sessions.GetSession(session_index).QueryInterface(IAudioSessionControl2)
                # AudioSessionStateActive = 1. PlaySound uses this process's own session.
                if control.GetState() == 1 and control.GetProcessId() != os.getpid():
                    yield control.GetSessionInstanceIdentifier(), control.QueryInterface(ISimpleAudioVolume)
            except COMError:
                logger.debug("Не вдалося прочитати аудіосесію", exc_info=True)


class AudioDucker:
    """Manage volume and its timer on the same GUI thread as sound playback."""

    def __init__(self, root, settings):
        self.root = root
        self.settings = settings
        self.timer = None
        self.changed = {}

    def start(self):
        if self.settings.enabled and self.settings.remaining_percent < 100 and self.timer is None:
            self._refresh()

    def _refresh(self):
        self.timer = None
        try:
            for session_id, volume in playing_sessions():
                if session_id in self.changed:
                    continue
                try:
                    original = volume.GetMasterVolume()
                    reduced = min(original, max(
                        original * self.settings.remaining_percent / 100,
                        self.settings.minimum_percent / 100,
                    ))
                    if reduced < original and not volume.GetMute():
                        volume.SetMasterVolume(reduced, None)
                        self.changed[session_id] = (volume, original, reduced)
                except COMError:
                    logger.debug("Не вдалося приглушити аудіосесію", exc_info=True)
        except (ImportError, COMError):
            logger.warning("Не вдалося запустити приглушення звуку Windows", exc_info=True)
            self.stop()
            return
        self.timer = self.root.after(SESSION_SCAN_MS, self._refresh)

    def stop(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        for volume, original, reduced in self.changed.values():
            try:
                # Keep any volume adjustment made while the notification was playing.
                if isclose(volume.GetMasterVolume(), reduced, abs_tol=1e-6):
                    volume.SetMasterVolume(original, None)
            except COMError:
                logger.warning("Не вдалося відновити гучність аудіосесії", exc_info=True)
        self.changed.clear()
