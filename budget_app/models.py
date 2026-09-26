"""도메인 모델과 입력 검증 규칙.

이 모듈은 파일이나 콘솔을 전혀 모른다. "올바른 거래란 무엇인가"만 정의한다.
그래서 CLI(대화형 입력), CSV import, 저장 파일 로딩이 모두 같은 검증 함수를 재사용한다.
"""

import calendar
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Final, Iterable, Literal, Mapping, cast, get_args

from .errors import ValidationError

TxType = Literal["income", "expense"]
TX_TYPES: Final[tuple[str, ...]] = get_args(TxType)

MAX_CATEGORY_LEN: Final = 30
_ID_PREFIX: Final = "TX-"
_DATE_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONTH_RE: Final = re.compile(r"\d{4}-\d{2}")
_INT_RE: Final = re.compile(r"[+-]?\d+")
_ID_RE: Final = re.compile(r"(?:TX-)?(\d+)")


# ---------------------------------------------------------------------------
# 값 검증/정규화 함수: 실패 시 ValidationError(원인, 힌트)를 던진다.
# ---------------------------------------------------------------------------
def today() -> str:
    return date.today().isoformat()


def parse_date(value: str) -> str:
    """'YYYY-MM-DD' 형식이고 실제 존재하는 날짜인지 검사한다."""
    text = value.strip()
    if _DATE_RE.fullmatch(text):
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            pass  # 2024-13-40 처럼 형식은 맞지만 존재하지 않는 날짜
    raise ValidationError("날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).", "예: 2024-01-15")


def parse_month(value: str) -> str:
    """'YYYY-MM' 형식인지 검사한다."""
    text = value.strip()
    if _MONTH_RE.fullmatch(text) and 1 <= int(text[5:7]) <= 12:
        return text
    raise ValidationError("월 형식이 올바르지 않습니다 (YYYY-MM).", "예: 2024-01")


def month_range(month: str) -> tuple[str, str]:
    """'2024-02' -> ('2024-02-01', '2024-02-29')"""
    month = parse_month(month)
    year, mon = int(month[:4]), int(month[5:7])
    last_day = calendar.monthrange(year, mon)[1]
    return f"{month}-01", f"{month}-{last_day:02d}"


def parse_type(value: str) -> TxType:
    text = value.strip().lower()
    if text in TX_TYPES:
        return cast(TxType, text)
    raise ValidationError(f"허용되지 않은 타입입니다: '{value.strip()}'", "income 또는 expense 중 하나를 입력하세요.")


def parse_amount(value: str | int) -> int:
    """양수 정수만 허용한다. '15,000' 처럼 쉼표가 있는 입력은 허용한다."""
    if isinstance(value, bool):  # bool은 int의 하위 타입이므로 명시적으로 거부
        raise ValidationError("금액은 숫자(정수)여야 합니다.", "예: 15000")
    if isinstance(value, int):
        amount = value
    else:
        text = str(value).strip().replace(",", "")
        if not _INT_RE.fullmatch(text):
            raise ValidationError("금액은 숫자(정수)로 입력해야 합니다.", "예: 15000 (소수점, 문자, 단위 없이)")
        amount = int(text)
    if amount <= 0:
        raise ValidationError("금액은 0보다 큰 양수여야 합니다.", "예: 15000")
    return amount


def normalize_category(value: str) -> str:
    """카테고리명은 앞뒤 공백 제거 + 소문자로 통일한다(Food == food)."""
    text = value.strip().lower()
    if not text:
        raise ValidationError("카테고리명이 비어 있습니다.", "예: food")
    if len(text) > MAX_CATEGORY_LEN:
        raise ValidationError(f"카테고리명은 {MAX_CATEGORY_LEN}자 이하여야 합니다.", "짧은 이름을 사용하세요. 예: transport")
    if "," in text:
        raise ValidationError("카테고리명에는 쉼표(,)를 쓸 수 없습니다.", "예: eating_out")
    return text


def normalize_memo(value: str | None) -> str:
    return " ".join((value or "").split())  # 줄바꿈/연속 공백을 한 칸으로


