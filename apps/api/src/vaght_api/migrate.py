"""Run Alembic from the installed package: ``python -m vaght_api.migrate upgrade head``.

Used by the Argo CD PreSync Job (handbook §11.5) and by tests; no alembic.ini needed in the image.
"""

import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config


def config(url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url or os.environ["VAGHT_DATABASE_URL"])
    return cfg


def main(argv: list[str] | None = None) -> None:
    args = argv if argv is not None else sys.argv[1:]
    action, target = ([*args, "head"] if len(args) == 1 else args or ["upgrade", "head"])[:2]
    if action == "upgrade":
        command.upgrade(config(), target)
    elif action == "downgrade":
        command.downgrade(config(), target)
    else:
        raise SystemExit(f"unknown action {action}; use upgrade|downgrade <revision>")


if __name__ == "__main__":
    main()
