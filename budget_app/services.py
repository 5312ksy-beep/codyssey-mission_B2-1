"""서비스 계층: 비즈니스 규칙을 담당한다.

- 저장소(storage)를 조합해 "무엇을 허용하고 무엇을 막을지"를 결정한다.
  예) 등록되지 않은 카테고리로는 거래를 추가할 수 없다, 사용 중인 카테고리는 삭제할 수 없다.
- 콘솔 입출력(print/input)은 전혀 하지 않는다 → CLI 없이도 테스트/재사용 가능.
- 조회 계열은 저장소의 제너레이터를 그대로 이어 받아 스트리밍을 유지한다.
"""

import csv
import heapq
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Final, Iterable, Iterator, TypeVar

from .errors import DataFileError, NotFoundError, ValidationError
from .models import (
    ImportReport,
    MonthlySummary,
    RowError,
    SearchFilter,
    Transaction,
    format_id,
    month_range,
    normalize_category,
    normalize_id,
    normalize_memo,
    parse_amount,
    parse_date,
    parse_month,
    parse_tags,
    parse_type,
)
from .storage import (
    BUDGETS_FILE,
    CATEGORIES_FILE,
    DEFAULT_CATEGORIES,
    TRANSACTIONS_FILE,
    BudgetStore,
    CategoryStore,
    TransactionRepository,
    atomic_open,
)

T = TypeVar("T")

CSV_COLUMNS: Final[tuple[str, ...]] = ("date", "type", "category", "amount", "memo", "tags")
CSV_REQUIRED: Final[tuple[str, ...]] = ("date", "type", "category", "amount")


def build_filter(
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    month: str | None = None,
    category: str | None = None,
    tx_type: str | None = None,
    keyword: str | None = None,
    tag: str | None = None,
) -> SearchFilter:
    """CLI에서 받은 문자열 조건을 검증해 SearchFilter로 만든다."""
    if month and (date_from or date_to):
        raise ValidationError("--month 와 --from/--to 는 함께 쓸 수 없습니다.", "둘 중 한 가지 방식만 지정하세요.")
    if month:
        date_from, date_to = month_range(month)
    else:
        date_from = parse_date(date_from) if date_from else None
        date_to = parse_date(date_to) if date_to else None
    if date_from and date_to and date_from > date_to:
        raise ValidationError(
            f"시작일({date_from})이 종료일({date_to})보다 늦습니다.", "--from 은 --to 보다 같거나 이른 날짜여야 합니다."
        )
    return SearchFilter(
        date_from=date_from,
        date_to=date_to,
        category=normalize_category(category) if category else None,
        type=parse_type(tx_type) if tx_type else None,
        keyword=keyword.strip() if keyword and keyword.strip() else None,
        tag=tag.strip() if tag and tag.strip() else None,
    )


def _require_positive(value: int, option: str) -> int:
    if value < 1:
        raise ValidationError(f"{option} 값은 1 이상이어야 합니다.", f"예: {option} 5")
    return value


