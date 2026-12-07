from datetime import date

from src.classifier import predict_overspend
from src.prediction import forecast
from src.planner import build_monthly_plan
from tests.support import IsolatedTest, ledger


def history(expenses):
    rows = []
    for i, amount in enumerate(expenses, 1):
        when = f"2025-{i:02d}-01"
        rows.append((when, 50, "Salary", "Job", "Income"))
        if amount:
            rows.append((when, amount, "Food", "Food", "Expense"))
    return ledger(*rows)


class ForecastTests(IsolatedTest):
    def test_known_linear_and_moving_average_errors(self):
        result = forecast(history([10, 20, 30, 40, 50]), date(2025, 6, 1))
        self.assertEqual(result.n_folds, 2)
        self.assertEqual(result.predicted_expense, 60)
        self.assertEqual(result.next_month, "2025-06")
        scores = result.scores.set_index("model")
        self.assertEqual(scores.loc["Linear Regression", "mae"], 0)
        self.assertEqual(scores.loc["3-month Moving Average", "mae"], 20)
        self.assertEqual(scores.loc["3-month Moving Average", "mape"], 45)

    def test_zero_actual_and_maximum_folds(self):
        result = forecast(history([0] * 11), date(2025, 12, 1))
        self.assertEqual(result.n_folds, 6)
        self.assertEqual(result.model_used, "3-month Moving Average")
        self.assertTrue(result.scores.mape.isna().all())
        self.assertTrue(result.scores.mae.eq(0).all())

    def test_partial_month_and_gap(self):
        frame = history([10, 20, 30, 40, 50])
        self.assertEqual(forecast(frame, date(2025, 4, 20)).n_months, 3)
        gap = frame[~frame.date.str.startswith("2025-03")]
        result = forecast(gap, date(2025, 6, 1))
        self.assertEqual((result.n_months, result.n_folds), (2, 0))

    def test_classifier_and_empty_inputs(self):
        self.assertEqual(predict_overspend(history([80] * 8)).status, "insufficient_data")
        risk = predict_overspend(history([20, 80, 10, 90, 10, 80, 10, 80]), date(2025, 9, 1))
        self.assertEqual(risk.status, "fitted")
        self.assertEqual(risk.n_folds, 3)
        self.assertTrue(0 <= risk.cv_accuracy <= 1)
        self.assertIsNone(build_monthly_plan(ledger()).projected_savings_rate)
        self.assertEqual(forecast(ledger()).n_months, 0)
