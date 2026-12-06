"""Cleaning + feature engineering."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .transactions import FIELDS, date_series


def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for column in FIELDS:
        if column not in df:
            df[column] = pd.Series(index=df.index, dtype="object")

    df["date"] = date_series(df["date"])
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").round(2)
    df["category"] = df["category"].fillna("Other").astype(str).str.strip().replace("", "Other")
    df["description"] = df["description"].fillna("").astype(str).str.strip()
    df["type"] = df["type"].fillna("").astype(str).str.strip().str.title()
    df = df[df["date"].notna() & df["amount"].gt(0) & np.isfinite(df["amount"])
            & df["type"].isin(["Income", "Expense"])]
    return df.reset_index(drop=True)


def add_features(df: pd.DataFrame) -> pd.DataFrame:
    """Engineer time + behavioral features."""
    df = clean(df)
    if df.empty:
        return df

    # Make feature engineering safe to run more than once on the same frame.
    df = df.drop(columns=["rolling_7d_expense"], errors="ignore")

    df["year"]        = df["date"].dt.year
    df["month"]       = df["date"].dt.month
    df["month_str"]   = df["date"].dt.strftime("%Y-%m")
    df["day"]         = df["date"].dt.day
    df["day_of_week"] = df["date"].dt.day_name()
    df["dow_num"]     = df["date"].dt.day_of_week
    df["is_weekend"]  = df["dow_num"] >= 5

    # rolling 7-day expense (per row)
    expense_only = df[df["type"] == "Expense"].copy()
    daily = expense_only.groupby("date")["amount"].sum().sort_index()
    rolling7 = daily.rolling(7, min_periods=1).mean().round(2)
    df = df.merge(
        rolling7.rename("rolling_7d_expense"),
        left_on="date", right_index=True, how="left",
    )
    df["rolling_7d_expense"] = df["rolling_7d_expense"].fillna(0)

    return df


def monthly_income_expense(df: pd.DataFrame) -> pd.DataFrame:
    """Return per-month income, expense, savings, expense_ratio."""
    if df.empty:
        return pd.DataFrame(columns=["month_str", "income", "expense", "savings", "expense_ratio"])

    g = (
        df.groupby(["month_str", "type"])["amount"].sum().unstack(fill_value=0).reset_index()
    )
    for col in ("Income", "Expense"):
        if col not in g.columns:
            g[col] = 0.0
    g = g.rename(columns={"Income": "income", "Expense": "expense"})
    g[["income", "expense"]] = g[["income", "expense"]].round(2)
    g["savings"] = (g["income"] - g["expense"]).round(2)
    g["expense_ratio"] = g["expense"].div(g["income"].where(g["income"] > 0))
    return g.sort_values("month_str").reset_index(drop=True)


def closed_months(df, as_of=None):
    """Latest contiguous observed run before the open month. Missing months are unknown."""
    monthly = monthly_income_expense(df if "month_str" in df else add_features(df))
    cutoff = pd.Timestamp(as_of or pd.Timestamp.today()).tz_localize(None).to_period("M")
    periods = pd.PeriodIndex(monthly["month_str"], freq="M")
    monthly = monthly.loc[periods < cutoff].reset_index(drop=True)
    if monthly.empty:
        return monthly
    numbers = pd.PeriodIndex(monthly["month_str"], freq="M").asi8
    gaps = np.flatnonzero(np.diff(numbers) != 1)
    start = int(gaps[-1]) + 1 if len(gaps) else 0
    return monthly.iloc[start:].reset_index(drop=True)