class TransactionService:
    """거래 추가/조회/검색/수정/삭제 규칙."""

    def __init__(self, repo: TransactionRepository, categories: CategoryStore) -> None:
        self._repo = repo
        self._categories = categories

    def require_category(self, name: str) -> str:
        """카테고리가 등록되어 있는지 확인한다. 대화형 입력의 재입력 검증에도 사용."""
        category = normalize_category(name)
        if not self._categories.exists(category):
            available = ", ".join(self._categories.names()) or "(없음)"
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: {category}",
                f"사용 가능: {available} / 새 카테고리는 'category add' 로 먼저 등록하세요.",
            )
        return category

    def add(
        self,
        *,
        date: str,
        tx_type: str,
        category: str,
        amount: str | int,
        memo: str = "",
        tags: str | Iterable[str] = (),
    ) -> Transaction:
        tx = Transaction(
            id=self._repo.next_id(),
            type=parse_type(tx_type),
            date=parse_date(date),
            amount=parse_amount(amount),
            category=self.require_category(category),
            memo=normalize_memo(memo),
            tags=parse_tags(tags),
        )
        self._repo.add(tx)
        return tx

    def stream(self, flt: SearchFilter | None = None) -> Iterator[Transaction]:
        """조건에 맞는 거래를 저장 순서대로 하나씩 흘려보내는 제너레이터."""
        for tx in self._repo.iter_all():
            if flt is None or flt.matches(tx):
                yield tx

    def recent(self, limit: int = 10) -> list[Transaction]:
        """최신순 상위 limit건.

        heapq.nlargest는 스트림을 한 번 훑으면서 크기 limit의 힙만 유지한다.
        → 거래가 100만 건이어도 메모리에는 limit건만 올라간다.
        """
        _require_positive(limit, "--limit")
        return heapq.nlargest(limit, self.stream(), key=Transaction.sort_key)

    def search(self, flt: SearchFilter, limit: int | None = None) -> list[Transaction]:
        """조건 검색 결과를 최신순으로 반환. 필터링은 스트리밍, 정렬은 '일치한 것'만 대상."""
        if limit is not None:
            _require_positive(limit, "--limit")
            return heapq.nlargest(limit, self.stream(flt), key=Transaction.sort_key)
        return sorted(self.stream(flt), key=Transaction.sort_key, reverse=True)

    def get(self, tx_id: str) -> Transaction:
        tx_id = normalize_id(tx_id)
        tx = self._repo.get(tx_id)
        if tx is None:
            raise NotFoundError(f"존재하지 않는 거래 id 입니다: {tx_id}", "'list' 또는 'search' 로 id를 확인하세요.")
        return tx

    def update(
        self,
        tx_id: str,
        *,
        date: str | None = None,
        tx_type: str | None = None,
        category: str | None = None,
        amount: str | None = None,
        memo: str | None = None,
        tags: str | None = None,
    ) -> tuple[Transaction, Transaction]:
        """지정한 필드만 바꾼다. (변경 전, 변경 후) 를 반환."""
        changes: dict[str, object] = {}
        if date is not None:
            changes["date"] = parse_date(date)
        if tx_type is not None:
            changes["type"] = parse_type(tx_type)
        if category is not None:
            changes["category"] = self.require_category(category)
        if amount is not None:
            changes["amount"] = parse_amount(amount)
        if memo is not None:
            changes["memo"] = normalize_memo(memo)
        if tags is not None:
            changes["tags"] = parse_tags(tags)
        if not changes:
            raise ValidationError(
                "수정할 항목이 지정되지 않았습니다.",
                "예: update --id TX-000001 --amount 20000 --memo 저녁 (옵션은 update --help 참고)",
            )
        before = self.get(tx_id)
        after = replace(before, **changes)  # type: ignore[arg-type]
        if after != before:
            self._repo.update(after)
        return before, after

    def delete(self, tx_id: str) -> Transaction:
        tx = self.get(tx_id)
        self._repo.delete(tx.id)
        return tx


class CategoryService:
    """카테고리 추가/목록/삭제 규칙(사용 중인 카테고리 보호 포함)."""

    def __init__(self, store: CategoryStore, repo: TransactionRepository) -> None:
        self._store = store
        self._repo = repo

    def list(self) -> list[str]:
        return self._store.names()

    def add(self, name: str) -> str:
        category = normalize_category(name)
        if self._store.exists(category):
            raise ValidationError(f"이미 등록된 카테고리입니다: {category}", "'category list' 로 목록을 확인하세요.")
        self._store.add(category)
        return category

    def remove(self, name: str, replace_with: str | None = None) -> int:
        """카테고리를 삭제한다. 옮겨진 거래 건수를 반환.

        사용 중이면 기본적으로 삭제를 막고, --replace-with 로 대체 카테고리를 주면
        거래를 먼저 옮긴 뒤 삭제한다. (순서: 거래 이동 → 카테고리 삭제)
        중간에 실패해도 '쓰이지 않는 카테고리가 남는' 안전한 상태만 생긴다.
        """
        category = normalize_category(name)
        names = self._store.names()
        if category not in names:
            raise NotFoundError(f"존재하지 않는 카테고리입니다: {category}", "'category list' 로 목록을 확인하세요.")
        if len(names) == 1:
            raise ValidationError("마지막 남은 카테고리는 삭제할 수 없습니다.", "다른 카테고리를 먼저 추가한 뒤 삭제하세요.")

        used = self._repo.count_by_category(category)
        if used and replace_with is None:
            raise ValidationError(
                f"'{category}' 카테고리를 사용하는 거래가 {used}건 있어 삭제할 수 없습니다.",
                f"대체 카테고리를 지정하세요. 예: category remove --name {category} --replace-with etc",
            )
        moved = 0
        if used and replace_with is not None:
            target = normalize_category(replace_with)
            if target == category:
                raise ValidationError("대체 카테고리가 삭제할 카테고리와 같습니다.", "다른 카테고리를 지정하세요.")
            if target not in names:
                raise NotFoundError(f"대체 카테고리가 존재하지 않습니다: {target}", "'category add' 로 먼저 등록하세요.")
            moved = self._repo.replace_category(category, target)
        self._store.remove(category)
        return moved


