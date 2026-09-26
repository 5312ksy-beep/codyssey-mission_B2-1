# 나만의 용돈 기입장 (budget_app)

파일(JSONL) 기반 콘솔 가계부입니다. 수입/지출 추가·목록·검색·수정·삭제, 월별 요약, 예산 경고, 카테고리 관리, CSV 가져오기/내보내기를 지원합니다.

- Python 3.10 이상, **표준 라이브러리만 사용** (pip install 불필요)
- 설계 설명(모듈 책임, 스트리밍, 데코레이터, 원자적 저장, 10만 건 확장 등): [docs/DESIGN.md](docs/DESIGN.md)

---

## 1. 실행 방법

프로젝트 루트(이 README가 있는 폴더)에서 실행합니다.

```bash
python -m budget_app <command> [options]
# 또는
python main.py <command> [options]
```

도움말

```bash
python -m budget_app --help            # 전체 명령 목록
python -m budget_app search --help     # 명령별 옵션과 예시
python -m budget_app budget set --help
```

공통 옵션 (명령 앞/뒤 어디에 써도 됩니다)

| 옵션 | 설명 |
| --- | --- |
| `--data-dir <폴더>` | 저장 폴더 변경 (기본값: `./data`) |
| `--verbose` | 실행 로그와 소요 시간을 화면(stderr)에 표시 |

테스트 실행

```bash
python -m unittest discover -s tests -v
```

---

## 2. 저장 파일 위치 / 형식

- 기본 위치: 실행한 폴더 기준 `./data/` (`--data-dir`로 변경 가능)
- 형식: **JSONL** (UTF-8, 한 줄 = JSON 객체 1개)
- 처음 실행하면 파일이 없을 경우 자동으로 만들고 `[안내]` 메시지를 출력합니다.

| 파일 | 내용 | 한 줄 예시 |
| --- | --- | --- |
| `transactions.jsonl` | 거래 내역 | `{"id": "TX-000001", "type": "expense", "date": "2024-01-15", "amount": 15000, "category": "food", "memo": "점심", "tags": ["meal"]}` |
| `categories.jsonl` | 카테고리 목록 | `{"name": "food"}` |
| `budgets.jsonl` | 월별 예산 | `{"month": "2024-01", "amount": 500000}` |
| `app.log` | 실행 로그 (예상 못한 오류의 상세 정보 포함) | `2024-01-15 10:00:00,000 INFO 실행 시작: cmd_add` |

### 거래(Transaction) 필드

| 필드 | 규칙 |
| --- | --- |
| `id` | `TX-000001` 형식, 자동 증가, 유일 |
| `type` | `income` 또는 `expense` |
| `date` | `YYYY-MM-DD` (실제 존재하는 날짜) |
| `amount` | 양의 정수 (원) |
| `category` | 등록된 카테고리 (소문자로 통일) |
| `memo` | 선택, 문자열 |
| `tags` | 선택, 문자열 목록 |

### 정해 둔 동작 방식

| 항목 | 선택 |
| --- | --- |
| 저장 포맷 | JSONL |
| 카테고리 파일이 비었을 때 | **(안 A) 기본 카테고리 자동 생성**: `food, transport, rent, salary, shopping, etc` |
| update 방식 | **(안 A) 옵션 기반**: `update --id <id> [--date] [--type] [--category] [--amount] [--memo] [--tags]` |
| 사용 중인 카테고리 삭제 | 기본은 **삭제를 막음**. `--replace-with <대체>`를 주면 거래를 대체 카테고리로 옮긴 뒤 삭제 |
| update/delete 저장 | 임시 파일에 전부 쓴 뒤 `os.replace()`로 **원자적 교체** |
| 손상된 줄 | 조회 시 `[경고]`와 함께 건너뛰고, 재작성 시에도 원문 그대로 보존 |

---

## 3. 주요 명령 예시

### add: 거래 추가 (대화형)

```text
$ python -m budget_app add
새 거래를 입력하세요. (취소: Ctrl+C)
날짜(YYYY-MM-DD, 엔터=오늘): 2024-13-40
[오류] 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).
[힌트] 예: 2024-01-15
날짜(YYYY-MM-DD, 엔터=오늘): 2024-01-15
타입(income/expense): expense
  등록된 카테고리: etc, food, rent, salary, shopping, transport
카테고리: food
금액(양수): 15000
메모(선택): 점심
태그(쉼표로 구분, 없으면 엔터): meal
[저장 완료] id=TX-000001
```

