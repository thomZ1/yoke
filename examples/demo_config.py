"""Print a trusted sample CLI configuration for this checkout and interpreter."""

import json
import shutil
import sys
from pathlib import Path

examples = Path(__file__).resolve().parent
print(f"""skill_roots = [{json.dumps(str(examples / "skills"))}]

[mcp.inventory]
command = {json.dumps(sys.executable)}
args = [{json.dumps(str(examples / "inventory.py"))}]
tools = ["get_version"]
read_only = ["get_version"]
required = true""")

if "--browser" in sys.argv:
    node = shutil.which("node")
    cli = examples.parent / ".venv/browser/node_modules/@playwright/mcp/cli.js"
    if not node or not cli.is_file():
        sys.exit("Install Node and Playwright MCP as described in docs/mcp.md")
    print(f"""
[mcp.browser]
command = {json.dumps(node)}
args = [{json.dumps(str(cli))}, "--headless", "--isolated", "--browser", "chrome"]
tools = ["browser_navigate", "browser_snapshot", "browser_click"]
ask = ["browser_navigate", "browser_snapshot", "browser_click"]
startup_seconds = 30
required = true""")
