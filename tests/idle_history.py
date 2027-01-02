"""Arrange already-aged history for existing downstream memory regressions.

The old suites exercise approval, delivery, expiry and revocation after publication.
Each successful fixture turn is followed by a simulated later opener. The scheduler
tests and PTY use ordinary sessions and explicitly control each startup themselves.
"""

import time
import uuid
from unittest.mock import patch

from yoke.core import Session


def after_idle(session):
    """Drive the same startup scan under a later wall clock, without running the model."""
    # Simulate a different opener for the archived turn, preserving the model and audit sink.
    session.conversation_id = uuid.uuid4().hex
    with patch("time.time_ns", return_value=time.time_ns() + 6 * 3600 * 10**9):
        from types import SimpleNamespace

        opener = SimpleNamespace(cfg={}, emit=session.emit, conversation_id=session.conversation_id)
        return session.project.learning.release(opener)


class HistoricalSession(Session):
    async def turn(self, *args, **kwargs):
        result = await super().turn(*args, **kwargs)
        if result[0] == 0 and not self.cfg.get("_child") and self.project.learning.state()[0]:
            if after_idle(self):
                self.project.learning.start(self)
        return result
