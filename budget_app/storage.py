"""저장소 계층: JSONL 파일 입출력만 책임진다.

설계 원칙
- 읽기는 항상 제너레이터(yield)로 한 줄씩 흘려보낸다 → 파일 크기와 무관하게 메모리 일정.
- 추가(add)는 파일 끝에 한 줄 append.
- 수정/삭제/일괄 추가는 "임시 파일에 전부 쓴 뒤 os.replace()로 원자적 교체".
  쓰는 도중 프로그램이 죽어도 원본 파일은 그대로 남는다(반쯤 쓰인 파일이 생기지 않음).
- 손상된 줄은 건너뛰며 경고만 남기고, 재작성 시에도 원문 그대로 보존한다(데이터 유실 방지).
"""

import json
import logging
import os
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import IO, Any, Callable, Final, Iterable, Iterator, Mapping

from .errors import DataFileError, ValidationError
from .models import (
    Transaction,
    format_id,
    id_number,
    normalize_category,
    normalize_id,
    parse_amount,
    parse_month,
)

logger = logging.getLogger("budget_app")

TRANSACTIONS_FILE: Final = "transactions.jsonl"
CATEGORIES_FILE: Final = "categories.jsonl"
BUDGETS_FILE: Final = "budgets.jsonl"
DEFAULT_CATEGORIES: Final[tuple[str, ...]] = ("food", "transport", "rent", "salary", "shopping", "etc")


@contextmanager
def atomic_open(path: Path, newline: str | None = "\n") -> Iterator[IO[str]]:
    """같은 폴더의 임시 파일에 쓰고, 성공했을 때만 대상 파일과 교체한다.

    - 같은 폴더에 만들어야 os.replace()가 같은 파일시스템 안의 rename(원자적)이 된다.
    - fsync로 디스크 기록을 보장한 뒤 교체한다.
    - 예외가 나면 임시 파일만 지우고 원본은 건드리지 않는다.
    """
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as tmp:
            yield tmp
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


class JsonlFile:
    """JSON Lines 파일 1개에 대한 저수준 입출력(한 줄 = JSON 객체 1개)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def dumps(record: Mapping[str, Any]) -> str:
        return json.dumps(record, ensure_ascii=False)

    def ensure_exists(self) -> bool:
        """파일이 없으면 빈 파일을 만든다. 새로 만들었으면 True."""
        if self.path.exists():
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()
        return True

    def iter_lines(self) -> Iterator[tuple[int, str]]:
        """(줄 번호, 원문) 을 한 줄씩 yield. 빈 줄은 건너뛴다."""
        if not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as f:
                for lineno, line in enumerate(f, start=1):
                    text = line.strip()
                    if text:
                        yield lineno, text
        except UnicodeDecodeError:
            raise DataFileError(
                f"{self.path} 파일을 UTF-8로 읽을 수 없습니다.",
                "파일이 손상되었을 수 있습니다. 백업본으로 교체하거나 깨진 줄을 삭제하세요.",
            ) from None

    def iter_records(self) -> Iterator[tuple[int, dict[str, Any]]]:
        """(줄 번호, dict) 를 한 줄씩 yield. JSON이 깨진 줄은 경고 후 건너뛴다."""
        for lineno, text in self.iter_lines():
            record = self.loads(text)
            if record is None:
                logger.warning(f"{self.path.name} {lineno}행이 손상되어 건너뜁니다.")
                continue
            yield lineno, record

    def append(self, record: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prefix = "\n" if self._missing_trailing_newline() else ""
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(prefix + self.dumps(record) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def rewrite(self, lines: Iterable[str]) -> None:
        """lines(제너레이터 가능)를 임시 파일에 흘려 쓴 뒤 원자적으로 교체."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with atomic_open(self.path) as tmp:
            for line in lines:
                tmp.write(line + "\n")

    @staticmethod
    def loads(text: str) -> dict[str, Any] | None:
        try:
            record = json.loads(text)
        except json.JSONDecodeError:
            return None
        return record if isinstance(record, dict) else None

    def _missing_trailing_newline(self) -> bool:
        """사람이 직접 편집해 마지막 줄바꿈이 빠진 경우, 다음 줄과 붙지 않게 한다."""
        if not self.path.exists() or self.path.stat().st_size == 0:
            return False
        with self.path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b"\n"


