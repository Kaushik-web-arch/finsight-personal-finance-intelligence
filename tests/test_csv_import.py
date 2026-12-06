import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from src import database as db
from src import recurring
from src.transactions import parse_csv
from tests.support import IsolatedTest, ledger


class ImportTests(IsolatedTest):
    row = ("2026-02-03", 10, "Food", " Café ", "expense")

    def test_validation_and_fingerprints(self):
        frame = ledger(
            self.row,
            ("2026-02-03T23:00:00-07:00", 10.001, "Travel", "CAFÉ", "Expense"),
            ("no date", 1, "A", "", "income"),
            ("2026-03-01", 0, "A", "", "income"),
            ("2026-03-01", -2, "A", "", "income"),
            ("2026-03-01", "inf", "A", "", "income"),
            ("2026-03-01", "x", "A", "", "income"),
            ("2026-03-01", 3, "A", "", "other"),
        )
        result = db.preview_import(frame)
        self.assertEqual(result.status.tolist(), ["Valid & New", "Duplicate"] + ["Invalid"] * 6)
        self.assertTrue(result.error_reason.iloc[1:].str.len().gt(0).all())
        self.assertEqual(result.fingerprint[0], result.fingerprint[1])
        self.assertTrue(
            db.preview_import(frame.drop(columns="amount")).error_reason.str.contains("amount").all()
        )
        self.assertTrue(db.load_transactions().empty)

    def test_csv_structure_and_append_replace(self):
        frame = parse_csv(
            b"date,amount,category,description,type\n2026-02-03,10,Food,Cafe,Expense\n2026-02-03,10,Food,Cafe,Expense\nbad,1\n"
        )
        self.assertEqual(db.import_transactions(frame), 1)
        self.assertEqual(db.import_transactions(frame), 0)
        db.insert_transaction("2026-03-01", 100, "Salary", "Job", "Income")
        self.assertEqual(db.replace_transactions(frame), 1)
        self.assertEqual(db.load_transactions().description.tolist(), ["Cafe"])
        with self.assertRaises(ValueError):
            db.replace_transactions(frame.iloc[2:])
        self.assertEqual(len(db.load_transactions()), 1)

    def test_concurrent_append(self):
        frame = ledger(self.row)
        with ThreadPoolExecutor(2) as pool:
            inserted = list(pool.map(db.import_transactions, [frame, frame]))
        self.assertEqual(sorted(inserted), [0, 1])

    def test_failed_backup_preserves_ledger(self):
        db.import_transactions(ledger(self.row))
        before = db.load_transactions()
        with patch.object(db, "_snapshot", side_effect=OSError("disk full")), self.assertRaises(OSError):
            db.replace_transactions(ledger(("2026-01-01", 100, "Other", "New", "Income")))
        self.assertTrue(before.equals(db.load_transactions()))

    def test_restore_data_rules_settings_and_preserve_audit(self):
        db.import_transactions(ledger(self.row))
        db.set_budget("Food", 200)
        db.set_setting("monthly_savings_goal", 20)
        recurring.save_bill("Coffee", 10, "Food", "weekly", 3)
        first = db.create_snapshot()
        db.replace_transactions(ledger(("2026-02-01", 123, "Other", "Second", "Income")))
        db.set_budget("Food", 1)
        db.set_setting("monthly_savings_goal", 99)
        recurring.save_bill("Rent", 500, "House", "monthly", 31)
        before = {r["id"] for r in db.recent_changes()}
        db.restore_snapshot(first)
        self.assertEqual(db.load_transactions().id.tolist(), [1])
        self.assertEqual(db.get_budgets(), {"Food": 200})
        self.assertEqual(db.get_setting("monthly_savings_goal"), "20")
        self.assertEqual(recurring.list_bills().name.tolist(), ["Coffee"])
        self.assertTrue(before < {r["id"] for r in db.recent_changes()})
        self.assertEqual(len(db.list_snapshots()), 3)

    def test_migrate_existing_database_twice(self):
        with sqlite3.connect(self.path) as c:
            c.execute(
                "CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT,date TEXT,amount REAL,category TEXT,description TEXT,type TEXT)"
            )
            c.executemany(
                "INSERT INTO transactions VALUES(?,?,?,?,?,?)",
                [(i, "2026-02-03", 10, "Food", "Café", "Expense") for i in (3, 9)],
            )
        db.init_db()
        db.init_db()
        self.assertEqual(db.load_transactions().id.tolist(), [3, 9])
        self.assertEqual(db.preview_import(ledger(self.row)).status[0], "Duplicate")
        self.assertFalse(db.recent_changes())

    def test_replace_rollback_after_insert_failure(self):
        db.import_transactions(ledger(self.row))
        before = db.ledger_records()
        history = db.recent_changes()
        with db.get_conn(write=True) as c:
            c.execute("""CREATE TRIGGER fail_test BEFORE INSERT ON transactions
                         WHEN NEW.description='Stop' BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        inputs = ledger(
            ("2026-01-01", 12, "Other", "First", "Expense"),
            ("2026-01-02", 25, "Other", "Stop", "Expense"),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            db.replace_transactions(inputs)
        self.assertTrue(before.equals(db.ledger_records()))
        self.assertEqual(db.recent_changes(), history)
        self.assertEqual(len(db.list_snapshots()), 1)

    def test_invalid_restore_leaves_current_state(self):
        db.import_transactions(ledger(self.row))
        snapshot = db.create_snapshot()
        snapshot.write_bytes(b"damaged snapshot")
        with self.assertRaises(sqlite3.DatabaseError):
            db.restore_snapshot(snapshot)
        self.assertEqual(db.load_transactions().id.tolist(), [1])
        self.assertEqual(len(db.recent_changes()), 1)
