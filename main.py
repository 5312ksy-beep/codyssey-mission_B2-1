"""편의 실행 진입점: `python main.py <command> [options]` == `python -m budget_app <command> [options]`"""

from budget_app.cli import main

if __name__ == "__main__":
    # 직접 실행했을 때 main()을 호출하고, 반환값을 종료 코드로 사용한다.
    raise SystemExit(main())
