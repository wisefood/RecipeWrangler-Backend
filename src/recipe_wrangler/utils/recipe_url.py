"""Safe, deterministic recipe extraction from a public web page.

Only schema.org ``Recipe`` JSON-LD is accepted. Missing duration or serving
count stays missing; callers decide whether a preview is importable.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import certifi
import requests
import urllib3
from bs4 import BeautifulSoup
from requests.utils import get_encoding_from_headers

MAX_HTML_BYTES = 2_000_000
MAX_REDIRECTS = 4
USER_AGENT = "RecipeWrangler/1.0 (+recipe import)"


def _fetch_deadline() -> float:
    """Wall-clock seconds for one whole fetch, redirects included (RW-13).

    The per-read timeout alone let a server dripping a byte at a time hold the
    thread for hours.
    """
    try:
        return max(1.0, float(os.getenv("RW_URL_FETCH_DEADLINE_S", "20")))
    except ValueError:
        return 20.0


class RecipeUrlError(ValueError):
    pass


def _validate_public_url(url: str) -> str:
    return _resolve_public(url)[0]


def _resolve_public(url: str) -> tuple[str, str]:
    """(url, the one public address to connect to). Every address the name resolves to must be public.

    The fetch connects to the address returned here instead of letting the
    HTTP client resolve the name a second time: between the check and the
    connect, a DNS answer could change to an internal address (rebinding,
    RW-13).
    """
    raw = str(url or "").strip()
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError as exc:
        raise RecipeUrlError("Invalid URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise RecipeUrlError("Recipe URL must be an absolute http(s) URL")
    if parsed.username or parsed.password:
        raise RecipeUrlError("Recipe URL must not contain credentials")
    if port not in {None, 80, 443}:
        raise RecipeUrlError("Recipe URL must use port 80 or 443")
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise RecipeUrlError("Private or local recipe URLs are not allowed")
    try:
        addresses = socket.getaddrinfo(hostname, port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise RecipeUrlError("Recipe host could not be resolved") from exc
    if not addresses:
        raise RecipeUrlError("Recipe host could not be resolved")
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise RecipeUrlError("Private, local, or reserved recipe URLs are not allowed")
    return raw, str(ipaddress.ip_address(addresses[0][4][0]))


def _pinned_get(url: str, ip: str, *, accept: str, timeout: float):
    """GET ``url`` over a connection to ``ip``; Host and TLS name stay the URL's host. Returns (pool, response)."""
    parsed = urlparse(url)
    https = parsed.scheme == "https"
    port = parsed.port or (443 if https else 80)
    host = parsed.hostname or ""
    host_header = host if parsed.port is None else f"{host}:{parsed.port}"
    target = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    limits = urllib3.Timeout(connect=timeout, read=timeout)
    if https:
        pool = urllib3.HTTPSConnectionPool(
            ip, port, timeout=limits, retries=False, maxsize=1,
            server_hostname=host, assert_hostname=host,
            cert_reqs="CERT_REQUIRED", ca_certs=certifi.where(),
        )
    else:
        pool = urllib3.HTTPConnectionPool(ip, port, timeout=limits, retries=False, maxsize=1)
    try:
        response = pool.urlopen(
            "GET", target,
            headers={"User-Agent": USER_AGENT, "Accept": accept, "Host": host_header},
            redirect=False, preload_content=False, retries=False,
        )
    except urllib3.exceptions.TimeoutError as exc:
        pool.close()
        raise requests.Timeout("Recipe page timed out") from exc
    except urllib3.exceptions.HTTPError as exc:
        pool.close()
        raise requests.ConnectionError("Recipe page could not be reached") from exc
    return pool, response


#: Public name for the SSRF check, because bulk discovery needs the same one.
#: Copying it would be the mistake — two copies of a security check drift, and
#: the one that drifts is never the one anybody is looking at.
validate_public_url = _validate_public_url


