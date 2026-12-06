"""Goal-based monthly spending planner.

The planner turns transaction history into an actionable answer to a common
question: "How much can I safely spend for the rest of this month?"
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from .preprocessing import add_features
from .recurring import occurrences


@dataclass
class MonthlyPlan:
    month: str
    income: float
    spent: float
    savings_goal: float
    paid_bills: float
    variable_spend: float
    projected_savings_rate: float | None
    saved_so_far: float
    committed_remaining: float
    safe_to_spend: float
    shortfall: float
    days_remaining: int
    daily_allowance: float
    projected_expense: float
    projected_savings: float
    status: str
    message: str
    pending_recurring: pd.DataFrame


def _as_timestamp(value: date | pd.Timestamp | None) -> pd.Timestamp:
    return pd.Timestamp(value or date.today()).tz_localize(None).normalize()


def _current_rows(df: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    required = {"date", "amount", "type", "description", "month_str", "day"}
    featured = df.copy() if required.issubset(df.columns) else add_features(df)
    if featured.empty:
        return featured
    featured["date"] = pd.to_datetime(featured["date"], errors="coerce")
    month = as_of.strftime("%Y-%m")
    current = featured[
        (featured["month_str"] == month) & (featured["date"] <= as_of)
    ].copy()
    return current


def build_monthly_plan(df: pd.DataFrame, savings_goal: float = 0.0,
                       as_of: date | pd.Timestamp | None = None, *, confirmed_bills=None,
                       expected_income=None, excluded_bills=()) -> MonthlyPlan:
    """Build a conservative safe-to-spend plan for the month containing ``as_of``."""
    as_of_ts = _as_timestamp(as_of)
    current = _current_rows(df, as_of_ts)
    goal = round(max(0.0, float(savings_goal)), 2)

    recorded_income = current.loc[current["type"] == "Income", "amount"].sum()
    income = round(float(recorded_income if expected_income is None else expected_income), 2)
    spent = round(float(current.loc[current["type"] == "Expense", "amount"].sum()), 2)
    schedule = occurrences(
        current, pd.DataFrame() if confirmed_bills is None else confirmed_bills, as_of_ts
    )
    paid_bills = round(float(schedule.paid_amount.sum()), 2)
    variable = round(spent - paid_bills, 2)
    pending = schedule[(schedule.due_status != "Paid") & ~schedule.bill_id.isin(excluded_bills)]
    committed = round(float(pending.expected_amount.sum()), 2)
    available = round(income - spent - goal - committed, 2)
    safe_to_spend = max(0.0, available)
    shortfall = max(0.0, -available)
    days_remaining = int(as_of_ts.days_in_month - as_of_ts.day + 1)
    daily_allowance = round(safe_to_spend / days_remaining, 2) if days_remaining else 0.0

    elapsed_days = max(1, int(as_of_ts.day))
    projected_expense = round(
        paid_bills + committed + variable * as_of_ts.days_in_month / elapsed_days, 2
    )
    projected_savings = round(income - projected_expense, 2)

    if income <= 0:
        status = "Add income"
        message = "Add this month's income to calculate a reliable spending allowance."
    elif goal > income:
        status = "Goal too high"
        message = "The savings goal is higher than this month's expected income."
    elif available < 0:
        status = "Over plan"
        message = f"Your plan is short by ₹{shortfall:,.2f}. Reduce spending or adjust the goal."
    elif projected_savings < goal:
        status = "At risk"
        message = "Your current spending pace may miss the savings goal."
    else:
        status = "On track"
        message = "Your spending pace supports the savings goal."

    return MonthlyPlan(
        month=as_of_ts.strftime("%B %Y"),
        income=income,
        spent=spent,
        savings_goal=goal,
        paid_bills=paid_bills,
        variable_spend=variable,
        projected_savings_rate=round(100 * projected_savings / income, 2) if income else None,
        saved_so_far=round(income - spent, 2),
        committed_remaining=committed,
        safe_to_spend=safe_to_spend,
        shortfall=shortfall,
        days_remaining=days_remaining,
        daily_allowance=daily_allowance,
        projected_expense=projected_expense,
        projected_savings=projected_savings,
        status=status,
        message=message,
        pending_recurring=pending,
    )


def category_budget_status(
    df: pd.DataFrame, budgets: dict[str, float], as_of: date | pd.Timestamp | None = None
) -> pd.DataFrame:
    """Return current-month utilization for every configured category budget."""
    columns = ["category", "limit", "spent", "remaining", "used_pct", "status"]
    if not budgets:
        return pd.DataFrame(columns=columns)

    as_of_ts = _as_timestamp(as_of)
    current = _current_rows(df, as_of_ts)
    expenses = current[current["type"] == "Expense"]
    totals = expenses.groupby("category")["amount"].sum() if not expenses.empty else pd.Series(dtype=float)

    rows = []
    for category, limit in sorted(budgets.items()):
        limit = max(0.0, float(limit))
        spent = round(float(totals.get(category, 0.0)), 2)
        used_pct = spent / limit * 100 if limit > 0 else 0.0
        if limit == 0:
            status = "No limit"
        elif spent > limit:
            status = "Over"
        elif used_pct >= 80:
            status = "Watch"
        else:
            status = "OK"
        rows.append({
            "category": category,
            "limit": limit,
            "spent": spent,
            "remaining": round(limit - spent, 2),
            "used_pct": used_pct,
            "status": status,
        })
    return pd.DataFrame(rows, columns=columns)
