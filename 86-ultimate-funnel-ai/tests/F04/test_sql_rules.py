"""F04-A8 and F04-A9: no SQL or sqlite3 outside the store folder, every statement passes the SQL rules,
the database-specific lines live in dialect.py only, and the test folder takes its connection from one
fixture."""
import ast
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import store_fixture  # noqa: E402
from ufa.core.store import dialect, queries  # noqa: E402

TESTS = Path(__file__).resolve().parent
ENGINE = TESTS.parents[1]
UFA = ENGINE / "ufa"
STORE = UFA / "core" / "store"

# A SQL statement held as a string: a keyword, then the shape that only SQL has.
SQL_STATEMENT = re.compile(
    r"\b(SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+[\w.]+\s+SET|DELETE\s+FROM|CREATE\s+TABLE|"
    r"CREATE\s+(UNIQUE\s+)?INDEX|DROP\s+TABLE|ALTER\s+TABLE|PRAGMA\s+\w+|ON\s+CONFLICT\s*\()", re.I | re.S)

# F04-A9: a statement that holds one of these fails the check.
FORBIDDEN_WORDS = (
    "AUTOINCREMENT", "ROWID", "INSERT OR REPLACE", "OR REPLACE", "OR IGNORE", "PRAGMA", "CURRENT_TIMESTAMP",
    "DATETIME(", "STRFTIME", "RETURNING", "VACUUM", "ATTACH", "FOR UPDATE", "BEGIN IMMEDIATE", "NOW()", "SERIAL",
    "ILIKE", "::", "PG_", "SQLITE_MASTER", "%S",
)
# F04-A9: words a database name, which may appear only in dialect.py.
DIALECT_WORDS = ("sqlite", "sqlite3", "postgres", "pg_", "PRAGMA", "BEGIN IMMEDIATE", "sqlite_master", "FOR UPDATE")


def sql_problems(statement):
    upper = statement.upper()
    return [word for word in FORBIDDEN_WORDS if word in upper]


