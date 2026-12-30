"""
Asynchronous HTTP helpers with rate-limiting, headers, and retry logic.
"""
from __future__ import annotations

import asyncio
import aiohttp
import weakref
from typing import Any, Optional
from urllib.parse import urlsplit

DEFAULT_HEADERS = {
    "User-Agent": "SCVA/1.0 (Scientific Citation Verification Agent; mailto:scva-polite@research-community.org)",
    "Accept": "application/json",
}


# Published limits: host -> (simultaneous requests, seconds between request starts).
# Going faster gets HTTP 429, and the reference then looks as if the source did not know it.
_HOST_LIMITS = {
    "api.crossref.org": (1, 0.2),
    "api.semanticscholar.org": (1, 1.0),
    "api.openalex.org": (5, 0.1),
    "sparql.dblp.org": (4, 0.1),
    "api.openreview.net": (2, 0.2),
    "api2.openreview.net": (2, 0.2),
}


#: After this many such requests in a row, stop asking the host for the rest of the run.
_MAX_REFUSALS = 2


class _Pacer:
    """Limits concurrency and request rate for one host."""

    def __init__(self, concurrent: int, interval: float) -> None:
        self.gate = asyncio.Semaphore(concurrent)
        self.interval = interval
        self.next_start = 0.0
        self.refusals = 0  # requests in a row that stayed rate-limited through every retry

    async def __aenter__(self) -> None:
        await self.gate.acquire()
        now = asyncio.get_running_loop().time()
        start = max(now, self.next_start)
        self.next_start = start + self.interval
        try:
            await asyncio.sleep(start - now)
        except BaseException:
            self.gate.release()
            raise

    async def __aexit__(self, *exc: object) -> None:
        self.gate.release()


_pacers: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # event loop -> {host: _Pacer}


def _pacer(url: str) -> _Pacer:
    host = urlsplit(url).hostname or ""
    per_loop = _pacers.setdefault(asyncio.get_running_loop(), {})
    if host not in per_loop:
        per_loop[host] = _Pacer(*_HOST_LIMITS.get(host, (8, 0.0)))
    return per_loop[host]


async def fetch_json(
    session: aiohttp.ClientSession,
    url: str,
    headers: Optional[dict[str, str]] = None,
    params: Optional[dict[str, Any]] = None,
    retries: int = 3,
    backoff: float = 1.5,
    timeout: float = 15,
    json_body: Any = None,
) -> Any:
    """Fetch JSON from URL (POST when json_body is given), backing off on transient errors."""
    req_headers = {**DEFAULT_HEADERS, **(headers or {})}

    pacer = _pacer(url)
    limited = False

    for attempt in range(retries):
        if attempt:
            await asyncio.sleep(backoff * attempt)  # outside the pacer, so others can proceed
        try:
            async with pacer:
                if pacer.refusals >= _MAX_REFUSALS:
                    return None
                async with session.request(
                    "GET" if json_body is None else "POST",
                    url,
                    headers=req_headers,
                    params=params,
                    json=json_body,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    if resp.status == 200:
                        pacer.refusals = 0
                        return await resp.json()
                    if resp.status not in (429, 500, 502, 503, 504):
                        return None
                    limited = resp.status == 429
        except (aiohttp.ClientError, asyncio.TimeoutError):
            limited = False
    if limited:
        pacer.refusals += 1
    return None


async def fetch_bytes(
    session: aiohttp.ClientSession,
    url: str,
    headers: Optional[dict[str, str]] = None,
    retries: int = 2,
    timeout: float = 20,
) -> Optional[bytes]:
    """Fetch raw bytes (e.g. PDF) from URL."""
    req_headers = {**DEFAULT_HEADERS, **(headers or {})}
    req_headers.pop("Accept", None)

    for attempt in range(retries):
        try:
            async with session.get(url, headers=req_headers, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                if resp.status == 200:
                    return await resp.read()
                elif resp.status in (429, 500, 502, 503):
                    await asyncio.sleep(1.0 * (attempt + 1))
                else:
                    return None
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass
    return None
