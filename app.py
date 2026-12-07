"""FinSight — intelligent personal finance dashboard.

Run with:
    streamlit run app.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import date

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src import database as db
from src.transactions import FIELDS, parse_csv
from src import anomaly, classifier, eda, insights, planner, prediction, recurring, ui
from src.database import (
    get_budgets, get_setting, init_db, insert_transaction,
    set_budget,
)
from src.data_generator import generate
from src.preprocessing import add_features, monthly_income_expense


st.set_page_config(
    page_title="FinSight — Finance Intelligence",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)
ui.inject_theme()
init_db()


def load_demo_data() -> int:
    from src.database import replace_transactions

    demo = generate(out_path=None)
    return replace_transactions(demo)


def money_delta(current: float, previous: float | None) -> str | None:
    if previous is None:
        return None
    difference = current - previous
    sign = "+" if difference >= 0 else "-"
    return f"{sign}₹{abs(difference):,.2f} vs prior month"


def backup_controls():
    with st.expander("Backup & Restore"):
        if st.button("Create snapshot"):
            with report_errors():
                db.create_snapshot()
                st.rerun()
        snapshots = db.list_snapshots()
        if snapshots:
            selected = st.selectbox("Saved snapshot", snapshots, format_func=lambda p: p.name)
            st.download_button("Download backup", selected.read_bytes(), file_name=selected.name)
            confirm = st.checkbox(
                "Restore ledger, bills, budgets and settings from this snapshot",
                key=f"restore_{selected.name}",
            )
            if st.button("Restore snapshot", disabled=not confirm):
                with report_errors():
                    db.restore_snapshot(selected)
                    st.rerun()


@contextmanager
def report_errors():
    try:
        yield
    except (ValueError, OverflowError, OSError, sqlite3.Error, csv.Error) as exc:
        st.error(str(exc))


def bill_controls(bills):
    with st.expander("Add recurring bill"):
        with st.form("manual_bill"):
            name = st.text_input("Bill name")
            merchant = st.text_input(
                "Transaction description to match", help="Defaults to the bill name."
            )
            amount = st.number_input("Expected charge (₹)", min_value=0.01, value=1.0)
            category = st.text_input("Bill category", value="Other")
            cadence = st.selectbox("Cadence", ["monthly", "weekly"])
            day = st.number_input("Due day (weekly: Monday = 1, Sunday = 7)", 1, 31)
            if st.form_submit_button("Add confirmed bill"):
                with report_errors():
                    recurring.save_bill(name, amount, category, cadence, day, key=merchant)
                    st.rerun()
    dismissed = st.checkbox("Show dismissed rules")
    visible = bills if dismissed else bills[bills.status != "dismissed"]
    if visible.empty:
        st.caption("No bills to review.")
        return
    st.dataframe(
        visible[["name", "expected_amount", "cadence", "due_day", "category", "status"]], hide_index=True
    )
    rules = visible.set_index("id")
    selected = st.selectbox("Choose a bill", rules.index, format_func=lambda i: rules.loc[i, "name"])
    rule = rules.loc[selected]
    with st.form(f"bill_{selected}_{rule.updated_at}"):
        st.caption(f"Matches transactions described as {rule.merchant_key}")
        name = st.text_input("Display name", rule["name"])
        amount = st.number_input(
            "Expected amount (₹)", min_value=0.01, value=float(rule.expected_amount)
        )
        category = st.text_input("Category", rule.category)
        cadence = st.selectbox(
            "Bill cadence", ["monthly", "weekly"], index=int(rule.cadence == "weekly")
        )
        day = st.number_input("Due day (weekly uses 1–7)", 1, 31, int(rule.due_day))
        save = st.form_submit_button("Save edits")
        confirm = st.form_submit_button("Confirm")
        dismiss = st.form_submit_button("Dismiss")
        reopen = rule.status == "dismissed" and st.form_submit_button("Reopen suggestion")
        if save or confirm or dismiss or reopen:
            status = (
                "confirmed"
                if confirm
                else "dismissed"
                if dismiss
                else "pending"
                if reopen
                else rule.status
            )
            with report_errors():
                recurring.save_bill(name, amount, category, cadence, day, status, selected)
                st.rerun()


def ledger_controls(raw):
    backup_controls()
    if not raw.empty:
        with st.expander("Edit or delete a transaction"):
            by_id = raw.set_index("id")
            selected = st.selectbox(
                "Transaction",
                by_id.index[::-1],
                format_func=lambda i: (
                    f"{i} · {by_id.loc[i, 'date']} · {by_id.loc[i, 'description']} · ₹{by_id.loc[i, 'amount']}"
                ),
            )
            before = by_id.loc[selected].to_dict()
            version = hashlib.sha256(
                json.dumps(before, default=str, sort_keys=True).encode()
            ).hexdigest()
            with st.form(f"edit_{selected}_{version}"):
                day = st.text_input("Transaction date", str(before["date"]))
                amount = st.text_input("Transaction amount (₹)", str(before["amount"]))
                category = st.text_input("Transaction category", before["category"])
                description = st.text_input("Transaction description", before["description"] or "")
                kind = st.selectbox(
                    "Transaction type", ["Expense", "Income"], index=int(before["type"] == "Income")
                )
                save = st.form_submit_button("Save transaction edits")
                delete = st.form_submit_button("Delete transaction")
                if save or delete:
                    updated = dict(
                        date=day, amount=amount, category=category, description=description, type=kind
                    )
                    with report_errors():
                        db.change_transaction(selected, before, None if delete else updated)
                        st.rerun()
    with st.expander("Recent Changes"):
        changes = db.recent_changes()
        if not changes:
            st.caption("Changes will appear here when you edit the ledger.")
        for entry in changes:
            before = json.loads(entry["before_json"] or "{}")
            after = json.loads(entry["after_json"] or "{}")
            diffs = [
                f"{k.title()}: {before.get(k, '—')} → {after.get(k, '—')}"
                for k in FIELDS
                if before.get(k) != after.get(k)
            ]
            st.text(f"#{entry['transaction_id']} · {entry['action']} · {entry['changed_at']} UTC")
            st.caption(" · ".join(diffs))
            if entry["can_undo"] and st.button("Undo", key=f"undo_{entry['id']}"):
                with report_errors():
                    db.undo_change(entry["id"])
                    st.rerun()


def import_controls():
    upload = st.file_uploader("Choose a transaction file", type=["csv"])
    if upload is not None:
        with report_errors():
            data = upload.getvalue()
            frame = parse_csv(data)
            if frame.empty:
                missing = sorted(set(FIELDS) - set(frame.columns))
                raise ValueError(
                    "Missing columns: " + ", ".join(missing) if missing else "CSV contains no data rows"
                )
            preview = db.preview_import(frame)
            st.dataframe(preview.drop(columns="fingerprint"), hide_index=True)
            mode = st.radio("Import action", ["Append New Only", "Replace Ledger"])
            replace = mode == "Replace Ledger"
            allowed = (
                (preview.status != "Invalid").any()
                if replace
                else (preview.status == "Valid & New").any()
            )
            if replace:
                confirm = st.checkbox(
                    "Replace existing transactions with valid rows from this file",
                    key="replace_" + hashlib.sha256(data).hexdigest(),
                )
                allowed = allowed and confirm
            if st.button("Apply import", disabled=not allowed):
                count = db.import_transactions(frame, "replace" if replace else "append")
                st.session_state["ledger_notice"] = f"Imported {count} transactions."
                st.rerun()
    template = pd.DataFrame(columns=FIELDS)
    st.download_button(
        "Download CSV template", template.to_csv(index=False), "finsight_import_template.csv"
    )


raw = db.ledger_records()
if notice := st.session_state.pop("ledger_notice", None):
    st.success(notice)

# --------------------------------------------------------------------------
# Sidebar — focused data controls
# --------------------------------------------------------------------------
with st.sidebar:
    ui.sidebar_brand()
    st.caption("Add, import, or generate data without leaving the dashboard.")

    with st.expander("＋ Add transaction", expanded=True):
        with st.form("add_tx", clear_on_submit=True):
            tx_date = st.date_input("Date", value=date.today())
            tx_type = st.selectbox("Type", ["Expense", "Income"])
            tx_amount = st.number_input("Amount (₹)", min_value=0.0, step=100.0)
            tx_category = st.text_input("Category", value="Food")
            tx_description = st.text_input("Description", placeholder="e.g. Team lunch")
            save_tx = st.form_submit_button("Save transaction", width="stretch")
            if save_tx:
                with report_errors():
                    insert_transaction(
                        tx_date.isoformat(), float(tx_amount), tx_category.strip(),
                        tx_description.strip(), tx_type,
                    )
                    st.success("Transaction saved.")
                    st.rerun()

    with st.expander("⇧ Import CSV"):
        import_controls()

    st.divider()
    st.markdown("##### Portfolio demo")
    st.caption("Load synthetic transactions. FinSight saves a backup before replacing the current ledger.")
    if st.button("Generate demo dataset", width="stretch"):
        with report_errors():
            count = load_demo_data()
            st.session_state["ledger_notice"] = f"Loaded {count:,} demo transactions."
            st.rerun()

    if not raw.empty:
        st.divider()
        st.caption(f"Database status  ·  {len(raw):,} records")
        st.markdown("<span class='meta-pill live'><span class='live-dot'></span>Local database connected</span>", unsafe_allow_html=True)

# --------------------------------------------------------------------------
# Empty state
# --------------------------------------------------------------------------
if raw.empty:
    ui.hero("No data", "No data", 0)
    st.markdown(
        """
        <div class="empty-card">
          <div class="empty-title">Your financial command center is ready.</div>
          <div class="empty-copy">Add a transaction, import a CSV, or load the portfolio demo to explore the complete experience.</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("Launch with demo data", type="primary"):
        with report_errors():
            load_demo_data()
            st.rerun()

