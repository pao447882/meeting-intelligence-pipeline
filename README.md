# Meeting Intelligence Pipeline

**17.33 vs 17.35 minutes across independent runs:** this pipeline turns recorded business meetings into an executive knowledge base, routes data findings to an analyst worklist, and auto-measures presentation KPIs. Duration comes from model-committed segment boundaries; question and error counts come from auditable timestamped lists. The operational design fits a measured 20-request daily free-tier budget.

```mermaid
flowchart LR
    A["Meeting audio"] --> B["Gemini one-shot analysis"]
    B --> C["Lenient parser + validation"]
    C --> D["Evergreen insights"]
    C --> E["Change log"]
    C --> F["Analyst insight inbox"]
    C --> G["KPI work card"]
```

## Why the KPI design matters

Asking a model to guess presentation duration produced 17.3 minutes in one run and 5.7 in another. The fix was to ask the model to commit to `data_present_start` and `data_present_end`, then compute the duration in deterministic code. Independent runs produced 17.33 and 17.35 minutes, a difference of about 0.1%.

Counts follow the same evidence-first principle. The model emits one timestamped `- ` bullet per attendee question or data error. Code derives each count from those bullets and warns when the model's integer disagrees. A reviewer can audit every number instead of trusting an opaque score.

## Robust parsing under imperfect model output

Production runs exposed four recurring failure modes:

- the requested section header was omitted;
- JSON strings contained literal newlines;
- objects contained trailing commas;
- the response contained malformed or unrelated text.

The parser accepts the first three safely through a scoped fallback, `strict=False`, and trailing-comma cleanup. Malformed responses are logged and skipped. They never create garbage worklist rows.

## Operational design

- Idempotent state records completed files and saves a generated checkpoint before external writes.
- Batches run sequentially and stop cleanly when an error identifies a per-day quota; two-minute retry loops are reserved for transient failures.
- Sheet rows are built by header name, so inserted or reordered columns do not shift data into the wrong field.
- A non-empty `card_id` marks a human-owned work card. The targeted note backfill never changes those rows.
- All spreadsheet IDs, worksheet names, section names, and column mappings live outside code in environment variables and `config.json`.
- The committed sanitization gate checks disclosure patterns, forbidden artifacts, Python syntax, parser behavior, the synthetic sample, and commit count.

## Quickstart

Requires Python 3.10+ and Google service-account credentials with access to the destination spreadsheets.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
cp config.example.json config.json
```

Set `GEMINI_API_KEY`, `INSIGHTS_SPREADSHEET_ID`, and `WORKLIST_SPREADSHEET_ID` in `.env`. Place `credentials.json` in the repository root and recordings in `recordings/`. Both locations are ignored by Git.

Use filenames such as `MEETING_WHY_20260701_data_seller_churn.wav`; the `_data_` marker enables the data-insight and KPI sections.

```bash
python pipeline.py MEETING_WHY_20260701_data_seller_churn.wav
python pipeline.py
python backfill_da_metrics.py
python backfill_notunderstand_note.py
python tools/sanitize_check.py --allow-no-commit
```

## Limits

- Prompts should be calibrated to the meeting language and vocabulary; the production origin was Thai-centric.
- The example configuration is single-tenant and assumes two spreadsheet destinations.
- Presentation metrics are estimates and should be calibrated against each team's facilitation style.
- File upload and spreadsheet writes are external side effects; use least-privilege credentials and review provider retention policies.

## Related project

`technical-meeting-kb-pipeline` focuses on deep, per-topic technical knowledge for engineers and a document-oriented write path. This repository focuses on business insight routing and quantified KPI extraction into analytics-oriented sheets.

All examples are synthetic; production metrics were measured on private company meetings.
