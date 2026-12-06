import json

from src import database as db
from tests.support import IsolatedTest


class LedgerTests(IsolatedTest):
    def test_edit_delete_and_undo_with_original_id(self):
        key = db.insert_transaction("2026-03-01", 55, "Dining", "Lunch", "Expense")
        old = db.load_transactions().iloc[0].to_dict()
        new = dict(old, category="Groceries")
        db.change_transaction(key, old, new)
        edit = db.recent_changes()[0]
        self.assertEqual(json.loads(edit["before_json"])["category"], "Dining")
        self.assertEqual(json.loads(edit["after_json"])["category"], "Groceries")
        with self.assertRaises(ValueError):
            db.change_transaction(key, old)
        db.undo_change(edit["id"])
        with self.assertRaises(ValueError):
            db.undo_change(edit["id"])
        db.change_transaction(key, old)
        deletion = db.recent_changes()[0]
        self.assertIsNone(deletion["after_json"])
        self.assertTrue(db.load_transactions().empty)
        db.undo_change(deletion["id"])
        self.assertEqual(db.load_transactions().iloc[0].to_dict(), old)
        self.assertEqual(db.recent_changes()[0]["undo_of"], deletion["id"])

    def test_invalid_edit_is_atomic(self):
        key = db.insert_transaction("2026-01-01", 1, "A", "", "Expense")
        row = db.load_transactions().iloc[0].to_dict()
        with self.assertRaises(ValueError):
            db.change_transaction(key, row, dict(row, amount=-1))
        self.assertEqual(len(db.recent_changes()), 1)
        self.assertEqual(db.load_transactions().iloc[0].to_dict(), row)