ledger = add_features(raw)
as_of = pd.Timestamp(date.today())
df = ledger[ledger.date <= as_of]
monthly_summary = monthly_income_expense(df)
bills = recurring.sync(df)
if len(ledger) > len(df):
    st.caption("Future-dated transactions are visible in Transactions and enter analytics on their recorded date.")

if not monthly_summary.empty:
    latest = monthly_summary.iloc[-1]
    period = pd.Period(latest["month_str"], freq="M")
    prior_rows = df[df["month_str"] == str(period - 1)]
    if period == as_of.to_period("M"):
        prior_rows = prior_rows[prior_rows.day <= as_of.day]
    previous = monthly_income_expense(prior_rows).iloc[0] if not prior_rows.empty else None

    # --------------------------------------------------------------------------
    # Product hero and current-month executive snapshot
    # --------------------------------------------------------------------------
    ui.hero(
        df["date"].min().strftime("%b %Y"),
        df["date"].max().strftime("%b %Y"),
        len(df),
    )

    ui.section(
        "Executive snapshot",
        f"{pd.Period(latest['month_str'], freq='M').strftime('%B %Y')} performance",
        "Month to date, compared through the same day of the prior month."
        if period == as_of.to_period("M") else "Totals for the latest recorded month.",
    )

    income = float(latest["income"])
    expense = float(latest["expense"])
    savings = float(latest["savings"])
    savings_rate = (savings / income * 100) if income > 0 else None
    prior_income = float(previous["income"]) if previous is not None else None
    prior_expense = float(previous["expense"]) if previous is not None else None
    prior_savings = float(previous["savings"]) if previous is not None else None
    prior_rate = (prior_savings / prior_income * 100) if prior_income else None

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Income", f"₹{income:,.2f}", money_delta(income, prior_income))
    k2.metric(
        "Expenses", f"₹{expense:,.2f}", money_delta(expense, prior_expense),
        delta_color="inverse",
    )
    k3.metric("Net savings", f"₹{savings:,.2f}", money_delta(savings, prior_savings))
    k4.metric(
        "Savings rate", f"{savings_rate:.1f}%" if savings_rate is not None else "Unavailable",
        f"{savings_rate - prior_rate:+.1f} pts vs prior month" if savings_rate is not None and prior_rate is not None else None,
    )

