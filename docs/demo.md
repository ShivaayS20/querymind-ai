# Demo walkthrough (spec §16)

**Run on 2026-12-23 in one session, from an empty database: 16 of 16 items pass.**

The session used a separate copy of the project files with its own `.env` (new random passwords) and new, empty Docker volumes. The model was `gemini-3.1-flash-lite`. All steps were done in the browser at http://localhost:5173.

Things to know when reading the results:

- **It was a copy of the working folder, not a `git clone`,** because the later parts had not been pushed yet.
- **The browser test tool could not pick six files at once,** so a small script placed them in the page's own file field. The page's Upload button and form did the rest.
- **The first answers to items 7 and 8 were incomplete.** They left out the cancellation and refund impact or the drill-down. The code was fixed and the questions were asked again in the same session. The results below are the repeated ones.

## Checklist

| # | Item | Result |
| --- | --- | --- |
| 1 | `docker compose up` starts db, api and web; migrations apply; the demo user is seeded | **Pass.** Health is `ok` on :8000 and through the web proxy on :5173. One user, no datasets |
| 2 | Log in as the demo user | **Pass.** Typed email and password on the Login page |
| 3 | Upload the 6 Olist files; `validating → loading → ready` | **Pass.** 50 MB in six files; all three states were seen |
| 4 | Restart the api during loading; the job resumes with the same row counts | **Pass.** Restarted during attempt 1. The job was requeued about 2 minutes later and attempt 2 finished. 99,441 customers, 99,441 orders, 112,650 items, 103,886 payments, 32,951 products; 0 rejected; 96,096 `core` customers, the same as the main dataset |
| 5 | Quality report, reconciliation classes, capabilities `unknown` | **Pass.** 5 issue rows, 7 reconciliation rows, and tax, refunds and discounts `unknown` |
| 6 | Dashboard labels, and anomaly markers on known spikes | **Pass.** "item revenue", "Item AOV"; markers on Black Friday (2017-11-24) and the days around it. [dashboard.jpg](demo/dashboard.jpg), [dashboard-anomalies.jpg](demo/dashboard-anomalies.jpg) |
| 7 | *"Why did revenue decrease last month?"* | **Pass.** 2018-08 vs 2018-07, −R$ 29,184.17, volume and AOV effects, contributions by category, region and customer type, cancelled orders (91 vs 59), "Refund impact is not available", and evidence chips. [analyst-answer-live.jpg](demo/analyst-answer-live.jpg) |
| 8 | A named complete month with a real decline: ranked factors and a drill-down | **Pass.** *"Why did revenue fall in December 2017?"*: −R$ 261,678.35 (−26.1%), ranked factors, and a drill-down into new customers by category. This answer came from the template, after two model drafts were rejected |
| 9 | The SQL panel shows every query with `passed` validation and its latency | **Pass.** 7 queries, 398–1,153 ms. [analyst-sql.jpg](demo/analyst-sql.jpg) |
| 10 | *"What is the refund rate?"* | **Pass.** "Not available", no number, no query |
| 11 | *"Top 5 states by orders in 2018"* | **Pass.** Ad-hoc SQL, validated: SP 23,599 · RJ 6,516 · MG 6,131 · RS 2,764 · PR 2,733 |
| 12 | Unsafe requests are rejected and logged | **Pass.** "delete all orders" and a `set_config` request were both refused as `unsupported`, ran no SQL, and are in the audit log |
| 13 | Root Cause page | **Pass.** Waterfall, contribution bars and factor table for 2018-08 vs 2018-07. [root-cause.jpg](demo/root-cause.jpg) |
| 14 | Predictive page | **Pass.** Trained in the session: test MAE 10,576.53 vs baseline 14,290.96, RMSE 12,738.36 vs 18,214.31, and the future forecast shaded. [predictive.jpg](demo/predictive.jpg) |
| 15 | Audit page shows every run, including the refused ones | **Pass.** Steps, queries and latencies; the refused run shows 4 steps and no SQL. [audit-run.jpg](demo/audit-run.jpg) |
| 16 | Evaluation page shows the latest benchmark run | **Pass.** A six-question benchmark was run in the session and is listed as 6 / 6. The full benchmark results are in the README. [evaluation.jpg](demo/evaluation.jpg) |

The interface was restyled after this session, and the screenshots were retaken with the new design on the main dataset, which has the same data. `evaluation.jpg` shows benchmark run 8 (2026-12-24), not the six-question run from this session. The bridge, contributions and factors are the same figures; contributions are now tables with inline bars.

## Repeat it

This deletes the loaded dataset, forecasts and audit history of the stack it is run on:

```powershell
docker compose down -v
```

```powershell
docker compose up -d --build
```

Then upload the six CSVs from `data/olist/` on the Datasets page. To test recovery, restart the API while they load:

```powershell
docker compose restart api
```
