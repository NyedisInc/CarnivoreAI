
from __future__ import annotations

from src.core.app_alerts import constants as AK
from src.core.app_alerts import service

ALERT_SOURCE = "screens"
KEY_PREFIX = "screens.new."
TITLE_KEY = AK.KEY_PREFIX + "screens.new.title"
DETAIL_KEY = AK.KEY_PREFIX + "screens.new.detail"


def raise_new_screen_alert(digest: str, trigger: str, family: str) -> None:
    service.raise_alert(KEY_PREFIX + digest, source=ALERT_SOURCE, severity=AK.SEV_INFO, title_key=TITLE_KEY,
                        params={"trigger": trigger, "family": family}, detail_key=DETAIL_KEY, auto_resolve=False)
