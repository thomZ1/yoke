"""Optional signed macOS window helper. No system permission prompts during discovery."""

import asyncio
import base64
import hashlib
import json
import os
import platform
import plistlib
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .tools import Tool, ToolError, schema

_HOME = Path.home() / ".config/yoke"
APP = _HOME / "YokeControl2.app"
_PAIR = _HOME / "keys" / "mac-control-v2"
_BUILTINS = {
    "Calculator": "/System/Applications/Calculator.app",
    "TextEdit": "/System/Applications/TextEdit.app",
    "Finder": "/System/Library/CoreServices/Finder.app",
    "System Settings": "/System/Applications/System Settings.app",
}


def build():
    """Build once. Replacing a signed binary can require new system approvals."""
    _HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    _PAIR.parent.mkdir(mode=0o700, exist_ok=True)
    for folder in (_HOME, _PAIR.parent):
        if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o022:
            raise ValueError("Unsafe helper configuration directory")
    if APP.exists() or APP.is_symlink() or _PAIR.exists() or _PAIR.is_symlink():
        raise ValueError("Existing helper or pairing key. Move both aside before rebuilding.")
    token = secrets.token_hex(32)
    with tempfile.TemporaryDirectory(dir=_HOME) as folder:
        app = Path(folder) / APP.name
        contents = app / "Contents"
        executable = contents / "MacOS" / "YokeControl"
        executable.parent.mkdir(parents=True)
        info = dict(
            CFBundleIdentifier="local.yoke.control.v2",
            CFBundleName="YokeControl2",
            CFBundleExecutable=executable.name,
            CFBundlePackageType="APPL",
            LSUIElement=True,
            CFBundleVersion="2",
            LSMinimumSystemVersion="14.0",
            YokePairingHash=base64.b64encode(hashlib.sha256(token.encode()).digest()).decode(),
        )
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(
            [
                "/usr/bin/swiftc",
                "-parse-as-library",
                "-target",
                f"{platform.machine()}-apple-macos14.0",
                str(Path(__file__).with_name("YokeControl.swift")),
                "-o",
                str(executable),
            ],
            check=True,
        )
        subprocess.run(
            ["/usr/bin/codesign", "--sign", "-", "--options", "runtime", str(app)], check=True
        )
        with os.fdopen(os.open(_PAIR, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "w") as f:
            f.write(token)
        app.rename(APP)
    return {"app": str(APP)}


def rpc(request):
    if (
        not APP.is_dir()
        or APP.is_symlink()
        or _PAIR.is_symlink()
        or not _PAIR.is_file()
        or _PAIR.stat().st_mode & 0o077
    ):
        raise ToolError("denied", "Build YokeControl with python -m yoke.mac_native build")
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "in"
        dest = Path(folder) / "out"
        src.write_text(json.dumps(dict(request, token=_PAIR.read_text())))
        dest.touch()
        try:
            proc = subprocess.run(
                [
                    "/usr/bin/open",
                    "-n",
                    "-g",
                    "-W",
                    "--stdin",
                    str(src),
                    "--stdout",
                    str(dest),
                    str(APP),
                ],
                check=False,
                timeout=60 if request["op"].startswith("request-") else 12,
                capture_output=True,
            )
            # A short-lived helper may exit before open -W subscribes to kevent.
            # Consume its complete reply without ever replaying a submitted action.
            if proc.returncode and b"kevent() failed: No such process" not in proc.stderr:
                proc.check_returncode()
            value = json.loads(dest.read_bytes())
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            if request["op"].startswith("request-"):
                raise ToolError(
                    "desktop_unavailable",
                    f"Check {APP} in Privacy & Security, then rerun status ({type(exc).__name__}).",
                ) from exc
            kind = "unknown_effect" if request["op"] in ("act", "launch") else "desktop_unavailable"
            raise ToolError(
                kind, "YokeControl failed. Check helper status before retrying.", True
            ) from exc
    if error := value.get("error"):
        if error == "stale_frame":
            raise ToolError(
                error,
                "Window changed before input. List windows and observe again with visual=false. "
                "Verify the target and result before requesting a new action.",
            )
        raise ToolError(error, "Check YokeControl permissions and the action arguments.")
    return value


def status():
    """Return diagnostics from the signed app, independent of terminal permissions."""
    try:
        return rpc({"op": "status"})
    except (ToolError, OSError) as exc:
        return {"error": str(exc)}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("build", "status", "request-ax", "request-screen"):
        sys.exit("python -m yoke.mac_native build|status|request-ax|request-screen")
    try:
        print(json.dumps(build() if sys.argv[1] == "build" else rpc({"op": sys.argv[1]})))
    except (ToolError, ValueError, OSError) as exc:
        sys.exit(str(exc))


_ACTIONS = (
    "focus",
    "press",
    "fill",
    "key",
    "type",
    "click",
    "right_click",
    "double_click",
    "drag",
    "scroll",
)
_POINTER = {"click", "right_click", "double_click", "drag", "scroll"}


def _apps(config):
    choices = config.get("apps", list(_BUILTINS))
    if not isinstance(choices, list) or not choices:
        raise ValueError(
            "computer.apps requires a list of trusted application names or absolute .app paths"
        )
    result = {}
    for item in choices:
        if not isinstance(item, str) or not item.isprintable():
            raise ValueError("Invalid app name")
        path = Path(_BUILTINS.get(item, item))
        if not path.is_absolute() or path.suffix != ".app" or ".." in path.parts:
            raise ValueError("Use a known app name or an absolute .app path")
        if path.stem in result:
            raise ValueError("Ambiguous app name")
        result[path.stem] = str(path)
    return result


def native_tools(config, vision, grants=None):
    """Expose only trusted bundle paths. Each observation replaces all earlier references."""
    if config.get("enabled") is not True or config.get("native") is not True:
        raise ValueError("Enable computer.native explicitly")
    paths = _apps(config)
    private = config.get("title_only", [])
    if not isinstance(private, list) or not all(isinstance(n, str) and n in paths for n in private):
        raise ValueError("computer.title_only must contain allowed app names")
    frame = None
    pending = None

    def request(app, op):
        if app not in paths:
            raise ToolError("denied", "Application outside computer.apps")
        return dict(op=op, path=paths[app])

    async def apps():
        running = (await asyncio.to_thread(rpc, dict(op="apps", paths=list(paths.values()))))["running"]
        return dict(
            apps=[dict(name=k, running=v in running) for k, v in paths.items()],
            helper_permissions=await asyncio.to_thread(status),
        )

    def single(op, description, effect):
        def target(app):
            return request(app, op)["path"]

        async def handle(app):
            nonlocal frame
            if op == "launch":
                frame = None
            try:
                return await asyncio.to_thread(rpc, request(app, op))
            except ToolError as exc:
                if op != "windows" or exc.code != "stale_frame":
                    raise
                raise ToolError(
                    "app_unavailable",
                    "No unique running app. Check computer_apps for status and permissions. "
                    "Do not repeat window listing until the application is available.",
                ) from exc

        params = schema(app=str)
        params["properties"]["app"]["description"] = "Allowed: " + ", ".join(paths)
        return Tool("computer_" + op, description, params, effect, handle, prepare=target)

    def observe_target(app, window_id, visual):
        nonlocal pending
        pending = None
        info = request(app, "windows")
        if visual and (not vision or app in private):
            raise ToolError("denied", "Use visual=false for this model")
        windows = rpc(info)
        if not any(w["window_id"] == window_id for w in windows["windows"]):
            raise ToolError("stale_frame", "List windows again")
        pending = dict(info, op="observe", pid=windows["pid"], window_id=window_id, visual=visual)
        return observation_key(pending)

    def observation_key(req):
        return json.dumps(req, ensure_ascii=False, sort_keys=True)

    async def observe(app, window_id, visual):
        nonlocal frame, pending
        frame = None
        req, pending = pending, None
        if (
            not req
            or req["path"] != request(app, "observe")["path"]
            or req["window_id"] != window_id
            or req["visual"] != visual
        ):
            raise ToolError("denied", "Missing observation approval")
        return await capture(req, app)

    async def capture(req, app, grant=None):
        nonlocal frame
        # macOS can briefly hide an AX window during activation. Retry reads
        # only, keeping the exact approved PID, window and observation mode.
        try:
            data = await asyncio.to_thread(rpc, req)
        except ToolError as exc:
            if exc.code != "stale_frame":
                raise
            await asyncio.sleep(0.25)
            if grant and grant not in grants:
                raise ToolError("denied", "Observation revoked")
            data = await asyncio.to_thread(rpc, req)
        if (data.get("pid"), data.get("window_id")) != (req["pid"], req["window_id"]):
            raise ToolError("stale_frame", "Window changed")
        # Optional title-only views keep private sidebar entries out of model context.
        data.pop("documentID", None)
        controls = data["controls"]
        if app in private:
            controls[:] = [c for c in controls if c.get("role") == "AXWindow"]
            data["partial"] = True
            data["visibility"] = "Title only. Screenshots are disabled. Use visual=false."
        if req["path"] == _BUILTINS["System Settings"]:
            data["helper_permissions"] = await asyncio.to_thread(status)
            data["read_only"] = True
        while controls and len(json.dumps(controls, ensure_ascii=False).encode()) > 6900:
            controls.pop()
            data["partial"] = True
        frame_id = secrets.token_hex(12)
        frame = (
            frame_id,
            time.monotonic(),
            dict(req, stamp=data.pop("stamp")),
            controls,
        )
        return dict(data, frame_id=frame_id, app=app)

    def target(frame_id, action, ref, text, x, y, end_x, end_y):
        if not frame or frame[0] != frame_id or time.monotonic() - frame[1] > 90:
            raise ToolError("stale_frame", "Observe this window again")
        _, _, req, controls = frame
        if req["path"] == _BUILTINS["System Settings"]:
            raise ToolError("denied", "System Settings is read-only")
        if action not in _ACTIONS:
            raise ToolError("denied", "Unknown action")
        if action in ("fill", "press") and not any(c["ref"] == ref and c.get(action) for c in controls):
            raise ToolError("stale_frame", "Observe and choose an actionable control")
        if not 0 <= ref <= 60 or any(abs(v) > 10000 for v in (x, y, end_x, end_y)):
            raise ToolError("denied", "Control or coordinate outside limits")
        if action in ("key", "type") and ref:
            raise ToolError(
                "denied",
                "Keyboard actions target the focused field. Use ref=0 or fill a specific control.",
            )
        if action in _POINTER and not req["visual"]:
            raise ToolError("denied", "Mouse input requires an approved visual frame")
        if action in ("key", "type", "fill") and not (0 < len(text) <= 500 and text.isprintable()):
            raise ToolError("denied", "Use 1–500 printable characters")
        label = (
            next(
                (
                    json.dumps(c.get("label", ""), ensure_ascii=False)
                    for c in controls
                    if c["ref"] == ref
                ),
                "",
            )
            if action in ("fill", "press")
            else ""
        )
        focus_note = " · restore foreground" if action in _POINTER | {"key", "type"} else ""
        return f"{req['path']} pid={req['pid']} window={req['window_id']} {action} {label} · may change app data{focus_note}"

    async def act(**args):
        nonlocal frame
        target(**args)
        _, _, req, _ = frame
        frame = None
        restore = args["action"] in _POINTER | {"key", "type"}
        response = await asyncio.to_thread(rpc, dict(req, op="act", restore=restore, **args))
        req.pop("stamp")
        # A post-observation is a separate read, never a replay of a submitted action.
        grant = ("observe", observation_key(req))
        if (
            response.get("submitted")
            and response.get("window_open") is True
            and grants
            and grant in grants
        ):
            try:
                # Let the rename field or edited-document title settle.
                if args["action"] in ("key", "fill", "type"):
                    await asyncio.sleep(0.6)
                if grant not in grants:
                    raise ToolError("denied", "Observation revoked")
                fresh = await capture(req, Path(req["path"]).stem, grant)
                if grant in grants:
                    return dict(response, **fresh, verify="Check the new frame before continuing.")
                frame = None
            except Exception:
                frame = None
            return dict(
                response,
                verify="Submitted but verification failed. Observe again before continuing. Do not repeat input.",
            )
        return dict(
            response,
            verify="Observe again before claiming success. If closed, list windows and recover.",
        )

    observation = "Use visual=false for AX and keys. Use visual=true only for pixels."
    if private:
        observation += " Screenshots forbidden for: " + ", ".join(private) + "."
    arguments = schema(frame_id=str, action=str, ref=int, text=str, x=int, y=int, end_x=int, end_y=int)
    arguments["properties"]["action"]["enum"] = list(_ACTIONS)
    return [
        Tool(
            "computer_apps",
            "Check helper permissions and allowed apps without opening System Settings.",
            schema(),
            "screen",
            apps,
        ),
        single("launch", "Launch or activate an approved app.", "input"),
        single(
            "windows", "List visible window IDs for this app. Use again after window changes.", "screen"
        ),
        Tool(
            "computer_window_observe",
            observation,
            schema(app=str, window_id=int, visual=bool),
            "screen",
            observe,
            prepare=observe_target,
        ),
        Tool(
            "computer_window_act",
            "One action on a fresh frame. press/fill use ref. type/fill/key use text (e.g. cmd+s, cmd+shift+n, return). Key/type/mouse restore the approved window focus. Prefer visual=false for keyboard and AX. Visual x,y are image pixels. Drag to end_x,end_y. Scroll end_y pixels (+up). Unused numbers=0, text=''. Verify using returned fresh frame_id if present, otherwise observe again.",
            arguments,
            "input",
            act,
            prepare=target,
        ),
    ]


if __name__ == "__main__":
    main()