(
    overview_tab, planner_tab, insights_tab, forecast_tab,
    detection_tab, budgets_tab, transactions_tab,
) = st.tabs([
    "Overview", "Smart Plan", "Insights", "Forecast & Risk",
    "Detection", "Budgets", "Transactions",
])

# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------
with overview_tab:
    ui.section(
        "Portfolio intelligence", "The complete financial picture",
        "Income, spending concentration, cash-flow movement, and behavioral patterns.",
    )
    daily = eda.daily_spend(df)
    category = eda.category_spend(df)

    chart_left, chart_right = st.columns([1.55, 1], gap="large")
    with chart_left:
        st.markdown("##### Income vs expense")
        monthly_chart = monthly_summary.melt(
            id_vars="month_str", value_vars=["income", "expense"],
            var_name="series", value_name="value",
        )
        monthly_fig = px.bar(
            monthly_chart, x="month_str", y="value", color="series", barmode="group",
            color_discrete_map={"income": ui.GREEN, "expense": ui.RED},
            labels={"value": "Amount (₹)", "month_str": "", "series": ""},
        )
        monthly_fig.update_traces(marker_line_width=0, hovertemplate="%{x}<br>₹%{y:,.0f}<extra></extra>")
        monthly_fig.update_layout(bargap=.28)
        st.plotly_chart(ui.style_figure(monthly_fig, 390), width="stretch", config={"displayModeBar": False})

    with chart_right:
        st.markdown("##### Spend concentration")
        category_fig = px.pie(
            category, names="category", values="amount", hole=.7,
            color_discrete_sequence=ui.CHART_COLORS,
        )
        category_fig.update_traces(
            textinfo="percent", textposition="inside",
            hovertemplate="%{label}<br>₹%{value:,.0f}<br>%{percent}<extra></extra>",
            marker={"line": {"color": "#0A1827", "width": 3}},
        )
        category_fig.update_layout(annotations=[{
            "text": f"₹{category['amount'].sum()/1000:,.0f}K<br><span style='font-size:11px;color:#94A3B8'>total spend</span>",
            "showarrow": False, "font": {"color": ui.INK, "size": 18},
        }])
        st.plotly_chart(ui.style_figure(category_fig, 390), width="stretch", config={"displayModeBar": False})

    st.markdown("##### Daily cash-flow movement")
    daily_fig = go.Figure(go.Scatter(
        x=daily["date"], y=daily["amount"], mode="lines",
        line={"color": ui.GREEN, "width": 2.4},
        fill="tozeroy", fillcolor="rgba(52,211,153,.07)",
        hovertemplate="%{x|%d %b %Y}<br>₹%{y:,.0f}<extra></extra>",
    ))
    st.plotly_chart(ui.style_figure(daily_fig, 310, legend=False), width="stretch", config={"displayModeBar": False})

    behavior_left, behavior_right = st.columns([1, 1.35], gap="large")
    with behavior_left:
        st.markdown("##### Spending rhythm")
        weekday = eda.weekday_pattern(df)
        weekday_fig = px.bar(
            weekday, x="day_of_week", y="amount", color="amount",
            color_continuous_scale=[[0, "#1B5260"], [1, ui.CYAN]],
            labels={"amount": "Average spend (₹)", "day_of_week": ""},
        )
        weekday_fig.update_layout(coloraxis_showscale=False)
        weekday_fig.update_traces(marker_line_width=0, hovertemplate="%{x}<br>₹%{y:,.0f}<extra></extra>")
        st.plotly_chart(ui.style_figure(weekday_fig, 310, legend=False), width="stretch", config={"displayModeBar": False})

    with behavior_right:
        st.markdown("##### Signals worth noticing")
        preview = insights.generate(df)[:4]
        for row_start in range(0, len(preview), 2):
            cards = st.columns(2)
            for offset, text in enumerate(preview[row_start:row_start + 2]):
                with cards[offset]:
                    ui.insight_card(row_start + offset + 1, text)

