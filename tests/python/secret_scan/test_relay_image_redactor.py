
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_the_files_the_relay_image_copies_from_src_can_import_the_redactor(tmp_path: Path) -> None:
    copies = re.findall(r"^COPY (src/\S+) /app/(src/\S*)$", (REPO_ROOT / "relay/Dockerfile").read_text(), re.M)
    assert copies
    for source, target in copies:
        files = sorted(REPO_ROOT.glob(source))
        assert files, source
        for file in files:
            to = tmp_path / target / file.name if target.endswith("/") else tmp_path / target
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, to)
    done = subprocess.run([sys.executable, "-c", "import src.core.stream_redactor"], cwd=tmp_path, env={"PYTHONPATH": str(tmp_path)},
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
