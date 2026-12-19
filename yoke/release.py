"""Optional verification for the release-check example, outside the agent loop."""

import json
import re
from datetime import datetime
from urllib.parse import urlsplit

from .core import ToolError

ROW = re.compile(
    r"v?(\d+\.\d+\.\d+)[ \t]+(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d))"
)


class Release:
    def __init__(self, zone, desktop=False):
        self.zone, self.desktop = zone, desktop

    def reset(self, day):
        self.day = day
        self.current = self.project = self.registered = None
        self.line = self.saved = self.confirmed = self.latest = None
        self.results = {}

    def before(self, name, args):
        name = name.replace("computer_pad_", "desktop_", 1)
        if name.startswith("mcp__") and name != "mcp__inventory__get_version":
            raise ToolError("denied", "Only inventory lookups are allowed in the release workflow")
        if name.startswith("computer_"):
            raise ToolError("denied", "Only DraftPad is supported in the release workflow")
        if name in ("write_file", "shell", "shell_network", "pip_install") or name.startswith(
            "process_"
        ):
            raise ToolError("denied", "No file writes in release workflow")
        if name.startswith("desktop_") and name != "desktop_observe":
            if not self.line:
                raise ToolError(
                    "verification_required", "Need verified stable release before input", True
                )
            if name == "desktop_type" and args["text"] != self.line:
                raise ToolError("denied", "Unexpected draft contents")
            if args.get("target") == "save" and self.current != self.line:
                raise ToolError("denied", "Check draft before saving")

    def page(self, rid, data):
        url = self.results.get(rid)
        if not url or url != data["url"] or data.get("id", rid) != rid:
            return
        path = urlsplit(url).path.rstrip("/").casefold()
        lines = [line.strip() for line in data["text"].splitlines() if line.strip()]
        header = f"{self.project.casefold()} stable"
        if path not in (f"/{self.project.casefold()}/stable", "/downloads") or not lines:
            return
        if (path == "/downloads" or not ROW.fullmatch(lines[0])) and lines[0].casefold() != header:
            return
        for line in lines:
            if match := ROW.fullmatch(line):
                version, stamp = match.groups()
                try:
                    dt = datetime.fromisoformat(stamp)
                except ValueError:
                    continue
                if str(dt.astimezone(self.zone).date()) == self.day and (
                    not self.latest or dt > self.latest
                ):
                    self.latest = dt
                    self.line = " | ".join([self.day, self.project, self.registered, version, url])

    def record(self, name, args, data):
        name = name.replace("computer_pad_", "desktop_", 1)
        if name == "read_file" and args["path"] == "project.json":
            self.project = self.registered = self.line = self.latest = None
            self.results.clear()
            self.project = json.loads(data["text"])["project"]
        elif name == "mcp__inventory__get_version":
            self.registered = self.line = self.latest = None
            row = data["structuredContent"]
            if self.project and self.project == args["project"] == row["project"]:
                self.registered = row["version"]
        elif name == "web_search":
            self.results.update((r["id"], r["url"]) for r in data["results"])
        elif name == "web_fetch" and self.registered:
            self.page(args["result_id"], data)
        elif name.startswith("desktop_"):
            self.current = data["text"]
            if args.get("target") == "save":
                self.saved = self.current if data["saved"] else None
            if (
                name == "desktop_observe"
                and data["reopened"]
                and data["saved"]
                and data["save_count"] == 1
            ):
                self.confirmed = self.current

    def failure(self):
        return "未核实当天稳定版，未填写草稿" if not self.line else "草稿状态未确认，请核对"

    def finish(self):
        if self.line and not self.desktop:
            return self.line
        if self.line and self.saved == self.confirmed == self.line:
            return self.line + "（已保存草稿，未发布）"