def string_literals(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def store_modules():
    return sorted(path for path in STORE.glob("*.py") if path.is_file())


class TestF04A8NoSqlOutsideTheStore(unittest.TestCase):
    def test_no_file_outside_the_store_imports_sqlite3(self):
        checked = 0
        for path in sorted(UFA.rglob("*.py")):
            if STORE in path.parents:
                continue
            checked += 1
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                for name in names:
                    self.assertNotEqual("sqlite3", name.split(".")[0], f"{path.relative_to(ENGINE)} imports {name}")
        self.assertTrue(checked, "the scan found no files to check")

    def test_no_file_outside_the_store_holds_a_sql_statement(self):
        checked = 0
        for path in sorted(UFA.rglob("*.py")):
            if STORE in path.parents:
                continue
            checked += 1
            for literal in string_literals(path):
                self.assertIsNone(SQL_STATEMENT.search(literal),
                                  f"{path.relative_to(ENGINE)} holds a SQL statement: {literal[:80]!r}")
        self.assertTrue(checked, "the scan found no files to check")


class TestF04A9SqlRulesAndDialect(unittest.TestCase):
    def test_the_sql_rules_document_is_in_the_store(self):
        rules = (STORE / "SQL-RULES.md").read_text(encoding="utf-8")
        for word in ("AUTOINCREMENT", "rowid", "ON CONFLICT", "PRAGMA", "INSERT OR REPLACE", "dialect.py"):
            self.assertIn(word, rules)

    def test_every_statement_in_the_store_passes_the_rules(self):
        statements = {name: value for name, value in vars(queries).items() if name.isupper() and isinstance(value, str)}
        self.assertGreater(len(statements), 30)
        for name, statement in statements.items():
            self.assertRegex(statement, r"^(SELECT|INSERT|UPDATE)\b", name)
            self.assertEqual([], sql_problems(statement), name)

    def test_the_rules_check_catches_a_forbidden_word(self):
        # Built from pieces at run time, so this test file holds no statement of its own.
        good = " ".join(("SELECT", "text", "FROM", "records", "WHERE", "client_id = ?", "AND", "kind = ?"))
        self.assertEqual([], sql_problems(good))
        for bad in (" ".join(("INSERT", "OR", "REPLACE", "INTO", "records", "VALUES (?)")),
                    " ".join(("SELECT", "rowid", "FROM", "records")),
                    " ".join(("UPDATE", "jobs", "SET", "state = ?", "WHERE", "claimed_until <= CURRENT_TIMESTAMP")),
                    " ".join(("INSERT", "INTO", "records", "VALUES (?)", "RETURNING", "revision")),
                    " ".join(("PRAGMA", "table_info(records)"))):
            self.assertTrue(sql_problems(bad), bad)

    def test_the_dialect_statements_pass_the_rules_and_hold_only_the_allowed_differences(self):
        self.assertGreater(len(dialect.DDL), 5)
        for statement in dialect.DDL:
            self.assertTrue(statement.startswith("CREATE "), statement[:40])
            self.assertEqual([], sql_problems(statement), statement[:60])
        for statement in dialect.CONNECT_PRAGMAS:
            self.assertTrue(statement.startswith("PRAGMA "), statement)
        self.assertIn("sqlite_master", dialect.HAS_TABLE)
        self.assertIn("BEGIN IMMEDIATE", dialect.BEGIN_WRITE)
        self.assertEqual([], sql_problems(dialect.CONNECT_PRAGMAS[2].replace("PRAGMA", "")))

    def test_the_database_specific_words_are_in_dialect_py_only(self):
        for path in store_modules():
            text = path.read_text(encoding="utf-8")
            if path.name == "dialect.py":
                continue
            for word in DIALECT_WORDS:
                self.assertNotIn(word, text, f"{path.name} names {word!r}; that line belongs in dialect.py")

    def test_only_dialect_py_imports_sqlite3_and_only_queries_and_dialect_hold_sql(self):
        for path in store_modules():
            text = path.read_text(encoding="utf-8")
            if path.name != "dialect.py":
                tree = ast.parse(text)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotEqual("sqlite3", alias.name, path.name)
                    elif isinstance(node, ast.ImportFrom):
                        self.assertNotEqual("sqlite3", (node.module or "").split(".")[0], path.name)
            if path.name in ("queries.py", "dialect.py"):
                continue
            for literal in string_literals(path):
                self.assertIsNone(SQL_STATEMENT.search(literal), f"{path.name}: {literal[:80]!r}")

    def test_the_store_never_opens_a_file_or_builds_a_path(self):
        text = (STORE / "__init__.py").read_text(encoding="utf-8")
        for word in ("sqlite3", "open(", "Path(", "os.path", ".db", "connect("):
            self.assertNotIn(word, text.replace("host.store_connection()", ""), word)
        # The only connection call is the host's, made once.
        self.assertEqual(1, text.count("host.store_connection()"))

    def test_the_ddl_carries_the_client_id_on_every_record_table(self):
        for statement in dialect.DDL:
            if statement.startswith("CREATE TABLE"):
                table = statement.split("CREATE TABLE IF NOT EXISTS ")[1].split(" ")[0]
                if table == "store_meta":  # the one store-wide row: the engine version stamp, not a record
                    continue
                self.assertIn("client_id TEXT NOT NULL", statement, table)

    def test_every_test_file_takes_its_connection_from_the_one_fixture(self):
        files = sorted(TESTS.glob("*.py"))
        self.assertIn("store_fixture.py", [path.name for path in files])
        fixture_text = (TESTS / "store_fixture.py").read_text(encoding="utf-8")
        self.assertIn("UFA_STORE_TEST_DB", fixture_text)
        self.assertIn("StoreConnector", fixture_text)
        for path in files:
            if path.name in ("store_fixture.py", "test_sql_rules.py"):  # this file only names the rule; it connects nothing
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("sqlite3", text, f"{path.name} makes its own connection instead of store_fixture")
            self.assertNotIn("StoreConnector()", text, f"{path.name} opens a connection outside the fixture")
            self.assertIn("store_fixture", text, path.name)
        own = ast.parse((TESTS / "test_sql_rules.py").read_text(encoding="utf-8"))
        called = {node.func.attr for node in ast.walk(own)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and isinstance(node.func.value, ast.Name) and node.func.value.id == "store_fixture"}
        self.assertEqual(set(), called, "this file connects nothing; it only reads the rules")
        self.assertEqual(os.environ.get("UFA_STORE_TEST_DB", "sqlite"), store_fixture.DATABASE)


if __name__ == "__main__":
    unittest.main()
