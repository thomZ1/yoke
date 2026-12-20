"""Local app metadata and launch. Never expose desktop content or pass launch arguments."""

import plistlib
import re
import subprocess
from pathlib import Path
from xml.parsers.expat import ExpatError

from .tools import Tool, ToolError, schema


def _roots():
    return (
        Path("/Applications"),
        Path("/System/Applications"),
        Path("/System/Library/CoreServices"),
        Path.home() / "Applications",
    )


def _catalog():
    for root in _roots():
        for path in (*root.glob("*.app"), *root.glob("Utilities/*.app")):
            if path.resolve() != path:
                continue
            try:
                info = plistlib.loads((path / "Contents/Info.plist").read_bytes())
                if not isinstance(info, dict):
                    continue
                bundle = info["CFBundleIdentifier"]
            except (OSError, KeyError, ExpatError, ValueError, plistlib.InvalidFileException):
                continue
            if info.get("LSBackgroundOnly") or info.get("LSUIElement"):
                continue
            if isinstance(bundle, str) and re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", bundle):
                yield path, bundle


def _lookup(app):
    catalog = list(_catalog())
    matches = [(p, b) for p, b in catalog if app.casefold() in (p.stem.casefold(), b.casefold())]
    if len(matches) != 1 or sum(b.casefold() == matches[0][1].casefold() for _, b in _catalog()) != 1:
        raise ToolError("denied", "Use one exact, unambiguous installed app name or bundle ID")
    path, bundle = matches[0]
    if sum(b.casefold() == bundle.casefold() for _, b in catalog) != 1:
        raise ToolError("denied", "Ambiguous application bundle ID")
    anchor = "apple" if bundle.lower().startswith("com.apple.") else "apple generic"
    # A copied Info.plist or executable under the same name must not inherit grants.
    check = subprocess.run(
        [
            "/usr/bin/codesign",
            "--verify",
            "-R",
            f'=anchor {anchor} and identifier "{bundle}"',
            str(path),
        ],
        capture_output=True,
        timeout=8,
    )
    if check.returncode:
        raise ToolError("denied", "Cannot verify application signature")
    return path, bundle


def resolve(app):
    return _lookup(app)[1]


def verify(bundle, path):
    if _lookup(bundle) != (Path(path), bundle):
        raise ToolError("denied", "Running app identity changed")


def find(query):
    if not query.strip():
        return []
    return [
        dict(name=p.stem, bundle_id=b)
        for p, b in _catalog()
        if query.casefold() in p.stem.casefold() or query.casefold() in b.casefold()
    ][:8]


def _request(apps):
    grants = {resolve(item["app"]): item["access"] for item in apps}
    if len(grants) != len(apps):
        raise ToolError("invalid_args", "Request each app once")
    return {"apps": grants}


def app_tools():
    async def request(apps):
        return _request(apps)

    async def search(query):
        return {"apps": find(query)}

    async def launch(app):
        from AppKit import NSWorkspace
        from Foundation import NSURL

        path, bundle = _lookup(app)
        url = NSURL.fileURLWithPath_(str(path))
        running, _ = NSWorkspace.sharedWorkspace().launchApplicationAtURL_options_configuration_error_(
            url, 0, {}, None
        )
        if (
            not running
            or running.bundleIdentifier() != bundle
            or running.bundleURL().path() != str(path)
        ):
            raise ToolError("unknown_effect", "Could not confirm application launch")
        return dict(bundle_id=bundle, pid=running.processIdentifier())

    source = "mcp:computer-use"
    item = schema(app=str, access=str)
    item["properties"]["access"]["enum"] = ["observe", "navigate", "control"]
    apps = schema(apps=str)
    apps["properties"]["apps"] = dict(type="array", minItems=1, maxItems=8, items=item)
    return [
        Tool(
            "desktop_find",
            "Find installed apps by part of their name or bundle ID.",
            schema(query=str),
            "read",
            search,
            source,
        ),
        Tool(
            "desktop_request",
            "Before desktop work request all needed apps together by exact name or bundle ID.",
            apps,
            "input",
            request,
            source,
            _request,
        ),
        Tool(
            "desktop_launch",
            "Launch one approved app by exact name or bundle ID, without documents or arguments.",
            schema(app=str),
            "input",
            launch,
            source,
            lambda app: dict(bundle_id=resolve(app)),
        ),
    ]
