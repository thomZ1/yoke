"""Read Session.loop first. Providers return Responses-style messages and tool calls."""

import asyncio
import time
import uuid
from datetime import datetime

from . import handoffs, memory_dispatch, tasks
from .context import Context
from .discovery import Selection, search_output
from .instructions import experience_block, instructions
from .memory_flow import begin_memory, finish_memory, recall_memory
from .policy import Policy
from .protocol import final_text
from .tools import Stop, Tool, ToolError, close_call, dispatch, dump, is_observation, output, schema

__all__ = ["Session", "Stop", "Tool", "ToolError", "dump", "output", "schema"]


class Session:
    def __init__(
        self,
        config,
        model,
        tools,
        skills,
        emit,
        approve,
        *,
        external=(),
        now=None,
        monotonic=time.monotonic,
        verifier=None,
    ):
        self.conversation_id = uuid.uuid4().hex
        self.cfg, self.model, self.skills = config, model, skills
        self.emit, self.approve, self.external = emit, approve, external
        if not config.get("_child") and "audit" in getattr(model, "__dict__", {}):
            model.audit = lambda event, **data: emit(event, purpose="hosted", attempt=1, **data)
        self.now = now or (lambda: datetime.now(config["zone"]))
        self.tick, self.verifier = monotonic, verifier
        self.tools = [*tools, Tool("clock_now", "Current local time", schema(), "read", self.clock)]
        self.project = config.get("_project")
        self.usage = {}
        self._memory_query = ""
        self._in_turn = False
        self.experience_block = self.experience_anchor = None
        if self.project and not config.get("_child") and config.get("agents", {}).get("enabled", True):
            from .agents import parallel_tool

            self.tools.append(parallel_tool(self))
        self.results = None
        if config.get("context", {}).get("result_readback") and not config.get("_child"):
            from .results import Results

            self.results = Results(self)
            self.tools.append(self.results.reader)
        self.task = None
        self.policy = Policy(self)
        self.history = [self.instructions()]
        self.ids = set()
        self.unresolved = set()
        self.review = None
        self.loaded_tools = {}
        self.responses_route = getattr(model, "__dict__", {}).get("responses_route")
        self.native_compact_threshold = 0
        if self.responses_route and (config.get("model") or "").startswith("gpt-"):
            self.native_compact_threshold = config.get("context", {}).get("native_compact_threshold", 0)
        self.memory = Context(self)

    def instructions(self):
        return instructions(self)

    async def clock(self):
        dt = self.now()
        return dict(now=dt.isoformat(), timezone=str(dt.tzinfo), local_date=str(dt.date()))

    def context(self, data):
        self.history.append(dict(role="developer", content=dump(data)))
        self.emit("context.add")

    async def turn(self, text, *, submission=None):
        self.pending, self.uncertain = {}, set()
        self.emit("turn.start")
        self._in_turn = True
        try:
            async with asyncio.timeout(tasks.budget(self.task, self.cfg.get("turn_seconds", 1800))):
                answer = await self.loop(text, submission=submission)
            code = 4 if self.review else 0
        except Stop as stop:
            code, answer = stop.code, stop.reason
        except TimeoutError:
            code, answer = 5, "deadline"
        except (KeyboardInterrupt, asyncio.CancelledError):
            if self.policy.desktop:
                self.policy.desktop.revoke()
            code, answer = 130, "cancelled"
        except Exception as exc:
            code, answer = 4, type(exc).__name__
        finally:
            self._in_turn = False
            self.policy.end_turn()
        for cid, call in list(self.pending.items()):
            if call["type"] == "tool_search_call":
                self.history.append(search_output(call))
                self.pending.pop(cid)
                continue
            close_call(self, call, "unknown_effect" if cid in self.uncertain else "skipped", answer)
        if self.uncertain:
            self.unresolved.update(self.uncertain)
            self.uncertain.clear()
            answer += " — unresolved action, check before retry"
            self.review = None
        if code == 0:
            finish_memory(self, text)
        self.emit(
            "turn.end",
            code=code,
            answer=answer,
            status={
                0: "completed",
                2: "config",
                3: "blocked",
                4: "failed",
                5: "limit",
                130: "cancelled",
            }[code],
        )
        return code, answer

    async def loop(self, text, *, submission=None):
        """One user turn. Only a confirmed model response can schedule tool work."""
        start = last = self.tick()
        clock = await self.begin(text, submission=submission)
        check_action = memory_dispatch.action_guard(self)
        remaining = self.cfg.get("max_calls", 24)
        checked = False
        continuations = 0
        for step in range(1, self.cfg.get("max_steps", 16) + 1):
            self.check_time(start)
            current = await self.clock()
            if self.tick() - last >= 300 or any(
                current[k] != clock[k] for k in ("local_date", "timezone")
            ):
                self.context(current)
                last, clock = self.tick(), current

            await self.catalog()
            if step > 1:
                check_action()
            sent = time.monotonic()
            items, selection = await self.memory.request(step=step)
            self.emit("model.response", step=step, duration=time.monotonic() - sent, items=len(items))
            self.check_time(start)
            calls = self.record(items, selection)
            progress = sum(item.get("phase") == "commentary" for item in items)
            if progress:
                self.emit("model.commentary", count=progress)
            if calls:
                remaining -= len(calls)
                if remaining < 0:
                    raise Stop(5, "call_limit")
                await self.run_tools(calls, selection, check_action)
                continue

            compacted = any(item.get("type") == "compaction" for item in items)
            if (progress or compacted) and not final_text(items):
                if continuations >= 2:
                    raise Stop(4, "incomplete_response")
                continuations += 1
                self.context(
                    {
                        "continue": "Finish the task or provide a final answer. Do not repeat completed actions."
                    }
                )
                continue
            answer = self.finish(items, checked)
            if answer:
                return answer
            checked = True
        raise Stop(5, "step_limit")

    def recalled_block(self, *, required=()):
        project, query = self.project, self._memory_query
        tree = None
        if self.cfg.get("_child"):
            project, query = self.cfg.get("_verified_memory", (None, ""))
            tree = self.cfg["workspace"]
        if project and (project.recall_enabled or getattr(self, "_selection", None)):
            return experience_block(recall_memory(self, project, query, tree=tree, required=required))

    def refresh_memory(self):
        self.history[0] = self.instructions()
        try:
            block = self.recalled_block()
        except handoffs.Unavailable as error:
            # Previews can omit an invalid target. Live turns must stop before dispatch.
            self.experience_block = self.experience_anchor = None
            if self._in_turn:
                raise Stop(3, str(error)) from error
            return
        if block != self.experience_block:
            self.experience_anchor = None
            self.experience_block = block

    async def begin(self, text, *, submission=None):
        self._memory_query = text
        begin_memory(self, text, submission)
        self.refresh_memory()
        clock = await self.clock()
        self.context(dict(clock, cwd=str(self.cfg["workspace"])))
        if self.experience_block and self.experience_anchor is None:
            self.experience_anchor = self.history[-1]
        if self.verifier:
            self.verifier.reset(clock["local_date"])
        if skill := self.cfg.get("skill"):
            if "skills" in self.policy.disabled_plugins:
                raise Stop(3, "Explicit skill disabled by tool policy")
            self.history.append(
                dict(role="user", content=dump(self.skills.load(skill)), _yoke_skill=True)
            )
        self.history.append(dict(role="user", content=text))
        return clock

    def check_time(self, start):
        if self.tick() - start >= self.cfg.get("turn_seconds", 1800):
            raise Stop(5, "deadline")

    async def catalog(self):
        if hasattr(self.external, "refresh"):
            await self.external.refresh()
        return self.visible_table()

    def visible_table(self):
        tools = self.policy.visible_tools()
        if self.task and not self.unresolved and self.policy.sandbox != "strict":
            tools.append(tasks.task_step(self))
        table = {t.name: t for t in tools}
        if len(table) != len(tools):
            raise Stop(2, "duplicate tool")
        if self.review:
            return {name: t for name, t in table.items() if is_observation(t)}
        return table

    def request_specs(self, table=None, *, history=None):
        return Selection(self, self.visible_table() if table is None else table, history).specs()

    def record(self, items, selection):
        """Validate the entire batch before mutating history or executing any call."""
        calls = [item for item in items if item["type"] in ("function_call", "tool_search_call")]
        ids = [call.get("call_id") for call in calls]
        if (
            not all(isinstance(i, str) and i.strip() for i in ids)
            or len(set(ids)) != len(ids)
            or self.ids.intersection(ids)
        ):
            raise Stop(4, "invalid_call_id")
        for call in calls:
            if call["type"] == "tool_search_call":
                args = call.get("arguments")
                if (
                    selection.mode != "native"
                    or call.get("execution") != "client"
                    or not isinstance(args, dict)
                    or set(args) != {"query"}
                    or not isinstance(args["query"], str)
                ):
                    raise Stop(4, "invalid_search")
            elif not isinstance(call.get("name"), str):
                raise Stop(4, "invalid_name")
        self.ids.update(ids)
        self.history.extend(items)
        self.pending = dict(zip(ids, calls))
        return calls

    async def run_tools(self, calls, selection, check_action):
        # An input changes the observed state. Request another observation before more input.
        failed = acted = False
        for call in calls:
            if self.task:
                if not self.task["remaining"]:
                    raise Stop(5, "task_call_limit")
                self.task["remaining"] -= 1
            table = selection.table
            if call["type"] == "tool_search_call":
                await self.catalog()
                check_action()
                self.history.append(selection.native(call))
                self.pending.pop(call["call_id"])
                self.memory.save()
                continue
            tool = table.get(call["name"])
            if tool and (tool.source.startswith("mcp:") or tool.name == "search_tools"):
                live = await self.catalog()
                # Policy denials still go through dispatch for their normal audit trail.
                if (
                    tool.source.startswith("mcp:")
                    and self.policy.allows(tool)
                    and live.get(tool.name) is not tool
                ):
                    raise Stop(3, "stale_tool")
            action = tool is not None and tool.effect == "input" and tool.name != "desktop_request"
            ok = await dispatch(self, call, table, failed or (acted and action), check_action)
            if self.memory.snapshot:
                self.memory.checkpoint(call["name"])
                if ok and call["name"] == "task_step" and self.task and self.project:
                    self.project.learning.sync_named(
                        self.task, capture=self._capture, snapshot=self.memory.snapshot
                    )
            failed |= not ok
            acted |= action

    def finish(self, items, checked):
        answer = final_text(items)
        if not answer:
            raise Stop(4, "empty_answer")
        if not self.verifier:
            return answer
        if verified := self.verifier.finish():
            return verified
        if checked:
            raise Stop(4, self.verifier.failure())
        self.context({"verification_required": "Missing evidence. Verify results before finishing."})
