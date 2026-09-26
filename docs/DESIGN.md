# 설계 설명

이 문서는 "왜 이렇게 만들었는가"를 정리합니다. 사용법은 [README.md](../README.md)를 보세요.

---

## 1. 모듈 분리: 계층별 책임

```text
cli.py ──▶ services.py ──▶ storage.py ──▶ (data/*.jsonl)
  │             │               │
  └─────────────┴───────────────┴──▶ models.py, errors.py   (모든 계층이 공유)
decorators.py : cli의 명령 함수에 붙는 공통 기능
```

| 모듈 | 책임 | 하지 않는 일 |
| --- | --- | --- |
| `models.py` | 데이터 구조(`Transaction`, `SearchFilter`, `MonthlySummary`, `ImportReport`)와 값 검증(`parse_date`, `parse_amount` 등) | 파일 I/O, print/input |
| `storage.py` | JSONL 파일 읽기/쓰기. 스트리밍 읽기, append, 원자적 재작성 | "카테고리가 등록돼 있어야 한다" 같은 규칙 판단 |
| `services.py` | 비즈니스 규칙. 카테고리 존재 확인, 사용 중인 카테고리 보호, 요약 계산, CSV 검증 정책 | 콘솔 입출력 |
| `cli.py` | argparse 명령 정의, 대화형 재입력, 결과 출력 형식 | 규칙 판단, 파일 형식 처리 |
| `decorators.py` | 예외를 메시지로 변환, 실행 로그, 시간 측정 | 명령별 로직 |
| `errors.py` | 오류 타입 (원인, 힌트, 종료 코드) | 출력 |

**나눈 기준은 "이게 바뀌면 어느 파일만 고치면 되는가"입니다.**

- 저장 포맷을 JSONL에서 SQLite로 바꾸면 → `storage.py`만 교체하면 됩니다. services는 `iter_all()`, `add()`, `update()` 같은 메서드 이름만 알고 있습니다.
- 콘솔 대신 웹 화면을 붙이면 → `cli.py`만 새로 만들면 됩니다. services는 print를 하지 않고 값을 반환하므로 그대로 씁니다.
- "금액 상한 1억" 같은 규칙이 생기면 → `models.parse_amount` 한 곳만 고치면 됩니다. 대화형 add, update 옵션, CSV import, 저장 파일 로딩이 모두 이 함수를 쓰므로 동시에 적용됩니다.

의존 방향은 `cli → services → storage → models` 한쪽으로만 흐릅니다. 아래 계층은 위 계층을 import하지 않습니다.

---

## 2. 클래스별 책임 경계

| 클래스 | 경계를 정한 기준 |
| --- | --- |
| `Transaction` (frozen dataclass) | 거래 1건의 값. `frozen=True`라서 수정하려면 `dataclasses.replace()`로 새 객체를 만들어야 하고, 덕분에 "변경 전/후" 비교(`before == after`)가 안전합니다 |
| `JsonlFile` | 포맷을 모르는 저수준 파일 도구. 줄 단위 읽기, append, 원자적 교체만 합니다 |
| `TransactionRepository` | `Transaction` ↔ JSON 한 줄 변환과 CRUD. **규칙은 모릅니다.** 예를 들어 없는 카테고리여도 저장하라고 하면 저장합니다 |
| `CategoryStore`, `BudgetStore` | 파일마다 저장소 1개. 데이터 모양과 수명이 서로 다르기 때문입니다 |
| `TransactionService` | 거래 규칙. 카테고리 존재 확인, 없는 id를 `NotFoundError`로 처리, 최신순 정렬 |
| `CategoryService` | 카테고리 삭제 규칙. 사용 중이면 막고, 대체 카테고리를 주면 거래를 먼저 옮긴 뒤 삭제 |
| `BudgetService` | 예산 저장과 월별 요약(사용률, 초과 금액) |
| `CsvService` | CSV 스키마 검증과 import 정책(부분 성공, strict, dry-run, 리포트) |

