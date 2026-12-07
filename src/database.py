"""SQLite persistence for the local FinSight workspace."""

import json
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .transactions import FIELDS, date_series, fingerprint, normalized, stage

BILL_FIELDS = (
    "merchant_key",
    "name",
    "expected_amount",
    "cadence",
    "due_day",
    "category",
    "status",
    "source",
    "updated_at",
)
TX_COLUMNS = ", ".join(FIELDS)
INSERT_TX = f"INSERT INTO transactions ({TX_COLUMNS}, fingerprint) VALUES (?,?,?,?,?,?)"


def db_path():
    return Path(os.environ.get("FINANCE_DB", "data/finance.db")).resolve()


def _migrate(c):
    c.execute("BEGIN IMMEDIATE")
    if c.execute("PRAGMA user_version").fetchone()[0] == 1:
        c.commit()
        return
    c.execute("""CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, amount REAL NOT NULL,
        category TEXT NOT NULL, description TEXT, type TEXT NOT NULL
        CHECK(type IN ('Income','Expense')))""")
    c.execute(
        "CREATE TABLE IF NOT EXISTS budgets (category TEXT PRIMARY KEY, monthly_limit REAL NOT NULL)"
    )
    c.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    if "fingerprint" not in {r["name"] for r in c.execute("PRAGMA table_info(transactions)")}:
        c.execute("ALTER TABLE transactions ADD COLUMN fingerprint TEXT")
    for row in c.execute("SELECT * FROM transactions WHERE fingerprint IS NULL"):
        try:
            tx = normalized(row)
        except ValueError:
            continue  # Retain invalid legacy rows for correction in the ledger.
        c.execute(
            "UPDATE transactions SET date=?,fingerprint=? WHERE id=?",
            (tx["date"], fingerprint(tx), row["id"]),
        )
    c.execute("CREATE INDEX IF NOT EXISTS tx_fingerprint ON transactions(fingerprint)")
    c.execute("""CREATE TABLE IF NOT EXISTS recurring_bills (
        id INTEGER PRIMARY KEY AUTOINCREMENT, merchant_key TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL, expected_amount REAL NOT NULL CHECK(expected_amount>0),
        cadence TEXT NOT NULL CHECK(cadence IN ('monthly','weekly')),
        due_day INTEGER NOT NULL CHECK(due_day BETWEEN 1 AND
            CASE WHEN cadence='weekly' THEN 7 ELSE 31 END),
        category TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('confirmed','dismissed','pending')),
        source TEXT NOT NULL CHECK(source IN ('manual','detected')), updated_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER NOT NULL, action TEXT NOT NULL,
        before_json TEXT, after_json TEXT, changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        undo_of INTEGER UNIQUE)""")
    c.execute("CREATE INDEX IF NOT EXISTS audit_tx ON audit_log(transaction_id,id)")
    for action in ("INSERT", "UPDATE", "DELETE"):

        def record(prefix):
            fields = ", ".join(f"'{k}', {prefix}.{k}" for k in ("id", *FIELDS))
            return f"json_object({fields})"

        before = "NULL" if action == "INSERT" else record("OLD")
        after = "NULL" if action == "DELETE" else record("NEW")
        row_id = "OLD.id" if action == "DELETE" else "NEW.id"
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS audit_{action} AFTER {action} ON transactions
            BEGIN INSERT INTO audit_log(transaction_id,action,before_json,after_json)
            VALUES({row_id},'{action}',{before},{after}); END""")
    c.execute("PRAGMA user_version=1")
    c.commit()


@contextmanager
def get_conn(write=False):
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as c, c:
        c.row_factory = sqlite3.Row
        version = c.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            _migrate(c)
        elif version != 1:
            raise ValueError("Unsupported FinSight database version")
        if write:
            c.execute("BEGIN IMMEDIATE")
        yield c


def init_db():
    with get_conn():
        pass


def _values(tx):
    return (*[tx[k] for k in FIELDS], fingerprint(tx))


def ledger_records():
    """Stored values, including malformed legacy rows that need correction."""
    with get_conn() as c:
        return pd.read_sql(f"SELECT id,{TX_COLUMNS} FROM transactions ORDER BY id", c)


def load_transactions():
    df = ledger_records()
    df["date"] = date_series(df["date"])
    return df


def insert_transaction(date, amount, category, description, type_):
    tx = normalized(dict(zip(FIELDS, (date, amount, category, description, type_))))
    with get_conn(write=True) as c:
        return c.execute(INSERT_TX, _values(tx)).lastrowid


def preview_import(frame):
    with get_conn() as c:
        return stage(frame, (r[0] for r in c.execute("SELECT fingerprint FROM transactions")))


def import_transactions(frame, mode="append"):
    if mode not in ("append", "replace"):
        raise ValueError("Unknown import mode")
    with get_conn(write=True) as c:
        preview = stage(frame, (r[0] for r in c.execute("SELECT fingerprint FROM transactions")))
        valid = preview[preview.status != "Invalid"].drop_duplicates("fingerprint")
        if valid.empty:
            raise ValueError("The file contains no valid transactions")
        if mode == "replace":
            _snapshot()
            c.execute("DELETE FROM transactions")
        else:
            valid = valid[valid.status == "Valid & New"]
        c.executemany(INSERT_TX, (_values(row) for row in valid.to_dict("records")))
        return len(valid)


def replace_transactions(df):
    return import_transactions(df, "replace")


def backup_dir():
    path = db_path()
    folder = path.parent / "backups"
    return folder if path == Path("data/finance.db").resolve() else folder / path.name


def list_snapshots():
    return sorted(backup_dir().glob("finance_*.db"), reverse=True)


def _snapshot():
    # Caller holds the writer reservation. A separate read connection sees its committed predecessor.
    directory = backup_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stem = datetime.now(timezone.utc).strftime("finance_%Y%m%d_%H%M%S")
    dest = directory / (stem + ".db")
    number = 0
    while dest.exists():
        number += 1
        dest = directory / f"{stem}_{number:03}.db"
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    os.close(fd)
    try:
        with closing(sqlite3.connect(db_path())) as src, closing(sqlite3.connect(tmp)) as target:
            src.backup(target)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return dest


def create_snapshot():
    with get_conn(write=True):
        return _snapshot()


def restore_snapshot(path):
    path = Path(path)
    if path not in list_snapshots() or path.is_symlink():
        raise ValueError("Choose a saved snapshot for this ledger")
    with (
        get_conn(write=True) as c,
        closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as saved,
    ):
        saved.row_factory = sqlite3.Row
        saved.execute("PRAGMA trusted_schema=OFF")
        if saved.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Snapshot integrity check failed")
        version = saved.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            raise ValueError("Unsupported snapshot version")
        tables = {r[0] for r in saved.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"transactions", "app_settings", "budgets"}
        if version == 1:
            required.update({"recurring_bills", "audit_log"})
        if not required <= tables:
            raise ValueError("Snapshot is missing FinSight tables")
        snapshot_rows = list(saved.execute(f"SELECT id,{TX_COLUMNS} FROM transactions"))
        _snapshot()
        current = {r["id"]: dict(r) for r in c.execute(f"SELECT id,{TX_COLUMNS} FROM transactions")}
        restored_ids = {r["id"] for r in snapshot_rows}
        c.executemany(
            "DELETE FROM transactions WHERE id=?", ((i,) for i in current.keys() - restored_ids)
        )
        for row in snapshot_rows:
            if current.get(row["id"]) == dict(row):
                continue
            try:
                key = fingerprint(normalized(row))
            except ValueError:
                key = None
            values = [row[k] for k in FIELDS] + [key, row["id"]]
            if row["id"] in current:
                c.execute(
                    """UPDATE transactions SET date=?,amount=?,category=?,description=?,
                          type=?,fingerprint=? WHERE id=?""",
                    values,
                )
            else:
                c.execute(
                    f"INSERT INTO transactions({TX_COLUMNS},fingerprint,id) VALUES(?,?,?,?,?,?,?)",
                    values,
                )
        for table, fields in (
            ("budgets", ("category", "monthly_limit")),
            ("app_settings", ("key", "value")),
            ("recurring_bills", ("id", *BILL_FIELDS)),
        ):
            c.execute(f"DELETE FROM {table}")
            if table in tables:
                cols = ",".join(fields)
                marks = ",".join("?" for _ in fields)
                c.executemany(
                    f"INSERT INTO {table}({cols}) VALUES({marks})",
                    saved.execute(f"SELECT {cols} FROM {table}"),
                )


def change_transaction(tx_id, before, replacement=None):
    with get_conn(write=True) as c:
        row = c.execute(f"SELECT id,{TX_COLUMNS} FROM transactions WHERE id=?", (int(tx_id),)).fetchone()
        expected = dict(before)
        if isinstance(expected["date"], pd.Timestamp):
            expected["date"] = expected["date"].date().isoformat()
        if row is None or any(row[k] != expected[k] for k in FIELDS):
            raise ValueError("Transaction changed since selection. Reload the row.")
        if replacement is None:
            c.execute("DELETE FROM transactions WHERE id=?", (int(tx_id),))
        else:
            tx = normalized(replacement)
            c.execute(
                """UPDATE transactions SET date=?,amount=?,category=?,description=?,type=?,fingerprint=?
                      WHERE id=?""",
                (*_values(tx), int(tx_id)),
            )


def recent_changes(limit=50):
    with get_conn() as c:
        return [
            dict(r)
            for r in c.execute(
                """SELECT a.*, (a.action IN ('UPDATE','DELETE')
            AND a.undo_of IS NULL AND a.id=(SELECT MAX(id) FROM audit_log WHERE transaction_id=a.transaction_id))
            AS can_undo FROM audit_log a ORDER BY a.id DESC LIMIT ?""",
                (limit,),
            )
        ]


def undo_change(change_id):
    with get_conn(write=True) as c:
        row = c.execute("SELECT * FROM audit_log WHERE id=?", (change_id,)).fetchone()
        if not row or row["action"] == "INSERT" or row["undo_of"] is not None:
            raise ValueError("Change cannot be undone")
        tx_id = row["transaction_id"]
        if (
            c.execute("SELECT MAX(id) FROM audit_log WHERE transaction_id=?", (tx_id,)).fetchone()[0]
            != change_id
        ):
            raise ValueError("A later change exists for this transaction")
        before = json.loads(row["before_json"])
        try:
            key = fingerprint(normalized(before))
        except ValueError:
            key = None
        values = [before[k] for k in FIELDS] + [key, tx_id]
        if row["action"] == "DELETE":
            c.execute(
                f"INSERT INTO transactions({TX_COLUMNS},fingerprint,id) VALUES(?,?,?,?,?,?,?)", values
            )
        else:
            c.execute(
                """UPDATE transactions SET date=?,amount=?,category=?,description=?,type=?,fingerprint=?
                      WHERE id=?""",
                values,
            )
        c.execute(
            "UPDATE audit_log SET undo_of=? WHERE id=(SELECT MAX(id) FROM audit_log)", (change_id,)
        )


def get_budgets() -> dict[str, float]:
    with get_conn() as c:
        rows = c.execute("SELECT category, monthly_limit FROM budgets").fetchall()
    return {cat: float(lim) for cat, lim in rows}


def set_budget(category: str, monthly_limit: float) -> None:
    with get_conn() as c:
        c.execute(
            "INSERT INTO budgets(category, monthly_limit) VALUES (?,?) "
            "ON CONFLICT(category) DO UPDATE SET monthly_limit=excluded.monthly_limit",
            (category, float(monthly_limit)),
        )


def get_setting(key: str, default: str = "") -> str:
    with get_conn() as c:
        row = c.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(key: str, value: str | float | int) -> None:
    with get_conn() as c:
        c.execute(
            "INSERT INTO app_settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )


def save_baseline(income_key, income, goal):
    with get_conn(write=True) as c:
        c.executemany(
            "INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [(income_key, str(income)), ("monthly_savings_goal", str(goal))],
        )
