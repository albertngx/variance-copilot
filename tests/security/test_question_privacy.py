from __future__ import annotations

import os
import subprocess
import sys

from variance_copilot.cli import app

QUESTION = "Why did the Zephyr launch miss its plan in Lisbon?"
VC = "from variance_copilot.cli import app; app(prog_name='vc')"


def test_the_cli_never_prints_local_variables_in_a_traceback() -> None:
    assert app.pretty_exceptions_show_locals is False


def test_a_crashed_vc_ask_does_not_print_the_question() -> None:
    env = os.environ | {"VC_DATABASE_URL": "postgresql+psycopg://vc:vc@127.0.0.1:1/vc"}

    crashed = subprocess.run(  # noqa: S603
        [sys.executable, "-c", VC, "ask", QUESTION, "--user", "analyst_us"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )

    assert crashed.returncode != 0
    assert "OperationalError" in crashed.stderr
    assert "Zephyr" not in crashed.stdout + crashed.stderr
