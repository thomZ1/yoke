from scripts.shell_baseline import measure


def test_real_scans_and_late_link(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    report = measure(root, tmp_path, sizes=(0, 1, 101), repeats=3)
    assert report["late_link_denied"]
    assert [row["files"] for row in report["results"]] == [0, 1, 101]
    for row in report["results"]:
        assert len(row["samples_ms"]) == 3 and row["median_ms"] > 0
