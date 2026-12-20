import json

import pytest

from examples.verified_edit import run, scripted


@pytest.mark.parametrize("deny", [False, True])
async def test_verify_both_permission_outcomes(tmp_path, deny):
    assert await run(tmp_path, scripted, deny)


async def test_claiming_success_without_tools_fails(tmp_path):
    async def claim(history, specs):
        return [dict(type="message", content=[dict(type="output_text", text="完成")])]

    assert not await run(tmp_path, claim, False)
    assert not await run(tmp_path, claim, True)


async def test_successful_edit_with_wrong_value_fails(tmp_path):
    async def wrong_port(history, specs):
        items = await scripted(history, specs)
        for item in items:
            if item.get("name") == "edit_file":
                args = json.loads(item["arguments"])
                item["arguments"] = json.dumps(dict(args, new="port=9001"))
        return items

    assert not await run(tmp_path, wrong_port, False)
    assert (tmp_path / "app.ini").read_text().startswith("port=9001")
