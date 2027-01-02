"""Render session events in the full-screen terminal."""

import time

from .events import UNVERIFIED_EVIDENCE
from .retry import accumulate_usage

STATUS = {
    "completed": "完成",
    "cancelled": "已中断",
    "failed": "失败",
    "blocked": "已阻止",
    "config": "检查配置",
    "limit": "达到上限",
}


def dispatch_event(ui, row):
    """Only show confirmed events. Don't copy tool payloads into the transcript."""
    from . import view

    kind = row["type"]
    if kind == "model.request":
        ui.state["step"] = row["step"]
        ui.progress("正在请求模型 · " + ui.state["model"])
    elif kind == "model.usage":
        if getattr(ui, "session", None):
            accumulate_usage(ui.session.usage, row)
    elif kind == "model.commentary":
        ui.progress("已收到进度 · 等待最终结果")
    elif kind == "memory.learned" and row["ids"]:
        ui.note("已自动记住 " + " ".join(f"#{n}" for n in row["ids"]) + " · /memory list")
    elif kind == "memory.learning" and row["status"] in ("skipped", "unavailable"):
        if row.get("reason") == "project_store":
            ui.note("项目记忆写入失败，未尝试写入共享偏好 · /memory list 核对")
        elif row.get("reason") == "personal_store":
            ui.note("项目库已提交，共享偏好写入失败 · /memory list 核对后可重新声明")
        elif row.get("reason") == "sharing_changed":
            ui.note("项目库已提交，范围或共享设置变化，未写入共享偏好")
        elif row.get("reason") == "queue_full":
            ui.note("提炼队列已满，最早的待提炼内容已跳过 · /memory learn 查看")
        elif row.get("reason") == "unverified_evidence":
            ui.note(UNVERIFIED_EVIDENCE)
        else:
            ui.note("自动学习未完成，当前对话可继续 · /memory learn 查看")
    elif kind == "memory.candidate":
        ui.note("已记录偏好候选，/memory list 查看" if row["status"] == "recorded" else "偏好候选未保存")
    elif kind == "model.retry":
        ui.note(f"请求失败 {row['reason']} · 第 {row['attempt']} 次尝试 · {row['model']}")
    elif kind == "model.response":
        ui.progress("正在处理模型响应")
    elif kind == "worktree.verify":
        outcome = "通过" if row["passed"] else "失败"
        ui.note(f"隔离测试 · 第 {row['attempt']} 次 · {outcome}")
    elif kind == "memory.recall":
        ui.note("已召回项目经验 " + " ".join(f"#{n}" for n in row["ids"]))
    elif kind in ("agent.start", "agent.end"):
        status = "开始" if kind == "agent.start" else "结束"
        role = row.get("role", "")
        ui.note(f"子任务 {row['agent']} · {status}" + (f" · {role}" if role else ""))
        ui.progress("并行分析中" if role else "隔离开发与审查")
    elif kind == "tool.request":
        ui.progress("正在检查权限 · " + row["name"])
    elif kind == "tool.start":
        task = f"{row['app']} · 第 {row['action']} 次 · " if "action" in row else ""
        ui.progress("正在执行 · " + task + row["name"])
        if ui.state["detail"]:
            ui.note(f"{row['name']}  ·  {row['source']}", "tool")
    elif kind == "tool.reviewed":
        ui.note("窗口观察已核实预期结果", "ok")
    elif kind == "tool.end" and row["status"] == "awaiting_review":
        ui.note(f"{row['name']}  ·  已发送，等待观察核实")
        ui.progress("等待窗口核验")
    elif kind == "tool.end":
        ok = row["status"] == "ok"
        suffix = f"完成 {row['duration']:.2f}s" if ok else row["status"]
        if "exit_code" in row:
            stopped = row["name"] == "process_stop" and row.get("process_status") == "stopped"
            ok = ok and (stopped or row["exit_code"] == 0)
            suffix = f"退出码 {row['exit_code']} · {row['duration']:.2f}s"
            if ok and stopped:
                suffix = "已按请求停止 · " + suffix
        ui.note(f"{row['name']}  ·  {suffix}", "ok" if ok else "error")
    elif kind == "context.compact":
        ui.note(f"压缩上下文 · {row['before_bytes']:,} → {row['after_bytes']:,} B")
    elif kind == "context.limit":
        ui.note(f"必需上下文 {row['bytes']:,} B 超过限制 {row['limit_bytes']:,} B", "error")
    elif kind == "context.retry":
        ui.progress("上下文已缩减 · 正在重试")
    elif kind == "turn.end":
        if row["code"] == 0:
            ui.note(row["answer"], "assistant")
        elif row["answer"] != "denied":
            ui.warn(row["answer"])
        ui.progress(
            f"{STATUS.get(row['status'], row['status'])} · {row['step']} 步 · "
            f"{view.duration_text(time.monotonic() - ui.started)}"
        )
