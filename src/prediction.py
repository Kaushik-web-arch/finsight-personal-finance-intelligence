"""Next-month forecasts evaluated on expanding, past-only training windows."""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

from .preprocessing import closed_months


@dataclass
class Forecast:
    n_months: int
    start_month: str = ""
    end_month: str = ""
    next_month: str = ""
    predicted_expense: float | None = None
    model_used: str = ""
    n_folds: int = 0
    scores: pd.DataFrame = field(default_factory=pd.DataFrame)
    history: pd.DataFrame = field(default_factory=pd.DataFrame)


def _estimates(expenses):
    months = np.arange(len(expenses)).reshape(-1, 1)
    trend = LinearRegression().fit(months, expenses).predict([[len(expenses)]])[0]
    return {
        "3-month Moving Average": float(np.mean(expenses[-3:])),
        "Linear Regression": max(0.0, float(trend)),
    }


def forecast(df, as_of=None):
    monthly = closed_months(df, as_of)
    result = Forecast(len(monthly))
    if monthly.empty:
        return result
    result.start_month, result.end_month = monthly.month_str.iloc[[0, -1]]
    if len(monthly) < 4:
        return result
    expenses = monthly.expense.to_numpy(dtype=float)
    rows = []
    for i in range(max(3, len(monthly) - 6), len(monthly)):
        estimates = _estimates(expenses[:i])
        rows.append(dict(month_str=monthly.month_str.iat[i], expense=expenses[i], **estimates))
    history = pd.DataFrame(rows)
    actual = history.expense
    scores = []
    for name in estimates:
        error = (history[name] - actual).abs()
        nonzero = actual > 0
        mape = (100 * error[nonzero] / actual[nonzero]).mean() if nonzero.any() else None
        scores.append(
            dict(
                model=name,
                mae=error.mean(),
                mape=mape,
                n_folds=len(rows),
                mape_months=int(nonzero.sum()),
            )
        )
    result.model_used = min(scores, key=lambda score: score["mae"])["model"]
    result.scores = pd.DataFrame(scores).round(2)
    result.history = history.round(2)
    result.n_folds = len(rows)
    result.next_month = str(pd.Period(result.end_month, freq="M") + 1)
    result.predicted_expense = round(_estimates(expenses)[result.model_used], 2)
    return result
