from pathlib import Path

from streamlit.testing.v1 import AppTest

from src import database as db
from tests.support import IsolatedTest


class AppTests(IsolatedTest):
    def open_app(self):
        app = AppTest.from_file(
            str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30
        ).run()
        self.assertFalse(list(app.exception), [e.message for e in app.exception])
        self.assertEqual(len(app.tabs), 7)
        return app

    def test_empty_ledger_all_tabs_and_backup(self):
        app = self.open_app()
        next(b for b in app.button if b.label == "Create snapshot").click().run()
        self.assertFalse(list(app.exception))
        self.assertEqual(len(db.list_snapshots()), 1)

    def test_single_income(self):
        db.insert_transaction("2026-01-01", 20, "Income", "Gift", "Income")
        self.open_app()

    def test_single_expense(self):
        db.insert_transaction("2026-01-01", 20, "Food", "Lunch", "Expense")
        self.open_app()

    def test_demo_and_confirm_bill_then_compare_scenario(self):
        from src import recurring

        app = self.open_app()
        next(b for b in app.button if b.label == "Launch with demo data").click().run()
        self.assertFalse(list(app.exception), [e.message for e in app.exception])
        self.assertGreater(len(db.load_transactions()), 0)
        self.assertEqual(len(db.list_snapshots()), 1)
        next(b for b in app.button if b.label == "Confirm").click().run()
        self.assertFalse(list(app.exception), [e.message for e in app.exception])
        rules = recurring.list_bills()
        self.assertEqual((rules.status == "confirmed").sum(), 1)
        before = db.get_setting("monthly_savings_goal")
        next(x for x in app.number_input if x.label == "Scenario savings goal (₹)").set_value(
            12345.0
        ).run()
        self.assertFalse(list(app.exception), [e.message for e in app.exception])
        self.assertEqual(db.get_setting("monthly_savings_goal"), before)

    def test_edit_and_undo_from_form(self):
        db.insert_transaction("2026-03-02", 10, "Dining", "Lunch", "Expense")
        app = self.open_app()
        next(x for x in app.text_input if x.label == "Transaction category").set_value("Groceries")
        next(b for b in app.button if b.label == "Save transaction edits").click().run()
        self.assertEqual(db.load_transactions().category.tolist(), ["Groceries"])
        next(b for b in app.button if b.label == "Undo").click().run()
        self.assertFalse(list(app.exception))
        self.assertEqual(db.load_transactions().category.tolist(), ["Dining"])

    def test_csv_preview_append_replace_and_restore(self):
        initial = db.insert_transaction("2026-01-01", 100, "Salary", "Job", "Income")
        app = self.open_app()
        data = b"date,amount,category,description,type\n2026-01-02,20,Food,Lunch,expense\n"
        app.file_uploader[0].set_value(("ledger.csv", data, "text/csv")).run()
        self.assertEqual(len(db.load_transactions()), 1)
        next(b for b in app.button if b.label == "Apply import").click().run()
        self.assertEqual(len(db.load_transactions()), 2)
        app.radio[0].set_value("Replace Ledger").run()
        self.assertTrue(next(b for b in app.button if b.label == "Apply import").disabled)
        next(x for x in app.checkbox if x.label.startswith("Replace existing")).check().run()
        next(b for b in app.button if b.label == "Apply import").click().run()
        self.assertEqual(db.load_transactions().description.tolist(), ["Lunch"])
        next(x for x in app.checkbox if x.label.startswith("Restore ledger")).check().run()
        next(b for b in app.button if b.label == "Restore snapshot").click().run()
        self.assertFalse(list(app.exception), [e.message for e in app.exception])
        self.assertEqual(db.load_transactions().id.iat[0], initial)
        self.assertEqual(len(db.load_transactions()), 2)
