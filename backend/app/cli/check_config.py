"""`check-config`: validate the environment exactly as startup does, without a database.

It builds `Settings()` (the same validator the API runs when it boots), prints every problem
with its variable name and returns a non-zero exit code when there is one. This module must not
import anything that imports `app.core.config.settings`, because that import is what fails when
the configuration is bad.
"""

import sys
from typing import TextIO

from pydantic import ValidationError

EXIT_BAD_CONFIG = 1


def problems_from(exc: ValidationError) -> list[str]:
    """One line per problem, each starting with the variable name where pydantic knows it."""
    lines: list[str] = []
    for item in exc.errors():
        error = (item.get("ctx") or {}).get("error")
        problems = getattr(error, "problems", None)  # app.core.config.ConfigProblems
        if isinstance(problems, list):
            lines.extend(str(p) for p in problems)
            continue
        name = ".".join(str(part) for part in item["loc"])
        lines.append(f"{name}: {item['msg']}" if name else str(item["msg"]))
    return lines


def check(out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    try:
        # Importing the module already builds the module-level `settings`, which is the exact
        # check the API makes at boot; `Settings()` repeats it so the result is explicit.
        from app.core.config import Settings

        cfg = Settings()
    except ValidationError as exc:
        print("configuration problems:", file=err)
        for line in problems_from(exc):
            print(f"  - {line}", file=err)
        return EXIT_BAD_CONFIG
    for warning in cfg.startup_warnings():
        print(f"warning: {warning}", file=err)
    print(f"configuration ok (ENVIRONMENT={cfg.ENVIRONMENT})", file=out)
    return 0
