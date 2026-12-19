import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CSS_DIR = REPO / "client" / "css"
_MANIFEST = REPO / "tests" / "fixtures" / "app_css_files.json"


def app_css_files() -> list[str]:
    return json.loads(_MANIFEST.read_text(encoding="utf-8"))["files"]


def read_app_css() -> str:
    return "".join((CSS_DIR / name).read_text(encoding="utf-8") for name in app_css_files())
