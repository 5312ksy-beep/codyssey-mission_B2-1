"""CLI 계층: 명령어 파싱, 대화형 입력, 화면 출력만 담당한다.

비즈니스 규칙은 services, 파일 처리는 storage에 맡기고
여기서는 "사용자와 어떻게 대화할지"만 결정한다.
"""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Callable, NoReturn, TypeVar

from . import __version__
from .decorators import EXIT_ERROR, EXIT_OK, handle_errors, log_execution, print_error, timed
from .errors import ValidationError
from .models import ImportReport, MonthlySummary, Transaction, normalize_category, parse_amount, parse_date, parse_type, today
from .services import CSV_COLUMNS, Services, build_filter, create_services

T = TypeVar("T")
Handler = Callable[[argparse.Namespace, Services], int]

PROG = "python -m budget_app"
DEFAULT_DATA_DIR = "data"
MAX_ERRORS_SHOWN = 20


# ---------------------------------------------------------------------------
# 출력/입력 도우미
# ---------------------------------------------------------------------------
def format_tx(tx: Transaction) -> str:
    tags = " " + " ".join(f"#{t}" for t in tx.tags) if tx.tags else ""
    return f"{tx.id} | {tx.date} | {tx.type:<7} | {tx.category} | {tx.amount} | {tx.memo}{tags}".rstrip()


def ask(label: str, parse: Callable[[str], T]) -> T:
    """올바른 값이 들어올 때까지 재입력을 요구한다."""
    while True:
        raw = input(label)
        try:
            return parse(raw)
        except ValidationError as exc:
            print_error(exc.message, exc.hint)


def parse_date_or_today(value: str) -> str:
    return parse_date(value) if value.strip() else today()


# ---------------------------------------------------------------------------
# 명령 핸들러: (args, services) -> 종료 코드
# ---------------------------------------------------------------------------
@log_execution
@timed
def cmd_add(args: argparse.Namespace, s: Services) -> int:
    print("새 거래를 입력하세요. (취소: Ctrl+C)")
    tx_date = ask("날짜(YYYY-MM-DD, 엔터=오늘): ", parse_date_or_today)
    tx_type = ask("타입(income/expense): ", parse_type)
    print(f"  등록된 카테고리: {', '.join(s.categories.list())}")
    category = ask("카테고리: ", s.transactions.require_category)
    amount = ask("금액(양수): ", parse_amount)
    memo = input("메모(선택): ")
    tags = input("태그(쉼표로 구분, 없으면 엔터): ")
    tx = s.transactions.add(date=tx_date, tx_type=tx_type, category=category, amount=amount, memo=memo, tags=tags)
    print(f"[저장 완료] id={tx.id}")
    return EXIT_OK


@log_execution
@timed
def cmd_list(args: argparse.Namespace, s: Services) -> int:
    txs = s.transactions.recent(args.limit)
    if not txs:
        print("거래 내역이 없습니다. 'add' 명령으로 첫 거래를 추가해 보세요.")
        return EXIT_OK
    for tx in txs:
        print(format_tx(tx))
    return EXIT_OK


@log_execution
@timed
def cmd_search(args: argparse.Namespace, s: Services) -> int:
    flt = build_filter(
        date_from=args.date_from,
        date_to=args.date_to,
        category=args.category,
        tx_type=args.type,
        keyword=args.q,
        tag=args.tag,
    )
    txs = s.transactions.search(flt, args.limit)
    if not txs:
        print("조건에 맞는 거래가 없습니다.")
        return EXIT_OK
    for tx in txs:
        print(format_tx(tx))
    print(f"(검색 결과 {len(txs)}건, 최신순)")
    return EXIT_OK


def print_summary(summary: MonthlySummary) -> None:
    print(f"[{summary.month} 월별 요약]")
    if not summary.has_data:
        print("데이터 없음 (해당 월에 등록된 거래가 없습니다)")
    else:
        print(f"총 수입: {summary.total_income}원")
        print(f"총 지출: {summary.total_expense}원")
        print(f"잔액: {summary.balance}원")

    if summary.budget is not None and summary.usage_rate is not None:
        print(f"예산: {summary.budget}원 (사용률 {summary.usage_rate:.1f}%)")
        if summary.over_budget:
            print(f"[경고] 예산을 {summary.over_budget}원 초과했습니다!")
        elif summary.usage_rate >= 80:
            print(f"[주의] 예산의 {summary.usage_rate:.1f}%를 사용했습니다. 남은 예산: {summary.budget - summary.total_expense}원")
    else:
        print(f"예산: 미설정 (설정: budget set --month {summary.month} --amount 금액)")

    if summary.has_data:
        print()
        print(f"지출 TOP {len(summary.top_expenses)}" if summary.top_expenses else "지출 내역 없음")
        for rank, (category, amount) in enumerate(summary.top_expenses, start=1):
            print(f"{rank}) {category} {amount}원")


