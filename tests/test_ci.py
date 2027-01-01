"""CI runs both test suites on every pull request (Linux only)."""

from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "test.yml"


def test_workflow_runs_both_suites_on_pull_requests():
    text = WORKFLOW.read_text()
    assert "pull_request:" in text
    assert "runs-on: ubuntu-latest" in text
    assert "macos" not in text.lower()
    assert "run: uv run pytest" in text  # the app suite
    assert "working-directory: wallrender" in text
    assert "run: uv run --project .. pytest" in text  # wallrender, on the app's Pillow pin
    assert "86e3u984w" in text  # why wallrender does not run on its own Pillow range


def test_the_browser_job_runs_every_browser_test_in_parallel():
    browser = WORKFLOW.read_text().split("\n  browser:\n", 1)[1]
    (run,) = [line.split("run:", 1)[1].split() for line in browser.splitlines() if " pytest " in line]
    assert 'REQUIRE_BROWSER: "1"' in browser
    assert run[run.index("pytest") + 1] == "tests/browser"  # the whole folder
    assert run[run.index("-n") + 1] == "4"  # one browser for each of the runner's cores (EWOK-221)
    assert not [a for a in run if a in ("-k", "-m", "-x") or a.startswith(("--ignore", "--deselect", "--maxfail"))]
