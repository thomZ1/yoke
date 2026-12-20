"""The batch must keep usable results even when a sibling failed."""

import unittest

from yoke.roles import report


class ReportTest(unittest.TestCase):
    def test_partial(self):
        rows = [
            dict(role="tester", status="ok", calls=2),
            dict(role="reviewer", status="error", calls=1),
        ]
        data = report(rows)
        self.assertEqual(data["results"], rows)
        self.assertEqual(data["summary"], dict(failed=[2], calls=3, completed=1))

    def test_all_pass(self):
        self.assertEqual(
            report([dict(status="ok", role="tester", calls=1)])["summary"],
            dict(failed=[], calls=1, completed=1),
        )

    def test_original_positions_with_multiple_failures(self):
        rows = [dict(status=s, calls=1) for s in ("error", "ok", "error", "ok")]
        self.assertEqual(report(rows)["summary"], dict(failed=[1, 3], calls=4, completed=2))
