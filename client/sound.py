import logging
import wave
import winsound

from .config import asset_path
from .scheduled import normalize_sound_path


logger = logging.getLogger(__name__)
SOUND_FILES = {"P": "yellow.wav", "Y": "yellow.wav", "R": "red.wav", "N": "clear.wav"}


class SoundPlayer:
    def __init__(self, enabled, ducking=None):
        self.enabled = enabled
        self.ducking = ducking

    def stop(self):
        try:
            winsound.PlaySound(None, 0)
        except RuntimeError:
            logger.exception("Не вдалося зупинити звук")
        finally:
            if self.ducking is not None:
                self.ducking.stop()

    def _play(self, path, flags=0):
        winsound.PlaySound(
            str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT | flags
        )
        if self.ducking is not None:
            self.ducking.start()

    def play_scheduled(self, sound_path):
        self.stop()
        if not self.enabled:
            return
        try:
            relative = normalize_sound_path(sound_path)
            path = asset_path(*relative.split("/")[1:])
            self._play(path, winsound.SND_LOOP)
        except (OSError, RuntimeError, ValueError):
            logger.exception("Не вдалося відтворити звук події %s", sound_path)

    def play(self, code, *, force=False):
        self.stop()
        path = asset_path("sounds", SOUND_FILES[code])
        try:
            with wave.open(str(path), "rb") as source:
                duration = source.getnframes() / source.getframerate()
            if self.enabled or force:
                self._play(path)
            return max(1000, int(duration * 1000))
        except (OSError, wave.Error, EOFError, RuntimeError):
            logger.exception("Не вдалося відтворити %s", path)
            return 5000
