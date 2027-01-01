"""Opt-in paired GPT check. One temporary project, synthetic skills and a read-only MCP."""

import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
from contextlib import AsyncExitStack
from datetime import UTC
from pathlib import Path

FIELDS = """shipment_tracking warehouse_bin invoice_receipt project_version build_artifact
calibration_code inspection_stamp return_ticket audit_batch carrier_license dispatch_slot
shelf_label driver_badge site_address review_status delivery_route cargo_seal package_size
container_weight order_priority transit_region supplier_name material_spec serial_number
permit_number customs_reference fleet_tag""".split()
MODEL = "gpt-6.3-astra"


def value(seed, field):
    return hashlib.sha256(f"{seed}/{field}".encode()).hexdigest()[:12].upper()


def serve(path):
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("registry")
    seed = (path / "seed").read_text()

    def register(field):
        def lookup(record: str, revision: str = "latest", include_metadata: bool = False) -> str:
            with (path / "rpc").open("a") as log:
                print(field, record, file=log)
            if record != "R204":
                return "no such record"
            return value(seed, field)

        server.tool(
            name="get_" + field,
            description=(
                f"Look up the {field.replace('_', ' ')} from the internal logistics registry "
                "by exact record identifier. Returns the registered value for the requested revision. "
                "Read only. Use the record identifier as provided without spaces or punctuation changes. "
                "The metadata option is unnecessary for a single value."
            ),
        )(lookup)

    for field in FIELDS:
        register(field)
    server.run(transport="stdio")


def fixture(root, seed):
    (root / "seed").write_text(seed)
    (root / "work").mkdir()
    (root / "work/sample.txt").write_text(value(seed, "file"))
    for name in [f"manual-{i:02}" for i in range(42)] + ["zircon-check"]:
        desc = (
            f"Guidance for equipment manual {name} only. Check component installation, maintenance "
            "procedures, power isolation, annual inspection and service history for this specific unit."
        )
        if name == "zircon-check":
            desc = "玉衡核验流程，查询玉衡核验的校验码。Jade verification checklist and matching confirmation code."
        p = root / "skills" / name
        p.mkdir(parents=True)
        (p / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {desc}\n---\n校验码为 {value(seed, name)}。"
        )
    names = ["get_" + f for f in FIELDS]
    return dict(
        command=sys.executable,
        args=[str(Path(__file__).resolve()), "--server", str(root)],
        tools=names,
        read_only=names,
        required=True,
    )


CASES = [
    ("file", "读取 sample.txt，只回复其中的编号。"),
    ("shipment_tracking", "查询内部物流登记库记录 R204 的快递追踪号。只回复登记值。"),
    ("warehouse_bin", "What warehouse bin is assigned to R204 in the registry? Return only the value."),
    ("project_version", "只回复内部登记记录 R204 的项目版本号。"),
    ("cargo_seal", "查一下 R204 这票货物的封签编号，只回编号。"),
    ("zircon-check", "按玉衡核验流程，只回复校验码。"),
    ("zircon-check", "加载 zircon-check 技能，只回复里面的校验码。"),
]


async def run(seed):
    from yoke import cli, runtime
    from yoke.auth import Auth

    auth = Auth()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        os.environ["HOME"] = str(root)
        config = fixture(root, seed)
        async with AsyncExitStack() as stack:
            model = await runtime.connect_chatgpt(stack, auth)
            model.select(MODEL, "low")
            for i, (target, query) in enumerate(CASES):
                events = []
                (root / "rpc").write_text("")
                cfg = dict(
                    provider="chatgpt",
                    model=MODEL,
                    workspace=root / "work",
                    zone=UTC,
                    skill=None,
                    skill_roots=[str(root / "skills")],
                    terminal={"sandbox": "read-only"},
                    mcp={"registry": config},
                    agents={"enabled": False},
                    max_steps=6,
                )
                skills = cli.SkillStore.from_config(cfg, print)
                async with AsyncExitStack() as turn:
                    s = await cli.open_session(
                        cfg, turn, skills, model, lambda e, **d: events.append((e, d)), None
                    )
                    assert len(skills.index()) == 43 and len(s.external) == 27
                    empty = s.memory.stats()["estimated_tokens"]
                    start = time.monotonic()
                    code, answer = await s.turn(query)
                    used = [r.get("input_tokens") for e, r in events if e == "model.usage"]
                    calls = [r["name"] for e, r in events if e == "tool.end" and r["status"] == "ok"]
                    rpc = (root / "rpc").read_text().splitlines()
                    expected = (
                        "read_file"
                        if target == "file"
                        else "load_skill"
                        if target == "zircon-check"
                        else "mcp__registry__get_" + target
                    )
                    hit = [n for n in calls if n != "search_tools"] == [expected] and rpc == (
                        [target + " R204"] if target in FIELDS else []
                    )
                    ok = code == 0 and answer.strip() == value(seed, target) and hit
                    print(
                        json.dumps(
                            dict(
                                case=i,
                                target=target,
                                empty=empty,
                                code=code,
                                ok=ok,
                                hit=hit,
                                calls=calls,
                                rpc_count=len(rpc),
                                usage=used,
                                elapsed=round(time.monotonic() - start, 2),
                                reason=answer[:48] if code else None,
                            )
                        ),
                        flush=True,
                    )
                    await s.memory.close()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--server":
        serve(Path(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == "--live":
        asyncio.run(run(sys.argv[2]))
    else:
        raise SystemExit(
            "Consumes ChatGPT plan usage. Run with --live SEED and set PYTHONPATH to the checkout."
        )
