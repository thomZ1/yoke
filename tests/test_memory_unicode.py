"""Independent regression for Chinese keyboards, runnable in a stdlib-only checkout."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yoke.experience import Experience


class RecallTest(unittest.TestCase):
    def test_full_width(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, HOME=temp):
            store = Experience(Path(temp))
            store.change(["propose", "会议", "Orchid 版本 ４２"])
            store.change(["confirm", "1"])
            self.assertTrue(store.recall("Ｏｒｃｈｉｄ"))
            self.assertTrue(store.recall("42"))
            self.assertFalse(store.recall("other"))
