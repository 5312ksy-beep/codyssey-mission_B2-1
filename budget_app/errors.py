"""사용자에게 보여줄 오류 타입.

모든 예상 가능한 오류는 AppError 하위 클래스로 표현한다.
- message : 무엇이 잘못됐는지(원인)
- hint    : 어떻게 고치면 되는지(해결 힌트)
- exit_code : 프로세스 종료 코드(0이 아닌 값)

CLI의 handle_errors 데코레이터가 이 정보를 읽어 스택트레이스 없이 출력한다.
"""


class AppError(Exception):
    """사용자에게 원인 + 힌트로 안내할 수 있는 오류의 기본 클래스."""

    exit_code: int = 1

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(AppError):
    """입력값(날짜, 금액, 타입, 카테고리 등)이 규칙에 맞지 않을 때."""

    exit_code = 1


class DataFileError(AppError):
    """저장 파일/CSV 파일을 읽거나 쓸 수 없을 때."""

    exit_code = 3


class NotFoundError(AppError):
    """존재하지 않는 id/카테고리 등을 요청했을 때."""

    exit_code = 4
