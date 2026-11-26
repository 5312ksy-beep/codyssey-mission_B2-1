"""거래 데이터와 입력값 검사."""

from datetime import date


# 오류의 원인과 해결 힌트를 함께 전달한다.
class AppError(Exception):
    def __init__(self, message: str, hint: str = "명령어 뒤에 --help를 붙여 사용법을 확인하세요."):
        super().__init__(message)
        self.hint = hint


# 실제 존재하는 날짜이며 YYYY-MM-DD 형식인지 검사한다.
def parse_date(value: str) -> str:
    text = value.strip()

    try:
        if date.fromisoformat(text).isoformat() == text:
            return text
    except ValueError:
        pass

    raise AppError(
        "날짜 형식이 올바르지 않습니다.",
        "실제 날짜를 YYYY-MM-DD로 입력하세요. 예: 2026-11-21",
    )


# 월 뒤에 01일을 붙여 실제 날짜로 검사한다.
def parse_month(value: str) -> str:
    text = value.strip()

    try:
        if len(text) == 7 and date.fromisoformat(text + "-01").isoformat()[:7] == text:
            return text
    except ValueError:
        pass

    raise AppError("월 형식이 올바르지 않습니다.", "YYYY-MM로 입력하세요. 예: 2026-11")


# 쉼표를 제거해 정수로 바꾸고, 0보다 큰지 검사한다.
def parse_amount(value: str | int) -> int:
    try:
        amount = int(str(value).replace(",", ""))
        if amount > 0:
            return amount
    except ValueError:
        pass

    raise AppError("금액은 0보다 큰 정수여야 합니다.", "예: 5000")


# 카테고리의 앞뒤 공백을 제거하고 소문자로 통일한다.
def normalize_category(value: str) -> str:
    name = value.strip().lower()
    if not name:
        raise AppError("카테고리가 비어 있습니다.", "category list로 이름을 확인하세요.")

    return name


# 수입(income)과 지출(expense)만 허용한다.
def parse_type(value: str) -> str:
    value = value.strip().lower()
    if value not in ("income", "expense"):
        raise AppError("허용되지 않은 타입입니다.", "income 또는 expense를 입력하세요.")

    return value


# 숫자만 입력해도 TX-000001 형태로 통일한다.
def normalize_id(value: str) -> str:
    number = value.strip().upper().removeprefix("TX-")
    if not number.isascii() or not number.isdigit() or int(number) < 1:
        raise AppError("거래 id 형식이 올바르지 않습니다.", "예: TX-000001 또는 1")

    return f"TX-{int(number):06d}"


class Transaction:
    """거래 1건의 값을 검사하고 저장한다."""

    def __init__(
        self,
        id: str,
        date: str,
        type: str,
        category: str,
        amount: str | int,
        memo: str = "",
        tags: str | list[str] | tuple[str, ...] = (),
    ):
        # 필수 값은 검사한 뒤 객체에 저장한다.
        self.id = normalize_id(id)
        self.date = parse_date(date)
        self.type = parse_type(type)
        self.category = normalize_category(category)
        self.amount = parse_amount(amount)

        # 메모의 연속 공백을 정리하고, 태그는 목록으로 만든다.
        self.memo = " ".join(memo.split())
        if isinstance(tags, str):
            tags = tags.split(",")

        self.tags = [tag.strip() for tag in tags if tag.strip()]

    # 최신순 정렬에 사용할 날짜와 id 번호
    def sort_key(self) -> tuple[str, int]:
        return self.date, int(self.id[3:])

    # 파일에 저장하거나 값을 수정할 수 있도록 딕셔너리로 바꾼다.
    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "date": self.date,
            "type": self.type,
            "category": self.category,
            "amount": self.amount,
            "memo": self.memo,
            "tags": self.tags,
        }
