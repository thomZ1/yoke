import os
import subprocess
import sys

import pytest

from yoke import sandbox
from yoke.install import install_tool
from yoke.tools import ToolError


@pytest.mark.parametrize(
    "pin", ["pkg", "wheel>=1", "-i xxx", "a==1; echo bad", "pkg==https://x", "pkg==1.*", "pkg==1\n"]
)
def test_requirement_rejected(tmp_path, pin):
    with pytest.raises(ToolError, match="exact"):
        install_tool(tmp_path, 10).prepare(pin)


@pytest.mark.skipif(
    not sandbox.available() or os.getenv("YOKE_INSTALL_TEST") != "1",
    reason="requires explicit PyPI and Seatbelt opt-in",
)
async def test_real_wheel(tmp_path):
    from yoke.runner import run

    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp_path / ".venv")], check=True)
    (tmp_path / "pip.py").write_text("raise RuntimeError('must not import project pip')")
    result = await install_tool(tmp_path, 120).handler("colorama==0.4.6")
    print(result)
    assert result["exit_code"] == 0, result
    result = await run(tmp_path, "python -I -c 'import colorama;print(colorama.__version__)'")
    assert result["stdout"].strip() == "0.4.6", result
