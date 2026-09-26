"""통합/단위 테스트 (표준 라이브러리 unittest만 사용).

실행: python -m unittest discover -s tests -v
"""

import contextlib
import csv
import inspect
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from budget_app import cli
from budget_app.errors import ValidationError
from budget_app.models import Transaction, parse_amount, parse_date, parse_month, parse_tags, parse_type
from budget_app.storage import TransactionRepository


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.data = self.dir / "data"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *argv: str, inputs: list[str] | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch("builtins.input", side_effect=inputs or []):
            try:
                code = cli.main([*argv, "--data-dir", str(self.data)])
            except SystemExit as exc:  # argparse 오류/--help
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def add(self, date: str, tx_type: str, category: str, amount: str, memo: str = "", tags: str = "") -> str:
        code, out, err = self.run_cli("add", inputs=[date, tx_type, category, amount, memo, tags])
        self.assertEqual(code, 0, err)
        return out.strip().splitlines()[-1].split("id=")[1]

    def seed(self) -> None:
        self.add("2024-01-15", "expense", "food", "15000", "점심", "meal")
        self.add("2024-01-14", "income", "salary", "3000000")
        self.add("2024-01-20", "expense", "rent", "150000", "월세")
        self.add("2024-01-12", "expense", "transport", "20000")
        self.add("2024-02-01", "expense", "food", "9000", "점심 김밥", "meal,lunch")


class ValidationTests(unittest.TestCase):
    def test_parsers(self) -> None:
        self.assertEqual(parse_date(" 2024-01-05 "), "2024-01-05")
        for bad in ("2024-13-40", "2024-02-30", "2024/01/05", "20240105", ""):
            with self.assertRaises(ValidationError):
                parse_date(bad)
        self.assertEqual(parse_month("2024-01"), "2024-01")
        with self.assertRaises(ValidationError):
            parse_month("2024-13")
        self.assertEqual(parse_amount("15,000"), 15000)
        for bad in ("0", "-1", "1.5", "abc", True):
            with self.assertRaises(ValidationError):
                parse_amount(bad)
        self.assertEqual(parse_type(" Income "), "income")
        with self.assertRaises(ValidationError):
            parse_type("spend")
        self.assertEqual(parse_tags("a, b,,a"), ("a", "b"))


