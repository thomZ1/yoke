"""Keep paid provider checks out of ordinary regression runs."""

import os

# Keep explicit opt-in even if a credential happens to be present on this machine.
LIVE_API = {
    ("test_chatgpt_live.py", "test_inventory"): "YOKE_CHATGPT_TEST",
    ("test_native_web_live.py", "test_direct_search_and_verified_summary"): "YOKE_CHATGPT_WEB_TEST",
    ("test_codex_live.py", "test_inventory_with_auto_skill"): "YOKE_CODEX_TEST",
    ("test_codex_live.py", "test_verified_search_and_open"): "YOKE_CODEX_SEARCH_TEST",
    ("test_deepseek_live.py", "test_live_deepseek_read_and_answer"): "YOKE_DEEPSEEK_TEST",
    ("test_live.py", "test_auto_skill"): "YOKE_MODEL_TEST",
    ("test_live.py", "test_search"): "YOKE_SEARCH_TEST",
}


def pytest_collection_modifyitems(config, items):
    selected, excluded = [], []
    for item in items:
        flag = LIVE_API.get((item.path.name, item.name))
        if flag and os.getenv(flag) != "1":
            excluded.append(item)
        else:
            selected.append(item)
    if excluded:
        config.hook.pytest_deselected(items=excluded)
        items[:] = selected