**Repository와 Service를 나눈 기준은 "파일을 어떻게 다루는가"와 "무엇을 허용하는가"의 분리입니다.**
예를 들어 `category remove`에서 "사용 중인지 세기"는 Repository(`count_by_category`)가 하고, "사용 중이면 막을지 옮길지"는 Service(`CategoryService.remove`)가 결정합니다.

---

## 3. 파일 기반 update/delete를 안전하게 처리한 방법

`storage.py`의 `atomic_open()`과 `TransactionRepository._rewrite()`가 담당합니다.

1. 원본을 **한 줄씩 읽으면서** 같은 폴더의 임시 파일(`.transactions.jsonl.xxxx.tmp`)에 씁니다.
   대상 줄만 바꾸거나 빼고, 나머지 줄은 **원문 그대로** 복사합니다.
2. 다 쓰면 `flush()`와 `os.fsync()`로 디스크 기록을 보장합니다.
3. `os.replace(tmp, 원본)`로 교체합니다. 같은 폴더 안의 rename은 **원자적**이어서, 다른 프로그램이 보는 파일은 "완전한 이전 파일"이거나 "완전한 새 파일" 둘 중 하나뿐입니다.
4. 쓰는 도중 예외가 나거나 Ctrl+C를 누르면 임시 파일만 지웁니다. **원본은 한 글자도 바뀌지 않습니다.**
   → `tests/test_budget_app.py::test_failed_rewrite_keeps_original`에서 확인합니다.

추가로 챙긴 점:

- **없는 id는 쓰기 전에 확인합니다.** `get()`으로 먼저 찾아서 없으면 `NotFoundError`를 내고, 파일은 건드리지 않습니다.
- **손상된 줄은 보존합니다.** 파싱할 수 없는 줄도 원문 그대로 복사하므로, delete 한 번에 다른 데이터가 사라지지 않습니다.
- **import도 원자적입니다.** 여러 건을 한 줄씩 append하다 중간에 죽으면 일부만 들어가므로, 기존 줄과 새 줄을 한 번에 재작성합니다.
- **add는 append를 씁니다.** 한 줄만 붙이면 되므로 전체 재작성보다 훨씬 쌉니다. 사람이 직접 편집해 마지막 줄바꿈이 빠졌어도 줄이 붙지 않게 처리했습니다(`_missing_trailing_newline`).
- **카테고리 교체 삭제는 순서를 정했습니다.** "거래 이동 → 카테고리 삭제" 순서라서, 중간에 실패해도 "쓰이지 않는 카테고리가 남는" 안전한 상태만 생깁니다. 반대 순서였다면 "없는 카테고리를 가리키는 거래"가 남았을 것입니다.

---

## 4. 제너레이터 스트리밍

### 구현

```python
# storage.py: 파일을 한 줄씩 흘려보내는 파이프라인의 시작
def iter_lines(self) -> Iterator[tuple[int, str]]:
    with self.path.open("r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            if line.strip():
                yield lineno, line.strip()

def iter_all(self) -> Iterator[Transaction]:          # JSON → Transaction
    for lineno, record in self._file.iter_records():
        ...
        yield tx

# services.py: 조건 필터도 제너레이터
def stream(self, flt) -> Iterator[Transaction]:
    for tx in self._repo.iter_all():
        if flt is None or flt.matches(tx):
            yield tx

# 최신순 상위 N건: 스트림을 한 번 훑으며 크기 N짜리 힙만 유지
def recent(self, limit): return heapq.nlargest(limit, self.stream(), key=Transaction.sort_key)
```

`iter_lines → iter_records → iter_all → stream → nlargest / summarize / export`로 이어지는 파이프라인입니다. 각 단계는 **한 번에 한 건씩만** 다음 단계로 넘깁니다.

