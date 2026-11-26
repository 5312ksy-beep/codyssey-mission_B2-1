"""거래 파일은 ID순으로 저장하고, 조회할 때 날짜 최신순으로 정렬한다."""

import csv
import heapq
import json
import os
import tempfile
from contextlib import ExitStack
from itertools import chain, islice
from pathlib import Path
from typing import Iterable, Iterator

from .models import AppError, Transaction

SORT_CHUNK_SIZE = 1000


def read_rows(path: Path) -> Iterator[dict]:
    """파일 전체를 모으지 않고 한 줄씩 읽는다."""
    with path.open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, 1):
            # 빈 줄은 건너뛰고, 한 줄을 JSON 객체 하나로 해석한다.
            if not line.strip():
                continue

            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("JSON 객체가 아닙니다.")
            except ValueError:
                raise AppError(
                    f"{path.name} {line_number}행이 손상되었습니다.",
                    "저장 파일을 백업한 뒤 해당 줄을 복구하세요. 원본은 덮어쓰지 않습니다.",
                ) from None

            yield row


def write_rows(
    path: Path,
    rows: Iterable[dict],
    columns: tuple[str, ...] | None = None,
) -> int:
    """임시 파일을 완성한 뒤 교체한다. 실패하면 원본을 유지한다."""
    # 1. 원본과 같은 폴더에 임시 파일을 준비한다.
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    count = 0

    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
            # 2. 컬럼이 지정되면 CSV로, 아니면 JSONL로 한 행씩 쓴다.
            writer = csv.DictWriter(file, fieldnames=columns) if columns else None
            if writer:
                writer.writeheader()

            for row in rows:
                if writer:
                    writer.writerow(row)
                else:
                    file.write(json.dumps(row, ensure_ascii=False) + "\n")
                count += 1

            # 3. 버퍼의 내용을 디스크에 기록한다.
            file.flush()
            os.fsync(file.fileno())

        # 4. 쓰기가 모두 끝난 경우에만 원본을 교체한다.
        os.replace(temporary, path)
        return count

    except BaseException:
        # 실패하거나 취소하면 임시 파일을 지우고 원래 오류를 전달한다.
        os.unlink(temporary)
        raise


class TransactionRepository:
    """거래 파일의 ID순 저장, 날짜 최신순 조회, 수정·삭제를 담당한다."""

    def __init__(self, path: Path):
        self.path = path

    # 파일을 한 줄씩 읽어 거래 객체를 하나씩 전달한다.
    def all(self) -> Iterator[Transaction]:
        for row in read_rows(self.path):
            yield Transaction(**row)

    # 검색은 1000건씩 임시 파일에 정렬하고 병합해 전체 거래를 메모리에 모으지 않는다.
    def latest(self) -> Iterator[Transaction]:
        with tempfile.TemporaryDirectory(prefix="budget-search-") as directory, ExitStack() as stack:
            source = self.all()
            streams = []

            while chunk := list(islice(source, SORT_CHUNK_SIZE)):
                chunk.sort(key=Transaction.sort_key, reverse=True)
                path = Path(directory) / f"{len(streams)}.jsonl"

                with path.open("w", encoding="utf-8") as file:
                    for tx in chunk:
                        file.write(json.dumps(tx.to_dict(), ensure_ascii=False) + "\n")

                file = stack.enter_context(path.open(encoding="utf-8"))
                streams.append((Transaction(**json.loads(line)) for line in file))

            yield from heapq.merge(*streams, key=Transaction.sort_key, reverse=True)

    # 현재 가장 큰 id 번호보다 1 큰 값을 다음 번호로 사용한다.
    def next_number(self) -> int:
        return max((int(tx.id[3:]) for tx in self.all()), default=0) + 1

    # 저장할 때는 ID가 작은 거래부터 정렬한다. ID 자체는 바꾸지 않는다.
    def save(self, transactions: Iterable[Transaction]) -> None:
        ordered = sorted(transactions, key=lambda tx: int(tx.id[3:]))
        write_rows(self.path, (tx.to_dict() for tx in ordered))

    # 기존 거래와 추가할 거래를 공통 저장 함수에 전달한다.
    def add(self, transactions: list[Transaction]) -> None:
        self.save(chain(self.all(), transactions))

    # 대상 id를 제외한 뒤 수정 거래를 넣는다. updated가 없으면 삭제다.
    def replace(self, tx_id: str, updated: Transaction | None = None) -> None:
        remaining = (tx for tx in self.all() if tx.id != tx_id)
        added = [] if updated is None else [updated]

        self.save(chain(remaining, added))
