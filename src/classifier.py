"""Chronological evaluation of exploratory next-month overspend risk."""

from dataclasses import dataclass

import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .preprocessing import closed_months


@dataclass
class OverspendResult:
    status: str
    note: str
    n_samples: int
    probability: float | None = None
    training_accuracy: float | None = None
    cv_accuracy: float | None = None
    n_folds: int = 0
    target_month: str = ""


def _enough_classes(labels):
    counts = labels.value_counts()
    return len(counts) == 2 and counts.min() >= 2


def _model():
    return make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000, random_state=0))


def predict_overspend(df, as_of=None):
    monthly = closed_months(df, as_of)
    expense, income = monthly.expense, monthly.income
    features = pd.DataFrame(
        dict(
            previous_expense=expense,
            previous_income=income,
            trailing_expense=expense.rolling(3, min_periods=1).mean(),
        )
    )
    X = features.shift().iloc[1:]
    y = (expense > income).astype(int).iloc[1:]
    result = OverspendResult(
        "insufficient_data",
        "Requires six closed months and two usable observations per class after lagging.",
        len(y),
    )
    if len(monthly) < 6 or not _enough_classes(y):
        return result
    correct = []
    for i in range(4, len(y)):
        if _enough_classes(y.iloc[:i]):
            model = _model().fit(X.iloc[:i], y.iloc[:i])
            correct.append(int(model.predict(X.iloc[[i]])[0] == y.iloc[i]))
    if not correct:
        result.note = "No later month can be evaluated after observing two examples of each class."
        return result
    model = _model().fit(X, y)
    return OverspendResult(
        "fitted",
        "Exploratory probability of monthly expense exceeding income.",
        len(y),
        float(model.predict_proba(features.iloc[[-1]])[0, 1]),
        model.score(X, y),
        sum(correct) / len(correct),
        len(correct),
        str(pd.Period(monthly.month_str.iloc[-1], freq="M") + 1),
    )