- `list --limit N`: `heapq.nlargest`가 N건만 메모리에 둡니다. 전체를 정렬하지 않습니다.
- `summary`: 거래 목록을 보관하지 않고 합계 숫자만 누적합니다.
- `export`: 한 줄 읽을 때마다 CSV 한 줄을 씁니다.
- `update/delete`: 읽기 제너레이터를 바로 임시 파일 쓰기에 연결합니다(`rewrite(lines())`).
- `search`(`--limit` 없음): 필터링은 스트리밍이고, 최신순 정렬은 **조건에 맞은 결과만** 대상으로 합니다.

"최신순"은 날짜 기준입니다. 과거 날짜를 나중에 import할 수 있으므로 파일 순서와 날짜 순서가 다를 수 있습니다. 그래서 파일을 거꾸로 읽는 대신, 힙으로 상위 N건을 고르는 방식을 택했습니다.

### 유리한 이유 (실측)

거래 10만 건(12.7MB) 파일에서 `tracemalloc`으로 잰 최대 메모리:

| 명령 | 최대 메모리 |
| --- | --- |
| `list --limit 10` | 약 0.2MB |
| `summary --month 2024-06` | 약 0.2MB |
| `update --id ...` / `delete --id ...` | 약 0.2MB |
| `search --category food --q 점심` (결과 2,200건) | 약 1.3MB (결과 크기만큼) |

전체를 `readlines()`나 `list`로 올렸다면 Transaction 객체 10만 개가 수십 MB를 차지했을 것입니다. 스트리밍에서는 **메모리가 파일 크기가 아니라 결과 크기에 비례**합니다. 게다가 첫 결과를 만들 때 파일 전체를 기다리지 않고, 파일 핸들도 `with` 블록이 끝나면 자동으로 닫힙니다.

---

## 5. 데코레이터로 분리한 공통 기능

`decorators.py`

| 데코레이터 | 하는 일 | 적용 위치 |
| --- | --- | --- |
| `@handle_errors` | `AppError` → `[오류] 원인` + `[힌트] 해결책` + 종료 코드. Ctrl+C → 130, 파일 오류 → 3. 예상 못한 예외는 요약만 화면에 보이고, 스택트레이스는 `app.log`에만 기록 | `cli.dispatch` (모든 명령의 진입점) |
| `@log_execution` | 명령의 시작, 종료(결과 코드), 실패를 `app.log`에 기록 | 모든 `cmd_*` 함수 |
| `@timed` | 실행 시간을 측정해 DEBUG 로그로 남김 (`--verbose`면 화면에도 표시) | 모든 `cmd_*` 함수 |

```python
@log_execution
@timed
def cmd_delete(args, s):
    tx = s.transactions.delete(args.id)     # 명령 함수에는 try/except도, 로그 코드도 없습니다
    print(f"[삭제 완료] {format_tx(tx)}")
    return EXIT_OK
```

분리한 이유:

- **중복 제거와 일관성.** 명령이 13개인데 각자 try/except와 로그를 쓰면, 어떤 명령은 스택트레이스를 흘리고 어떤 명령은 종료 코드를 빼먹는 식으로 **정책이 제각각**이 됩니다. 데코레이터 한 곳에서 처리하면 "스택트레이스 금지, 0이 아닌 종료 코드" 요구사항이 모든 명령에 똑같이 보장됩니다.
- **가독성.** 명령 함수에는 핵심 로직만 남습니다.
- **변경이 쉬움.** 예를 들어 오류 메시지 형식을 바꾸거나 로그를 JSON으로 바꿀 때 한 파일만 고치면 됩니다. 새 명령도 데코레이터만 붙이면 같은 정책을 따릅니다.
- **계층 분리.** services와 storage는 `raise ValidationError(원인, 힌트)`만 합니다. 이 오류를 **화면에 어떻게 보여 줄지는 CLI 쪽 데코레이터가 결정**하므로, 서비스 코드는 콘솔을 몰라도 됩니다.

---

## 6. 타입 힌트의 이점 (실제 코드 예)

