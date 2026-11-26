"""명령어 해석, 대화형 입력, 결과 출력."""

import argparse
import sys
from pathlib import Path

from .decorators import handle_errors
from .models import AppError, parse_amount, parse_date, parse_month, parse_type
from .services import BudgetApp, CSV_COLUMNS


# 명령어를 잘못 입력했을 때 원인과 사용법을 안내한다.
class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise AppError(message, f"{self.prog} --help로 사용법을 확인하세요.")


def create_parser() -> argparse.ArgumentParser:
    # 프로그램 설명과 모든 명령에서 사용할 저장 폴더 옵션
    parser = Parser(prog="python -m budget_app", description="나만의 용돈 기입장")
    parser.add_argument("--data-dir", default="data", help="저장 폴더 (기본: ./data)")

    # add, list 등의 명령을 등록할 그룹
    commands = parser.add_subparsers(dest="command", required=True)

    # 명령 하나를 만들고, 명령 뒤에도 --data-dir을 쓸 수 있게 한다.
    def command(group, name: str, help_text: str):
        child = group.add_parser(name, help=help_text, description=help_text)
        child.add_argument(
            "--data-dir",
            default=argparse.SUPPRESS,
            help="저장 폴더",
        )

        return child

    # add: 거래 추가에 필요한 값은 실행 후 input()으로 받는다.
    command(commands, "add", "거래를 대화형으로 추가합니다.")

    # list: 출력할 거래 수를 --limit으로 받는다.
    child = command(commands, "list", "최신 거래를 출력합니다.")
    child.add_argument("--limit", type=int, default=10)

    # search: 카테고리, 타입, 메모, 태그, 기간 조건을 받는다.
    child = command(commands, "search", "조건을 모두 만족하는 거래를 검색합니다.")
    for option in ("category", "type", "tag"):
        child.add_argument("--" + option)

    # 메모 검색은 --meno로 안내하고, 과제에서 지정한 --q도 함께 허용한다.
    child.add_argument("--meno", "--q", dest="memo", help="메모에 포함된 문자열 검색")
    child.add_argument("--from", dest="date_from")
    child.add_argument("--to", dest="date_to")

    # summary: 요약할 월과 지출 순위를 몇 개 보여 줄지 받는다.
    child = command(commands, "summary", "월별 수입·지출·예산과 지출 TOP N을 출력합니다.")
    child.add_argument("--month", required=True)
    child.add_argument("--top", type=int, default=3)

    # budget: 하위 명령 set(설정), show(조회)를 등록한다.
    child = command(commands, "budget", "월별 예산을 설정하거나 조회합니다.")
    actions = child.add_subparsers(dest="action", required=True)

    for action in ("set", "show"):
        child = command(actions, action, "예산 " + action)
        child.add_argument("--month", required=True)

        # 금액은 예산을 설정할 때만 필요하다.
        if action == "set":
            child.add_argument("--amount", required=True)

    # category: 하위 명령 add(추가), list(조회), remove(삭제)를 등록한다.
    child = command(commands, "category", "카테고리를 추가·조회·삭제합니다.")
    actions = child.add_subparsers(dest="action", required=True)

    for action in ("add", "list", "remove"):
        child = command(actions, action, "카테고리 " + action)

        if action != "list":
            child.add_argument("--name", help="생략하면 대화형 입력")

    # update: 거래 id와 변경할 항목만 옵션으로 받는다.
    child = command(commands, "update", "id로 거래를 수정합니다. 바꿀 항목만 지정하세요.")
    child.add_argument("--id", required=True)

    for name in CSV_COLUMNS:
        child.add_argument("--" + name)

    # delete: 삭제할 거래 id를 받는다.
    child = command(commands, "delete", "id로 거래를 삭제합니다.")
    child.add_argument("--id", required=True)

    # export: 출력할 CSV 경로와 거래 기간을 받는다.
    child = command(commands, "export", "기간에 해당하는 거래를 CSV로 내보냅니다.")
    child.add_argument("--out", required=True)
    child.add_argument("--month")
    child.add_argument("--from", dest="date_from")
    child.add_argument("--to", dest="date_to")

    # import: 가져올 CSV 경로를 받는다.
    child = command(commands, "import", "CSV의 정상 행을 가져오고 오류 행을 안내합니다.")
    child.add_argument("--from", dest="source", required=True)

    return parser


# 값을 입력받고, 검사에 실패하면 같은 항목을 다시 묻는다.
def ask(label: str, validate):
    while True:
        value = input(label)

        try:
            return validate(value)
        except AppError as error:
            print(f"[오류] {error}\n[힌트] {error.hint}", file=sys.stderr)


