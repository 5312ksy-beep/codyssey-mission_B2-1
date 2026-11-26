# 나만의 용돈 기입장

수입·지출 기록, 검색, 수정·삭제, 월별 요약, 예산, 카테고리 관리와 CSV 입출력을 지원하는 콘솔 프로그램입니다.
Python 3.10 이상과 표준 라이브러리만 사용합니다.

## 실행

프로젝트 폴더에서 실행합니다. `pip install`은 필요 없습니다.

```powershell
python -m budget_app --help
python main.py --help
python -m budget_app search --help
python -m budget_app budget set --help
```

모든 명령과 하위 명령은 `--help`를 지원합니다. 저장 폴더는 `--data-dir`로 변경합니다.

```powershell
python -m budget_app list --data-dir ./my_data
```

## 주요 명령

```powershell
# 날짜, 타입, 카테고리, 금액, 메모, 태그를 순서대로 입력
python -m budget_app add

python -m budget_app list --limit 10
python -m budget_app search --from 2026-11-01 --to 2026-11-30
python -m budget_app search --category food --type expense --meno 점심 --tag meal

python -m budget_app summary --month 2026-11 --top 3
python -m budget_app budget set --month 2026-11 --amount 100000
python -m budget_app budget show --month 2026-11

python -m budget_app category add
python -m budget_app category list
python -m budget_app category remove

# update는 옵션 방식으로 고정. 지정한 항목만 변경
python -m budget_app update --id TX-000001 --amount 3000 --memo 간식
python -m budget_app update --id 1 --date 2026-11-20
python -m budget_app delete --id TX-000001

python -m budget_app export --out export.csv --month 2026-11
python -m budget_app export --out export.csv --from 2026-11-01 --to 2026-11-30
python -m budget_app import --from samples/import_sample.csv
```

카테고리 추가·삭제는 기본적으로 대화형이며 `--name food`로 지정할 수도 있습니다.
사용 중인 카테고리와 마지막 카테고리는 삭제를 막습니다. 새 카테고리로 옮기려면 해당 거래를 먼저 `update`하세요.

검색 조건은 모두 AND로 적용하며 시작일·종료일을 포함합니다. 메모는 부분 일치, 태그는 정확히 일치하며 대소문자는 무시합니다.
메모 검색에는 `--meno`를 사용합니다. 과제에서 지정한 `--q`도 같은 기능으로 지원합니다.
목록과 검색은 날짜 내림차순이며 같은 날짜에서는 큰 id가 먼저 나옵니다.

## 저장 파일

기본 위치는 실행한 폴더의 `./data`입니다. 파일이 없으면 자동으로 생성합니다.

| 파일 | 내용 |
| --- | --- |
| `transactions.jsonl` | 거래 내역. ID 오름차순으로 저장 |
| `categories.jsonl` | 등록된 카테고리 |
| `budgets.jsonl` | 월별 예산 |

모두 UTF-8 JSONL이며 한 줄이 JSON 객체 하나입니다. 카테고리가 비어 있으면 `food`, `transport`, `rent`, `salary`, `shopping`, `etc`를 만듭니다.
실행 데이터는 Git에 포함하지 않으며, 처음 실행할 때 저장 폴더와 파일 3개를 자동으로 준비합니다.

```json
{"id": "TX-000001", "date": "2026-11-21", "type": "expense", "category": "food", "amount": 5000, "memo": "간식", "tags": ["meal"]}
```

거래 파일은 ID가 작은 순서로 저장하고, 목록·검색은 날짜 기준 최신순으로 출력합니다.
목록은 필요한 N건만 메모리에 유지하고, 검색은 1,000건씩 임시 파일로 나눠 정렬한 뒤 병합합니다.
저장 시에는 전체 거래를 ID순으로 정렬해 재작성합니다. ID는 거래 식별 번호이며 날짜와 별개입니다.
원본과 같은 폴더의 임시 파일에 쓰기를 마친 뒤 `os.replace()`로 교체하므로, 쓰는 도중 오류가 발생하면 기존 파일을 유지합니다.
손상된 JSON은 조용히 버리지 않고 오류로 처리합니다.

## CSV 스키마와 가져오기 정책

UTF-8, 헤더 포함입니다. 가져오기는 UTF-8 BOM도 허용합니다.
CSV에는 id를 넣지 않으며 가져올 때 새로 발급합니다.

| 컬럼 | 필수 | 값 |
| --- | --- | --- |
| `date` | O | 실제 날짜, `YYYY-MM-DD` |
| `type` | O | `income` 또는 `expense` |
| `category` | O | 등록된 카테고리 |
| `amount` | O | 0보다 큰 정수 |
| `memo` | X | 메모 |
| `tags` | X | 쉼표로 구분한 태그 |

```csv
date,type,category,amount,memo,tags
2026-11-01,income,salary,100000,용돈,
2026-11-21,expense,food,5000,"간식, 음료","meal,lunch"
```

- 정상 행만 저장하고 오류 행은 줄 번호·이유·해결 힌트를 출력합니다.
- `samples/import_sample.csv`는 정상 입력 예제이며, `samples/import_broken.csv`는 잘못된 날짜·타입·금액·카테고리 등이 섞인 예제입니다.
- 일부 행을 건너뛰어도 종료 코드는 1입니다. 정상 행은 이미 저장되므로 거부된 행만 수정해 다시 가져오세요.
- 헤더·인코딩·닫히지 않은 따옴표 같은 파일 전체 오류는 아무 거래도 저장하지 않습니다.

## 오류와 종료 코드

오류는 스택트레이스 대신 `[오류]` 원인과 `[힌트]` 해결 방법으로 안내합니다.

| 종료 코드 | 의미 |
| --- | --- |
| `0` | 정상 종료 |
| `1` | 입력·명령어·파일 오류 또는 CSV 일부 행 실패 |
| `130` | Ctrl+C로 취소 |

```powershell
# PowerShell에서 직전에 실행한 프로그램의 종료 코드 확인
echo $LASTEXITCODE
```

## 프로젝트 구조

| 파일 | 역할 |
| --- | --- |
| `budget_app/cli.py` | 명령어 해석, 대화형 입력, 화면 출력 |
| `budget_app/services.py` | 거래·카테고리·예산·CSV의 처리 규칙 |
| `budget_app/storage.py` | JSONL 읽기, ID순 저장, 최신순 검색, 안전한 파일 교체 |
| `budget_app/models.py` | 거래 데이터와 날짜·금액 등의 입력 검증 |
| `budget_app/decorators.py` | 직접 만든 오류 처리 데코레이터 |
| `budget_app/__main__.py` | `python -m budget_app` 실행 진입점 |
| `main.py` | `python main.py` 실행 진입점 |
| `samples/` | 가져오기용 정상·오류 CSV 예제 |
