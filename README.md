# FinSight | Personal Finance Dashboard

FinSight turns a local transaction ledger into a monthly spending plan. Its central question is: **How much can I still spend after setting aside my savings goal and unpaid recurring bills?** The dashboard also explains where spending changed and offers exploratory forecasts and anomaly flags.

[Try the synthetic demo](#run-locally) · [Review the spending plan](src/planner.py) · [Open the analysis notebook](notebooks/analysis.ipynb)

![FinSight dashboard showing monthly income, expenses, savings and savings rate](assets/screenshots/finsight-executive-dashboard.png)

## What you can do

| Workflow | What FinSight shows |
|---|---|
| **Plan the rest of the month** | A daily and monthly spending allowance, with reservations for recognized unpaid recurring bills and warnings when the savings target is infeasible. |
| **Understand spending** | Monthly cash flow, category breakdowns, weekday and weekend patterns, and rule-based explanations. |
| **Review unusual transactions** | Category-level outlier flags using Z-score and IQR, plus recurring expense candidates identified from amounts and timing. |
| **Inspect and export the ledger** | Add a transaction, replace the ledger from a CSV, filter rows, and export a subset. |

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

For CSV import, use the in-app template with these columns: `date,amount,category,description,type`. **Import and replace** and the demo generator both replace the current local transaction ledger. Use a fresh checkout or a separate SQLite file through the `FINANCE_DB` environment variable if you want to preserve existing transactions. The default is `data/finance.db`.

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

[Planner tests](tests/test_planner.py) check unpaid and paid recurring bills, an infeasible savings goal, and category budget guardrails. The [analysis notebook](notebooks/analysis.ipynb) documents the educational EDA and modeling work.

- The forecast compares linear regression and a three-month moving average using one held-out final observation. That is not a rolling backtest.
- The classifier targets expense exceeding income, not a category-budget breach. Its reported accuracy is training-set accuracy, not evidence of predictive performance on unseen data. Its output is exploratory.
- The insights are rules, not an LLM. This is a local single-user portfolio app, not a multi-user financial service or financial advice.

## License

See [LICENSE](LICENSE) for the current rights notice and the treatment of earlier MIT-licensed material.