def parse_tags(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """'meal, lunch' 또는 ['meal', 'lunch'] -> ('meal', 'lunch'). 중복/빈 값 제거."""
    if value is None:
        return ()
    items = value.split(",") if isinstance(value, str) else [str(v) for v in value]
    seen: dict[str, None] = {}
    for item in items:
        tag = item.strip()
        if tag:
            seen.setdefault(tag, None)
    return tuple(seen)


def format_id(number: int) -> str:
    return f"{_ID_PREFIX}{number:06d}"


def id_number(tx_id: str) -> int:
    return int(tx_id[len(_ID_PREFIX):])


def normalize_id(value: str) -> str:
    """'TX-000012', 'tx-12', '12' 모두 'TX-000012'로 정규화한다."""
    match = _ID_RE.fullmatch(value.strip().upper())
    if not match:
        raise ValidationError(f"거래 id 형식이 올바르지 않습니다: '{value}'", "예: TX-000012 (또는 숫자만 12)")
    return format_id(int(match.group(1)))


# ---------------------------------------------------------------------------
# 데이터 구조
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Transaction:
    """거래 1건. frozen=True 이므로 수정은 dataclasses.replace()로 '새 객체'를 만든다."""

    id: str
    type: TxType
    date: str  # YYYY-MM-DD (ISO 형식이라 문자열 비교 == 날짜 비교)
    amount: int  # 양수 정수(원)
    category: str
    memo: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def month(self) -> str:
        return self.date[:7]

    def sort_key(self) -> tuple[str, int]:
        """최신순 정렬 기준: 날짜 → 같은 날이면 나중에 등록된 id."""
        return self.date, id_number(self.id)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tags"] = list(self.tags)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Transaction":
        """저장 파일의 한 줄(dict)을 검증하며 Transaction으로 복원한다."""
        try:
            return cls(
                id=normalize_id(str(data["id"])),
                type=parse_type(str(data["type"])),
                date=parse_date(str(data["date"])),
                amount=parse_amount(data["amount"]),
                category=normalize_category(str(data["category"])),
                memo=normalize_memo(data.get("memo")),
                tags=parse_tags(data.get("tags")),
            )
        except KeyError as exc:
            raise ValidationError(f"필수 필드가 없습니다: {exc.args[0]}") from None


@dataclass(frozen=True, slots=True)
class SearchFilter:
    """검색 조건. None인 조건은 적용하지 않는다(모든 조건은 AND)."""

    date_from: str | None = None
    date_to: str | None = None
    category: str | None = None
    type: TxType | None = None
    keyword: str | None = None
    tag: str | None = None

    def matches(self, tx: Transaction) -> bool:
        if self.date_from and tx.date < self.date_from:
            return False
        if self.date_to and tx.date > self.date_to:
            return False
        if self.category and tx.category != self.category:
            return False
        if self.type and tx.type != self.type:
            return False
        if self.keyword and self.keyword.lower() not in tx.memo.lower():
            return False
        if self.tag and self.tag.lower() not in (t.lower() for t in tx.tags):
            return False
        return True


@dataclass(frozen=True, slots=True)
class MonthlySummary:
    month: str
    count: int
    total_income: int
    total_expense: int
    top_expenses: tuple[tuple[str, int], ...]
    budget: int | None = None

    @property
    def has_data(self) -> bool:
        return self.count > 0

    @property
    def balance(self) -> int:
        return self.total_income - self.total_expense

    @property
    def usage_rate(self) -> float | None:
        """예산 대비 지출 비율(%). 예산이 없으면 None."""
        if not self.budget:
            return None
        return self.total_expense / self.budget * 100

    @property
    def over_budget(self) -> int:
        """예산 초과 금액(초과하지 않았으면 0)."""
        if not self.budget:
            return 0
        return max(0, self.total_expense - self.budget)


@dataclass(frozen=True, slots=True)
class RowError:
    """CSV import 중 거부된 행 1개에 대한 리포트."""

    line: int
    reason: str
    row: dict[str, str]


@dataclass(frozen=True, slots=True)
class ImportReport:
    total: int
    imported: int
    errors: tuple[RowError, ...]
    rolled_back: bool = False
    dry_run: bool = False

    @property
    def skipped(self) -> int:
        return self.total - self.imported
