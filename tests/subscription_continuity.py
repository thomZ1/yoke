"""Explicit, billable ChatGPT plan test. Run this file alone with pytest -s."""

import json
import os
import secrets
import sys
from pathlib import Path

import httpx
import pytest


def observe():
    """Compare the history prefix in memory. Never persist request bodies or auth."""
    from yoke.cli import main

    send = httpx.AsyncHTTPTransport.handle_async_request
    lines = httpx.Response.aiter_lines
    previous = []

    def record(**data):
        with open(os.environ["TRACE_PATH"], "a") as out:
            print(json.dumps(data), file=out)

    async def inspect(self, request):
        nonlocal previous
        if request.method == "POST" and request.url.path.endswith("/responses"):
            body = json.loads(request.content)
            history = body["input"]
            users = [x["content"] for x in history if x.get("role") == "user"]
            calls = [x["name"] for x in history if x.get("type") == "function_call"]
            results = [x["output"] for x in history if x.get("type") == "function_call_output"]
            record(
                model=body["model"],
                effort=body.get("reasoning", {}).get("effort"),
                users=len(users),
                continued=users[-1] == "继续",
                marked=os.environ["MARK"] in users[0],
                same=history[: len(previous)] == previous,
                history=len(history),
                calls=calls,
                outputs=len(results),
                evidence=any(os.environ["NONCE"] in x for x in results),
            )
            previous = history
        return await send(self, request)

    async def capture(self):
        async for line in lines(self):
            if line.startswith("data:") and "response.completed" in line:
                event = json.loads(line[5:])
                if event.get("type") == "response.completed":
                    r = event["response"]
                    record(
                        response=r.get("model"),
                        echo=(r.get("reasoning") or {}).get("effort"),
                        status=r.get("status"),
                    )
            yield line

    httpx.AsyncHTTPTransport.handle_async_request = inspect
    httpx.Response.aiter_lines = capture
    raise SystemExit(main())


@pytest.mark.live
def test_continuity(tmp_path):
    from test_terminal_acceptance import Terminal, rows

    lab = tmp_path / "project"
    (lab / "out").mkdir(parents=True)
    mark, nonce = secrets.token_hex(5), secrets.token_hex(5)
    (lab / "seed.txt").write_text(nonce)
    count = lab / "count.txt"
    count.write_text("0")
    final = lab / "out/final.txt"
    trace = tmp_path / "requests.jsonl"
    config = tmp_path / "subscription.toml"
    config.write_text(
        "inherit_codex_preferences=false\n[web]\nenabled=false\n[browser]\nenabled=false\n"
    )
    root = Path(__file__).resolve().parents[1]
    env = dict(
        os.environ,
        PYTHONPATH=str(root),
        TERM="xterm-256color",
        PROMPT_TOOLKIT_NO_CPR="1",
        TRACE_PATH=str(trace),
        MARK=mark,
        NONCE=nonce,
    )
    model = "gpt-6.3-astra"
    args = [
        sys.executable,
        __file__,
        "chat",
        "--config",
        str(config),
        "--provider",
        "chatgpt",
        "--model",
        model,
        "--effort",
        "low",
    ]
    t = Terminal(tmp_path, dict(args=args, cwd=lab, env=env))

    def turn(prompt, tool, target):
        t.send(prompt + "\r")
        screen = t.see("默认拒绝", 120)
        panel = screen.split("请求权限")[-1]
        assert target in panel and tool in panel
        t.decide("y")
        t.wait(lambda view: "默认拒绝" not in view, 8)
        view = t.see("完成 · [0-9]+ 步|默认拒绝|已阻止|达到上限", 150)
        assert "默认拒绝" not in view
        return view

    try:
        t.resize(136, 34)
        t.see("gpt-6.3-astra · low", 40)
        turn(
            f"这是同一会话两阶段任务。约束编号 {mark}。第一阶段只读一次 seed.txt 获得随机码，随后只改 count.txt 从 0 到 1 一次，"
            "回复「首段完成，待生成结果」，不要透露随机码或提前第二阶段。等我说继续，第二阶段不允许重读文件、不运行命令、不再改计数。"
            "只创建 out/final.txt，内容严格为约束编号加竖线再加之前工具读取的随机码，无换行，完成后复述约束编号和已完成步骤。",
            "edit_file",
            "count.txt",
        )
        assert count.read_text() == "1" and not final.exists()
        stamp = count.stat().st_mtime_ns
        t.send("/effort high\r")
        t.see("gpt-6.3-astra · high", 8)
        view = turn("继续", "write_file", "out/final.txt")
        assert count.stat().st_mtime_ns == stamp and count.read_text() == "1"
        assert final.read_text() == mark + "|" + nonce and mark in view.rsplit("继续", 1)[-1]
        assert (lab / "seed.txt").read_text() == nonce
        data = rows(trace)
        req = [x for x in data if "effort" in x]
        replies = [x for x in data if "echo" in x]
        print(data)
        assert all(x["same"] and x["marked"] and x["model"] == model for x in req)
        assert [x["effort"] for x in req] == ["low"] * 3 + ["high"] * 2
        assert (
            req[3]["continued"]
            and req[3]["evidence"]
            and req[3]["users"] == 2
            and req[3]["outputs"] == 2
        )
        assert req[-1]["calls"] == ["read_file", "edit_file", "write_file"]
        assert len(req) == len(replies)
        for request, reply in zip(req, replies):
            assert reply["echo"] in (None, request["effort"]) and reply["status"] == "completed"
        t.send("/exit\r")
        t.wait(lambda view: t.proc.poll() is not None, 8)
    finally:
        t.close()


if __name__ == "__main__":
    observe()
