# FinSight | Personal Finance Dashboard

FinSight turns a local transaction ledger into a monthly spending plan. Its central question is: **How much can I still spend after setting aside my savings goal and unpaid recurring bills?** The dashboard also explains where spending changed and offers exploratory forecasts and anomaly flags.

[Try the synthetic demo](#run-locally) · [Review the spending plan](src/planner.py) · [Open the analysis notebook](notebooks/analysis.ipynb)

![FinSight dashboard showing monthly income, expenses, savings and savings rate](assets/screenshots/finsight-executive-dashboard.png)

## What you can do

| Workflow | What FinSight shows |
|---|---|
| **Plan the rest of the month** | A daily and monthly spending allowance, with reservations for confirmed unpaid recurring bills and warnings when the savings target is infeasible. |
| **Understand spending** | Monthly cash flow, category breakdowns, weekday and weekend patterns, and rule-based explanations. |
| **Review unusual transactions** | Category-level outlier flags using Z-score and IQR, plus recurring expense candidates identified from amounts and timing. |
| **Inspect and export the ledger** | Preview CSV imports, edit or delete transactions, undo changes, and export filtered rows. |

[See the spending analytics screenshot](assets/screenshots/finsight-spending-intelligence.png). The screenshots use synthetic data.

## Run locally

Use Python 3.12, the version in [GitHub Actions](.github/workflows/tests.yml). No API key, external database, or personal financial data is needed.

```bash
git clone https://github.com/Kaushik-web-arch/finsight-personal-finance-intelligence.git
cd finsight-personal-finance-intelligence
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

On Windows PowerShell, activate with `& .\.venv\Scripts\Activate.ps1` instead. Open [localhost:8501](http://localhost:8501) and choose **Launch with demo data**. Then open **Smart Plan** and change the savings goal to see how it affects your remaining allowance, or open **Detection** to inspect recurring charges and outliers.

The demo covers nine calendar months through today and is repeatable for a given end date. Future-dated entries remain visible in Transactions and enter dashboard totals on their recorded date. The executive snapshot compares the open month with the same elapsed portion of the preceding calendar month when records are available. An undefined savings rate or spending comparison displays as unavailable.

## Ledger, backups and recovery

Import a UTF-8 CSV with the columns `date,amount,category,description,type`. The preview shows the source row and the reason for every rejected or duplicate entry. Use ISO dates such as `2026-07-14`, a positive amount, and `income` or `expense`. A blank category becomes Other. FinSight identifies repeated transactions by date, amount to two decimals, and trimmed, lowercased description and type. A different category alone does not distinguish two charges.

**Append New Only** adds unseen fingerprints. **Replace Ledger** keeps the first valid occurrence of each fingerprint in the file, including transactions already in the ledger. A file with no valid rows cannot replace anything. Individually entered transactions can share a fingerprint, so you can record two genuine identical purchases.

Open **Transactions → Backup & Restore** to create, download or restore a snapshot. Replacement, demo generation and restore automatically take a snapshot first. The default database is `data/finance.db` and its snapshots live in `data/backups/`. Set `FINANCE_DB` to use a separate ledger with its own backup directory. Existing files migrate on startup and retain their transaction IDs, budgets and settings.

A restore brings back transactions, budgets, saved plan settings and bill rules. The current audit history retains intervening changes and records the restored differences. **Recent Changes** shows before and after values. Undo is available for the latest eligible update or deletion for each transaction in the 50 most recent changes.

## Build a monthly plan

In **Detection**, confirm a recurring suggestion or add a bill with its usual transaction description. You can edit its amount, category, display name and due day, dismiss it or reopen it. A weekly bill uses a weekday. Monthly due dates beyond the last day of a month fall on its last day.

Smart Plan reserves each confirmed occurrence until it finds an expense from the same normalized merchant within 10% of the expected amount. Each payment matches one occurrence in the current month. For a weekly bill, the nearest due date wins. Review the schedule when the same merchant also handles unrelated charges.

The allocation separates paid bills, variable spending, unpaid bills, the savings goal and the remaining allowance. A shortfall appears when those allocations exceed income. Baseline income defaults to receipts so far, with an optional saved expected total for this month. The daily allowance divides available funds by the remaining days, including today, and rounds down to whole cents so the daily amounts fit the available balance. Projected savings uses the pace of variable spending plus paid bills and outstanding reservations.

Use **What-if scenario** to change income, adjust the savings goal or exclude individual bill reservations for the session. Recorded payments still count toward spending.

## How it works

```text
Manual entry / CSV / synthetic demo → SQLite → pandas cleaning and features
                                               ├─ Smart Plan and budget guardrails
                                               ├─ Trends, rules and recurring expenses
                                               └─ Forecast, risk and outlier analysis
                                                                            ↓
                                                               Streamlit + Plotly
```

- [app.py](app.py) renders the dashboard; [src/database.py](src/database.py) owns local SQLite storage.
- [src/preprocessing.py](src/preprocessing.py) cleans input and computes transaction and monthly features.
- [src/planner.py](src/planner.py) calculates the spending allowance and category guardrails; [src/recurring.py](src/recurring.py) detects recurring expense candidates.
- [src/prediction.py](src/prediction.py) compares forecast baselines; [src/classifier.py](src/classifier.py) implements logistic regression for exploratory overspend classification.

## Verification and limits

```bash
python -m compileall -q app.py src tests
python -m unittest discover -s tests -v
```

Tests use temporary SQLite files and cover migration, CSV previews, concurrency, snapshots, audit history, undo, payment matching, planning scenarios, forecasting and Streamlit rendering.

Forecasting uses the most recent consecutive run of closed calendar months with entries. An income-only month has zero recorded expense. A month with no transactions breaks the history. The ledger cannot establish whether every transaction in an observed month was entered.

With at least four such months, FinSight compares linear regression on month index with a trailing three-month average. Each of up to six held-out months uses only earlier data, beginning with at least three training months. The dashboard reports MAE in rupees and MAPE across months with positive actual expenses. All evaluated months contribute to MAE. The lowest unrounded MAE wins, with ties going to the moving average. The selected model is refit before predicting the month immediately after the observed history.

The exploratory classifier estimates whether monthly expenses will exceed income. It needs six closed months, two usable observations per class and a later month that can be evaluated after fitting on both classes with at least two examples each. The dashboard labels chronological validation accuracy separately from training accuracy. Insufficient data produces a diagnostic. The [analysis notebook](notebooks/analysis.ipynb) runs the same models against in-memory synthetic data.

## License

See [LICENSE](LICENSE) for the current rights notice and the treatment of earlier MIT-licensed material.