@log_execution
@timed
def cmd_summary(args: argparse.Namespace, s: Services) -> int:
    print_summary(s.budgets.summarize(args.month, args.top))
    return EXIT_OK


@log_execution
@timed
def cmd_budget_set(args: argparse.Namespace, s: Services) -> int:
    month, amount = s.budgets.set_budget(args.month, args.amount)
    print(f"[저장 완료] {month} 예산 {amount}원")
    return EXIT_OK


@log_execution
@timed
def cmd_budget_show(args: argparse.Namespace, s: Services) -> int:
    if args.month:
        amount = s.budgets.get_budget(args.month)
        print(f"{args.month} 예산: {amount}원" if amount is not None else f"{args.month} 예산이 설정되어 있지 않습니다.")
        return EXIT_OK
    budgets = s.budgets.all_budgets()
    if not budgets:
        print("설정된 예산이 없습니다. (설정: budget set --month YYYY-MM --amount 금액)")
    for month, amount in sorted(budgets.items()):
        print(f"- {month}: {amount}원")
    return EXIT_OK


@log_execution
@timed
def cmd_category_add(args: argparse.Namespace, s: Services) -> int:
    name = args.name if args.name is not None else ask("카테고리명: ", normalize_category)
    print(f"[저장 완료] category={s.categories.add(name)}")
    return EXIT_OK


@log_execution
@timed
def cmd_category_list(args: argparse.Namespace, s: Services) -> int:
    for name in s.categories.list():
        print(f"- {name}")
    return EXIT_OK


@log_execution
@timed
def cmd_category_remove(args: argparse.Namespace, s: Services) -> int:
    name = args.name if args.name is not None else ask("삭제할 카테고리명: ", normalize_category)
    moved = s.categories.remove(name, args.replace_with)
    name = normalize_category(name)
    if moved:
        print(f"[이동 완료] {name} → {normalize_category(args.replace_with)} 거래 {moved}건")
    print(f"[삭제 완료] category={name}")
    return EXIT_OK


@log_execution
@timed
def cmd_update(args: argparse.Namespace, s: Services) -> int:
    before, after = s.transactions.update(
        args.id,
        date=args.date,
        tx_type=args.type,
        category=args.category,
        amount=args.amount,
        memo=args.memo,
        tags=args.tags,
    )
    if before == after:
        print(f"[안내] {before.id}: 변경된 내용이 없습니다.")
        return EXIT_OK
    print(f"[수정 완료] id={after.id}")
    print(f"  변경 전: {format_tx(before)}")
    print(f"  변경 후: {format_tx(after)}")
    return EXIT_OK


@log_execution
@timed
def cmd_delete(args: argparse.Namespace, s: Services) -> int:
    tx = s.transactions.delete(args.id)
    print(f"[삭제 완료] {format_tx(tx)}")
    return EXIT_OK


def print_import_report(report: ImportReport) -> None:
    for err in report.errors[:MAX_ERRORS_SHOWN]:
        print(f"  - {err.line}행: {err.reason}", file=sys.stderr)
    if len(report.errors) > MAX_ERRORS_SHOWN:
        print(f"  ... 외 {len(report.errors) - MAX_ERRORS_SHOWN}건 (전체 목록: --error-report 옵션)", file=sys.stderr)


@log_execution
@timed
def cmd_import(args: argparse.Namespace, s: Services) -> int:
    report = s.csv.import_csv(Path(args.src), strict=args.strict, dry_run=args.dry_run)
    print_import_report(report)
    if args.error_report and report.errors:
        s.csv.write_error_report(report, Path(args.error_report))
        print(f"[리포트] 거부된 행 {len(report.errors)}건을 {args.error_report} 에 저장했습니다. 수정 후 다시 import 하세요.")

    if report.dry_run:
        print(f"[검사 완료] 전체={report.total}, 가져오기 가능={report.total - len(report.errors)}, 오류={len(report.errors)} (저장하지 않음)")
        return EXIT_OK if not report.errors else EXIT_ERROR
    if report.rolled_back:
        print_error(
            f"오류 행이 {len(report.errors)}건 있어 전체 {report.total}건을 가져오지 않았습니다(--strict, 롤백).",
            "오류 행을 고치거나 --strict 없이 실행하면 올바른 행만 가져옵니다.",
        )
        return EXIT_ERROR
    print(f"[완료] imported={report.imported}, skipped={report.skipped}")
    if report.errors and report.imported == 0:
        print_error("가져올 수 있는 올바른 행이 없습니다.", f"CSV 스키마를 확인하세요: {','.join(CSV_COLUMNS)}")
        return EXIT_ERROR
    return EXIT_OK


