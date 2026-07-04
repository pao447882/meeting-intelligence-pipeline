# Destination sheet schema

All names are configurable in `config.json`. These generic defaults demonstrate the routing contract.

## Insights workbook

### Evergreen Insights

| Column | Purpose |
|---|---|
| `topic` | Meeting topic parsed from the recording filename |
| `content` | Long-lived business principle or customer insight |

### Change Log

| Column | Purpose |
|---|---|
| `topic` | Meeting topic |
| `meeting_date` | Date parsed from the filename |
| `content` | Process, product, policy, or strategy change |

## Analyst worklist workbook

### Insight Inbox

| Column | Purpose |
|---|---|
| `topic` | Meeting topic |
| `finding` | Numerical finding or proposed action |

### Work Cards

| Column | Purpose |
|---|---|
| `card_id` | Non-empty means human-owned; backfills never modify the row |
| `topic` | Meeting topic |
| `summary` | Two-to-four-sentence presentation summary |
| `present_min` | Duration computed from committed timestamps |
| `question_count` / `question_note` | Count derived from timestamped bullet items |
| `error_count` / `error_note` | Count derived from timestamped bullet items |
| `is_business_lead` / `business_lead_note` | Decision-routing signal and evidence |
