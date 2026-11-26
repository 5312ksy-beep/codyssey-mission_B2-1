"""`python -m budget_app <command>` 실행 진입점."""

from .cli import main

if __name__ == "__main__":
    # python -m budget_app으로 실행하면 CLI의 main()에서 처리를 시작한다.
    raise SystemExit(main())
