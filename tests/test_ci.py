"""CI runs both test suites on every pull request (Linux only)."""

import shlex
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


def test_the_browser_job_runs_every_browser_test_four_at_a_time_or_alone():
    browser = WORKFLOW.read_text().split("\n  browser:\n", 1)[1]
    assert 'REQUIRE_BROWSER: "1"' in browser
    runs = [shlex.split(line.split("run:", 1)[1]) for line in browser.splitlines() if " pytest " in line]
    # The two halves of the whole folder: what one leaves out, the other runs (EWOK-221).
    assert [run[run.index("-m") + 1] for run in runs] == ["not alone", "alone"]
    assert all(run[run.index("pytest") + 1] == "tests/browser" for run in runs)
    assert runs[0][runs[0].index("-n") + 1] == "4"  # one browser for each of the runner's cores
    assert "-n" not in runs[1]
    assert not [a for run in runs for a in run if a in ("-k", "-x") or a.startswith(("--ignore", "--deselect", "--maxfail"))]
