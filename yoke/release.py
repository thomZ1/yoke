"""Optional verification for the release-check example, outside the agent loop."""

import json
import re
from datetime import datetime
from urllib.parse import urlsplit

from .tools import ToolError

ROW = re.compile(
    r"v?(\d+\.\d+\.\d+)[ \t]+(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d))"
)


class Release:
    def __init__(self, zone):
        self.zone = zone

    def reset(self, day):
        self.day = day
        self.project = self.registered = None
        self.line = self.latest = None
        self.results = {}

    def before(self, name, args):
        if name not in {
            "clock_now",
            "load_skill",
            "read_file",
            "mcp__inventory__get_version",
            "web_search",
            "web_fetch",
        }:
            raise ToolError("denied", "Release checks only allow read-only evidence collection")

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

    def failure(self):
        return "未核实当天稳定版"

    def finish(self):
        return self.line