# --------------------------------------------------------------------------
# Smart Plan
# --------------------------------------------------------------------------
with planner_tab:
    ui.section(
        "Decision support", "Your safe-to-spend plan",
        "Savings are protected first, unpaid recurring bills are reserved next, and the remainder becomes your allowance.",
    )
    month = date.today().strftime("%Y-%m")
    saved_goal = float(get_setting("monthly_savings_goal", "0") or 0)
    income_key = f"expected_income_{month}"
    saved_income = get_setting(income_key)
    plan = planner.build_monthly_plan(
        df,
        saved_goal,
        confirmed_bills=bills,
        expected_income=float(saved_income) if saved_income else None,
    )
    with st.expander("Saved baseline"):
        with st.form("baseline"):
            goal = st.number_input("Monthly savings goal (₹)", min_value=0.0, value=saved_goal)
            override = st.checkbox(
                "Use an expected income total for this month", value=bool(saved_income)
            )
            income = st.number_input("Expected monthly income (₹)", min_value=0.0, value=plan.income)
            if st.form_submit_button("Save baseline"):
                db.save_baseline(income_key, income if override else "", goal)
                st.rerun()
    ui.safe_spend_card(
        plan.safe_to_spend, plan.daily_allowance, plan.days_remaining, plan.status, plan.message
    )
    st.metric("Expected income", f"₹{plan.income:,.2f}")
    segments = {
        "Savings goal": plan.savings_goal,
        "Paid bills": plan.paid_bills,
        "Unpaid bills": plan.committed_remaining,
        "Variable spending": plan.variable_spend,
        "Safe allowance": plan.safe_to_spend,
    }
    allocation = go.Figure()
    for label, value in segments.items():
        allocation.add_bar(
            name=label,
            x=[value],
            y=["Monthly allocation"],
            orientation="h",
            hovertemplate=label + " · ₹%{x:,.2f}<extra></extra>",
        )
    allocation.update_layout(barmode="stack")
    st.plotly_chart(ui.style_figure(allocation, 220), width="stretch")
    st.caption(" · ".join(f"{label} ₹{value:,.2f}" for label, value in segments.items()))
    if plan.shortfall:
        st.warning(f"Allocations exceed expected income by ₹{plan.shortfall:,.2f}.")
    with st.expander("What-if scenario"):
        scenario_income = st.number_input("Scenario income (₹)", min_value=0.0, value=plan.income)
        scenario_goal = st.number_input("Scenario savings goal (₹)", min_value=0.0, value=saved_goal)
        confirmed = bills[bills.status == "confirmed"].set_index("id")
        included = st.multiselect(
            "Include confirmed bills",
            confirmed.index,
            default=confirmed.index.tolist(),
            format_func=lambda i: confirmed.loc[i, "name"],
        )
        scenario = planner.build_monthly_plan(
            df,
            scenario_goal,
            confirmed_bills=bills,
            expected_income=scenario_income,
            excluded_bills=confirmed.index.difference(included),
        )

        def comparison(p):
            rate = (
                "Unavailable" if p.projected_savings_rate is None else f"{p.projected_savings_rate:.2f}%"
            )
            return [
                f"₹{p.safe_to_spend:,.2f}",
                f"₹{p.daily_allowance:,.2f}",
                rate,
                f"₹{p.shortfall:,.2f}",
            ]

        st.table(
            pd.DataFrame(
                {"Saved Baseline": comparison(plan), "What-If Scenario": comparison(scenario)},
                index=[
                    "Monthly allowance",
                    "Daily safe-to-spend",
                    "Projected savings rate",
                    "Shortfall",
                ],
            )
        )

    if plan.savings_goal > 0 and plan.income > 0:
        protected = max(0.0, min(plan.savings_goal, plan.saved_so_far - plan.committed_remaining))
        st.caption(f"Goal coverage  ·  ₹{protected:,.2f} protected of ₹{plan.savings_goal:,.2f}")
        st.progress(min(1.0, protected / plan.savings_goal))

    pending_col, guardrail_col = st.columns([1, 1.35], gap="large")
    with pending_col:
        st.markdown("##### Commitments still reserved")
        if plan.pending_recurring.empty:
            st.success("No confirmed bills are awaiting payment.")
        else:
            pending_view = plan.pending_recurring.rename(columns={
                "description": "Bill", "category": "Category",
                "expected_amount": "Expected amount", "due_day": "Usual day",
                "due_status": "Status",
            })
            st.dataframe(
                pending_view, width="stretch", hide_index=True,
                column_config={
                    "Expected amount": st.column_config.NumberColumn(format="₹ %.2f"),
                },
            )

    with guardrail_col:
        st.markdown("##### Category guardrails")
        budget_status = planner.category_budget_status(df, get_budgets())
        if budget_status.empty:
            st.info("Set category budgets to activate guardrails.")
        else:
            budget_chart = budget_status.sort_values("used_pct")
            guardrail_fig = px.bar(
                budget_chart, x="used_pct", y="category", orientation="h",
                color="status",
                color_discrete_map={"OK": ui.GREEN, "Watch": ui.AMBER, "Over": ui.RED, "No limit": ui.MUTED},
                labels={"used_pct": "Budget used (%)", "category": "", "status": ""},
            )
            guardrail_fig.add_vline(x=100, line_dash="dot", line_color=ui.RED, opacity=.65)
            guardrail_fig.update_traces(hovertemplate="%{y}<br>%{x:.1f}% used<extra></extra>")
            st.plotly_chart(ui.style_figure(guardrail_fig, 300), width="stretch", config={"displayModeBar": False})

