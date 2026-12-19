
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

_OS_MARKERS = (("iPhone", "iOS"), ("iPad", "iOS"), ("Android", "Android"), ("CrOS", "ChromeOS"), ("Windows", "Windows"),
               ("Macintosh", "macOS"), ("Mac OS X", "macOS"), ("Linux", "Linux"))
_BROWSER_MARKERS = (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("CriOS/", "Chrome"), ("Chrome/", "Chrome"),
                    ("Safari/", "Safari"))
_APP_MARKERS = ("Electron/", "Carnivore/")

FORM_PHONE, FORM_TABLET, FORM_DESKTOP = "phone", "tablet", "desktop"
CLIENT_APP, CLIENT_BROWSER = "app", "browser"
UNKNOWN_OS = "unknown system"


@dataclass(frozen=True)
class DeviceInfo:

    form: str = FORM_DESKTOP
    client: str = CLIENT_BROWSER
    os: str = UNKNOWN_OS
    browser: str = ""


def _first_marker(text: str, markers: tuple) -> Optional[str]:
    return next((family for needle, family in markers if needle in text), None)


def parse_user_agent(user_agent: Optional[str]) -> DeviceInfo:
    ua = (user_agent or "")[:512]
    os_family = _first_marker(ua, _OS_MARKERS) or UNKNOWN_OS
    if "iPad" in ua or ("Android" in ua and "Mobile" not in ua):
        form = FORM_TABLET
    elif "iPhone" in ua or "Mobile" in ua:
        form = FORM_PHONE
    else:
        form = FORM_DESKTOP
    client = CLIENT_APP if any(marker in ua for marker in _APP_MARKERS) else CLIENT_BROWSER
    return DeviceInfo(form=form, client=client, os=os_family, browser=_first_marker(ua, _BROWSER_MARKERS) or "")


def generic_label(info: DeviceInfo) -> str:
    kind = info.client if info.form == FORM_DESKTOP else f"{info.form} {info.client}"
    return f"{kind} on {info.os}"
