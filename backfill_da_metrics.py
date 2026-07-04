"""Idempotently add presentation metrics to previously processed data meetings."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from google.genai import types

from pipeline import (
    BASE_DIR,
    DAILY_QUOTA_MARKER,
    MODEL,
    OUTPUT_DIR,
    RECORDINGS_DIR,
    DailyQuotaExhausted,
    append_metrics_row,
    extract_metadata,
    get_genai_client,
    load_config,
    parse_da_work_metrics,
    required_env,
    with_retry,
)


METRICS_PROMPT = """You are a business analyst for the company.
Listen to the full meeting recording and return exactly this section:

# DA_Work_Metrics
```json
{
  "summary": "string",
  "data_present_start": "MM:SS",
  "data_present_end": "MM:SS",
  "notunderstand_cnt": 0,
  "notunderstand_note": "string",
  "error_cnt": 0,
  "error_note": "string",
  "is_business_lead": 0,
  "business_lead_note": "string"
}
```

Commit to boundaries for the full data presentation and discussion; code computes duration.
Scan the whole recording, but count ONLY questions from other attendees to the presenter
about the data or analysis being presented. Exclude questions about every other agenda topic.
Each counted question and each data error must be a separate timestamped line starting "- ".
Use an empty string for an empty list. Output no additional prose.
"""


def generate_metrics(uploaded_file) -> str:
    client = get_genai_client()

    def call() -> str:
        response = client.models.generate_content(
            model=MODEL,
            contents=[uploaded_file, METRICS_PROMPT],
            config=types.GenerateContentConfig(temperature=0.0),
        )
        if not response.text:
            raise RuntimeError("Model returned an empty response")
        return response.text

    return with_retry(call, "metrics generation")


def upload_and_wait(path: Path):
    client = get_genai_client()
    uploaded = with_retry(lambda: client.files.upload(file=str(path)), "file upload")
    while uploaded.state.name == "PROCESSING":
        time.sleep(5)
        uploaded = with_retry(
            lambda: client.files.get(name=uploaded.name), "file status check"
        )
    if uploaded.state.name == "FAILED":
        raise RuntimeError(f"Provider failed to process {path.name}")
    return uploaded


def backfill_one(audio_path: Path) -> bool:
    markdown_path = OUTPUT_DIR / f"{audio_path.stem}.md"
    if markdown_path.exists() and "# DA_Work_Metrics" in markdown_path.read_text(
        encoding="utf-8"
    ):
        print(f"Already has metrics: {audio_path.name}")
        return True

    temporary = BASE_DIR / f".metrics-upload{audio_path.suffix.lower()}"
    try:
        shutil.copy2(audio_path, temporary)
        response_text = generate_metrics(upload_and_wait(temporary))
        metrics = parse_da_work_metrics(response_text)
        if metrics is None:
            print(f"Unparseable response; skipped without writing: {audio_path.name}")
            return False

        import gspread

        credentials = BASE_DIR / "credentials.json"
        client = gspread.service_account(filename=str(credentials))
        book = client.open_by_key(required_env("WORKLIST_SPREADSHEET_ID"))
        append_metrics_row(book, extract_metadata(audio_path.name)["topic"], metrics, load_config())

        if markdown_path.exists():
            section = response_text.strip()
            if "# DA_Work_Metrics" not in section:
                section = "# DA_Work_Metrics\n" + section
            with markdown_path.open("a", encoding="utf-8") as output:
                output.write("\n\n" + section + "\n")
        return True
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    files = sorted(
        path
        for path in RECORDINGS_DIR.iterdir()
        if path.suffix.lower() in {".wav", ".m4a", ".mp3"}
        and "_data_" in path.name.lower()
    )
    for path in files:
        try:
            backfill_one(path)
        except DailyQuotaExhausted:
            print("Daily quota exhausted - batch stopped cleanly; resume tomorrow.")
            return


if __name__ == "__main__":
    main()