class TransactionRepository:
    """거래 저장소. Transaction 객체 <-> transactions.jsonl 변환과 CRUD를 담당한다.

    비즈니스 규칙(카테고리 존재 여부, 입력 검증 흐름)은 모른다 → services 계층의 몫.
    """

    def __init__(self, path: Path) -> None:
        self._file = JsonlFile(path)

    @property
    def path(self) -> Path:
        return self._file.path

    def ensure_file(self) -> bool:
        return self._file.ensure_exists()

    def iter_all(self) -> Iterator[Transaction]:
        """저장된 순서대로 거래를 하나씩 yield (파일 전체를 메모리에 올리지 않음)."""
        for lineno, record in self._file.iter_records():
            tx = self._to_transaction(record)
            if tx is None:
                logger.warning(f"{self.path.name} {lineno}행의 거래 데이터가 올바르지 않아 건너뜁니다.")
                continue
            yield tx

    def get(self, tx_id: str) -> Transaction | None:
        return next((tx for tx in self.iter_all() if tx.id == tx_id), None)

    def next_id_number(self) -> int:
        return max((id_number(tx.id) for tx in self.iter_all()), default=0) + 1

    def next_id(self) -> str:
        return format_id(self.next_id_number())

    def count_by_category(self, category: str) -> int:
        return sum(1 for tx in self.iter_all() if tx.category == category)

    def add(self, tx: Transaction) -> None:
        self._file.append(tx.to_dict())

    def add_many(self, txs: Iterable[Transaction]) -> None:
        """여러 건을 한 번에 추가. 중간 실패 시 일부만 들어가는 일이 없도록 원자적 재작성."""

        def lines() -> Iterator[str]:
            for _, raw in self._file.iter_lines():
                yield raw
            for tx in txs:
                yield self._file.dumps(tx.to_dict())

        self._file.rewrite(lines())

    def update(self, updated: Transaction) -> int:
        return self._rewrite(
            lambda r: self._record_id(r) == updated.id,
            lambda tx: updated,
        )

    def delete(self, tx_id: str) -> int:
        return self._rewrite(lambda r: self._record_id(r) == tx_id, lambda tx: None)

    def replace_category(self, old: str, new: str) -> int:
        return self._rewrite(
            lambda r: str(r.get("category", "")).strip().lower() == old,
            lambda tx: replace(tx, category=new),
        )

    def _rewrite(
        self,
        select: Callable[[Mapping[str, Any]], bool],
        transform: Callable[[Transaction], Transaction | None],
    ) -> int:
        """모든 줄을 스트리밍으로 읽어, select에 해당하는 줄만 transform한 결과로 원자적 교체.

        - 대상이 아닌 줄은 원문 그대로 흘려 쓴다(전체 검증 비용 없음, 원본 표현 보존).
        - transform이 None을 돌려주면 그 줄은 삭제된다. 바뀐 줄 수를 반환한다.
        - 파싱할 수 없는 줄도 원문 그대로 보존한다(수정/삭제가 손상 데이터를 지우지 않도록).
        """
        changed = 0

        def lines() -> Iterator[str]:
            nonlocal changed
            for _, raw in self._file.iter_lines():
                record = self._file.loads(raw)
                tx = self._to_transaction(record) if record is not None and select(record) else None
                if tx is None:
                    yield raw
                    continue
                result = transform(tx)
                changed += 1
                if result is not None:
                    yield self._file.dumps(result.to_dict())

        self._file.rewrite(lines())
        return changed

    @staticmethod
    def _record_id(record: Mapping[str, Any]) -> str | None:
        try:
            return normalize_id(str(record.get("id", "")))
        except ValidationError:
            return None

    @staticmethod
    def _to_transaction(record: Mapping[str, Any]) -> Transaction | None:
        try:
            return Transaction.from_dict(record)
        except ValidationError:
            return None


class CategoryStore:
    """카테고리 목록 저장소(categories.jsonl, 한 줄 = {"name": "food"}).

    카테고리는 수십 개 수준이라 목록 전체를 읽어도 부담이 없다.
    """

    def __init__(self, path: Path) -> None:
        self._file = JsonlFile(path)

    @property
    def path(self) -> Path:
        return self._file.path

    def ensure_file(self) -> bool:
        return self._file.ensure_exists()

    def ensure_defaults(self) -> bool:
        """(안 A) 카테고리가 하나도 없으면 기본 카테고리를 생성한다. 생성했으면 True."""
        if self.names():
            return False
        self._file.rewrite(self._file.dumps({"name": name}) for name in DEFAULT_CATEGORIES)
        return True

    def names(self) -> list[str]:
        found: set[str] = set()
        for lineno, record in self._file.iter_records():
            try:
                found.add(normalize_category(str(record["name"])))
            except (KeyError, ValidationError):
                logger.warning(f"{self.path.name} {lineno}행의 카테고리 데이터가 올바르지 않아 건너뜁니다.")
        return sorted(found)

    def exists(self, name: str) -> bool:
        return name in self.names()

    def add(self, name: str) -> None:
        self._file.append({"name": name})

    def remove(self, name: str) -> None:
        remaining = [n for n in self.names() if n != name]
        self._file.rewrite(self._file.dumps({"name": n}) for n in remaining)


class BudgetStore:
    """월별 예산 저장소(budgets.jsonl, 한 줄 = {"month": "2024-01", "amount": 500000})."""

    def __init__(self, path: Path) -> None:
        self._file = JsonlFile(path)

    @property
    def path(self) -> Path:
        return self._file.path

    def ensure_file(self) -> bool:
        return self._file.ensure_exists()

    def all(self) -> dict[str, int]:
        budgets: dict[str, int] = {}
        for lineno, record in self._file.iter_records():
            try:
                budgets[parse_month(str(record["month"]))] = parse_amount(record["amount"])
            except (KeyError, ValidationError):
                logger.warning(f"{self.path.name} {lineno}행의 예산 데이터가 올바르지 않아 건너뜁니다.")
        return budgets

    def get(self, month: str) -> int | None:
        return self.all().get(month)

    def set(self, month: str, amount: int) -> None:
        """같은 달 예산이 있으면 덮어쓴다(upsert). 원자적 재작성."""
        budgets = self.all()
        budgets[month] = amount
        self._file.rewrite(self._file.dumps({"month": m, "amount": a}) for m, a in sorted(budgets.items()))
