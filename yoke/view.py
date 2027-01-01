"""Pure, cell-sized terminal views. No terminal I/O or agent state changes here."""

import re
from itertools import chain

from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth as cells

# Keep terminal defaults on both text and empty cells. A painted fragment
# background ends at the last glyph, leaving stripes on light terminals.
STYLE = Style.from_dict(
    {
        "muted": "dim",
        "accent": "ansicyan bold",
        "key": "bold",
        "warn": "bold underline",
        "danger": "ansired bold",
        "menu-selected": "bold underline",
        "prompt": "ansicyan bold",
        "placeholder": "dim italic",
        "build": "ansigreen bold",
        "plan": "ansimagenta bold",
    }
)

# Strip terminal escapes and directional overrides from model, tool and path text.
_CONTROL = re.compile(
    r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~])"
    r"|[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]"
)


def clean(text):
    return _CONTROL.sub("", str(text).replace("\t", "    "))


def fit(text, width, *, tail=False):
    """Clip to terminal cells, retaining the most specific part of a path."""
    text = clean(text).replace("\n", " ")
    if width <= 0 or cells(text) <= width:
        return text if width > 0 else ""
    used = 1
    for i, char in enumerate(text[::-1] if tail else text):
        used += cells(char)
        if used > width:
            return "…" + text[len(text) - i :] if tail else text[:i] + "…"
    return text


def wrap(text, width, *, paths=False):
    width = max(2, width)
    for line in clean(text).split("\n"):
        start = used = 0
        for i, char in enumerate(line):
            if used + cells(char) > width:
                # Keep the last directory component legible in narrow approvals.
                split = line.rfind("/", start, i) + 1 if paths else 0
                if not paths and char.isascii() and not char.isspace():
                    split = line.rfind(" ", start, i) + 1
                if split <= start or cells(line[split : i + 1]) > width // 2:
                    split = i
                yield line[start:split]
                start, used = split, cells(line[split:i])
            used += cells(char)
        yield line[start:]


def row(width, *parts):
    """Use at most width cells."""
    line = []
    for style, text in parts:
        if width <= 0:
            break
        text = fit(text, width)
        line.append(("class:" + style if style else "", text))
        width -= cells(text)
    return line


def header(s, width):
    right = f"  {s.get('tools', 0)} 工具   MCP {s.get('mcp', 0)}  " if width >= 48 else ""
    if width >= 80 and s.get("session"):
        right = f"  ◇ {fit(s['session'], 18)}" + right
    logo = "  ◆ Yoke   "
    path = fit(s.get("workspace", ""), width - cells(logo + right), tail=True)
    space = " " * max(0, width - cells(logo + path + right))
    return row(width, ("accent", logo), ("", path + space + right))