# --------------------------------------------------------------------------
# Insights
# --------------------------------------------------------------------------
with insights_tab:
    ui.section(
        "Behavioral analytics", "Signals translated into plain English",
        "The rule engine converts category, savings, timing, and trend patterns into concise decisions.",
    )
    generated_insights = insights.generate(df)
    for row_start in range(0, len(generated_insights), 3):
        insight_columns = st.columns(3)
        for offset, text in enumerate(generated_insights[row_start:row_start + 3]):
            with insight_columns[offset]:
                ui.insight_card(row_start + offset + 1, text)

    st.markdown("##### Behavioral split")
    weekend = eda.weekend_vs_weekday(df)
    b1, b2, b3 = st.columns(3)
    b1.metric("Average weekday spend", f"₹{weekend['weekday_avg']:,.2f}" if weekend["weekday_avg"] is not None else "Unavailable")
    b2.metric("Average weekend spend", f"₹{weekend['weekend_avg']:,.2f}" if weekend["weekend_avg"] is not None else "Unavailable")
    b3.metric(
        "Weekend uplift", f"{weekend['uplift_pct']:+.1f}%" if weekend["uplift_pct"] is not None else "Unavailable",
        delta_color="inverse" if (weekend["uplift_pct"] or 0) > 0 else "normal",
    )

