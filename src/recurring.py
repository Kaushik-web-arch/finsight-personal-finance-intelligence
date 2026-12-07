"""Detect, manage and match recurring expenses."""

from datetime import datetime, timezone
from operator import index

import pandas as pd

from .database import get_conn
from .transactions import money


def merchant_key(value):
    return " ".join(str(value).strip().lower().split())


def detect(df, amount_tol=0.10, interval_tol_days=5):
    columns = [
        "merchant_key",
        "description",
        "category",
        "avg_amount",
        "occurrences",
        "avg_interval_days",
        "cadence",
        "due_day",
    ]
    expenses = df.loc[df["type"] == "Expense"].sort_values("date")
    rows = []
    for key, grp in expenses.groupby(expenses.description.map(merchant_key)):
        if not key or len(grp) < 2:
            continue
        amounts = grp.amount
        intervals = grp.date.diff().dt.days.dropna()
        avg = intervals.mean()
        if amounts.std(ddof=0) > amounts.mean() * amount_tol:
            continue
        if 6 <= avg <= 8 and intervals.std(ddof=0) <= 1:
            cadence, day = "weekly", int(grp.date.dt.day_of_week.mode().iat[0]) + 1
        elif 25 <= avg <= 35 and intervals.std(ddof=0) <= interval_tol_days:
            cadence, day = "monthly", round(grp.date.dt.day.median())
        else:
            continue
        rows.append(
            (
                key,
                grp.description.iloc[-1],
                grp.category.mode().iat[0],
                round(amounts.mean(), 2),
                len(grp),
                avg,
                cadence,
                day,
            )
        )
    return pd.DataFrame(rows, columns=columns)


def now():
    return datetime.now(timezone.utc).isoformat()


def sync(df):
    """Return reviewed bills and pending suggestions supported by this ledger."""
    candidates = detect(df)
    with get_conn(write=True) as c:
        known = {r[0] for r in c.execute("SELECT merchant_key FROM recurring_bills")}
        c.executemany(
            """INSERT INTO recurring_bills
            (merchant_key,name,category,expected_amount,cadence,due_day,status,source,updated_at)
            VALUES(?,?,?,?,?,?,'pending','detected',?) ON CONFLICT(merchant_key) DO NOTHING""",
            (
                (r.merchant_key, r.description, r.category, r.avg_amount, r.cadence, r.due_day, now())
                for r in candidates.itertuples(index=False)
                if r.merchant_key not in known
            ),
        )
        bills = pd.read_sql("SELECT * FROM recurring_bills ORDER BY name,id", c)
    reviewed = (bills.source != "detected") | (bills.status != "pending")
    return bills[reviewed | bills.merchant_key.isin(candidates.merchant_key)]



def list_bills():
    with get_conn() as c:
        return pd.read_sql("SELECT * FROM recurring_bills ORDER BY name,id", c)


def save_bill(name, amount, category, cadence, due_day, status="confirmed", bill_id=None, key=None):
    name, category = name.strip(), category.strip() or "Other"
    if cadence not in {"weekly", "monthly"} or status not in {"pending", "confirmed", "dismissed"}:
        raise ValueError("Invalid bill cadence or status")
    try:
        due_day = index(due_day)
    except TypeError as exc:
        raise ValueError("Due day must be a whole number") from exc
    if not name or not (1 <= due_day <= (7 if cadence == "weekly" else 31)):
        raise ValueError("Enter a name and a valid due day")
    values = (name, money(amount), category, cadence, due_day, status, now())
    with get_conn(write=True) as c:
        if bill_id is None:
            key = merchant_key(key or "") or merchant_key(name)
            if c.execute("SELECT 1 FROM recurring_bills WHERE merchant_key=?", (key,)).fetchone():
                raise ValueError("This merchant already has a rule. Edit the existing rule.")
            return c.execute(
                """INSERT INTO recurring_bills(name,expected_amount,category,cadence,
                due_day,status,updated_at,merchant_key,source) VALUES(?,?,?,?,?,?,?,?,'manual')""",
                (*values, key),
            ).lastrowid
        if not c.execute(
            """UPDATE recurring_bills SET name=?,expected_amount=?,category=?,cadence=?,
            due_day=?,status=?,updated_at=? WHERE id=?""",
            (*values, int(bill_id)),
        ).rowcount:
            raise ValueError("Bill no longer exists")


def occurrences(current, bills, as_of):
    """Match each payment to one scheduled occurrence within the plan month."""
    rows = []
    month = pd.date_range(as_of.replace(day=1), periods=as_of.days_in_month)
    expenses = current[current["type"] == "Expense"].sort_values("date", kind="stable").copy()
    expenses["merchant_key"] = expenses.description.map(merchant_key)
    for rule in bills.itertuples(index=False):
        if rule.status != "confirmed":
            continue
        if rule.cadence == "monthly":
            dates = [month[min(rule.due_day, len(month)) - 1]]
        else:
            dates = [d for d in month if d.isoweekday() == rule.due_day]
        unpaid = set(dates)
        paid = {}
        for tx in expenses[expenses.merchant_key == rule.merchant_key].itertuples(index=False):
            if not unpaid or abs(
                round(tx.amount * 100) - round(rule.expected_amount * 100)
            ) * 10 > round(rule.expected_amount * 100):
                continue
            due = min(unpaid, key=lambda d: (abs(d - tx.date), d))
            unpaid.remove(due)
            paid[due] = tx.amount
        for due in dates:
            status = (
                "Paid"
                if due in paid
                else ("Overdue" if due < as_of else "Due today" if due == as_of else "Upcoming")
            )
            rows.append(
                (
                    rule.id,
                    rule.name,
                    rule.category,
                    rule.expected_amount,
                    due.date(),
                    due.day,
                    status,
                    paid.get(due, 0.0),
                )
            )
    return pd.DataFrame(
        rows,
        columns=[
            "bill_id",
            "description",
            "category",
            "expected_amount",
            "due_date",
            "due_day",
            "due_status",
            "paid_amount",
        ],
    ).sort_values("due_date")
