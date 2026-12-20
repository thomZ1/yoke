"""An approved, no-clobber rename for a new empty folder in a Finder workspace."""

import asyncio
import ctypes
import os
import time
from pathlib import Path

from .local import _directory, _identity
from .tools import Tool, ToolError, schema


def _rename(fd, old, new):
    # Darwin sys/stdio.h: RENAME_EXCL fails atomically if the destination exists.
    rename = ctypes.CDLL(None, use_errno=True).renameatx_np
    if rename(fd, os.fsencode(old), fd, os.fsencode(new), 0x04):
        raise ToolError("denied", "Rename refused. Check the folder and destination.")


class NewFolder:
    opened = None
    approved = None

    def __init__(self, root):
        self.root = root

    def remember(self, directory):
        parts = Path(directory).relative_to(self.root).parts
        with _directory(self.root, parts) as fd:
            self.opened = (parts, _identity(os.fstat(fd)), set(os.listdir(fd)), time.time())

    def inspect(self, name, commit=False):
        if (
            not self.opened
            or not name
            or not name.isprintable()
            or name.startswith(".")
            or "/" in name
            or ":" in name
        ):
            raise ToolError("denied", "Open a workspace folder in Finder first. Use a visible basename.")
        parts, identity, previous, opened_at = self.opened
        try:
            with _directory(self.root, parts) as fd:
                current = set(os.listdir(fd))
                added = [item for item in current - previous if not item.startswith(".")]
                if _identity(os.fstat(fd)) != identity or len(added) != 1 or name in current:
                    raise ToolError("denied", "Need one new folder and an unused name. Check Finder.")
                old = added[0]
                with _directory(self.root, (*parts, old)) as child:
                    st = os.fstat(child)
                    if not old.isprintable() or os.listdir(child) or st.st_birthtime < opened_at:
                        raise ToolError("denied", "Choose only a newly created empty folder")
                    target = dict(
                        directory=str(self.root.joinpath(*parts)),
                        source=old,
                        destination=name,
                        revision=[st.st_dev, st.st_ino, st.st_ctime_ns],
                    )
                    if not commit:
                        self.approved = target
                        return target
                    if self.approved != target or not os.path.samestat(
                        st, os.stat(old, dir_fd=fd, follow_symlinks=False)
                    ):
                        raise ToolError("denied", "Folder changed after approval")
                    self.opened = self.approved = None
                    _rename(fd, old, name)
                    if not os.path.samestat(st, os.stat(name, dir_fd=fd, follow_symlinks=False)):
                        raise ToolError("unknown_effect", "Verify the result in Finder")
                    return target
        except OSError as exc:
            code = "unknown_effect" if commit and not self.opened else "denied"
            raise ToolError(code, "Cannot verify folder identity. Check Finder.") from exc

    async def apply(self, name):
        from AppKit import NSWorkspace

        if not self.approved or self.approved["destination"] != name:
            raise ToolError("denied", "Missing approved folder")
        parent = Path(self.approved["directory"])
        reveal = NSWorkspace.sharedWorkspace().selectFile_inFileViewerRootedAtPath_
        # Finish Finder's inline editor before changing the underlying name.
        reveal(str(parent / self.approved["source"]), "")
        await asyncio.sleep(0.6)
        target = self.inspect(name, commit=True)
        destination = parent / name
        revealed = reveal(str(destination), "")
        await asyncio.sleep(1)
        state = destination.lstat()
        if [state.st_dev, state.st_ino] != target["revision"][:2]:
            raise ToolError("unknown_effect", "Folder changed in Finder. Verify manually.")
        return dict(renamed=True, name=name, revealed=bool(revealed))

    def tool(self):
        return Tool(
            "computer_name_new_folder",
            "After computer_open_item on Finder and one cmd+shift+n, use this instead of typing. "
            "Rename the sole new empty workspace folder via macOS filesystem, verify identity and reveal in Finder. Never overwrite.",
            schema(name=str),
            "write",
            self.apply,
            prepare=self.inspect,
        )
