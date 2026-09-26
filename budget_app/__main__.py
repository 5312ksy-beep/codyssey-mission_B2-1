"""`python -m budget_app <command>` 실행 진입점."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