잘못된 값을 넣으면 오류와 힌트를 보여 주고 같은 항목을 다시 묻습니다.

### list: 목록 (최신순)

```text
$ python -m budget_app list --limit 3      # --limit 기본값 10
TX-000003 | 2024-01-20 | expense | rent | 150000 | 월세
TX-000001 | 2024-01-15 | expense | food | 15000 | 점심 #meal
TX-000002 | 2024-01-14 | income  | salary | 3000000 |
```

최신순 = 날짜 내림차순이고, 날짜가 같으면 나중에 등록한 거래가 먼저 나옵니다.

### search: 조건 검색 (조건끼리는 AND, 최신순)

```bash
python -m budget_app search --from 2024-01-01 --to 2024-01-31
python -m budget_app search --category food --type expense
python -m budget_app search --q 점심 --tag meal --limit 5
```

| 옵션 | 의미 |
| --- | --- |
| `--from`, `--to` | 기간 (시작일과 종료일 포함) |
| `--category` | 카테고리 |
| `--type` | income / expense |
| `--q` | 메모 키워드 (부분 일치, 대소문자 무시) |
| `--tag` | 태그 (정확히 일치, 대소문자 무시) |
| `--limit` | 최대 건수 (기본값: 전체) |

### budget / summary: 예산과 월별 요약

```text
$ python -m budget_app budget set --month 2024-01 --amount 500000
[저장 완료] 2024-01 예산 500000원

$ python -m budget_app summary --month 2024-01 --top 3
[2024-01 월별 요약]
총 수입: 3000000원
총 지출: 185000원
잔액: 2815000원
예산: 500000원 (사용률 37.0%)

지출 TOP 3
1) rent 150000원
2) transport 20000원
3) food 15000원
```

- 예산을 넘으면 `[경고] 예산을 35000원 초과했습니다!`, 80% 이상 쓰면 `[주의]`가 추가로 나옵니다.
- 거래가 없는 달은 `데이터 없음`이 나옵니다.
- `--month`를 생략하면 이번 달, `--top`을 생략하면 3입니다.
- `budget show [--month YYYY-MM]`로 저장된 예산을 조회합니다.

### category: 카테고리 관리

```text
$ python -m budget_app category add
카테고리명: hobby
[저장 완료] category=hobby

$ python -m budget_app category list
- etc
- food
...

$ python -m budget_app category remove --name food
[오류] 'food' 카테고리를 사용하는 거래가 2건 있어 삭제할 수 없습니다.
[힌트] 대체 카테고리를 지정하세요. 예: category remove --name food --replace-with etc

$ python -m budget_app category remove --name food --replace-with etc
[이동 완료] food → etc 거래 2건
[삭제 완료] category=food
```

`--name`을 생략하면 대화형으로 입력받습니다. 마지막 남은 카테고리는 삭제할 수 없습니다.

### update / delete: 수정과 삭제

```text
$ python -m budget_app update --id TX-000001 --amount 18000 --memo 저녁
[수정 완료] id=TX-000001
  변경 전: TX-000001 | 2024-01-15 | expense | food | 15000 | 점심 #meal
  변경 후: TX-000001 | 2024-01-15 | expense | food | 18000 | 저녁 #meal

$ python -m budget_app update --id 1 --tags ""          # 태그 비우기 (id는 숫자만 써도 됨)

$ python -m budget_app delete --id TX-000004
[삭제 완료] TX-000004 | 2024-01-12 | expense | transport | 20000 | 버스

$ python -m budget_app delete --id TX-000004
[오류] 존재하지 않는 거래 id 입니다: TX-000004
[힌트] 'list' 또는 'search' 로 id를 확인하세요.
```

### export / import: CSV 내보내기와 가져오기

```text
$ python -m budget_app export --out export.csv --month 2024-01
[완료] export.csv (3 records)

$ python -m budget_app export --out q1.csv --from 2024-01-01 --to 2024-03-31

$ python -m budget_app import --from samples/import_sample.csv
[완료] imported=5, skipped=0
```

깨진 행이 섞인 CSV 처리 (`samples/import_broken.csv`로 직접 확인할 수 있습니다)

