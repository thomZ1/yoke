"""Build an isolated AppKit target. No control API or access to its view hierarchy."""

import plistlib
import select
import subprocess
import uuid
from contextlib import contextmanager
from pathlib import Path


def build(directory):
    app = directory.resolve() / "DraftPad.app"
    contents = app / "Contents"
    executable = contents / "MacOS" / "DraftPad"
    executable.parent.mkdir(parents=True)
    info = dict(
        CFBundleIdentifier=f"local.yoke.draftpad.{uuid.uuid4().hex}",
        CFBundleExecutable="DraftPad",
        CFBundleName="DraftPad",
        CFBundlePackageType="APPL",
    )
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    source = Path(__file__).with_name("DraftPad.swift")
    subprocess.run(["swiftc", str(source), "-o", str(executable)], check=True)
    subprocess.run(["codesign", "--sign", "-", str(app)], check=True)
    return app


@contextmanager
def draftpad(directory):
    app = build(directory)
    with subprocess.Popen(
        [app / "Contents/MacOS/DraftPad"], cwd=directory, stdout=subprocess.PIPE
    ) as child:
        try:
            if not select.select([child.stdout], [], [], 12)[0] or child.stdout.readline() != b"ready\n":
                raise RuntimeError("DraftPad did not start")
            yield app
        finally:
            child.terminate()
            try:
                child.wait(3)
            except subprocess.TimeoutExpired:
                child.kill()