@log_execution
@timed
def cmd_export(args: argparse.Namespace, s: Services) -> int:
    count = s.csv.export(Path(args.out), s.transactions, month=args.month, date_from=args.date_from, date_to=args.date_to)
    print(f"[완료] {args.out} ({count} records)")
    return EXIT_OK


# ---------------------------------------------------------------------------
# argparse 구성
# ---------------------------------------------------------------------------
class KoreanArgumentParser(argparse.ArgumentParser):
    """인자 오류도 [오류]/[힌트] 형식으로 출력한다(종료 코드 2)."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print_error(f"명령 인자가 올바르지 않습니다: {message}", f"'{self.prog} --help' 로 사용법을 확인하세요.")
        sys.exit(2)


def _sub(subparsers: "argparse._SubParsersAction[KoreanArgumentParser]", name: str, handler: Handler | None,
         help_text: str, examples: str, common: argparse.ArgumentParser) -> KoreanArgumentParser:
    parser = subparsers.add_parser(
        name,
        help=help_text,
        description=help_text,
        epilog=f"예시:\n{examples}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
    )
    if handler is not None:
        parser.set_defaults(handler=handler)
    return parser


def build_parser() -> KoreanArgumentParser:
    # 하위 명령 뒤에 써도 되도록 공통 옵션을 parents로 공유(기본값은 최상위에서만 설정).
    common = KoreanArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=argparse.SUPPRESS, help=f"저장 폴더 (기본값: ./{DEFAULT_DATA_DIR})")
    common.add_argument("--verbose", action="store_true", default=argparse.SUPPRESS, help="실행 로그/소요 시간을 화면에 표시")

    parser = KoreanArgumentParser(
        prog=PROG,
        description="나만의 용돈 기입장 - 파일(JSONL) 기반 콘솔 가계부",
        epilog="각 명령의 자세한 사용법: python -m budget_app <command> --help",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help=f"저장 폴더 (기본값: ./{DEFAULT_DATA_DIR})")
    parser.add_argument("--verbose", action="store_true", default=False, help="실행 로그/소요 시간을 화면에 표시")
    sub = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    _sub(sub, "add", cmd_add, "거래 추가 (대화형 입력)", f"  {PROG} add", common)

    p = _sub(sub, "list", cmd_list, "거래 목록 (최신순)", f"  {PROG} list --limit 5", common)
    p.add_argument("--limit", type=int, default=10, help="출력할 최대 건수 (기본값: 10)")

    p = _sub(sub, "search", cmd_search, "조건 검색 (최신순, 조건은 모두 AND)",
             f"  {PROG} search --from 2024-01-01 --to 2024-01-31 --type expense\n"
             f"  {PROG} search --category food --q 점심 --tag meal", common)
    p.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="시작일(포함)")
    p.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="종료일(포함)")
    p.add_argument("--category", help="카테고리")
    p.add_argument("--type", help="income 또는 expense")
    p.add_argument("--q", metavar="KEYWORD", help="메모 키워드(대소문자 무시, 부분 일치)")
    p.add_argument("--tag", help="태그(정확히 일치)")
    p.add_argument("--limit", type=int, default=None, help="출력할 최대 건수 (기본값: 전체)")

    p = _sub(sub, "summary", cmd_summary, "월별 요약 (수입/지출/잔액/지출 TOP N/예산 사용률)",
             f"  {PROG} summary --month 2024-01 --top 3", common)
    p.add_argument("--month", default=date.today().strftime("%Y-%m"), metavar="YYYY-MM", help="대상 월 (기본값: 이번 달)")
    p.add_argument("--top", type=int, default=3, help="지출 TOP N (기본값: 3)")

    p = _sub(sub, "budget", None, "월 예산 설정/조회",
             f"  {PROG} budget set --month 2024-01 --amount 500000\n  {PROG} budget show --month 2024-01", common)
    budget_sub = p.add_subparsers(dest="budget_command", metavar="<set|show>", required=True)
    bp = _sub(budget_sub, "set", cmd_budget_set, "월 예산 저장(같은 달은 덮어쓰기)",
              f"  {PROG} budget set --month 2024-01 --amount 500000", common)
    bp.add_argument("--month", required=True, metavar="YYYY-MM")
    bp.add_argument("--amount", required=True, help="양수 정수(원)")
    bp = _sub(budget_sub, "show", cmd_budget_show, "예산 조회(--month 생략 시 전체)", f"  {PROG} budget show", common)
    bp.add_argument("--month", metavar="YYYY-MM")

    p = _sub(sub, "category", None, "카테고리 관리 (add/list/remove)",
             f"  {PROG} category add\n  {PROG} category list\n  {PROG} category remove --name food --replace-with etc",
             common)
    cat_sub = p.add_subparsers(dest="category_command", metavar="<add|list|remove>", required=True)
    cp = _sub(cat_sub, "add", cmd_category_add, "카테고리 추가 (--name 생략 시 대화형 입력)",
              f"  {PROG} category add\n  {PROG} category add --name hobby", common)
    cp.add_argument("--name", help="카테고리명")
    _sub(cat_sub, "list", cmd_category_list, "카테고리 목록", f"  {PROG} category list", common)
    cp = _sub(cat_sub, "remove", cmd_category_remove,
              "카테고리 삭제 (사용 중이면 삭제를 막고, --replace-with 지정 시 거래를 옮긴 뒤 삭제)",
              f"  {PROG} category remove --name hobby\n  {PROG} category remove --name food --replace-with etc", common)
    cp.add_argument("--name", help="삭제할 카테고리명 (생략 시 대화형 입력)")
    cp.add_argument("--replace-with", metavar="CATEGORY", help="사용 중인 거래를 옮길 대체 카테고리")

    p = _sub(sub, "update", cmd_update, "거래 수정 (옵션 방식: 지정한 항목만 변경)",
             f"  {PROG} update --id TX-000012 --amount 18000 --memo 저녁\n"
             f"  {PROG} update --id 12 --tags \"\"   (태그 비우기)", common)
    p.add_argument("--id", required=True, help="수정할 거래 id (예: TX-000012 또는 12)")
    p.add_argument("--date", metavar="YYYY-MM-DD")
    p.add_argument("--type", help="income 또는 expense")
    p.add_argument("--category")
    p.add_argument("--amount", help="양수 정수")
    p.add_argument("--memo", help="빈 문자열(\"\")을 주면 메모 삭제")
    p.add_argument("--tags", help="쉼표 구분. 빈 문자열(\"\")을 주면 태그 삭제")

    p = _sub(sub, "delete", cmd_delete, "거래 삭제", f"  {PROG} delete --id TX-000012", common)
    p.add_argument("--id", required=True, help="삭제할 거래 id (예: TX-000012 또는 12)")

    p = _sub(sub, "import", cmd_import, f"CSV 가져오기 (스키마: {','.join(CSV_COLUMNS)})",
             f"  {PROG} import --from samples/import_sample.csv\n"
             f"  {PROG} import --from data.csv --strict\n"
             f"  {PROG} import --from data.csv --dry-run --error-report rejected.csv", common)
    p.add_argument("--from", dest="src", required=True, metavar="CSV", help="가져올 CSV 파일(UTF-8, 헤더 포함)")
    p.add_argument("--strict", action="store_true", help="오류 행이 하나라도 있으면 전체를 가져오지 않음(롤백)")
    p.add_argument("--dry-run", action="store_true", help="검증만 하고 저장하지 않음")
    p.add_argument("--error-report", metavar="CSV", help="거부된 행과 사유를 저장할 CSV 경로")

    p = _sub(sub, "export", cmd_export, "CSV 내보내기 (--month 또는 --from/--to 중 하나 필수)",
             f"  {PROG} export --out export.csv --month 2024-01\n"
             f"  {PROG} export --out q1.csv --from 2024-01-01 --to 2024-03-31", common)
    p.add_argument("--out", required=True, metavar="CSV", help="저장할 CSV 파일 경로")
    p.add_argument("--month", metavar="YYYY-MM")
    p.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD")
    p.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD")
    return parser


# ---------------------------------------------------------------------------
# 로깅 설정 / 진입점
# ---------------------------------------------------------------------------
class _ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        prefix = "[경고]" if record.levelno >= logging.WARNING else "[로그]"
        return f"{prefix} {record.getMessage()}"


def setup_logging(data_dir: Path, verbose: bool) -> None:
    logger = logging.getLogger("budget_app")
    trace_logger = logging.getLogger("budget_app.trace")
    teardown_logging()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    trace_logger.setLevel(logging.DEBUG)
    trace_logger.propagate = False  # 스택트레이스가 콘솔로 올라가지 않도록

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if verbose else logging.WARNING)
    console.setFormatter(_ConsoleFormatter())
    logger.addHandler(console)

    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(data_dir / "app.log", encoding="utf-8")
    except OSError:
        return  # 로그 파일을 못 만들어도 프로그램은 계속(폴더 문제는 create_services가 안내)
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(file_handler)
    trace_logger.addHandler(file_handler)


def teardown_logging() -> None:
    for name in ("budget_app", "budget_app.trace"):
        lg = logging.getLogger(name)
        for handler in list(lg.handlers):
            lg.removeHandler(handler)
            handler.close()


@handle_errors
def dispatch(args: argparse.Namespace) -> int:
    services = create_services(Path(args.data_dir))
    for notice in services.notices:
        print(f"[안내] {notice}")
    handler: Handler = args.handler
    return handler(args, services)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(Path(args.data_dir), args.verbose)
    try:
        return dispatch(args)
    finally:
        teardown_logging()
