"""Expose one approved GET response to a command, never a general network tunnel."""

import asyncio
import os
import secrets
from urllib.parse import urlsplit

import httpx

from . import runner, web
from .tools import Tool, ToolError, schema


def network_tool(root, timeout, options):
    from .shell import check_command

    identity = root.stat()
    hosts = options.get("allowed_domains", [])
    ports = options.get("localhost_ports", [])
    if not isinstance(hosts, list) or not all(isinstance(h, str) and web._public_name(h) for h in hosts):
        raise ValueError("Expected public DNS names in shell.allowed_domains")
    if not isinstance(ports, list) or not all(type(p) is int and 0 < p < 65536 for p in ports):
        raise ValueError("Expected port numbers in shell.localhost_ports")

    def prepare(command, url):
        check_command(command)
        if root.resolve() != root or not os.path.samestat(root.stat(), identity):
            raise ToolError("denied", "Workspace changed")
        try:
            target = urlsplit(url)
            port = target.port
        except ValueError as exc:
            raise ToolError("invalid_args", "Invalid URL") from exc
        local = target.scheme == "http" and target.hostname == "127.0.0.1" and port in ports
        public = target.scheme == "https" and target.hostname in hosts and port in (None, 443)
        if (
            not (local or public)
            or target.username is not None
            or target.fragment
            or not url.isprintable()
            or "\\" in url
        ):
            raise ToolError(
                "denied", "Expected an allowed HTTPS domain or approved http://127.0.0.1 port"
            )
        return f"GET {url} · 仅此响应 · Seatbelt · 可改删 {root}"

    async def execute(command, url):
        prepare(command, url)
        if urlsplit(url).scheme == "http":
            async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
                async with client.stream("GET", url) as response:
                    if response.status_code != 200:
                        raise ToolError("denied", "Local request rejected")
                    data = bytearray()
                    async for chunk in response.aiter_raw():
                        data.extend(chunk)
                        if len(data) > 1_000_000:
                            raise ToolError("page_limit", "Response too large")
        else:
            data = (await asyncio.to_thread(web.request, url)).encode()
        token = secrets.token_hex(24)

        async def serve(reader, writer):
            try:
                async with asyncio.timeout(3):
                    header = await reader.readuntil(b"\r\n\r\n")
                    if header.startswith(f"GET /{token} HTTP/1.".encode()):
                        writer.write(b"HTTP/1.0 200 OK\r\n\r\n" + data)
                        await writer.drain()
            except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                pass
            finally:
                writer.close()

        async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            prepare(command, url)
            return await runner.run(
                root,
                command,
                timeout,
                proxy_port=port,
                extra_env={"YOKE_URL": f"http://127.0.0.1:{port}/{token}"},
            )

    return Tool(
        "shell_network",
        f'Fetch one approved text URL and run a command using curl -fsS "$YOKE_URL". Allowed HTTPS domains {hosts}, HTTP 127.0.0.1 ports {ports}. No redirects.',
        schema(command=str, url=str),
        "write",
        execute,
        prepare=prepare,
    )
