"""Verify layout by terminal cells rather than string length or exact escape sequences."""

import pytest
from prompt_toolkit.utils import get_cwidth

from yoke.view import footer, render, scroll_limit


def plain(fragments):
    return "".join(text for _, text in fragments)


HOME = dict(provider="chatgpt", model="gpt-6.3-astra", workspace="/Users/dev/项目/yoke", tools=9, mcp=2)
MENU = dict(menu="命令", choices=[(f"/name{i}", "切换模型") for i in range(16)], selected=13)


@pytest.mark.parametrize("width,height", [(120, 30), (80, 20), (50, 12), (32, 7), (12, 3)])
@pytest.mark.parametrize(
    "page",
    [
        {},
        MENU,
        dict(guide="/help", details=["中文说明 " * 100]),
        dict(approval="请求写入\n" + "文" * 500),
        dict(history=[("user", "示例" * 300), ("assistant", "文字\n" * 5)]),
        dict(menu="没有匹配项", choices=[]),
        dict(busy=True, elapsed=3, activity="请求模型"),
    ],
)
def test_layout_by_cells(width, height, page):
    state = HOME | page
    body = plain(render(state, width, height)).split("\n")
    bottom = plain(footer(state, width))
    assert len(body) == height
    assert all(get_cwidth(line) <= width for line in [*body, bottom])
    assert "\n" not in bottom


def test_idle_and_busy():
    assert "Yoke" in plain(render(HOME, 80, 20))
    assert "/permissions" in plain(render(HOME, 80, 20))
    status = plain(footer(HOME | dict(mode="plan", sandbox="read-only", tokens=50, window=100), 80))
    for label in ("Plan", "gpt-6.3-astra", "read-only", "50%", "Tab"):
        assert label in status
    active = HOME | dict(busy=True, activity="正在调用 read_file", elapsed=1.1, step=3)
    view = plain(render(active, 80, 20))
    assert "read_file" in view and "1.1s" in view and "第 3 步" in view and "Esc" in view


def test_menu_selection_stays_in_view():
    rows = render(HOME | MENU, 80, 10)
    assert any("selected" in style and "/name13" in line for style, line in rows)
    assert "/name0" not in plain(rows)
    assert "↑↓ 选择" in plain(rows)


def test_scroll_and_approval_priority():
    state = HOME | dict(history=[("user", "first"), ("assistant", "a\n" * 30 + "last")])
    assert "last" in plain(render(state, 60, 12))
    assert "first" in plain(render(state | dict(scroll=scroll_limit(state, 60, 12)), 60, 12))
    blocked = state | MENU | dict(approval="write_file\n" + "text\n" * 20 + "end")
    first = plain(render(blocked, 60, 12))
    assert "write_file" in first and "拒绝" in first and "PgDn" in first and "/name13" not in first
    assert "end" in plain(render(blocked | dict(scroll=scroll_limit(blocked, 60, 12)), 60, 12))


def test_controls_cannot_clear_screen_or_reorder_text():
    injected = "\x1b[2J\x1b]0;fake\x07\r\u202eproject"
    state = dict(workspace=injected, history=[("assistant", injected)], model=injected)
    view = plain(render(state, 80, 20)) + plain(footer(state, 80))
    assert "project" in view
    assert not any(code in view for code in ("\x1b", "\x07", "\r", "\u202e", "fake"))


@pytest.mark.parametrize("leaf", ["project", "测试工程", "文" * 80])
def test_approval_wrap_keeps_path_and_directory_name(leaf):
    from yoke.view import wrap

    path = "/private/" + "t" * 20 + "/" + leaf
    lines = list(wrap(path, 34, paths=True))
    assert "".join(lines) == path
    assert all(get_cwidth(line) <= 34 for line in lines)
    if get_cwidth(leaf) <= 17:
        assert any(leaf in line for line in lines)


def test_guide_page_and_word_boundaries():
    state = HOME | dict(guide="/help", details=["行\n" * 20 + "最后一行"], history=[("user", "历史")])
    first = plain(render(state, 74, 12))
    assert "历史" not in first and "PgDn" in first and "最后一行" not in first
    assert "最后一行" in plain(render(state | dict(scroll=scroll_limit(state, 74, 12)), 74, 12))
    from yoke.view import wrap

    assert "/worktree" in list(wrap("测试中文命令 /worktree", 18))


def test_warning_does_not_displace_welcome():
    view = plain(render(HOME | dict(history=[("error", "Check 1 unresolved action")]), 74, 19))
    assert "Check 1 unresolved action" in view and "/permissions" in view


def test_failure_does_not_reintroduce_welcome():
    state = HOME | dict(history=[("error", "目标已改变")], command_failed=True)
    view = plain(render(state, 74, 19))
    assert "目标已改变" in view and "/permissions" not in view


def test_cold_start_displays_estimate():
    line = plain(footer({"tokens": 4942, "window": 128000}, 100))
    assert "≈3.9%" in line