```text
$ python -m budget_app import --from samples/import_broken.csv --error-report rejected.csv
  - 3행: [date] 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).
  - 4행: [type] 허용되지 않은 타입입니다: 'spend'
  - 5행: [category] 등록되지 않은 카테고리입니다: unknown
  - 6행: [amount] 금액은 0보다 큰 양수여야 합니다.
  - 7행: [amount] 필수 값이 비어 있습니다.
  - 8행: 값의 개수가 헤더보다 많습니다. (메모/태그에 쉼표가 있으면 큰따옴표로 감싸세요)
[리포트] 거부된 행 6건을 rejected.csv 에 저장했습니다. 수정 후 다시 import 하세요.
[완료] imported=2, skipped=6
```

| 옵션 | 동작 |
| --- | --- |
| (기본) | **부분 성공**: 올바른 행만 저장하고, 깨진 행은 줄 번호와 사유를 보고 |
| `--strict` | **전체 롤백**: 깨진 행이 하나라도 있으면 아무것도 저장하지 않음 (exit 1) |
| `--dry-run` | 검증만 하고 저장하지 않음 |
| `--error-report <csv>` | 거부된 행을 원본 컬럼 + `line`, `error` 컬럼으로 저장. 고친 뒤 같은 파일을 다시 import 할 수 있음 |

---

## 4. import / export CSV 스키마

| column | required | 설명 |
| --- | --- | --- |
| `date` | Y | `YYYY-MM-DD` |
| `type` | Y | `income` / `expense` |
| `category` | Y | 등록된 카테고리 |
| `amount` | Y | 양의 정수 |
| `memo` | N | 문자열 |
| `tags` | N | 쉼표(`,`)로 구분한 문자열. CSV 안에서는 `"meal,lunch"`처럼 큰따옴표로 감쌈 |

- 공통: **UTF-8, 첫 줄은 헤더**. import는 엑셀이 붙이는 BOM(UTF-8 with BOM)도 허용합니다.
- 헤더의 대소문자와 컬럼 순서는 상관없고, 스키마에 없는 컬럼은 무시합니다.
- `id`는 CSV에 넣지 않습니다. import할 때 새로 발급합니다.
- export는 `--month YYYY-MM` 또는 `--from/--to` 중 하나 이상이 필요합니다. 두 방식을 함께 쓸 수는 없습니다.

```csv
date,type,category,amount,memo,tags
2024-01-02,income,salary,3000000,1월 월급,
2024-01-10,expense,food,12000,점심,"meal,lunch"
```

---

## 5. 오류 처리와 종료 코드

오류가 나도 스택트레이스는 출력하지 않고 **원인(`[오류]`)과 해결 힌트(`[힌트]`)** 만 보여 줍니다. 예상하지 못한 오류의 상세 정보는 `data/app.log`에만 기록합니다.

| 종료 코드 | 의미 |
| --- | --- |
| 0 | 정상 종료 |
| 1 | 입력값 검증 실패, 규칙 위반 (예: 사용 중인 카테고리 삭제, strict import 롤백) |
| 2 | 명령 인자 오류 (없는 옵션, 숫자가 아닌 `--limit` 등) |
| 3 | 파일 오류 (CSV 없음, 인코딩 오류, 권한 없음, 출력 폴더 없음) |
| 4 | 대상 없음 (존재하지 않는 id, 카테고리) |
| 130 | 사용자가 Ctrl+C로 취소 |

종료 코드 확인 방법

```bash
python -m budget_app delete --id 999; echo $?          # bash → 4
python -m budget_app delete --id 999; echo $LASTEXITCODE   # PowerShell → 4
```

---

## 6. 프로젝트 구조

```text
budget_app/
  __main__.py    # python -m budget_app 진입점
  cli.py         # CLI 계층: argparse, 대화형 입력, 출력
  services.py    # 서비스 계층: 비즈니스 규칙 (거래/카테고리/예산/CSV)
  storage.py     # 저장소 계층: JSONL 스트리밍 읽기, append, 원자적 재작성
  models.py      # 모델 계층: dataclass와 입력 검증 규칙
  decorators.py  # 공통 관심사: 예외 처리, 실행 로그, 시간 측정
  errors.py      # 사용자용 오류 타입 (원인, 힌트, 종료 코드)
tests/test_budget_app.py
samples/import_sample.csv, samples/import_broken.csv
docs/DESIGN.md   # 설계 설명
main.py          # python main.py 진입점
```
