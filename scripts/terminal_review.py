"""Run the TUI in the caller's terminal, using isolated files and an offline echo model."""

import json
import os
import platform
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("请在交互终端运行")
    root = Path(__file__).resolve().parents[1]
    phrase = "中文输入验收" + secrets.token_hex(2)
    print("离线实测 · 临时目录 · 无需登录 · 不输入私人信息")
    print(f"请记住这串文字  {phrase}")
    print("启动后用中文输入法输入这串文字，先不提交。切走窗口再切回。")
    print("把窗口缩窄到约 72 列，按 Tab 两次，拉宽到 110 列。核对字形、光标和草稿。")
    print("回车后核对 ACK 回显。输入 /exit 退出，再回答观察题。")
    input("按回车启动 ")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        lab = home / "lab"
        lab.mkdir()
        env = dict(
            HOME=tmp,
            PATH=os.defpath,
            TERM=os.getenv("TERM", "xterm-256color"),
            PYTHONPATH=str(root),
            PYTHONUTF8="1",
            DEEPSEEK_API_KEY="offline-fixture",
            PROMPT_TOOLKIT_NO_CPR="1",
        )
        subprocess.run(
            [
                sys.executable,
                str(root / "tests/test_terminal_acceptance.py"),
                "chat",
                "--provider",
                "deepseek",
                "--workspace",
                str(lab),
            ],
            cwd=lab,
            env=env,
            check=True,
        )
        requests = home / "requests"
        typed = requests.exists() and any(
            json.loads(line)[1]["input"][-1]["content"] == phrase
            for line in requests.read_text().splitlines()
        )
    checks = {
        "ime": "使用中文输入法完成候选选择",
        "focus": "切回窗口后光标位置正确",
        "font": "中文字形和回显完整",
        "resize": "宽窄窗口都保留草稿且无重叠",
    }
    observed = {k: input(f"{label}？[y/N] ").lower() == "y" for k, label in checks.items()}
    result = dict(
        terminal=os.getenv("TERM_PROGRAM"), os=platform.system(), exact_input=typed, observed=observed
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if typed and all(observed.values()) and result["terminal"] == "Apple_Terminal" else 1


if __name__ == "__main__":
    raise SystemExit(main())
