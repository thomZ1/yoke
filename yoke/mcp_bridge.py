"""Trusted stdio or Streamable HTTP servers, one session per declaration."""

import asyncio
import os
import re
from collections import Counter
from collections.abc import Callable
from contextlib import AsyncExitStack
from pathlib import Path

import httpx
from anyio import BrokenResourceError, ClosedResourceError, EndOfStream
from jsonschema import Draft202012Validator, SchemaError
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from .imports import Discover, DynamicDesktop
from .tools import Tool, ToolError


class _StartupError(ValueError):
    """Only local, non-sensitive diagnostics can be displayed verbatim."""


def _strings(config, key):
    items = config.get(key, [])
    if not isinstance(items, list) or not all(isinstance(v, str) for v in items):
        raise _StartupError(f"{key} must be a string array")
    return items


def _stdio(config, stack):
    command = Path(config["command"]).expanduser()
    cwd = Path(config.get("cwd", command.parent)).expanduser()
    if not command.is_absolute() or not cwd.is_absolute():
        raise _StartupError("command and cwd must be absolute")
    env = {key: os.environ[key] for key in _strings(config, "env_vars")}
    env.update(config.get("env", {}))
    params = StdioServerParameters(command=str(command), args=_strings(config, "args"), cwd=cwd, env=env)
    stderr = stack.enter_context(open(os.devnull, "w"))
    return stdio_client(params, errlog=stderr)


async def _http(config, stack):
    url = httpx.URL(config["url"])
    local = url.scheme == "http" and url.host in ("localhost", "127.0.0.1", "::1")
    if not url.host or url.userinfo or url.query or url.fragment or not (local or url.scheme == "https"):
        raise _StartupError("use HTTPS or loopback HTTP without credentials, query or fragment")
    headers = {}
    if "bearer_token_env_var" in config:
        token = os.getenv(config["bearer_token_env_var"])
        if not token or not token.isprintable() or not token.isascii() or " " in token:
            raise _StartupError("missing or invalid bearer token")
        headers["Authorization"] = "Bearer " + token
    client = await stack.enter_async_context(
        httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(10, read=300), trust_env=False)
    )
    return streamable_http_client(str(url), http_client=client)


def _local(schema):
    if isinstance(schema, list):
        return all(map(_local, schema))
    if isinstance(schema, dict):
        return all(
            (
                key not in ("$ref", "$dynamicRef", "$recursiveRef")
                or isinstance(value, str)
                and value.startswith("#")
            )
            and _local(value)
            for key, value in schema.items()
        )
    return True


def _normalize(result, terminal):
    if result.isError:
        raise ToolError("mcp_tool_error", "MCP tool returned isError", terminal=terminal)
    data = {"content": [], "structuredContent": result.structuredContent, "isError": False}
    for block in result.content:
        if block.type == "text":
            data["content"].append({"type": "text", "text": block.text})
        elif (
            block.type == "image"
            and "image" not in data
            and block.mimeType in ("image/png", "image/jpeg", "image/webp")
        ):
            data["image"] = f"data:{block.mimeType};base64,{block.data}"
            data["content"].append({"type": "image", "mimeType": block.mimeType})
        else:
            raise ToolError("mcp_content", "Unsupported MCP result block", terminal=terminal)
    return data


