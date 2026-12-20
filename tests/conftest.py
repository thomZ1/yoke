"""Keep paid provider checks out of ordinary regression runs."""

import os

import pytest

# Keep explicit opt-in even if a credential happens to be present on this machine.
OPT_IN = {
    ("test_chatgpt_live.py", "test_inventory"): "YOKE_CHATGPT_TEST",
    ("test_native_web_live.py", "test_direct_search_and_verified_summary"): "YOKE_CHATGPT_WEB_TEST",
    ("test_codex_live.py", "test_inventory_with_auto_skill"): "YOKE_CODEX_TEST",
    ("test_codex_live.py", "test_verified_search_and_open"): "YOKE_CODEX_SEARCH_TEST",
    ("test_deepseek_live.py", "test_live_deepseek_read_and_answer"): "YOKE_DEEPSEEK_TEST",
    ("test_live.py", "test_auto_skill"): "YOKE_MODEL_TEST",
    ("test_live.py", "test_search"): "YOKE_SEARCH_TEST",
}


# Classify by suite, independently of opt-in gates. Marking never grants access.
INTEGRATION = {
    "acceptance",
    "auth",
    "browser_live",
    "default_acceptance",
    "fault_cli",
    "install",
    "jobs",
    "mcp",
    "mcp_extended",
    "native_acceptance",
    "native_workflows_qa",
    "processes",
    "project_acceptance",
    "project_workflows",
    "runner",
    "sandbox",
    "shell_acceptance",
    "shell_network",
    "standalone_acceptance",
    "story",
    "terminal_acceptance",
    "workbench_acceptance",
    "worktrees",
}


def pytest_itemcollected(item):
    if (item.path.name, item.name) in OPT_IN or item.path.stem in {"api_configured", "soak_configured"}:
        item.add_marker(pytest.mark.live)
    elif item.path.stem.removeprefix("test_") in INTEGRATION:
        item.add_marker(pytest.mark.integration)


def pytest_collection_modifyitems(config, items):
    selected, excluded = [], []
    for item in items:
        flag = OPT_IN.get((item.path.name, item.name))
        if flag and os.getenv(flag) != "1":
            excluded.append(item)
        else:
            selected.append(item)
    if excluded:
        config.hook.pytest_deselected(items=excluded)
        items[:] = selected