class BudgetService:
    """월 예산 저장/조회 및 월별 요약(예산 사용률 포함)."""

    def __init__(self, store: BudgetStore, transactions: TransactionService) -> None:
        self._store = store
        self._transactions = transactions

    def set_budget(self, month: str, amount: str | int) -> tuple[str, int]:
        month, value = parse_month(month), parse_amount(amount)
        self._store.set(month, value)
        return month, value

    def get_budget(self, month: str) -> int | None:
        return self._store.get(parse_month(month))

    def all_budgets(self) -> dict[str, int]:
        return self._store.all()

    def summarize(self, month: str, top: int = 3) -> MonthlySummary:
        """해당 월 거래를 스트리밍으로 한 번 훑으며 합계만 누적한다(거래 목록을 보관하지 않음)."""
        month = parse_month(month)
        _require_positive(top, "--top")
        first, last = month_range(month)
        income = expense = count = 0
        by_category: Counter[str] = Counter()
        for tx in self._transactions.stream(SearchFilter(date_from=first, date_to=last)):
            count += 1
            if tx.type == "income":
                income += tx.amount
            else:
                expense += tx.amount
                by_category[tx.category] += tx.amount
        ranked = sorted(by_category.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
        return MonthlySummary(
            month=month,
            count=count,
            total_income=income,
            total_expense=expense,
            top_expenses=tuple(ranked),
            budget=self._store.get(month),
        )


class CsvService:
    """CSV 가져오기/내보내기. 스키마: date,type,category,amount,memo,tags (UTF-8, 헤더 포함)."""

    def __init__(self, repo: TransactionRepository, categories: CategoryStore) -> None:
        self._repo = repo
        self._categories = categories

    # ----------------------------------------------------------------- export
    def export(
        self,
        out: Path,
        transactions: TransactionService,
        *,
        month: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> int:
        if not (month or date_from or date_to):
            raise ValidationError(
                "내보낼 기간 조건이 필요합니다.",
                "예: export --out out.csv --month 2024-01  또는  --from 2024-01-01 --to 2024-01-31",
            )
        flt = build_filter(month=month, date_from=date_from, date_to=date_to)
        self._check_output_dir(out)
        count = 0
        with atomic_open(out, newline="") as f:
            writer = csv.writer(f)
            writer.writerow(CSV_COLUMNS)
            for tx in transactions.stream(flt):  # 한 줄씩 읽어 한 줄씩 쓴다(스트리밍)
                writer.writerow([tx.date, tx.type, tx.category, tx.amount, tx.memo, ",".join(tx.tags)])
                count += 1
        return count

    # ----------------------------------------------------------------- import
    def import_csv(self, src: Path, *, strict: bool = False, dry_run: bool = False) -> ImportReport:
        """CSV를 검증 후 일괄 등록한다.

        1) 모든 행을 먼저 검증한다(저장하지 않음).
        2) 기본: 올바른 행만 저장하고 깨진 행은 줄 번호/사유와 함께 리포트(부분 성공).
           --strict: 깨진 행이 하나라도 있으면 아무것도 저장하지 않음(전체 롤백).
           --dry-run: 검증 결과만 보여주고 저장하지 않음.
        3) 저장은 원자적 재작성 한 번으로 수행 → 절반만 들어가는 일이 없다.
        """
        valid, errors = self._validate_csv(src)
        total = len(valid) + len(errors)
        if (strict and errors) or dry_run or not valid:
            return ImportReport(total, 0, tuple(errors), rolled_back=bool(strict and errors), dry_run=dry_run)
        start = self._repo.next_id_number()
        self._repo.add_many(replace(tx, id=format_id(start + i)) for i, tx in enumerate(valid))
        return ImportReport(total, len(valid), tuple(errors))

    def write_error_report(self, report: ImportReport, out: Path) -> None:
        """거부된 행을 원본 컬럼 + line/error 컬럼으로 저장. 고친 뒤 그대로 다시 import 가능."""
        self._check_output_dir(out)
        with atomic_open(out, newline="") as f:
            writer = csv.DictWriter(f, fieldnames=[*CSV_COLUMNS, "line", "error"], extrasaction="ignore")
            writer.writeheader()
            for err in report.errors:
                writer.writerow({**err.row, "line": err.line, "error": err.reason})

    def _validate_csv(self, src: Path) -> tuple[list[Transaction], list[RowError]]:
        if not src.is_file():
            raise DataFileError(f"가져올 CSV 파일을 찾을 수 없습니다: {src}", "경로와 파일명을 확인하세요.")
        categories = set(self._categories.names())
        valid: list[Transaction] = []
        errors: list[RowError] = []
        try:
            with src.open("r", encoding="utf-8-sig", newline="") as f:  # utf-8-sig: 엑셀 BOM 허용
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    raise DataFileError("CSV 파일이 비어 있거나 헤더가 없습니다.", f"첫 줄에 헤더를 넣으세요: {','.join(CSV_COLUMNS)}")
                reader.fieldnames = [name.strip().lower() for name in reader.fieldnames]
                missing = [c for c in CSV_REQUIRED if c not in reader.fieldnames]
                if missing:
                    raise DataFileError(f"CSV 필수 컬럼이 없습니다: {', '.join(missing)}", f"헤더 예시: {','.join(CSV_COLUMNS)}")
                for row in reader:
                    clean = {k: (v or "") for k, v in row.items() if isinstance(k, str)}
                    try:
                        valid.append(self._parse_row(row, categories))
                    except ValidationError as exc:
                        errors.append(RowError(reader.line_num, exc.message, clean))
        except UnicodeDecodeError:
            raise DataFileError(
                "CSV 파일이 UTF-8 인코딩이 아닙니다.", "엑셀이라면 'CSV UTF-8(쉼표로 분리)' 형식으로 다시 저장하세요."
            ) from None
        except csv.Error as exc:
            raise DataFileError(f"CSV 형식을 해석할 수 없습니다: {exc}", "따옴표(\")가 제대로 닫혔는지 확인하세요.") from None
        return valid, errors

    @staticmethod
    def _parse_row(row: dict[str | None, str | None], categories: set[str]) -> Transaction:
        if None in row:  # 헤더보다 값이 많음
            raise ValidationError("값의 개수가 헤더보다 많습니다. (메모/태그에 쉼표가 있으면 큰따옴표로 감싸세요)")

        def value(column: str) -> str:
            raw = row.get(column)
            if column in CSV_REQUIRED and (raw is None or not raw.strip()):
                raise ValidationError(f"[{column}] 필수 값이 비어 있습니다.")
            return raw or ""

        def check(column: str, parse: Callable[[str], T]) -> T:
            try:
                return parse(value(column))
            except ValidationError as exc:
                if exc.message.startswith("["):
                    raise
                raise ValidationError(f"[{column}] {exc.message}") from None

        category = check("category", normalize_category)
        if category not in categories:
            raise ValidationError(f"[category] 등록되지 않은 카테고리입니다: {category}")
        return Transaction(
            id=format_id(0),  # 저장 직전에 실제 id를 부여한다
            date=check("date", parse_date),
            type=check("type", parse_type),
            category=category,
            amount=check("amount", parse_amount),
            memo=normalize_memo(value("memo")),
            tags=parse_tags(value("tags")),
        )

    @staticmethod
    def _check_output_dir(out: Path) -> None:
        if not out.parent.is_dir():
            raise DataFileError(f"출력 폴더가 존재하지 않습니다: {out.parent}", "폴더를 먼저 만들거나 다른 경로를 지정하세요.")
        if out.is_dir():
            raise DataFileError(f"출력 경로가 폴더입니다: {out}", "파일 이름까지 지정하세요. 예: --out export.csv")


@dataclass(slots=True)
class Services:
    """CLI가 사용하는 서비스 묶음 + 초기화 안내 메시지."""

    data_dir: Path
    transactions: TransactionService
    categories: CategoryService
    budgets: BudgetService
    csv: CsvService
    notices: list[str] = field(default_factory=list)


def create_services(data_dir: Path) -> Services:
    """데이터 폴더/파일을 준비하고 서비스 객체를 조립한다(의존성 주입 지점)."""
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        repo = TransactionRepository(data_dir / TRANSACTIONS_FILE)
        category_store = CategoryStore(data_dir / CATEGORIES_FILE)
        budget_store = BudgetStore(data_dir / BUDGETS_FILE)
        created = [s.path.name for s in (repo, category_store, budget_store) if s.ensure_file()]
        seeded = category_store.ensure_defaults()
    except OSError as exc:
        raise DataFileError(
            f"데이터 폴더를 준비할 수 없습니다: {data_dir} ({exc.strerror})",
            "--data-dir 옵션으로 쓰기 가능한 폴더를 지정하세요.",
        ) from None

    notices: list[str] = []
    if created:
        notices.append(f"저장 파일을 새로 만들었습니다: {', '.join(created)} (위치: {data_dir.resolve()})")
    if seeded:
        notices.append(f"카테고리가 비어 있어 기본 카테고리를 만들었습니다: {', '.join(DEFAULT_CATEGORIES)}")

    transactions = TransactionService(repo, category_store)
    return Services(
        data_dir=data_dir,
        transactions=transactions,
        categories=CategoryService(category_store, repo),
        budgets=BudgetService(budget_store, transactions),
        csv=CsvService(repo, category_store),
        notices=notices,
    )