class _Server:
    def __init__(self, name, config, warn):
        self.name = name
        self.warn = warn
        if "allowed_apps" in config:
            raise _StartupError("use allowed_apps in [mcp_servers.computer-use] only")
        self.scope = None
        self.dynamic = isinstance(config, DynamicDesktop)
        if name == "computer-use" and (self.dynamic or config.get("_apps")):
            from .desktop_mcp import WindowScope
            from .desktop_review import DesktopChecks

            self.scope = WindowScope(
                config.get("_apps"), config.get("windows") if self.dynamic else None
            )
            self.checks = DesktopChecks(config.get("_apps"))
        self.allowed = set(_strings(config, "tools"))
        self.discover = config.get("_discover")
        if not isinstance(self.discover, Discover):
            self.discover = None
        self.read = set(_strings(config, "read_only"))
        self.ask = set(_strings(config, "ask"))
        if self.read & self.ask:
            raise _StartupError("read_only and ask must not overlap")
        self.timeout = float(config.get("startup_seconds", 10))
        self.generation = 0
        self.loaded = -1
        self.tools = []

    async def message(self, message):
        if isinstance(getattr(message, "root", None), types.ToolListChangedNotification):
            self.generation += 1

    async def connect(self, config, stack):
        if not (self.allowed or self.discover) or not 0 < self.timeout <= 120:
            raise _StartupError("invalid MCP configuration")
        if ("command" in config) == ("url" in config):
            raise _StartupError("configure exactly one of command or url")
        transport = await _http(config, stack) if "url" in config else _stdio(config, stack)
        reader, writer, *_ = await stack.enter_async_context(transport)
        self.session = await stack.enter_async_context(
            ClientSession(reader, writer, message_handler=self.message)
        )
        try:
            info = await self.session.initialize()
        except Exception as exc:
            raise _StartupError(f"initialize failed ({type(exc).__name__})") from None
        if info.capabilities.tools is None:
            raise _StartupError("missing tools capability")
        await self.reload()

    async def reload(self):
        generation = self.generation
        tools = []
        cursor = None
        for _ in range(20):
            page = await self.session.list_tools(cursor=cursor)
            tools.extend(page.tools)
            if len(tools) > 512:
                raise _StartupError("too many tools")
            cursor = page.nextCursor
            if cursor is None:
                break
        else:
            raise _StartupError("too many pages")
        if generation != self.generation:
            raise _StartupError("unstable tool list")
        self.tools = []
        for item in tools:
            if self.discover:
                if not self.discover.allows(item.name):
                    continue
            elif item.name not in self.allowed:
                continue
            schema = item.inputSchema
            try:
                Draft202012Validator.check_schema(schema)
                if item.outputSchema is not None:
                    Draft202012Validator.check_schema(item.outputSchema)
                if (
                    schema.get("type") != "object"
                    or not item.name
                    or not _local([schema, item.outputSchema])
                ):
                    raise ValueError
            except (SchemaError, ValueError):
                self.warn(f"MCP {self.name}: incompatible schema for {item.name!r}")
                continue
            tool = self.bind(item, generation)
            if self.scope:
                tool = self.scope.restrict(item.name, tool)
                if tool:
                    self.checks.attach(item.name, tool)
            if tool:
                self.tools.append(tool)
        if self.dynamic and self.tools:
            from .desktop_apps import app_tools

            self.tools.extend(app_tools())
        self.loaded = generation

    def bind(self, item, generation):
        name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"mcp__{self.name}__{item.name}")[:64]
        effect = "read" if item.name in self.read else "unknown"
        if self.name == "computer-use" or self.discover or item.name in self.ask:
            effect = "input"
        terminal = effect != "read"

        async def call(**kwargs):
            if generation != self.generation:
                raise ToolError("mcp_stale", "MCP tool list changed")
            try:
                result = await self.session.call_tool(item.name, kwargs)
            except McpError as exc:
                code = "mcp_disconnected" if exc.error.code == types.CONNECTION_CLOSED else "mcp_rpc"
                raise ToolError(code, "MCP request failed", terminal=terminal) from None
            except (ClosedResourceError, BrokenResourceError, EndOfStream, OSError):
                raise ToolError("mcp_disconnected", "MCP connection lost", terminal=terminal) from None
            except Exception:
                raise ToolError("mcp_protocol", "Invalid MCP response", terminal=terminal) from None
            return _normalize(result, terminal)

        return Tool(
            name,
            item.description or item.name,
            item.inputSchema,
            effect,
            call,
            source=f"mcp:{self.name}",
            # Window and page accessibility trees often exceed the default text budget.
            output_limit=32768
            if self.name == "computer-use" or item.name in ("browser_snapshot", "browser_navigate")
            else 8192,
        )


class _Catalog(list):
    def __init__(self, warn):
        super().__init__()
        self.warn = warn
        self.servers = []

    async def refresh(self):
        for server in self.servers:
            if server.loaded != server.generation:
                try:
                    async with asyncio.timeout(server.timeout):
                        await server.reload()
                except Exception:
                    server.tools = []
                    self.warn(f"MCP {server.name}: list refresh failed")
        tools = [tool for server in self.servers for tool in server.tools]
        counts = Counter(tool.name for tool in tools)
        for name, count in counts.items():
            if count > 1:
                self.warn(f"MCP name collision: {name}")
        self[:] = [tool for tool in tools if counts[tool.name] == 1]


async def mcp_tools(config: dict, stack: AsyncExitStack, warn: Callable[[str], None]) -> list[Tool]:
    catalog = _Catalog(warn)
    for name, options in config.items():
        if isinstance(options, dict) and options.get("enabled", True) is not True:
            continue
        resources = AsyncExitStack()
        try:
            if options.get("_unavailable"):
                raise _StartupError("command not found on PATH")
            server = _Server(name, options, warn)
            async with asyncio.timeout(server.timeout):
                await server.connect(options, resources)
        except BaseException as exc:
            await resources.aclose()
            if not isinstance(exc, Exception):
                raise
            reason = str(exc) if isinstance(exc, _StartupError) else type(exc).__name__
            message = f"MCP {name}: startup failed ({reason})"
            if isinstance(options, dict) and options.get("required"):
                raise ValueError(message) from None
            warn(message)
        else:
            stack.push_async_callback(resources.aclose)
            catalog.servers.append(server)
    await catalog.refresh()
    for server in catalog.servers:
        if config[server.name].get("required") and not any(t in catalog for t in server.tools):
            raise ValueError(f"MCP {server.name}: no usable tools")
    return catalog
