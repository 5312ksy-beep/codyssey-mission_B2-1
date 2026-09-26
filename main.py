"""편의 실행 진입점: `python main.py <command> [options]` == `python -m budget_app <command> [options]`"""

from budget_app.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
