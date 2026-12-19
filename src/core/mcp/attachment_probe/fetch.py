
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import socket
import time
from dataclasses import dataclass, field
from typing import IO, Optional
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

import httpx

MAX_REDIRECTS = 3
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


class Refused(Exception):

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Outcome:

    status: int = 0
    content_type: str = ""
    content_length: Optional[int] = None
    bytes_read: int = 0
    sha256: str = ""
    duration_ms: int = 0
    redirects: int = 0
    error: str = ""
    over_ceiling: bool = False
    hosts: list = field(default_factory=list)


def url_shape(url: str) -> dict:
    try:
        parts = urlsplit(url if isinstance(url, str) else "")
        host = parts.hostname or ""
    except ValueError:
        return {"scheme": "", "host": "", "path_len": 0, "query_names": []}
    names = sorted({k for k, _ in parse_qsl(parts.query, keep_blank_values=True)})
    return {"scheme": parts.scheme, "host": host, "path_len": len(parts.path), "query_names": names}


def check_address(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


async def _resolve(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise Refused("unresolvable") from exc
    ips = [info[4][0] for info in infos]
    if not ips:
        raise Refused("unresolvable")
    if not all(check_address(ip) for ip in ips):
        raise Refused("private_address")
    return ips[0]


async def _pinned(url: str) -> tuple:
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port or 443
    except ValueError as exc:
        raise Refused("bad_url") from exc
    if parts.scheme != "https":
        raise Refused("not_https")
    if not host or parts.username or parts.password:
        raise Refused("bad_url")
    ip = await _resolve(host, port)
    netloc = (f"[{ip}]" if ":" in ip else ip) + f":{port}"
    host_header = host if port == 443 else f"{host}:{port}"
    return urlunsplit(("https", netloc, parts.path or "/", parts.query, "")), host_header, host


async def fetch(url: str, *, ceiling: int, timeout_s: float, sink: Optional[IO[bytes]] = None, read_body: bool = True) -> Outcome:
    out = Outcome()
    started = time.monotonic()
    try:
        await asyncio.wait_for(_fetch(url, out, ceiling, sink, read_body), timeout_s)
    except Refused as exc:
        out.error = exc.code
    except asyncio.TimeoutError:
        out.error = "timeout"
    except (httpx.HTTPError, OSError) as exc:
        out.error = type(exc).__name__
    out.duration_ms = int((time.monotonic() - started) * 1000)
    return out


async def _fetch(url: str, out: Outcome, ceiling: int, sink: Optional[IO[bytes]], read_body: bool) -> None:
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
        for hop in range(MAX_REDIRECTS + 1):
            target, host_header, sni = await _pinned(url)
            out.hosts.append(sni)
            request = client.build_request("GET", target, headers={"Host": host_header}, extensions={"sni_hostname": sni})
            response = await client.send(request, stream=True)
            try:
                out.status = response.status_code
                location = response.headers.get("location")
                if response.status_code in _REDIRECTS and location:
                    if hop == MAX_REDIRECTS:
                        raise Refused("too_many_redirects")
                    out.redirects += 1
                    url = urljoin(url, location)
                    continue
                out.content_type = response.headers.get("content-type", "")[:120]
                length = response.headers.get("content-length", "")
                out.content_length = int(length) if length.isdigit() else None
                if read_body:
                    await _read(response, out, ceiling, sink)
                return
            finally:
                await response.aclose()


async def _read(response: httpx.Response, out: Outcome, ceiling: int, sink: Optional[IO[bytes]]) -> None:
    digest = hashlib.sha256()
    async for chunk in response.aiter_bytes():
        if out.bytes_read + len(chunk) > ceiling:
            out.over_ceiling = True
            return
        out.bytes_read += len(chunk)
        digest.update(chunk)
        if sink is not None:
            sink.write(chunk)
    out.sha256 = digest.hexdigest()
