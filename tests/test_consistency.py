from datetime import date
import sqlite3

from src import database as db, eda, insights, recurring
from src.data_generator import generate
from src.planner import build_monthly_plan
from src.preprocessing import add_features
from tests.support import IsolatedTest, ledger


class ConsistencyTests(IsolatedTest):
    def test_demo_is_repeatable_and_stops_at_as_of(self):
        end = date(2024, 2, 8)
        first = generate(2, None, as_of=end)
        self.assertTrue(first.equals(generate(2, None, as_of=end)))
        self.assertEqual(first.date.min(), date(2024, 1, 1))
        self.assertLessEqual(first.date.max(), end)

    def test_partial_dates_and_legacy_amounts(self):
        rows = ledger(*[(d, 2.675, "Food", "", "Expense") for d in
                        ("14:00", "2024", "May 2024", "March 2, 2024", "2024-03-02T23:00:00-07:00")])
        preview = db.preview_import(rows)
        self.assertEqual(preview.status.tolist(), ["Invalid"]*3 + ["Valid & New", "Duplicate"])
        self.assertEqual(add_features(rows).amount.tolist(), [2.67, 2.67])

    def test_calendar_rolling_mean_and_daily_spending(self):
        rows = ledger(("2024-01-01", 100, "Food", "", "Expense"),
                      ("2024-02-05", 14, "Food", "", "Expense"),
                      ("2024-02-05", 7, "Food", "", "Expense"),
                      ("2024-02-06", 1, "Other", "", "Income"))
        df = add_features(rows)
        self.assertEqual(df.rolling_7d_expense.tolist(), [100, 3, 3, 3])
        weekday = eda.weekday_pattern(df).set_index("day_of_week")
        self.assertEqual(weekday.loc["Monday","amount"], 60.5)
        self.assertIsNone(eda.weekend_vs_weekday(df)["uplift_pct"])
        self.assertFalse(any("less** on weekends" in s for s in insights.generate(df)))

    def test_safe_daily_amount_fits_remaining_balance(self):
        rows = ledger(("2026-02-01", 0.10, "Other", "", "Income"))
        plan = build_monthly_plan(rows, as_of=date(2026, 2, 23))
        self.assertEqual(plan.daily_allowance, .01)
        self.assertLessEqual(plan.days_remaining * plan.daily_allowance, plan.safe_to_spend)

    def test_incomplete_snapshot_cannot_erase_rules(self):
        recurring.save_bill("Rent", 500, "Home", "monthly", 1, key="  ")
        self.assertEqual(recurring.list_bills().merchant_key.tolist(), ["rent"])
        with self.assertRaises(ValueError):
            recurring.save_bill("Bad", 10, "Food", "monthly", 2.5)
        path = db.create_snapshot()
        with sqlite3.connect(path) as c:
            c.execute("DROP TABLE recurring_bills")
        with self.assertRaisesRegex(ValueError, "missing FinSight tables"):
            db.restore_snapshot(path)
        self.assertEqual(recurring.list_bills().name.tolist(), ["Rent"])

    def test_suggestions_follow_the_active_ledger(self):
        history = ledger(("2026-01-01", 50, "Other", "Club", "Expense"),
                         ("2026-02-01", 50, "Other", "Club", "Expense"))
        self.assertEqual(recurring.sync(add_features(history)).name.tolist(), ["Club"])
        self.assertTrue(recurring.sync(add_features(ledger())).empty)
        rule_id = recurring.sync(add_features(history)).id.iat[0]
        recurring.save_bill("Membership", 55, "Health", "monthly", 1, bill_id=rule_id)
        self.assertEqual(recurring.sync(add_features(ledger())).name.tolist(), ["Membership"])