```python
TxType = Literal["income", "expense"]

@dataclass(frozen=True, slots=True)
class Transaction:
    id: str
    type: TxType
    amount: int
    tags: tuple[str, ...] = ()

def parse_type(value: str) -> TxType: ...
def recent(self, limit: int = 10) -> list[Transaction]: ...
def stream(self, flt: SearchFilter | None = None) -> Iterator[Transaction]: ...
def get_budget(self, month: str) -> int | None: ...
def handle_errors(func: Callable[P, int]) -> Callable[P, int]: ...   # ParamSpec
```

| 예 | 얻는 이점 |
| --- | --- |
| `type: Literal["income", "expense"]` | 허용 값이 코드에 문서로 남습니다. mypy나 IDE가 `tx.type == "incom"` 같은 오타를 잡아 줍니다 |
| `get_budget(...) -> int \| None` | "예산이 없을 수 있다"는 계약이 드러납니다. 호출하는 쪽(`print_summary`)이 None 처리를 빠뜨리면 정적 검사에 걸립니다 |
| `stream(...) -> Iterator[Transaction]` | 리스트가 아닌 **한 번만 소비되는 스트림**이라는 점이 시그니처에 드러나, `len()`을 호출하는 실수를 막습니다 |
| `tags: tuple[str, ...]` + `frozen=True` | 거래 객체를 불변으로 다룬다는 의도가 드러납니다 |
| `Callable[P, int]` (ParamSpec) | 데코레이터를 씌워도 원래 함수의 인자 타입이 유지되고, "명령 함수는 종료 코드(int)를 반환한다"는 규칙이 강제됩니다 |

확인 방법: VS Code(Pylance)에서 `s.budgets.get_budget(m) + 1`처럼 쓰면 `Operator "+" not supported for "None"` 경고가 뜹니다. `python -m mypy budget_app`(선택 사항, 외부 도구)으로도 검사할 수 있습니다. 런타임 검증은 `models.parse_*`가 따로 담당합니다. 타입 힌트는 **개발 중에** 계약을 확인하는 도구이고, 사용자 입력 검증을 대신하지는 않습니다.

---

## 7. JSONL을 선택한 이유 (CSV와 비교)

| 기준 | JSONL | CSV |
| --- | --- | --- |
| 목록 필드(`tags`) | `["meal","lunch"]` 배열 그대로 저장 | `"meal,lunch"` 문자열로 인코딩하고 다시 split 해야 함 |
| 타입 보존 | 숫자, 문자열, 배열 구분이 유지됨 | 모든 값이 문자열 |
| 필드 추가(스키마 변경) | 새 키를 추가해도 기존 줄과 호환 | 헤더 변경 시 기존 파일과 열 위치 문제가 생김 |
| 손상 격리 | 한 줄이 깨져도 **그 줄만** 건너뜀 | 따옴표 하나가 안 닫히면 **이후 행 전체**가 어긋날 수 있음 |
| append | 한 줄 추가로 끝남 | 가능하지만 헤더 관리가 필요 |
| 사람/엑셀 친화성 | 엑셀에서 바로 열 수 없음 | 엑셀로 바로 열림 |
| 파일 크기 | 매 줄 키 이름이 반복되어 더 큼 | 더 작음 |

**선택: JSONL.** 저장 포맷은 프로그램이 관리하는 "내부 데이터"이므로 **정확성, 확장성, 손상 격리**가 가장 중요하다고 판단했습니다. 스트리밍 처리와도 궁합이 좋습니다(줄 = 레코드).
CSV의 장점인 엑셀 호환은 `export`/`import` 명령으로 따로 제공하므로, 두 포맷의 장점을 모두 챙길 수 있습니다.

---

## 8. 거래가 10만 건으로 늘어나면

### 실측 (10만 건, 12.7MB, Windows 노트북, 측정 편차 있음)

| 명령 | 시간 | 병목 |
| --- | --- | --- |
| `list --limit 10` | 약 1.3~3.5초 | 전체 줄의 JSON 파싱과 `Transaction.from_dict` 검증 |
| `summary`, `search`, `export` | 약 1.4~3.5초 | 위와 같음 (조건과 상관없이 전 구간을 스캔) |
| `update`, `delete` | 약 1.4~3.5초 | 존재 확인 1회 스캔 + 12MB 파일 재작성 |
| `add` | 약 1초 이상 | `next_id()`가 최대 id를 찾으려고 전체를 스캔 |

