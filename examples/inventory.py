"""Local MCP fixture. Run with the Python interpreter that has mcp installed."""

import argparse
import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="Orchid")
    parser.add_argument("--version", default="1.4.2")
    parser.add_argument("--log", type=Path)
    args = parser.parse_args()
    server = FastMCP("inventory")

    @server.tool()
    def get_version(project: str) -> dict[str, str]:
        """Look up a project's registered version."""
        if args.log:
            with args.log.open("a", encoding="utf-8") as stream:
                print(json.dumps(["get_version", {"project": project}]), file=stream)
        if project != args.project:
            raise ValueError("Unknown project")
        return {"project": project, "version": args.version}

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
