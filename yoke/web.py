"""Live Brave search and pinned, allowlisted HTTPS document reads."""

import asyncio
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit

from .tools import Tool, ToolError, schema


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.hidden = [], False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True
        if tag in ("br", "p", "li", "article", "div", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def request(url, headers=None):
    parsed = urlsplit(url)
    host = parsed.hostname
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for record in records:
        ip = ipaddress.ip_address(record[4][0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ToolError(
                "denied", "Non-public address · 域名解析到非公网地址，请检查 DNS 或代理设置，已停止直连"
            )
    conn = http.client.HTTPSConnection(host, timeout=10)
    try:
        with socket.create_connection((records[0][4][0], 443), timeout=10) as raw:
            conn.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            path = parsed.path or "/"
            conn.request(
                "GET", path + ("?" + parsed.query if parsed.query else ""), headers=headers or {}
            )
            res = conn.getresponse()
            if res.status != 200:
                raise ToolError(f"http_{res.status}", "HTTP request rejected")
            mime = res.headers.get_content_type()
            if mime not in ("text/html", "text/plain", "application/json") or res.getheader(
                "Content-Encoding"
            ):
                raise ToolError("unsupported_content", "Expected uncompressed text")
            data = res.read(1_000_001)
            if len(data) > 1_000_000:
                raise ToolError("page_limit", "Page too large")
            return data.decode("utf-8", errors="replace")
    finally:
        conn.close()


def _public_name(host):
    # The hosted reader never opens a connection on this machine. Accept only
    # ordinary public-looking DNS names from a returned result, not literal IPs.
    return bool(
        re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
        and not host.endswith(
            (".localhost", ".local", ".internal", ".invalid", ".test", ".lan", ".arpa")
        )
    )


def web_tools(cfg):
    hosts = set(cfg.get("fetch_hosts", []))
    urls = {}
    key = os.getenv(cfg.get("api_key_env", "BRAVE_SEARCH_API_KEY"))
    fixture = callable(cfg.get("_search")) and callable(cfg.get("_fetch"))
    hosted = cfg.get("_hosted") or cfg.get("_codex")
    original = cfg.get("fetch_original", False)
    if not isinstance(original, bool) or (
        original and (not hosts or not isinstance(cfg["fetch_hosts"], list))
    ):
        raise ValueError("web.fetch_original requires explicit fetch_hosts")
    mode = hosted.search if hosted else ("fixture" if fixture else "live")

    async def search(query, limit):
        if not query.strip() or not 1 <= limit <= 5 or len(query) > 512:
            raise ToolError("invalid_args", "Provide a query and limit 1 to 5")
        if hosted:
            rows = await hosted.lookup(query, limit)
        elif fixture:
            rows = await cfg["_search"](query, limit)
        else:
            if not key:
                raise ToolError("missing_key", "Search credentials missing", True)
            url = "https://api.search.brave.com/res/v1/web/search?" + urlencode(
                dict(q=query, count=limit)
            )
            raw = await asyncio.to_thread(request, url, {"X-Subscription-Token": key})
            rows = json.loads(raw).get("web", {}).get("results", [])
        found = []
        for row in rows[:limit]:
            rid = secrets.token_hex(6)
            urls[rid] = row["url"]
            found.append(
                dict(
                    id=rid,
                    title=row["title"],
                    url=row["url"],
                    snippet=row.get("snippet", row.get("description", ""))[:500],
                )
            )
        return dict(results=found, mode=mode, retrieved_at=datetime.now(timezone.utc).isoformat())

    def target(result_id):
        url = urls.get(result_id, "")
        p = urlsplit(url)
        domain = p.hostname or ""
        dynamic = hosted and cfg.get("_hosted_results") and "fetch_hosts" not in cfg
        allowed = _public_name(domain) if dynamic else domain in hosts
        if p.scheme != "https" or not allowed or p.netloc != domain or not url.isprintable():
            raise ToolError("denied", "Only registered HTTPS results on approved hosts")
        return url

    async def fetch(result_id):
        url = target(result_id)
        if hosted and not original:
            return dict(
                url=url,
                text=await hosted.extract(url),
                mode=mode,
                id=result_id,
                kind="model_summary",
                retrieved_at=datetime.now(timezone.utc).isoformat(),
            )
        raw = await cfg["_fetch"](url) if fixture else await asyncio.to_thread(request, url)
        parser = Text()
        parser.feed(raw)
        return dict(
            url=url,
            text="".join(parser.parts).strip(),
            mode=mode,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            id=result_id,
        )

    description = (
        "Hosted page summary, not original HTML."
        if hosted and not original
        else "Read original page text by web_search result id over HTTPS."
    )
    return [
        Tool("web_search", "Search web, limit 1-5.", schema(query=str, limit=int), "network", search),
        Tool("web_fetch", description, schema(result_id=str), "network", fetch, prepare=target),
    ]
