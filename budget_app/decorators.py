"""공통 관심사(cross-cutting concerns) 데코레이터.

명령 함수(cmd_add, cmd_list, ...)는 "자기 일"만 하고,
예외 → 사용자 메시지 변환 / 실행 로그 / 실행 시간 측정은 여기서 한 번만 구현한다.
새 명령을 추가해도 데코레이터만 붙이면 같은 정책이 자동 적용된다.
"""

import functools
import logging
import sys
import time
from typing import Callable, ParamSpec, TypeVar

from .errors import AppError

P = ParamSpec("P")
R = TypeVar("R")

logger = logging.getLogger("budget_app")
# 스택트레이스는 콘솔이 아닌 로그 파일에만 남긴다(propagate=False, 파일 핸들러만 연결).
trace_logger = logging.getLogger("budget_app.trace")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_FILE_ERROR = 3
EXIT_INTERRUPTED = 130


def print_error(message: str, hint: str | None = None) -> None:
    print(f"[오류] {message}", file=sys.stderr)
    if hint:
        print(f"[힌트] {hint}", file=sys.stderr)


def handle_errors(func: Callable[P, int]) -> Callable[P, int]:
    """예외를 '원인 + 해결 힌트' 메시지와 0이 아닌 종료 코드로 바꾼다. 스택트레이스 출력 금지."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return func(*args, **kwargs)
        except AppError as exc:
            print_error(exc.message, exc.hint)
            return exc.exit_code
        except KeyboardInterrupt:
            print("\n[중단] 사용자가 작업을 취소했습니다. 저장된 데이터는 변경되지 않았습니다.", file=sys.stderr)
            return EXIT_INTERRUPTED
        except EOFError:
            print_error("입력이 끝나 더 이상 값을 읽을 수 없습니다.", "대화형 명령은 터미널에서 직접 값을 입력하세요.")
            return EXIT_ERROR
        except PermissionError as exc:
            print_error(f"파일 접근 권한이 없습니다: {exc.filename}", "파일이 다른 프로그램(엑셀 등)에서 열려 있는지 확인하세요.")
            return EXIT_FILE_ERROR
        except OSError as exc:
            print_error(f"파일 처리 중 오류가 발생했습니다: {exc.strerror} ({exc.filename})", "경로와 디스크 공간을 확인하세요.")
            return EXIT_FILE_ERROR
        except Exception as exc:  # 예상하지 못한 버그: 사용자에겐 요약만, 상세는 로그 파일에
            trace_logger.exception("unexpected error in %s", func.__name__)
            print_error(f"예상하지 못한 오류가 발생했습니다: {type(exc).__name__}: {exc}", "자세한 내용은 데이터 폴더의 app.log 를 확인하세요.")
            return EXIT_ERROR

    return wrapper


def log_execution(func: Callable[P, R]) -> Callable[P, R]:
    """명령 시작/종료(종료 코드)/실패를 로그로 남긴다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        logger.info(f"실행 시작: {func.__name__}")
        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            logger.info(f"실행 실패: {func.__name__} ({type(exc).__name__}: {exc})")
            raise
        logger.info(f"실행 종료: {func.__name__} (결과={result})")
        return result

    return wrapper


def timed(func: Callable[P, R]) -> Callable[P, R]:
    """실행 시간을 측정해 DEBUG 로그로 남긴다(--verbose 시 화면에도 표시)."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        start = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000
            logger.debug(f"{func.__name__} 소요 시간: {elapsed_ms:.1f}ms")

    return wrapper
