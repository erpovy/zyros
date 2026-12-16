"""Startup language shared by the desktop, speech pipeline and model prompt."""
import locale
import sys

from zyros import prefs


def resolve(choice, system):
    if choice in ("en", "tr"):
        return choice
    return "tr" if (system or "").lower().replace("_", "-").split("-")[0] == "tr" else "en"


def system_language():
    if sys.platform == "win32":
        import ctypes
        return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "en")
    return locale.getlocale()[0]


def save(choice):
    if choice not in ("auto", "tr", "en"):
        raise ValueError("Invalid language")
    prefs.save(language=choice)
    return resolve(choice, system_language())


ACTIVE = resolve(prefs.load().get("language"), system_language())
ENGLISH = ACTIVE == "en"