def welcome(s, width, height):
    mark = [
        "█   █  ▄███▄  █  ▄▀  ████",
        "▀▄▄▄▀  █   █  █▄▀    █▄▄ ",
        "  █    █   █  █▀▄    █   ",
        "  █    ▀███▀  █  ▀▄  ████",
    ]
    title = f"{s.get('provider', '')}  /  {s.get('model', '')}"

    def center(text, style):
        text = fit(text, width)
        return row(width, ("", " " * ((width - cells(text)) // 2)), (style, text))

    lines = [center(part, "accent") for part in mark] if width >= 30 and height >= 8 else []
    lines += [center(title, "muted")]
    if height >= 11:
        lines.append([])
    if height >= 4:
        lines.append(center("/model   /permissions   /settings", "key"))
    top = max(0, (height - len(lines)) // 2)
    return ([[]] * top + lines + [[]] * height)[:height]


_KEYS = {
    "user": ("key", "你"),
    "assistant": ("accent", "Yoke"),
    "tool": ("muted", "↳"),
    "ok": ("accent", "✓"),
    "error": ("danger", "×"),
    "info": ("key", "·"),
}


def timeline(s, width, limit=None):
    """Walk back from the newest event. Spinner ticks need only the visible tail."""
    chunks = []
    size = 0
    for kind, text in reversed(s.get("history", [])):
        chunk = []
        style, label = _KEYS.get(kind, _KEYS["info"])
        if kind in ("user", "assistant"):
            chunk.extend([[], row(width, (style, "  " + label))])
        prefix = "  " if kind in ("user", "assistant") else f"  {label} "
        for piece in wrap(text, width - cells(prefix) - 1):
            muted = "muted" if kind in ("tool", "ok", "info") else ""
            chunk.append(row(width, (style, prefix), (muted, piece)))
            prefix = " " * cells(prefix)
        chunks.append(chunk)
        size += len(chunk)
        if limit is not None and size >= limit:
            break
    return list(chain.from_iterable(reversed(chunks)))


def choices(s, width, height):
    items = s.get("choices", [])
    selected = min(max(0, s.get("selected", 0)), max(0, len(items) - 1))
    count = min(8, max(1, height - 2), max(1, len(items)))
    start = min(max(0, selected - count // 2), max(0, len(items) - count))
    position = f"  {selected + 1}/{len(items)}" if items else ""
    lines = [row(width, ("accent", "  " + str(s["menu"])), ("muted", position))]
    if not items:
        lines.append(row(width, ("muted", "    无匹配项")))
    name_width = min(width // 2, max((cells(clean(a)) for a, _ in items), default=0))
    for i, (name, hint) in enumerate(items[start : start + count], start):
        focused = i == selected
        title = fit(name, name_width)
        lines.append(
            row(
                width,
                ("accent", "  › " if focused else "    "),
                ("menu-selected" if focused else "", title),
                ("key" if focused else "muted", " " * (2 + name_width - cells(title)) + str(hint)),
            )
        )
    return lines


def guide_lines(s, width):
    for text in s["details"]:
        yield from wrap(text, width - 5)


def scroll_limit(s, width, height):
    if s.get("approval"):
        return max(0, len(list(wrap(s["approval"], width - 6, paths=True))) - max(1, height - 3))
    if s.get("guide"):
        return max(0, len(list(guide_lines(s, width))) - max(1, height - 3))
    return max(0, len(timeline(s, width)) - max(0, height - 2))


def approval(s, width, height):
    details = list(wrap(s["approval"], width - 6, paths=True))
    count = max(1, height - 3)
    offset = min(max(0, s.get("scroll", 0)), max(0, len(details) - count))
    nav = f"  PgUp/PgDn  {offset + 1}–{offset + count}/{len(details)}" if len(details) > count else ""
    title = row(width, ("warn", "  ◆ 请求权限"), ("muted", nav))
    return [title] + [
        row(width, ("key", "  │ "), ("", piece)) for piece in details[offset : offset + count]
    ]


def approval_options(s):
    """The displayed choices and the grant values always use the same order."""
    options = [(False, "拒绝")]
    if scope := s.get("desktop_scope"):
        label = {"task": "本任务", "auto": "本任务", "session": "本会话", "always": "申请并逐次确认"}[
            scope
        ]
        return options + [(True, "允许" + label)]
    options.append((True, "仅本次"))
    if s.get("reusable"):
        options.extend([("task", "本任务同命令"), ("session", "本会话同命令")])
    return options


def progress(s, width):
    if s.get("approval"):
        index = s.get("approval_index", 0)
        labels = [label for _, label in approval_options(s)]
        choices = "  ".join(f"[{label}]" if i == index else label for i, label in enumerate(labels))
        hint = "  ←→ 选择  Enter 确认"
        if cells(choices + hint) + 2 > width:
            choices = f"[{labels[index]}]"
        return row(width, ("warn", "  " + choices), ("key", hint))
    if s.get("menu"):
        return row(width, ("muted", "  ↑↓ 选择   Enter 执行   Tab 补全   Esc 返回"))
    if s.get("guide"):
        return row(width, ("muted", "  Esc 返回    直接输入下一条命令或任务"))
    if s.get("busy"):
        elapsed = s.get("elapsed", 0)
        spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(elapsed * 10) % 10]
        step = f"第 {s['step']} 步  ·  " if s.get("step") and width >= 56 else ""
        if s.get("question_held"):
            step = "追问已暂存 · "
        suffix = f"  {step}{duration_text(elapsed)}   Esc 中断"
        return row(
            width,
            ("accent", f"  {spin} "),
            ("", fit(s.get("activity") or "处理中", max(8, width - cells(suffix) - 5))),
            ("muted", suffix),
        )
    if s.get("scroll", 0):
        return row(width, ("key", "  ↑ 正在回看"), ("muted", "    PgDn 返回最新记录"))
    return row(
        width,
        ("accent", "  ● "),
        ("", s.get("activity") or "就绪"),
        ("muted", "    Ctrl+P 命令面板    PgUp 回看" if width >= 56 else "   Ctrl+P 命令"),
    )


def render(state, width, height):
    """Fixed-height body. Editor and footer are independent prompt_toolkit windows."""
    if width < 1 or height < 1:
        return []
    panel = []
    if state.get("approval"):
        panel = approval(state, width, height)
    elif state.get("menu"):
        panel = choices(state, width, height)
    elif state.get("guide"):
        details = list(guide_lines(state, width))
        count = max(1, height - 3)
        start = min(state.get("scroll", 0), max(0, len(details) - count))
        nav = f"  PgUp/PgDn  {start + 1}–{start + count}/{len(details)}" if len(details) > count else ""
        panel = [row(width, ("accent", "  " + state["guide"]), ("muted", nav))]
        panel.extend(row(width, ("", "    " + line)) for line in details[start : start + count])
        panel.extend([[]] * (count - len(panel) + 1))
    room = max(0, height - 2 - len(panel))
    if state.get("history"):
        wanted = 0 if panel else max(0, state.get("scroll", 0))
        rows = timeline(state, width, room + wanted)
        offset = min(wanted, max(0, len(rows) - room))
        end = len(rows) - offset
        body = rows[max(0, end - room) : end]
        free = room - len(body)
        if (
            free >= 5
            and not panel
            and not state.get("busy")
            and state.get("provider")
            and not state.get("command_failed")
            and all(kind == "error" for kind, _ in state["history"])
        ):
            body.extend(welcome(state, width, free))
        else:
            body.extend([[]] * free)
    elif panel or state.get("busy"):
        body = [[]] * room
    else:
        body = welcome(state, width, room)
    lines = [header(state, width), *body, *panel, progress(state, width)][-height:]
    return list(chain.from_iterable(line + [("", "\n")] for line in lines))[:-1]


def footer(state, width):
    mode = state.get("mode", "build")
    badge = f" {mode.title()} "
    model = state.get("model") or state.get("provider", "")
    sandbox = state.get("sandbox", "workspace")
    percent = round(100 * state.get("tokens", 0) / max(1, state.get("window", 1)), 1)
    percent = f"{percent:g}" if percent < 10 else str(int(percent))
    budget = f"  {percent}%"
    if width >= 78:
        budget = f"  上下文 ≈{percent}%"
    if state.get("approval"):
        keys = "   Esc 拒绝  " if state.get("approval_index") else "   默认拒绝  "
    elif state.get("menu") or state.get("guide"):
        keys = "   Esc 返回  "
    elif state.get("busy"):
        keys = "   Esc 中断  "
    else:
        keys = "   Tab 切模式   / 命令  " if width >= 64 else "  Tab  / "
    effort = " · " + state["effort"] if state.get("effort") else ""
    provider = state.get("provider") or ""
    full = f"{provider} / {model}" if provider else model
    room = width - cells(badge + sandbox + budget + keys) - 4
    if cells(full + effort) > room:
        budget = f"  {percent}%"
        if "Tab" in keys and width >= 64:
            keys = "  Tab 切模式  / "
        room = width - cells(badge + sandbox + budget + keys) - 4
    if room < cells(effort) + 5:
        effort = ""
    label = full if cells(full + effort) <= room else model
    model = fit(label, room - cells(effort)) + effort
    gap = " " * max(0, width - cells(badge + model + sandbox + budget + keys) - 4)
    return row(
        width,
        ("plan" if mode == "plan" else "build", badge),
        ("", "  " + model),
        ("muted", "  " + sandbox + gap + budget),
        ("key", keys),
    )


def duration_text(seconds):
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    return f"{minutes}m {seconds:02d}s"
