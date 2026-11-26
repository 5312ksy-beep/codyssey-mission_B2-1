"""공통 오류 처리를 직접 만든 데코레이터 하나로 분리한다."""

import csv
import sys

from .models import AppError


def handle_errors(func):
    def wrapper(*args, **kwargs) -> int:
        # 정상 실행 시 원래 함수의 반환값을 그대로 사용한다.
        try:
            return func(*args, **kwargs)

        # 입력 검사에서 원인과 힌트를 정해 둔 오류
        except AppError as error:
            message, hint = str(error), error.hint

        # 파일 경로, 인코딩, CSV 형식 관련 오류
        except (OSError, UnicodeError, csv.Error) as error:
            message = f"파일 처리 오류: {error}"
            hint = "경로·권한과 UTF-8 인코딩, CSV 헤더·따옴표를 확인하세요."

        # Ctrl+C로 취소한 경우에는 별도의 종료 코드를 사용한다.
        except KeyboardInterrupt:
            print("[중단] 작업을 취소했습니다.", file=sys.stderr)
            return 130

        except EOFError:
            message, hint = "입력이 끝났습니다.", "터미널에서 명령을 실행하고 값을 입력하세요."

        # 그 밖의 오류도 스택트레이스 대신 원인과 힌트로 안내한다.
        except Exception as error:
            message = f"처리 중 오류가 발생했습니다: {error}"
            hint = "입력값과 저장 파일을 확인하세요. 저장 파일은 먼저 백업하세요."

        print(f"[오류] {message}\n[힌트] {hint}", file=sys.stderr)
        return 1

    # 원래 함수 대신, 오류 처리로 감싼 함수를 돌려준다.
    return wrapper