# --------------------------------------------------------------------------
# Forecast and risk
# --------------------------------------------------------------------------
with forecast_tab:
    ui.section(
        "Predictive layer",
        "Forward-looking expense intelligence",
        "A model forecast and overspending probability shown together for a complete risk view.",
    )
    forecast_result = prediction.forecast(df)
    risk_result = classifier.predict_overspend(df)
    if forecast_result.n_months:
        st.caption(
            f"Consecutive closed months with entries: {forecast_result.start_month} through "
            f"{forecast_result.end_month}. Months without entries break the history."
        )
        if pd.Period(forecast_result.end_month, freq="M") < pd.Period(date.today(), freq="M") - 1:
            st.warning("Recent closed months are missing. The target follows the last observed month.")
    if not forecast_result.n_folds:
        st.info(
            f"{forecast_result.n_months} of 4 required consecutive closed months available for forecasting."
        )
    else:
        st.metric(
            f"Expense forecast · {forecast_result.next_month}",
            f"₹{forecast_result.predicted_expense:,.2f}",
        )
        st.caption(
            f"{forecast_result.model_used} selected by lowest held-out MAE. "
            "MAPE excludes zero-expense months."
        )
        if forecast_result.scores.mape.isna().any():
            st.caption("MAPE is unavailable because all held-out months had zero expense.")
        st.dataframe(
            forecast_result.scores.rename(columns={"mae": "MAE (₹)", "mape": "MAPE (%)"}),
            hide_index=True,
        )
        chart = forecast_result.history.melt(
            id_vars="month_str", var_name="series", value_name="expense_amount"
        )
        st.plotly_chart(
            px.line(
                chart,
                x="month_str",
                y="expense_amount",
                color="series",
                markers=True,
                title="Actual expenses and held-out forecasts",
            ),
            width="stretch",
        )
    st.markdown("##### Exploratory overspend risk")
    st.caption(risk_result.note)
    if risk_result.status == "fitted":
        st.metric(f"Estimated risk · {risk_result.target_month}", f"{risk_result.probability:.1%}")
        st.caption(
            f"Chronological validation accuracy {risk_result.cv_accuracy:.1%} across "
            f"{risk_result.n_folds} months · Training accuracy {risk_result.training_accuracy:.1%}"
        )

# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------
with detection_tab:
    ui.section(
        "Monitoring layer", "Anomalies and recurring commitments",
        "Statistical outliers surface unusual purchases while pattern mining identifies predictable monthly outflow.",
    )
    threshold = st.slider("Anomaly sensitivity · Z-score threshold", 1.5, 4.0, 2.5, 0.1)
    zscore_rows = anomaly.zscore_anomalies(df, threshold)
    iqr_rows = anomaly.iqr_anomalies_per_category(df)
    confirmed_rules = bills[bills.status == "confirmed"]

    detect_metrics = st.columns(3)
    detect_metrics[0].metric("Global outliers", f"{len(zscore_rows)}")
    detect_metrics[1].metric("Category outliers", f"{len(iqr_rows)}")
    detect_metrics[2].metric("Confirmed bill rules", len(confirmed_rules))

    anomaly_col, recurring_col = st.columns([1.35, 1], gap="large")
    with anomaly_col:
        st.markdown("##### Unusual activity")
        if zscore_rows.empty and iqr_rows.empty:
            st.success("No unusual spending was detected at this sensitivity.")
        else:
            anomaly_view = pd.concat([
                zscore_rows.assign(method="Global Z-score"),
                iqr_rows.assign(method="Category IQR"),
            ], ignore_index=True).drop_duplicates(subset=["date", "amount", "category", "description"])
            st.dataframe(
                anomaly_view[["date", "amount", "category", "description", "method", "reason"]]
                    .sort_values("amount", ascending=False),
                width="stretch", hide_index=True,
                column_config={
                    "date": st.column_config.DateColumn("Date", format="DD MMM YYYY"),
                    "amount": st.column_config.NumberColumn("Amount", format="₹ %.0f"),
                },
            )

    with recurring_col:
        st.markdown("##### Recurring commitments")
        bill_controls(bills)

# --------------------------------------------------------------------------
# Budgets
# --------------------------------------------------------------------------
with budgets_tab:
    ui.section(
        "Spending controls", "Category budget guardrails",
        "Define monthly limits and monitor utilization before a category becomes a problem.",
    )
    budgets = get_budgets()
    category_list = sorted(set(budgets).union(df.loc[df["type"] == "Expense", "category"]))

    budget_form_col, budget_view_col = st.columns([.75, 1.5], gap="large")
    with budget_form_col:
        with st.container(border=True):
            st.markdown("##### Set a monthly limit")
            selected_category = st.selectbox("Category", category_list)
            with st.form(f"budget_form_{selected_category}"):
                monthly_limit = st.number_input(
                    "Limit (₹)", min_value=0.0, step=500.0,
                    value=float(budgets.get(selected_category, 0.0)),
                )
                if st.form_submit_button("Save budget", width="stretch", disabled=not category_list):
                    set_budget(selected_category, monthly_limit)
                    st.success("Budget saved.")
                    st.rerun()
            st.caption("A zero limit keeps the category visible without enforcing a ceiling.")

    with budget_view_col:
        budget_status = planner.category_budget_status(df, budgets)
        if budget_status.empty:
            st.info("No budgets yet. Set your first category limit to activate this view.")
        else:
            budget_plot = budget_status.sort_values("used_pct")
            budget_fig = px.bar(
                budget_plot, x="used_pct", y="category", orientation="h", color="status",
                color_discrete_map={"OK": ui.GREEN, "Watch": ui.AMBER, "Over": ui.RED, "No limit": ui.MUTED},
                labels={"used_pct": "Budget used (%)", "category": "", "status": ""},
            )
            budget_fig.add_vline(x=100, line_dash="dot", line_color=ui.RED, opacity=.7)
            budget_fig.update_traces(hovertemplate="%{y}<br>%{x:.1f}% used<extra></extra>")
            st.plotly_chart(ui.style_figure(budget_fig, 330), width="stretch", config={"displayModeBar": False})

    if budgets:
        status_table = planner.category_budget_status(df, budgets).rename(columns={
            "category": "Category", "limit": "Limit", "spent": "Spent",
            "remaining": "Remaining", "used_pct": "Used", "status": "Status",
        })
        status_table["Status"] = status_table["Status"].map({
            "OK": "● On track", "Watch": "● Watch", "Over": "● Over", "No limit": "● No limit",
        })
        st.dataframe(
            status_table, width="stretch", hide_index=True,
            column_config={
                "Limit": st.column_config.NumberColumn(format="₹ %.0f"),
                "Spent": st.column_config.NumberColumn(format="₹ %.0f"),
                "Remaining": st.column_config.NumberColumn(format="₹ %.0f"),
                "Used": st.column_config.ProgressColumn(format="%.1f%%", min_value=0, max_value=max(100.0, float(status_table["Used"].max()))),
            },
        )

