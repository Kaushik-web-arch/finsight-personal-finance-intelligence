from datetime import date

from src import recurring
from src.planner import build_monthly_plan
from src.preprocessing import add_features
from tests.support import IsolatedTest, ledger


class RuleTests(IsolatedTest):
    def test_review_sync_and_payment(self):
        frame = ledger(
            ("2026-01-31", 100, "Home", "RENT", "Expense"),
            ("2026-02-28", 100, "Home", " rent ", "Expense"),
            ("2026-03-01", 500, "Salary", "Job", "Income"),
        )
        recurring.sync(add_features(frame))

        def plan():
            return build_monthly_plan(
                frame, 75, date(2026, 3, 20), confirmed_bills=recurring.list_bills()
            )

        self.assertEqual(plan().committed_remaining, 0)
        key = int(recurring.list_bills().id.iat[0])
        recurring.save_bill("Rent bill", 105, "Housing", "monthly", 31, "confirmed", key)
        recurring.sync(add_features(frame))
        self.assertEqual(plan().committed_remaining, 105)
        self.assertEqual(plan().pending_recurring.description.tolist(), ["Rent bill"])
        frame.loc[len(frame)] = ["2026-03-19", 110, "Other", "rent", "Expense"]
        self.assertEqual((plan().paid_bills, plan().committed_remaining), (110, 0))
        recurring.save_bill("Rent bill", 105, "Housing", "monthly", 31, "dismissed", key)
        recurring.sync(add_features(frame))
        self.assertEqual(recurring.list_bills().status.tolist(), ["dismissed"])
        self.assertEqual(plan().paid_bills, 0)

    def test_weekly_scenario_and_deficit(self):
        bill = recurring.save_bill("Coffee", 10, "Food", "weekly", 1)
        frame = ledger(
            ("2026-02-01", 100, "Salary", "Job", "Income"),
            ("2026-02-02", 9, "Food", "coffee", "Expense"),
            ("2026-02-09", 12, "Food", "Coffee", "Expense"),
        )
        args = dict(as_of=date(2026, 2, 9), confirmed_bills=recurring.list_bills())
        baseline = build_monthly_plan(frame, 20, **args)
        self.assertEqual(
            (baseline.paid_bills, baseline.variable_spend, baseline.committed_remaining), (9, 12, 30)
        )
        self.assertEqual(baseline.safe_to_spend, 29)
        scenario = build_monthly_plan(frame, 30, expected_income=120, excluded_bills=[bill], **args)
        self.assertEqual(
            (scenario.safe_to_spend, scenario.daily_allowance, scenario.paid_bills), (69, 3.45, 9)
        )
        deficit = build_monthly_plan(frame, 120, **args)
        self.assertEqual((deficit.shortfall, deficit.safe_to_spend), (71, 0))
        self.assertEqual(recurring.list_bills().status.iat[0], "confirmed")

    def test_short_month_and_future_payments(self):
        recurring.save_bill("Rent", 100, "Home", "monthly", 31)
        frame = ledger(("2024-02-29", 100, "Home", "Rent", "Expense"))
        plan = build_monthly_plan(frame, 0, date(2024, 2, 28), confirmed_bills=recurring.list_bills())
        self.assertEqual(plan.pending_recurring.due_day.tolist(), [29])
        self.assertEqual(plan.committed_remaining, 100)
