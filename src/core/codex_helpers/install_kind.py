
from __future__ import annotations

import json
import os
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import structlog

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import repair

logger = structlog.get_logger(__name__)

_ARCH_ALIASES = {"arm64": ("arm64", "aarch64"), "aarch64": ("arm64", "aarch64"), "x86_64": ("x64", "x86_64", "amd64")}


@dataclass(frozen=True)
class Install:

    kind: str
    binary: str
    native_dir: Optional[Path] = None
    package_root: Optional[Path] = None
    npm_root: Optional[Path] = None
    prefix: Optional[Path] = None

    @property
    def cache_key(self) -> str:
        root = self.package_root if self.kind == K.KIND_NPM else self.native_dir
        return str(root) if root is not None else self.binary

    @property
    def lock_anchor(self) -> Optional[Path]:
        if self.kind == K.KIND_CASK:
            return self.native_dir
        if self.kind == K.KIND_NPM and self.npm_root is not None:
            return self.npm_root
        return None

    @property
    def bin_dir(self) -> Optional[Path]:
        return self.prefix / "bin" if self.prefix is not None else None


def _arch_rank(path: Path) -> int:
    names = _ARCH_ALIASES.get(platform.machine().lower(), (platform.machine().lower(),))
    return 0 if any(n in str(path).lower() for n in names) else 1


def _native_dir(package_root: Path, npm_root: Path) -> Optional[Path]:
    found: List[Path] = []
    for base in (npm_root / K.NPM_SCOPE_DIR, package_root / K.NPM_ROOT_DIR / K.NPM_SCOPE_DIR):
        found += [p for p in base.glob(K.NPM_NATIVE_GLOB)
                  if p.is_dir() and ((p / K.HOST_NAME).exists() or (p / "codex").exists())]
    return sorted(found, key=lambda p: (_arch_rank(p), str(p)))[0] if found else None


def describe(binary: Optional[str]) -> Install:
    if not binary:
        return Install(K.KIND_OTHER, "")
    real = os.path.realpath(binary)
    cask = repair.cask_bin_folder(real)
    if cask is not None:
        return Install(K.KIND_CASK, real, native_dir=cask)
    parts = Path(real).parts
    if (len(parts) >= 5 and parts[-1] == K.NPM_ENTRY_FILE and parts[-2] == "bin" and parts[-3] == K.NPM_PACKAGE_DIR
            and parts[-4] == K.NPM_SCOPE_DIR):
        return from_package_root(Path(*parts[:-2]))
    return Install(K.KIND_OTHER, real, native_dir=Path(real).parent)


def from_package_root(package_root: Path) -> Install:
    npm_root = package_root.parent.parent
    prefix = npm_root.parent.parent if npm_root.name == K.NPM_ROOT_DIR and npm_root.parent.name == "lib" else None
    return Install(K.KIND_NPM, str(package_root / "bin" / K.NPM_ENTRY_FILE), native_dir=_native_dir(package_root, npm_root),
                   package_root=package_root, npm_root=npm_root, prefix=prefix)


def version_of_package(package_root: Path) -> Optional[str]:
    try:
        version = json.loads((package_root / "package.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("codex_npm_version_unreadable", package=str(package_root), error=str(exc))
        return None
    return version if isinstance(version, str) and version else None


def package_version(info: Install) -> Optional[str]:
    return version_of_package(info.package_root) if info.package_root is not None else None


def unavailable_reason(info: Install) -> Optional[str]:
    if info.kind != K.KIND_NPM or info.bin_dir is None or info.npm_root is None:
        return "this codex is not in a standard npm global folder (prefix/lib/node_modules)"
    for tool in ("npm", "node"):
        if not os.access(info.bin_dir / tool, os.X_OK):
            return f"{tool} was not found beside the codex link in {info.bin_dir}"
    if not (os.access(info.npm_root, os.W_OK) and os.access(info.bin_dir, os.W_OK) and os.access(info.npm_root.parent, os.W_OK)):
        return f"the npm prefix {info.prefix} is not writable by this account, and carnivore never uses sudo"
    return None
