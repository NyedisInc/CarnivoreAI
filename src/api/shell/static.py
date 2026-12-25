
from __future__ import annotations

from functools import cache
from pathlib import Path
from urllib.parse import parse_qs

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

from src.config import settings
from src.core import static_asset_keys, static_cache, theme_paths
from src.core.boot import shell_bundle
from src.core.catalog import theme_migration
from src.core.static_serving import (
    CRITICAL_SHELL_FILES,
    keyed_page_response,
    maybe_gzip_file_response,
    render_compressible_html_response,
    warm_static_gzip_cache,
)
from src.core.version import dev_build, resolve_version

logger = structlog.get_logger()


client_dir = Path(__file__).parent.parent.parent.parent / "client"


class NoCacheStaticFiles(StaticFiles):

    _NO_CACHE_SUFFIXES = (".js", ".html", ".json", ".css")

    def _cache_control_for(self, path: str, scope: dict) -> str:
        query = scope.get("query_string", b"")
        if b"v=" not in query:
            return static_asset_keys.REVALIDATE
        requested = parse_qs(query.decode("latin-1")).get("v", [""])[0]
        candidate = static_asset_keys.url_to_path(
            static_asset_keys.STATIC_PREFIX + path, Path(self.directory)
        )
        return static_asset_keys.cache_control_for(candidate, requested)

    async def get_response(self, path: str, scope: Scope) -> Response:
        path, build = static_asset_keys.split_module_path(path)
        bundled = shell_bundle.serve_bundle(path, scope, Path(self.directory))
        if bundled is not None:
            return bundled
        keyed = keyed_page_response(path, scope, Path(self.directory))
        if keyed is not None:
            return keyed
        response = await super().get_response(path, scope)
        if path.lower().endswith(self._NO_CACHE_SUFFIXES):
            response.headers["Cache-Control"] = (
                static_asset_keys.module_cache_control(path, build, Path(self.directory))
                if build else self._cache_control_for(path, scope))
            response = await maybe_gzip_file_response(response, scope)
        return response


_VERSION_PLACEHOLDER = "{{VERSION}}"
_CLIENT_BUILD_PLACEHOLDER = "{{CLIENT_BUILD}}"
_DEV_BUILD_PLACEHOLDER = "{{DEV_BUILD}}"

APP_VERSION = resolve_version()


def _render_index_html() -> str:
    html = (client_dir / "index.html").read_text(encoding="utf-8")
    stat_file = cache(Path.stat)
    chip = f"v{APP_VERSION}" if APP_VERSION else ""
    html = html.replace(_VERSION_PLACEHOLDER, chip).replace(
        _CLIENT_BUILD_PLACEHOLDER, static_asset_keys.client_build_key(client_dir, stat_file=stat_file)
    ).replace(_DEV_BUILD_PLACEHOLDER, dev_build())
    html = shell_bundle.render_bundled_shell(html, client_dir, stat_file=stat_file)
    return static_asset_keys.render(html, client_dir, stat_file=stat_file)


_INDEX_HTML_GZIP_CACHE_KEY = "index.html:rendered"


def _render_index_html_response(request: Request) -> Response:
    return render_compressible_html_response(
        request, _render_index_html, client_dir / "index.html",
        _INDEX_HTML_GZIP_CACHE_KEY,
        fingerprint=static_asset_keys.shell_fingerprint,
    )


def _mount_user_themes(app: FastAPI) -> None:
    user_themes_dir = theme_paths.user_themes_dir()
    theme_migration.ensure_user_themes_dir()
    if user_themes_dir.exists():
        app.mount(
            "/themes",
            NoCacheStaticFiles(directory=str(user_themes_dir), html=False),
            name="user-themes",
        )
        logger.info("user_themes_mount", path=str(user_themes_dir))
    else:
        logger.info("user_themes_mount_skipped", path=str(user_themes_dir), reason="dir not present")


def install_static(app: FastAPI) -> None:
    app.mount("/static", NoCacheStaticFiles(directory=str(client_dir)), name="static")
    static_cache.keep_on_disk(settings.get_state_dir() / "cache" / "static-gzip")

    _warmed_count = warm_static_gzip_cache(
        client_dir,
        NoCacheStaticFiles._NO_CACHE_SUFFIXES,
        only_files=CRITICAL_SHELL_FILES,
    )
    logger.info("static_gzip_cache_warmed", files=_warmed_count)

    _keyed_assets = static_asset_keys.warm(client_dir, client_dir / "index.html")
    logger.info("static_asset_keys_warmed", assets=_keyed_assets)
    _bundled_count = shell_bundle.warm(client_dir, client_dir / "index.html")
    logger.info("shell_bundles_warmed", bundles=_bundled_count)
    _mount_user_themes(app)


def warm_remaining_static_gzip_cache() -> int:
    count = warm_static_gzip_cache(client_dir, NoCacheStaticFiles._NO_CACHE_SUFFIXES, skip_dev=True)
    static_cache.drop_unused_on_disk()
    logger.info("static_gzip_cache_background_warmed", files=count)
    return count
