"""Normalize ledger input and stage imports without writing to SQLite."""

import csv
import hashlib
import io
import math
from datetime import datetime
from numbers import Number

import pandas as pd
from dateutil.parser import parse

FIELDS = ("date", "amount", "category", "description", "type")


def calendar_date(value):
    if isinstance(value, Number) or pd.isna(value):
        raise ValueError("Invalid transaction date")
    try:
        if isinstance(value, str):
            value = value.strip()
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                # A complete non-ISO date resolves identically with either default.
                first = parse(value, default=datetime(2000, 1, 1))
                second = parse(value, default=datetime(2004, 2, 2))
                if first.date() != second.date():
                    raise ValueError
                value = first
        stamp = pd.Timestamp(value)
        if pd.isna(stamp):
            raise ValueError
        return stamp.tz_localize(None).normalize().as_unit("ns").date().isoformat()
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid transaction date") from exc


def date_series(values):
    def parse(value):
        try:
            return calendar_date(value)
        except ValueError:
            return None

    return pd.to_datetime(values.map(parse)).astype("datetime64[ns]")


def money(value):
    try:
        amount = round(float(value), 2)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Amount must be numeric") from exc
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("Amount must be positive after rounding to cents")
    return amount


def normalized(row):
    kind = str(row["type"]).strip().lower()
    if kind not in {"income", "expense"}:
        raise ValueError("Type must be income or expense")
    category = "" if pd.isna(row["category"]) else str(row["category"]).strip()
    description = "" if pd.isna(row["description"]) else str(row["description"]).strip()
    return dict(
        date=calendar_date(row["date"]),
        amount=money(row["amount"]),
        category=category or "Other",
        description=description,
        type=kind.title(),
    )


def fingerprint(row):
    parts = [
        row["date"],
        format(row["amount"], ".2f"),
        row["description"].strip().lower(),
        row["type"].strip().lower(),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def parse_csv(data):
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    headers = [h.strip().lower() for h in next(reader, [])]
    if {"_source_row", "_parse_error"}.intersection(headers):
        raise ValueError("CSV uses a reserved staging column")
    if len(headers) != len(set(headers)):
        raise ValueError("CSV contains duplicate column names")
    records = []
    line = reader.line_num + 1
    for fields in reader:
        start_line = line
        line = reader.line_num + 1
        if not fields:
            continue
        row = dict(zip(headers, fields))
        row["_source_row"] = start_line
        row["_parse_error"] = "Wrong number of fields" if len(fields) != len(headers) else ""
        records.append(row)
    return pd.DataFrame(records, columns=[*headers, "_parse_error", "_source_row"])


def stage(frame, existing=()):
    missing = sorted(set(FIELDS) - set(frame.columns))
    existing = set(existing)
    seen = set()
    rows = []
    for number, raw in enumerate(frame.to_dict("records"), 2):
        row = {k: raw.get(k, "") for k in FIELDS}
        key = ""
        try:
            if missing:
                raise ValueError("Missing columns: " + ", ".join(missing))
            if raw.get("_parse_error"):
                raise ValueError(raw["_parse_error"])
            row = normalized(row)
            key = fingerprint(row)
            reason = "Repeated in CSV" if key in seen else "Already in ledger" if key in existing else ""
            status = "Duplicate" if reason else "Valid & New"
            seen.add(key)
        except ValueError as exc:
            status, reason = "Invalid", str(exc)
        rows.append(
            dict(
                source_row=raw.get("_source_row", number),
                **row,
                fingerprint=key,
                status=status,
                error_reason=reason,
            )
        )
    return pd.DataFrame(rows, columns=["source_row", *FIELDS, "fingerprint", "status", "error_reason"])
