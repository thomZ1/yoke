"""Read-only delegation roles and batch reporting."""

ROLES = {
    "explorer": (3, "Trace relevant code paths and summarize what the files establish."),
    "reviewer": (2, "Review for defects and regressions. Explain impact and uncertainty."),
    "tester": (2, "Inspect test coverage and propose edge cases. Do not claim tests ran."),
}


def report(results):
    return {"results": results}