# --------------------------------------------------------------------------
# Transactions
# --------------------------------------------------------------------------
with transactions_tab:
    ui.section(
        "Data workspace", "Explore the transaction ledger",
        "Search, filter, inspect, and export the exact records powering every insight and model.",
    )
    ledger_controls(raw)
    with st.container(border=True):
        filter_cols = st.columns([1, 1.5, 1, 1])
        with filter_cols[0]:
            type_filter = st.selectbox("Type", ["All", "Expense", "Income"], key="ledger_type")
        with filter_cols[1]:
            category_filter = st.multiselect(
                "Categories", sorted(ledger["category"].unique()), placeholder="All categories",
            )
        with filter_cols[2]:
            start_date = st.date_input("From", value=ledger["date"].min().date() if not ledger.empty else date.today(), key="ledger_start")
        with filter_cols[3]:
            end_date = st.date_input("To", value=ledger["date"].max().date() if not ledger.empty else date.today(), key="ledger_end")
        search_term = st.text_input("Search descriptions", placeholder="Try rent, food, salary…")

    filtered = ledger[(ledger["date"].dt.date >= start_date) & (ledger["date"].dt.date <= end_date)].copy()
    if type_filter != "All":
        filtered = filtered[filtered["type"] == type_filter]
    if category_filter:
        filtered = filtered[filtered["category"].isin(category_filter)]
    if search_term.strip():
        filtered = filtered[
            filtered["description"].str.contains(search_term.strip(), case=False, na=False, regex=False)
        ]

    ledger_metrics = st.columns(3)
    ledger_metrics[0].metric("Matching records", f"{len(filtered):,}")
    ledger_metrics[1].metric(
        "Filtered expense",
        f"₹{filtered.loc[filtered['type'] == 'Expense', 'amount'].sum():,.0f}",
    )
    ledger_metrics[2].metric(
        "Filtered income",
        f"₹{filtered.loc[filtered['type'] == 'Income', 'amount'].sum():,.0f}",
    )

    ledger_columns = ["date", "description", "category", "type", "amount"]
    st.dataframe(
        filtered[ledger_columns].sort_values("date", ascending=False),
        width="stretch", height=520, hide_index=True,
        column_config={
            "date": st.column_config.DateColumn("Date", format="DD MMM YYYY"),
            "description": st.column_config.TextColumn("Description", width="large"),
            "category": st.column_config.TextColumn("Category"),
            "type": st.column_config.TextColumn("Type"),
            "amount": st.column_config.NumberColumn("Amount", format="₹ %.2f"),
        },
    )
    st.download_button(
        "Download filtered CSV",
        filtered[ledger_columns].to_csv(index=False).encode("utf-8"),
        file_name="finsight_transactions.csv", mime="text/csv",
    )