메모리는 0.2MB 수준으로 문제가 없습니다. **병목은 CPU(매번 전체 파싱)와 I/O(매번 전체 재작성)** 입니다.

프로파일링 결과, 시간의 절반 이상이 `from_dict`(값 재검증)와 `json.loads`에 쓰였습니다.
그래서 이미 한 번 개선했습니다. update/delete 재작성 때 **대상이 아닌 줄은 검증 없이 원문 그대로 복사**하게 바꿔서 5.8초 → 약 1.4초가 됐습니다.

### 추가 개선 방향 (효과가 큰 순서)

1. **id 카운터 분리.** `meta.json`에 `last_id`를 저장하면 add가 O(1)이 됩니다.
2. **월별 파일 분할.** `transactions/2024-01.jsonl`처럼 나누면, summary와 export는 해당 월 파일만 읽고, update와 delete도 한 달치 파일만 재작성합니다.
3. **인덱스 파일.** `id → 바이트 오프셋` 인덱스로 get을 바로 찾습니다(seek).
4. **요약 캐시.** 월별 합계를 캐시해 두고, 거래가 바뀐 달만 무효화합니다.
5. **삭제 표시(tombstone)와 주기적 압축.** delete와 update를 "변경 기록 append"로 처리하고, 가끔 한 번만 전체를 재작성합니다.
6. **규모가 더 커지면 SQLite(표준 라이브러리 `sqlite3`)로 전환.** 인덱스와 트랜잭션을 DB가 제공합니다. 저장소 계층이 분리되어 있으므로 `TransactionRepository`만 교체하면 됩니다.

---

## 9. import CSV에 깨진 행이 섞이면

사용자 신뢰를 위한 원칙: **① 조용히 버리지 않는다 ② 절반만 저장된 상태를 만들지 않는다 ③ 선택권을 준다.**

| 단계 | 동작 |
| --- | --- |
| 1. 파일 단위 검사 | 파일 없음, UTF-8 아님, 헤더 없음, 필수 컬럼 누락 → **아무것도 저장하지 않고** 종료 (exit 3) |
| 2. 행 단위 검증 | 모든 행을 **먼저 검증만** 합니다. 행마다 `줄 번호 + [컬럼] 사유`를 기록합니다 (날짜, 타입, 금액, 미등록 카테고리, 값 개수 불일치, 필수 값 누락) |
| 3. 정책 선택 | 기본은 **부분 성공**(올바른 행만 저장). `--strict`는 **전체 롤백**(하나라도 깨지면 0건). `--dry-run`은 검증만 |
| 4. 원자적 저장 | 올바른 행은 **한 번의 원자적 재작성**으로 반영 → 중간에 죽어도 0건 또는 전체 중 하나 |
| 5. 리포트 | `imported=N, skipped=M`과 행별 사유를 출력. `--error-report`는 거부된 행을 원본 컬럼 그대로 CSV로 저장해서, **고친 뒤 같은 파일을 다시 import**할 수 있게 합니다 |
| 6. 종료 코드 | 한 건도 가져오지 못했거나 strict 롤백이면 exit 1 → 스크립트에서도 실패를 감지할 수 있습니다 |

기본값을 부분 성공으로 정한 이유: 개인 가계부에서는 100행 중 1행의 오타 때문에 99행을 모두 거부하면 불편합니다. 대신 **무엇이 빠졌는지 정확히 알려 주고** 다시 넣을 수 있는 파일을 제공합니다. 정합성이 더 중요한 상황(예: 은행 내역을 통째로 이관)에서는 `--strict`를 씁니다.

같은 파일을 두 번 import하면 중복이 생길 수 있습니다. 같은 날 같은 금액의 점심처럼 정상적으로 똑같은 거래도 있어서, 중복을 자동 제거하지는 않았습니다. 필요하면 `--dry-run`으로 먼저 확인하세요.
