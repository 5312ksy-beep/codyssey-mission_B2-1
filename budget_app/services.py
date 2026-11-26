"""카테고리 확인, 거래 관리, 요약, CSV 처리 규칙."""

import csv
import heapq
from contextlib import closing
from pathlib import Path
from typing import Iterator

from .models import (
    AppError,
    Transaction,
    normalize_category,
    normalize_id,
    parse_amount,
    parse_date,
    parse_month,
    parse_type,
)
from .storage import TransactionRepository, read_rows, write_rows

# CSV 입출력에 사용할 컬럼 순서와 최초 실행 시 등록할 카테고리
CSV_COLUMNS = ("date", "type", "category", "amount", "memo", "tags")
DEFAULT_CATEGORIES = ("food", "transport", "rent", "salary", "shopping", "etc")


class BudgetApp:
    def __init__(self, data_dir: Path):
        # 저장 폴더와 파일 3개를 준비한다.
        data_dir.mkdir(parents=True, exist_ok=True)
        self.paths = {
            name: data_dir / f"{name}.jsonl"
            for name in ("transactions", "categories", "budgets")
        }

        for path in self.paths.values():
            path.touch(exist_ok=True)

        # 거래는 필요할 때 저장소를 통해 한 건씩 읽는다.
        self.transactions = TransactionRepository(self.paths["transactions"])

        # 카테고리를 불러오고, 비어 있으면 기본 목록을 저장한다.
        self.categories = [row["name"] for row in read_rows(self.paths["categories"])]
        if not self.categories:
            self.categories = list(DEFAULT_CATEGORIES)
            write_rows(self.paths["categories"], ({"name": name} for name in self.categories))

        # 월별 예산은 월을 키로 하는 딕셔너리에 담는다.
        self.budgets = {
            parse_month(row["month"]): parse_amount(row["amount"])
            for row in read_rows(self.paths["budgets"])
        }

    # 공통 검사: 거래에 사용할 카테고리가 등록되어 있는지 확인한다.
    def require_category(self, name: str) -> str:
        name = normalize_category(name)

        if name not in self.categories:
            raise AppError(
                "등록되지 않은 카테고리입니다: " + name,
                "category list로 확인하거나 category add로 등록하세요.",
            )

        return name

    # 거래 추가: id 발급 → 값 검사 → 카테고리 확인 → 저장
    def add(self, data: dict) -> Transaction:
        tx = Transaction(id=f"TX-{self.transactions.next_number():06d}", **data)
        self.require_category(tx.category)

        self.transactions.add([tx])
        return tx

    # 거래 목록: 파일을 한 건씩 읽으며 최신 거래 N건만 메모리에 유지한다.
    def recent(self, limit: int = 10) -> Iterator[Transaction]:
        if limit < 1:
            raise AppError("--limit은 1 이상이어야 합니다.")

        yield from heapq.nlargest(limit, self.transactions.all(), key=Transaction.sort_key)

    # 거래 검색: 조건을 검사한 뒤 모든 조건에 맞는 거래만 전달한다.
    def search(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        category: str | None = None,
        type: str | None = None,
        keyword: str | None = None,
        tag: str | None = None,
    ) -> Iterator[Transaction]:
        # 검색 조건 자체가 올바른지 먼저 확인한다.
        start = parse_date(date_from) if date_from is not None else None
        end = parse_date(date_to) if date_to is not None else None

        if start and end and start > end:
            raise AppError("시작일이 종료일보다 늦습니다.", "--from을 --to보다 이르거나 같은 날짜로 지정하세요.")

        if category is not None:
            category = self.require_category(category)

        if type is not None:
            type = parse_type(type)

        # 최신순으로 받은 거래 중 조건에 맞는 것만 전달한다. 종료 시 임시 파일도 정리한다.
        with closing(self.transactions.latest()) as transactions:
            for tx in transactions:
                if (start and tx.date < start) or (end and tx.date > end):
                    continue

                if (category and tx.category != category) or (type and tx.type != type):
                    continue

                if keyword and keyword.lower() not in tx.memo.lower():
                    continue

                if tag and tag.lower() not in [value.lower() for value in tx.tags]:
                    continue

                yield tx

    # id로 거래 한 건 찾기: 수정과 삭제에서 함께 사용한다.
    def get(self, tx_id: str) -> Transaction:
        tx_id = normalize_id(tx_id)

        for tx in self.transactions.all():
            if tx.id == tx_id:
                return tx

        raise AppError("존재하지 않는 거래 id입니다: " + tx_id, "list 또는 search로 id를 확인하세요.")

    # 거래 수정: 원본 값을 복사하고 지정한 항목만 바꿔 새 거래를 만든다.
    def update(self, tx_id: str, changes: dict) -> Transaction:
        if not changes:
            raise AppError("수정할 항목이 없습니다.", "예: update --id 1 --amount 3000")

        before = self.get(tx_id)
        data = before.to_dict()
        data.update(changes)

        updated = Transaction(**data)
        self.require_category(updated.category)

        self.transactions.replace(before.id, updated)
        return updated

    # 거래 삭제: 존재 여부를 확인한 뒤 해당 id를 제외하고 저장한다.
    def delete(self, tx_id: str) -> None:
        tx = self.get(tx_id)
        self.transactions.replace(tx.id)

    # 카테고리 추가: 중복을 확인하고 저장에 성공하면 메모리 목록도 갱신한다.
    def category_add(self, name: str) -> None:
        name = normalize_category(name)
        if name in self.categories:
            raise AppError("이미 등록된 카테고리입니다.", "다른 이름을 입력하세요.")

        names = sorted(self.categories + [name])
        write_rows(self.paths["categories"], ({"name": value} for value in names))
        self.categories = names

    # 카테고리 삭제: 마지막 카테고리와 사용 중인 카테고리는 보호한다.
    def category_remove(self, name: str) -> None:
        name = self.require_category(name)

        if len(self.categories) == 1:
            raise AppError("마지막 카테고리는 삭제할 수 없습니다.", "다른 카테고리를 먼저 추가하세요.")

        if any(tx.category == name for tx in self.transactions.all()):
            raise AppError("사용 중인 카테고리는 삭제할 수 없습니다.", "해당 거래를 수정하거나 삭제한 뒤 다시 시도하세요.")

        names = [value for value in self.categories if value != name]
        write_rows(self.paths["categories"], ({"name": value} for value in names))
        self.categories = names

    # 예산 설정: 지정한 월의 금액을 추가하거나 덮어쓴다.
    def set_budget(self, month: str, amount: str | int) -> None:
        budgets = self.budgets.copy()
        budgets[parse_month(month)] = parse_amount(amount)

        write_rows(
            self.paths["budgets"],
            ({"month": key, "amount": value} for key, value in sorted(budgets.items())),
        )
        self.budgets = budgets

    # 월별 요약: 거래를 한 번 훑으며 수입·지출과 카테고리별 합계를 계산한다.
    def summary(self, month: str, top: int = 3) -> dict:
        month = parse_month(month)

        if top < 1:
            raise AppError("--top은 1 이상이어야 합니다.")

        income = expense = count = 0
        by_category = {}

        for tx in self.transactions.all():
            if not tx.date.startswith(month):
                continue

            count += 1
            if tx.type == "income":
                income += tx.amount
            else:
                expense += tx.amount
                by_category[tx.category] = by_category.get(tx.category, 0) + tx.amount

        return {
            "count": count,
            "income": income,
            "expense": expense,
            "balance": income - expense,
            "budget": self.budgets.get(month),
            "top": sorted(by_category.items(), key=lambda item: (-item[1], item[0]))[:top],
        }

    # CSV 내보내기: 기간 조건과 출력 경로를 확인한 뒤 해당 거래만 저장한다.
    def export_csv(
        self,
        out: Path,
        month: str | None,
        date_from: str | None,
        date_to: str | None,
    ) -> int:
        if not (month or date_from or date_to) or (month and (date_from or date_to)):
            raise AppError("내보낼 기간 조건을 한 가지 방식으로 지정하세요.", "--month YYYY-MM 또는 --from/--to를 사용하세요.")

        month = parse_month(month) if month else None

        if any(
            out.resolve() == path.resolve() or (out.exists() and out.samefile(path))
            for path in self.paths.values()
        ):
            raise AppError("저장 파일에 CSV를 덮어쓸 수 없습니다.", "별도의 CSV 파일 경로를 지정하세요.")

        # CSV에는 id를 빼고, 태그 목록을 쉼표로 연결한 문자열로 저장한다.
        def rows() -> Iterator[dict]:
            for tx in self.search(date_from, date_to):
                if month is None or tx.date.startswith(month):
                    row = tx.to_dict()
                    row.pop("id")
                    row["tags"] = ",".join(tx.tags)
                    yield row

        return write_rows(out, rows(), CSV_COLUMNS)

    # CSV 가져오기: 정상 행과 오류 행을 나눠 모은 뒤 정상 행만 한 번에 저장한다.
    def import_csv(self, source: Path) -> tuple[int, list[str]]:
        valid, errors = [], []
        start = self.transactions.next_number()

        with source.open(encoding="utf-8-sig", newline="") as file:
            # 파일 전체에 적용되는 헤더 규칙을 먼저 검사한다.
            reader = csv.DictReader(file, strict=True)
            names = [name.strip().lower() for name in reader.fieldnames or []]

            if not set(CSV_COLUMNS[:4]).issubset(names) or len(names) != len(set(names)):
                raise AppError("CSV 필수 헤더가 없거나 중복되었습니다.", "필수: date,type,category,amount / 선택: memo,tags")

            reader.fieldnames = names

            # 각 행은 거래 값과 카테고리를 검사하고, 실패 사유를 기록한다.
            for row in reader:
                try:
                    if None in row:
                        raise AppError("컬럼보다 값이 많습니다.", "쉼표가 들어간 메모·태그는 큰따옴표로 감싸세요.")

                    data = {name: row.get(name) or "" for name in CSV_COLUMNS}
                    tx = Transaction(id=f"TX-{start + len(valid):06d}", **data)
                    self.require_category(tx.category)
                    valid.append(tx)

                except AppError as error:
                    errors.append(f"{reader.line_num}행: {error} / {error.hint}")

        # CSV 문법 오류·인코딩 오류가 있으면 여기까지 오지 않으므로 전부 취소된다.
        if valid:
            self.transactions.add(valid)

        return len(valid), errors
