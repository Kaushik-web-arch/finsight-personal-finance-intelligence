"""EDA aggregations consumed by the dashboard."""
from __future__ import annotations

import pandas as pd


def kpis(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"income": 0.0, "expense": 0.0, "savings": 0.0, "savings_rate": None, "n_tx": 0}
    income = round(float(df.loc[df["type"] == "Income", "amount"].sum()), 2)
    expense = round(float(df.loc[df["type"] == "Expense", "amount"].sum()), 2)
    savings = round(income - expense, 2)
    rate = (savings / income) if income > 0 else None
    return {
        "income": income, "expense": expense, "savings": savings,
        "savings_rate": rate, "n_tx": int(len(df)),
    }


def category_spend(df: pd.DataFrame) -> pd.DataFrame:
    e = df[df["type"] == "Expense"]
    if e.empty:
        return pd.DataFrame(columns=["category", "amount", "share"])
    g = e.groupby("category")["amount"].sum().round(2).reset_index()
    total = g["amount"].sum()
    g["share"] = g["amount"] / total if total > 0 else 0
    return g.sort_values("amount", ascending=False).reset_index(drop=True)


def daily_spend(df: pd.DataFrame) -> pd.DataFrame:
    e = df[df["type"] == "Expense"]
    if e.empty:
        return pd.DataFrame(columns=["date", "amount"])
    return e.groupby("date")["amount"].sum().round(2).reset_index().sort_values("date")


def weekday_pattern(df: pd.DataFrame) -> pd.DataFrame:
    e = df[df["type"] == "Expense"]
    if e.empty:
        return pd.DataFrame(columns=["day_of_week", "amount"])
    order = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
    daily = daily_spend(df)
    g = daily.groupby(daily.date.dt.day_name().rename("day_of_week"))["amount"].mean()
    g = g.round(2).reindex(order).reset_index()
    return g


def weekend_vs_weekday(df: pd.DataFrame) -> dict:
    daily = daily_spend(df)
    wd = we = None
    if not daily.empty:
        weekend = daily.date.dt.day_of_week >= 5
        if (~weekend).any():
            wd = float(daily.loc[~weekend, "amount"].mean())
        if weekend.any():
            we = float(daily.loc[weekend, "amount"].mean())
    uplift = 100 * (we - wd) / wd if wd and we is not None else None
    return {"weekday_avg": round(wd, 2) if wd is not None else None,
            "weekend_avg": round(we, 2) if we is not None else None,
            "uplift_pct": uplift}