# 서비스에서 계산한 월별 요약을 화면에 출력한다.
def print_summary(app: BudgetApp, month: str, top: int) -> None:
    result = app.summary(month, top)

    # 거래 유무와 수입·지출·잔액
    print(f"[{month} 월별 요약]")
    if result["count"] == 0:
        print("데이터 없음")

    print(f"총 수입: {result['income']}원")
    print(f"총 지출: {result['expense']}원")
    print(f"잔액: {result['balance']}원")

    # 예산 사용률과 초과 경고
    budget = result["budget"]
    if budget is None:
        print("예산: 미설정")
    else:
        print(f"예산: {budget}원 (사용률 {result['expense'] / budget * 100:.1f}%)")
        if result["expense"] > budget:
            print(f"[경고] 예산을 {result['expense'] - budget}원 초과했습니다!")

    # 카테고리별 지출 순위
    print(f"지출 TOP {top}")
    for index, (category, amount) in enumerate(result["top"], 1):
        print(f"{index}) {category} {amount}원")


@handle_errors
def main(argv: list[str] | None = None) -> int:
    # 명령어를 해석한 뒤, 사용할 저장 폴더와 서비스를 준비한다.
    args = create_parser().parse_args(argv)
    app = BudgetApp(Path(args.data_dir))

    # add: 입력받은 값으로 거래를 만들어 저장한다.
    if args.command == "add":
        data = {
            "date": ask("날짜(YYYY-MM-DD): ", parse_date),
            "type": ask("타입(income/expense): ", parse_type),
            "category": ask(
                f"카테고리({', '.join(app.categories)}): ",
                app.require_category,
            ),
            "amount": ask("금액(양수 정수): ", parse_amount),
            "memo": input("메모(선택): "),
            "tags": input("태그(쉼표로 구분, 선택): "),
        }

        print(f"[저장 완료] id={app.add(data).id}")

    # list / search: 거래를 한 건씩 받아 출력한다.
    elif args.command in ("list", "search"):
        if args.command == "list":
            transactions = app.recent(args.limit)
        else:
            transactions = app.search(
                args.date_from,
                args.date_to,
                args.category,
                args.type,
                args.memo,
                args.tag,
            )

        count = 0
        for tx in transactions:
            print(
                f"{tx.id} | {tx.date} | {tx.type} | {tx.category} | "
                f"{tx.amount} | {tx.memo} | {','.join(tx.tags)}"
            )
            count += 1

        if count == 0:
            print("데이터 없음")

    # summary: 월별 요약을 계산해 출력한다.
    elif args.command == "summary":
        print_summary(app, args.month, args.top)

    # budget: 예산 설정 또는 저장된 예산 조회
    elif args.command == "budget":
        month = parse_month(args.month)

        if args.action == "set":
            app.set_budget(month, args.amount)
            print(f"[저장 완료] {month} 예산 {app.budgets[month]}원")
        else:
            print(f"{month} 예산: {app.budgets.get(month, '미설정')}")

    # category: 카테고리 목록, 추가, 삭제
    elif args.command == "category":
        if args.action == "list":
            for name in sorted(app.categories):
                print("- " + name)
        else:
            name = args.name if args.name is not None else input("카테고리명: ")
            if args.action == "add":
                app.category_add(name)
            else:
                app.category_remove(name)

            print(f"[완료] category {args.action}: {name}")

    # update: 옵션으로 지정한 항목만 변경한다.
    elif args.command == "update":
        changes = {
            name: getattr(args, name)
            for name in CSV_COLUMNS
            if getattr(args, name) is not None
        }

        print(f"[수정 완료] id={app.update(args.id, changes).id}")

    # delete: 해당 id의 거래를 삭제한다.
    elif args.command == "delete":
        app.delete(args.id)
        print(f"[삭제 완료] id={args.id}")

    # export: 기간에 맞는 거래를 CSV 파일로 저장한다.
    elif args.command == "export":
        count = app.export_csv(Path(args.out), args.month, args.date_from, args.date_to)
        print(f"[완료] {args.out} ({count} records)")

    # import: 정상 행을 저장하고 오류 행을 안내한다.
    elif args.command == "import":
        count, errors = app.import_csv(Path(args.source))

        for error in errors:
            print("[오류 행] " + error, file=sys.stderr)

        print(f"[완료] imported={count}, skipped={len(errors)}")
        if errors:
            print("[힌트] 정상 행은 이미 저장되었습니다. 거부된 행만 수정해서 다시 가져오세요.", file=sys.stderr)
            return 1

    # 오류 없이 처리한 경우 정상 종료 코드를 반환한다.
    return 0