class CommandTests(CliTestCase):
    def test_first_run_creates_three_files_and_default_categories(self) -> None:
        code, out, _ = self.run_cli("category", "list")
        self.assertEqual(code, 0)
        for name in ("transactions.jsonl", "categories.jsonl", "budgets.jsonl"):
            self.assertTrue((self.data / name).exists())
        self.assertIn("[안내]", out)
        self.assertIn("- food", out)

    def test_add_reprompts_invalid_values(self) -> None:
        inputs = ["2024-13-40", "2024-01-15", "spend", "expense", "nope", "food", "-5", "15000", "점심", "meal"]
        code, out, err = self.run_cli("add", inputs=inputs)
        self.assertEqual(code, 0)
        self.assertIn("[저장 완료] id=TX-000001", out)
        self.assertIn("[오류] 날짜 형식", err)
        self.assertIn("[힌트]", err)

    def test_data_persists_across_runs(self) -> None:
        self.seed()
        self.run_cli("budget", "set", "--month", "2024-01", "--amount", "500000")
        self.run_cli("category", "add", "--name", "hobby")
        # 새 프로세스처럼 main()을 다시 호출해도 데이터가 유지된다
        _, out, _ = self.run_cli("list", "--limit", "100")
        self.assertEqual(len(out.strip().splitlines()), 5)
        _, out, _ = self.run_cli("budget", "show")
        self.assertIn("2024-01: 500000원", out)
        _, out, _ = self.run_cli("category", "list")
        self.assertIn("- hobby", out)

    def test_list_is_latest_first_with_limit(self) -> None:
        self.seed()
        code, out, _ = self.run_cli("list", "--limit", "3")
        self.assertEqual(code, 0)
        dates = [line.split(" | ")[1] for line in out.strip().splitlines()]
        self.assertEqual(dates, ["2024-02-01", "2024-01-20", "2024-01-15"])

    def test_search_filters(self) -> None:
        self.seed()
        _, out, _ = self.run_cli("search", "--from", "2024-01-01", "--to", "2024-01-31", "--type", "expense")
        self.assertEqual(out.count("expense"), 3)
        _, out, _ = self.run_cli("search", "--q", "점심", "--tag", "MEAL")
        self.assertIn("TX-000005", out)
        self.assertIn("TX-000001", out)
        self.assertLess(out.index("TX-000005"), out.index("TX-000001"))  # 최신순
        code, _, err = self.run_cli("search", "--from", "2024-02-01", "--to", "2024-01-01")
        self.assertNotEqual(code, 0)
        self.assertIn("[힌트]", err)

    def test_summary_budget_and_warning(self) -> None:
        self.seed()
        self.run_cli("budget", "set", "--month", "2024-01", "--amount", "150000")
        code, out, _ = self.run_cli("summary", "--month", "2024-01", "--top", "2")
        self.assertEqual(code, 0)
        self.assertIn("총 수입: 3000000원", out)
        self.assertIn("총 지출: 185000원", out)
        self.assertIn("잔액: 2815000원", out)
        self.assertIn("사용률 123.3%", out)
        self.assertIn("[경고] 예산을 35000원 초과", out)
        self.assertIn("1) rent 150000원", out)
        self.assertNotIn("3)", out)
        _, out, _ = self.run_cli("summary", "--month", "2023-12")
        self.assertIn("데이터 없음", out)

    def test_category_remove_in_use(self) -> None:
        self.seed()
        code, _, err = self.run_cli("category", "remove", "--name", "food")
        self.assertNotEqual(code, 0)
        self.assertIn("2건", err)
        code, out, _ = self.run_cli("category", "remove", "--name", "food", "--replace-with", "etc")
        self.assertEqual(code, 0)
        self.assertIn("거래 2건", out)
        _, out, _ = self.run_cli("search", "--category", "etc")
        self.assertEqual(len(out.strip().splitlines()), 3)  # 2건 + 결과 요약 줄

    def test_update_and_delete(self) -> None:
        self.seed()
        code, out, _ = self.run_cli("update", "--id", "TX-000001", "--amount", "18000", "--tags", "")
        self.assertEqual(code, 0)
        self.assertIn("18000", out)
        code, _, err = self.run_cli("update", "--id", "999", "--amount", "1")
        self.assertEqual(code, 4)
        self.assertIn("존재하지 않는 거래 id", err)
        code, _, _ = self.run_cli("delete", "--id", "TX-000002")
        self.assertEqual(code, 0)
        code, _, err = self.run_cli("delete", "--id", "TX-000002")
        self.assertEqual(code, 4)
        # 원자적 교체 후 임시 파일이 남지 않는다
        self.assertEqual([p.name for p in self.data.glob("*.tmp")], [])

    def test_export_schema(self) -> None:
        self.seed()
        out_csv = self.dir / "export.csv"
        code, _, err = self.run_cli("export", "--out", str(out_csv))
        self.assertNotEqual(code, 0)
        self.assertIn("기간 조건", err)
        code, out, _ = self.run_cli("export", "--out", str(out_csv), "--month", "2024-01")
        self.assertEqual(code, 0)
        self.assertIn("(4 records)", out)
        with out_csv.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(list(rows[0].keys()), ["date", "type", "category", "amount", "memo", "tags"])
        self.assertEqual(len(rows), 4)

    def test_import_partial_strict_and_report(self) -> None:
        src = self.dir / "in.csv"
        src.write_text(
            "date,type,category,amount,memo,tags\n"
            "2024-03-01,expense,food,8000,아침,\"meal,breakfast\"\n"
            "2024-03-02,expense,food,-1,음수,\n"
            "2024-03-03,expense,nope,1000,없는 카테고리,\n",
            encoding="utf-8",
        )
        code, _, err = self.run_cli("import", "--from", str(src), "--strict")
        self.assertEqual(code, 1)
        self.assertIn("롤백", err)
        self.assertEqual((self.data / "transactions.jsonl").read_text(encoding="utf-8"), "")

        report = self.dir / "rejected.csv"
        code, out, err = self.run_cli("import", "--from", str(src), "--error-report", str(report))
        self.assertEqual(code, 0)
        self.assertIn("imported=1, skipped=2", out)
        self.assertIn("3행", err)
        with report.open(encoding="utf-8", newline="") as f:
            self.assertEqual(len(list(csv.DictReader(f))), 2)
        _, out, _ = self.run_cli("list")
        self.assertIn("#meal #breakfast", out)

    def test_import_file_errors(self) -> None:
        code, _, err = self.run_cli("import", "--from", str(self.dir / "missing.csv"))
        self.assertEqual(code, 3)
        bad = self.dir / "cp949.csv"
        bad.write_bytes("date,type,category,amount\n2024-01-01,expense,food,1000,밥\n".encode("cp949"))
        code, _, err = self.run_cli("import", "--from", str(bad))
        self.assertEqual(code, 3)
        self.assertIn("UTF-8", err)

    def test_usage_error_and_help(self) -> None:
        code, _, err = self.run_cli("list", "--limit", "abc")
        self.assertEqual(code, 2)
        self.assertIn("[오류]", err)
        code, out, _ = self.run_cli("search", "--help")
        self.assertEqual(code, 0)
        self.assertIn("--from", out)

    def test_unexpected_error_has_no_traceback(self) -> None:
        with mock.patch("budget_app.services.TransactionService.recent", side_effect=RuntimeError("boom")):
            code, out, err = self.run_cli("list")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", out + err)
        self.assertIn("RuntimeError: boom", err)
        self.assertIn("Traceback", (self.data / "app.log").read_text(encoding="utf-8"))

    def test_keyboard_interrupt_exit_code(self) -> None:
        code, _, err = self.run_cli("add", inputs=[KeyboardInterrupt()])
        self.assertEqual(code, 130)
        self.assertIn("[중단]", err)


class StorageTests(CliTestCase):
    def test_iter_all_is_generator_and_skips_corrupted_lines(self) -> None:
        self.seed()
        path = self.data / "transactions.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write("{broken\n")
        repo = TransactionRepository(path)
        self.assertTrue(inspect.isgenerator(repo.iter_all()))
        with self.assertLogs("budget_app", level="WARNING"):
            self.assertEqual(len(list(repo.iter_all())), 5)

    def test_rewrite_preserves_corrupted_lines(self) -> None:
        self.seed()
        path = self.data / "transactions.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write("{broken\n")
        self.run_cli("delete", "--id", "TX-000001")
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertIn("{broken", lines)
        self.assertEqual(len(lines), 5)

    def test_failed_rewrite_keeps_original(self) -> None:
        self.seed()
        path = self.data / "transactions.jsonl"
        before = path.read_text(encoding="utf-8")
        repo = TransactionRepository(path)
        with mock.patch.object(Transaction, "to_dict", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                repo.update(Transaction("TX-000001", "expense", "2024-01-15", 1, "food"))
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(list(self.data.glob("*.tmp")), [])

    def test_append_after_missing_trailing_newline(self) -> None:
        self.seed()
        path = self.data / "transactions.jsonl"
        path.write_text(path.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")
        self.add("2024-03-01", "expense", "food", "1000")
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(records), 6)


if __name__ == "__main__":
    unittest.main()