def fetch_bounded(
    url: str,
    *,
    timeout: float = 10.0,
    accept: str = "text/html,application/xhtml+xml",
    content_types: tuple[str, ...] = ("html",),
    max_bytes: int = MAX_HTML_BYTES,
) -> tuple[str, str]:
    """Fetch a bounded document, validating every redirect against SSRF targets.

    Generalised from `fetch_recipe_html` so sitemaps and feeds get the same
    protection as recipe pages: same host validation on every hop, same byte
    ceiling, same refusal to follow a redirect somewhere private.
    """
    deadline = time.monotonic() + _fetch_deadline()

    def remaining() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise RecipeUrlError("Recipe page took too long to load")
        return left

    current, ip = _resolve_public(url)
    for _ in range(MAX_REDIRECTS + 1):
        pool, response = _pinned_get(current, ip, accept=accept, timeout=min(timeout, remaining()))
        try:
            if response.status in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                if not location:
                    raise RecipeUrlError("Recipe page returned an invalid redirect")
                # Every hop is resolved and checked again, and pinned again.
                current, ip = _resolve_public(urljoin(current, location))
                continue
            if response.status >= 400:
                failure = requests.Response()
                failure.status_code = response.status
                failure.url = current
                raise requests.HTTPError(f"{response.status} error fetching the recipe page", response=failure)
            content_type = response.headers.get("Content-Type", "").lower()
            if content_types and not any(kind in content_type for kind in content_types):
                raise RecipeUrlError(
                    f"URL returned {content_type or 'no content type'}, expected "
                    f"{' or '.join(content_types)}")
            declared = response.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise RecipeUrlError("Page is too large")
            body = bytearray()
            # read1 returns what has arrived instead of waiting for a full
            # chunk, so the deadline is checked while a slow server drips.
            read = getattr(response, "read1", None) or (lambda amt: response.read(min(amt, 1024)))
            try:
                while True:
                    chunk = read(65536)
                    if not chunk:
                        break
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise RecipeUrlError("Page is too large")
                    remaining()
            except urllib3.exceptions.TimeoutError as exc:
                raise requests.Timeout("Recipe page timed out") from exc
            except urllib3.exceptions.HTTPError as exc:
                raise requests.ConnectionError("Recipe page could not be read") from exc
            encoding = get_encoding_from_headers(response.headers) or "utf-8"
            return body.decode(encoding, errors="replace"), current
        finally:
            response.release_conn()
            pool.close()
    raise RecipeUrlError("Page redirected too many times")


def fetch_recipe_html(url: str, *, timeout: float = 10.0) -> tuple[str, str]:
    """Fetch bounded HTML, validating every redirect against SSRF targets."""
    return fetch_bounded(url, timeout=timeout)


def _recipe_nodes(value: Any):
    if isinstance(value, list):
        for item in value:
            yield from _recipe_nodes(item)
    elif isinstance(value, dict):
        raw_type = value.get("@type")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if any(str(item).lower() == "recipe" for item in types):
            yield value
        if "@graph" in value:
            yield from _recipe_nodes(value["@graph"])


_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+(?:\.\d+)?)D)?(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<minutes>\d+(?:\.\d+)?)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)


def _minutes(value: Any) -> float | None:
    match = _DURATION_RE.match(str(value or "").strip())
    if not match:
        return None
    parts = {key: float(raw or 0) for key, raw in match.groupdict().items()}
    total = parts["days"] * 1440 + parts["hours"] * 60 + parts["minutes"] + parts["seconds"] / 60
    return total if total > 0 else None


def _serves(value: Any) -> float | None:
    if isinstance(value, (int, float)) and float(value) > 0:
        return float(value)
    text = str(value or "").strip()
    numbers = re.findall(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", text)
    if len(numbers) != 1:
        return None
    result = float(numbers[0])
    return result if result > 0 else None


def _instructions(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            text = str(item.get("text") or item.get("name") or "").strip()
            if text:
                out.append(text)
            out.extend(_instructions(item.get("itemListElement")))
    return list(dict.fromkeys(out))


def _image(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, list):
        for item in value:
            found = _image(item)
            if found:
                return found
    if isinstance(value, dict):
        return _image(value.get("url") or value.get("contentUrl"))
    return None


def parse_recipe_html(html: str, source_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    candidates: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            payload = json.loads(script.string or script.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        candidates.extend(_recipe_nodes(payload))
    if not candidates:
        raise RecipeUrlError("No schema.org Recipe data was found on this page")
    node = max(candidates, key=lambda item: len(item.get("recipeIngredient") or []))
    title = str(node.get("name") or "").strip()
    ingredients = [
        str(item).strip() for item in (node.get("recipeIngredient") or [])
        if str(item).strip()
    ]
    if not title or not ingredients:
        raise RecipeUrlError("Recipe data is missing a title or ingredients")
    total_time = _minutes(node.get("totalTime"))
    if total_time is None:
        prep = _minutes(node.get("prepTime")) or 0
        cook = _minutes(node.get("cookTime")) or 0
        total_time = prep + cook or None
    serves = _serves(node.get("recipeYield"))
    missing = [
        name for name, value in (
            ("duration", total_time),
            ("serves", serves),
            ("instructions", _instructions(node.get("recipeInstructions"))),
        ) if not value
    ]
    return {
        "title": title,
        "ingredients": ingredients,
        "instructions": _instructions(node.get("recipeInstructions")),
        "duration": total_time,
        "serves": serves,
        "image_url": _image(node.get("image")),
        "url": source_url,
        "missing_required_fields": missing,
    }


def fetch_recipe_from_url(url: str, *, timeout: float = 10.0) -> dict[str, Any]:
    html, final_url = fetch_recipe_html(url, timeout=timeout)
    return parse_recipe_html(html, final_url)
