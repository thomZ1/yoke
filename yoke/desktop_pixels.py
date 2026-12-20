"""Window-local pixel safety. No desktop-global pointer coordinates."""

import base64
import io

from .tools import ToolError


def _bounds(window):
    import Quartz

    (row,) = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, window)
    return tuple(row["kCGWindowBounds"][k] for k in ("X", "Y", "Width", "Height"))


def frame(image, window):
    from PIL import Image

    try:
        raw = base64.b64decode(image.split(",", 1)[1], validate=True)
        with Image.open(io.BytesIO(raw)) as pixels:
            return pixels.size, _bounds(window)
    except (OSError, ValueError, IndexError, KeyError):
        raise ToolError("stale_frame", "Cannot confirm screenshot dimensions") from None


def check_pixels(frame, window, args):
    """Compare both drag ends against the delivered image, not macOS points."""
    if not frame or _bounds(window) != frame[1]:
        raise ToolError("stale_frame", "Get a fresh screenshot after moving or resizing the window")
    for prefix in ("", "from_", "to_"):
        x, y = prefix + "x", prefix + "y"
        if x in args or y in args:
            if not (0 <= args.get(x, -1) < frame[0][0] and 0 <= args.get(y, -1) < frame[0][1]):
                raise ToolError("denied", "Use pixel coordinates inside the observed window")
