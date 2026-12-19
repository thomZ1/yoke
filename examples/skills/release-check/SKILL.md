---
name: release-check
description: 检查项目的官方稳定版本、对比登记版本，或查阅发布草稿字段顺序及保存流程。支持只读查询草稿格式。
---
Use the turn's local date. Read project.json, then call mcp__inventory__get_version with the project.
Use web_search and web_fetch to check the official page. Find a stable version and its timestamp,
not a preview or a search snippet. Stop if the evidence is missing. Format the draft exactly as
YYYY-MM-DD | <project> | <registered> | <stable> | <source_url>
When explicitly asked to save a draft, observe DraftPad, click field, type the line, click save,
click reopen and observe again. Use one action per step and the latest frame_id. Never publish.
