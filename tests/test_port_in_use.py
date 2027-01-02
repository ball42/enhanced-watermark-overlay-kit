"""`ewok` on a port another program holds: one line that says what to do, and nothing opened."""

import os
import socket
import subprocess
import sys

import pytest

import app as ewok_app


@pytest.fixture()
def taken():
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        yield held.getsockname()[1]


@pytest.fixture()
def started(monkeypatch):
    """What main() went on to do."""
    did = []
    monkeypatch.delenv("WERKZEUG_RUN_MAIN", raising=False)
    monkeypatch.setattr(ewok_app.app, "run", lambda **kwargs: did.append("run"))
    monkeypatch.setattr(ewok_app.threading, "Timer", lambda *args, **kwargs: did.append("open"))
    return did


def test_a_taken_port_is_said_before_anything_starts(taken, started, capsys):
    with pytest.raises(SystemExit) as stop:
        ewok_app.main(["--open", "--port", str(taken)])
    said = str(stop.value.code)  # Python prints it to stderr and exits with 1
    assert started == []
    assert capsys.readouterr().out == ""
    assert "\n" not in said
    assert said.startswith(f"Port {taken} is in use (is EWOK already running? open http://127.0.0.1:{taken}/template).")
    other = int(said.rsplit("uv run ewok --port ", 1)[1])
    assert other != taken and ewok_app.port_free(other)


def test_the_port_it_suggests_is_free_too(monkeypatch):
    monkeypatch.setattr(ewok_app, "port_free", lambda port: port not in (5055, 5056, 5057))
    assert ewok_app.another_port(5055) == 5058
    assert ewok_app.another_port(65535) == 5058  # no port comes after the last one


def test_the_debug_reloaders_second_process_does_not_check(taken, started, monkeypatch):
    # Its parent holds the port and hands it over.
    monkeypatch.setenv("WERKZEUG_RUN_MAIN", "true")
    ewok_app.main(["--port", str(taken)])
    assert started == ["run"]


def test_the_command_exits_with_an_error(taken, tmp_path):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "EWOK_ASSETS_DIR": str(tmp_path / "assets"), "EWOK_SHELF_DIR": str(tmp_path / "shelf")}
    env.pop("WERKZEUG_RUN_MAIN", None)
    done = subprocess.run([sys.executable, "app.py", "--port", str(taken)], cwd=root, env=env,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 1
    assert "EWOK on http" not in done.stdout
    assert f"Port {taken} is in use" in done.stderr
    assert "Traceback" not in done.stderr
