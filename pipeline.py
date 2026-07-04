"""Audio-to-knowledge-base pipeline with auditable presentation metrics."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import gspread
from dotenv import load_dotenv
from google import genai
from google.genai import types


BASE_DIR = Path(__file__).resolve().parent
RECORDINGS_DIR = BASE_DIR / "recordings"
OUTPUT_DIR = BASE_DIR / "knowledge_base"
STATE_FILE = BASE_DIR / "pipeline_state.json"
CONFIG_FILE = BASE_DIR / "config.json"
EXAMPLE_CONFIG_FILE = BASE_DIR / "config.example.json"
SUPPORTED_AUDIO = {".wav", ".m4a", ".mp3"}
MODEL = "gemini-2.5-flash"
MAX_RETRIES = 10
RETRY_DELAY_SECONDS = 120
DAILY_QUOTA_MARKER = "GenerateRequestsPerDayPerProjectPerModel"
RETRYABLE_MARKERS = (
    "503",
    "unavailable",
    "429",
    "resource_exhausted",
    "server disconnected",
    "getaddrinfo",
    "connection reset",
    "connecterror",
    "readtimeout",
    "remoteprotocolerror",
    "timed out",
)


class DailyQuotaExhausted(RuntimeError):
    """Raised when retrying cannot help until the provider's daily reset."""


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    path = CONFIG_FILE if CONFIG_FILE.exists() else EXAMPLE_CONFIG_FILE
    if not path.exists():
        raise FileNotFoundError("Copy config.example.json to config.json before running.")
    return json.loads(path.read_text(encoding="utf-8"))


def required_env(name: str) -> str:
    load_dotenv(BASE_DIR / ".env")
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Required environment variable is missing: {name}")
    return value


def get_genai_client():
    return genai.Client(api_key=required_env("GEMINI_API_KEY"))


def is_daily_quota_error(error: Exception) -> bool:
    message = str(error).lower()
    return DAILY_QUOTA_MARKER.lower() in message or (
        ("429" in message or "resource_exhausted" in message) and "perday" in message
    )


def is_retryable(error: Exception) -> bool:
    if is_daily_quota_error(error):
        return False
    message = str(error).lower()
    return any(marker in message for marker in RETRYABLE_MARKERS)


def with_retry(operation: Callable[[], Any], description: str):
    for attempt in range(MAX_RETRIES):
        try:
            return operation()
        except Exception as error:
            if is_daily_quota_error(error):
                print("Daily quota exhausted - resume tomorrow.")
                raise DailyQuotaExhausted(str(error)) from error
            if is_retryable(error) and attempt < MAX_RETRIES - 1:
                print(
                    f"{description} failed; retrying in {RETRY_DELAY_SECONDS}s "
                    f"({attempt + 1}/{MAX_RETRIES})."
                )
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            raise
    raise RuntimeError(f"{description} exhausted all retries")


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return {}
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def extract_metadata(filename: str) -> dict[str, Any]:
    stem = Path(filename).stem
    date_match = re.search(r"(202\d)(\d{2})(\d{2})", stem)
    date = (
        f"{date_match.group(1)}-{date_match.group(2)}-{date_match.group(3)}"
        if date_match
        else "Unknown"
    )
    upper = filename.upper()
    meeting_type = "WHY" if "WHY" in upper else "WHAT" if "WHAT" in upper else "General"
    after_date = stem[date_match.end() :] if date_match else stem
    parts = [part for part in after_date.split("_") if part]
    if parts and parts[0].lower() == "data":
        parts = parts[1:]
    topic = " ".join(parts).strip() or stem
    return {
        "date": date,
        "type": meeting_type,
        "has_data": "_data_" in filename.lower(),
        "topic": topic,
    }


def build_row_by_header(
    worksheet, values_by_header: dict[str, Any], header_cache: dict[int, list[str]] | None = None
) -> list[Any]:
    cache_key = id(worksheet)
    if header_cache is not None and cache_key in header_cache:
        headers = header_cache[cache_key]
    else:
        headers = worksheet.row_values(1)
        if header_cache is not None:
            header_cache[cache_key] = headers
    row: list[Any] = [""] * len(headers)
    for name, value in values_by_header.items():
        if name not in headers:
            print(f"WARNING: column {name!r} is absent from {worksheet.title!r}")
            continue
        row[headers.index(name)] = value
    return row


def timestamp_to_seconds(value: Any) -> int:
    parts = [part.strip() for part in str(value).strip().split(":")]
    if not 1 <= len(parts) <= 3 or not all(part.isdigit() for part in parts):
        raise ValueError(f"Invalid timestamp: {value!r}")
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds


def present_minutes(raw: dict[str, Any]) -> float:
    start = raw.get("data_present_start")
    end = raw.get("data_present_end")
    if start is None or end is None:
        return float(raw["present_min"])
    start_seconds = timestamp_to_seconds(start)
    end_seconds = timestamp_to_seconds(end)
    if end_seconds <= start_seconds:
        raise ValueError("data_present_end must be after data_present_start")
    return round((end_seconds - start_seconds) / 60, 2)


def count_note_bullets(note: Any, field_name: str, model_count: Any) -> int:
    text = str(note or "")
    if not text.strip():
        return int(model_count)
    derived = sum(line.startswith("- ") for line in text.splitlines())
    supplied = int(model_count)
    if supplied != derived:
        print(
            f"WARNING: {field_name} model count {supplied} differs from "
            f"the auditable list; using {derived}."
        )
    return derived


def _load_lenient_json(json_text: str) -> dict[str, Any]:
    try:
        return json.loads(json_text, strict=False)
    except json.JSONDecodeError:
        without_trailing_commas = re.sub(r",\s*([}\]])", r"\1", json_text)
        return json.loads(without_trailing_commas, strict=False)


def parse_da_work_metrics(text: str) -> dict[str, Any] | None:
    section = re.search(r"# DA_Work_Metrics\s*(.*?)(?=\n# |$)", text, re.DOTALL)
    if not section and "```json" in text:
        section_text = text
    elif section:
        section_text = section.group(1)
    else:
        print("WARNING: DA_Work_Metrics section not found; skipping KPI row.")
        return None
    fenced = re.search(r"```json\s*(.*?)\s*```", section_text, re.DOTALL | re.IGNORECASE)
    if not fenced:
        print("WARNING: metrics JSON fence not found; skipping KPI row.")
        return None
    try:
        raw = _load_lenient_json(fenced.group(1))
        question_note = str(raw.get("notunderstand_note", "") or "")
        error_note = str(raw.get("error_note", "") or "")
        lead = raw.get("is_business_lead", 0)
        return {
            "summary": str(raw.get("summary", "") or ""),
            "present_min": present_minutes(raw),
            "notunderstand_cnt": count_note_bullets(
                question_note, "notunderstand_cnt", raw["notunderstand_cnt"]
            ),
            "notunderstand_note": question_note,
            "error_cnt": count_note_bullets(error_note, "error_cnt", raw["error_cnt"]),
            "error_note": error_note,
            "is_business_lead": int(
                lead is True
                or lead == 1
                or (isinstance(lead, str) and lead.strip().lower() in {"1", "true"})
            ),
            "business_lead_note": str(raw.get("business_lead_note", "") or ""),
        }
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        print(f"WARNING: malformed metrics JSON ({error}); no KPI row written.")
        return None


def extract_section(text: str, heading: str) -> str:
    match = re.search(rf"# {re.escape(heading)}\s*(.*?)(?=\n# |$)", text, re.DOTALL)
    return match.group(1).strip() if match else ""


def build_analysis_prompt(has_data: bool) -> str:
    config = load_config()
    sections = config["sections"]
    prompt = f"""You are an executive assistant and business analyst for the company.
Listen to the meeting and return Markdown in the same language as the speakers.

# {sections['meeting_summary']}
- **Topic**: identify the main topic
- **Key Decisions**: final decisions
- **Action Items**: owner and action

# {sections['evergreen']}
Long-lived business principles, customer behavior, or organizational lessons.

# {sections['change_log']}
Process, product, policy, or strategy changes from prior operations.
"""
    if has_data:
        prompt += f"""

# {sections['data_insight']}
Numerical findings and data-driven insights presented by the analyst.

# DA_Work_Metrics
Return one fenced JSON object with exactly these keys:
summary, data_present_start, data_present_end, notunderstand_cnt,
notunderstand_note, error_cnt, error_note, is_business_lead, business_lead_note.

Rules:
- Commit to timestamps for the full data presentation and its discussion. Code computes duration.
- Scan the whole recording, but count ONLY questions from other attendees to the presenter
  about the data or analysis being presented. Exclude every other agenda topic.
- Put each counted question on its own line starting with "- ", with a timestamp.
- Put each data error found in the meeting on its own line starting with "- ", with a timestamp.
- Use an empty string when a note list has no items.
- is_business_lead is 1 only when the finding leads to a business decision or instruction.
- Output no prose inside DA_Work_Metrics besides the JSON fence.
"""
    return prompt


def _sheet_client():
    credentials = BASE_DIR / "credentials.json"
    if not credentials.exists():
        raise FileNotFoundError("credentials.json is required for Google Sheets writes")
    return gspread.service_account(filename=str(credentials))


def update_google_sheets(
    text: str, meeting_date: str, topic: str, metrics: dict[str, Any] | None
) -> None:
    config = load_config()
    worksheets = config["worksheets"]
    columns = config["columns"]
    sections = config["sections"]
    client = _sheet_client()
    cache: dict[int, list[str]] = {}
    evergreen = extract_section(text, sections["evergreen"])
    change = extract_section(text, sections["change_log"])
    data_insight = extract_section(text, sections["data_insight"])

    if evergreen or change:
        book = client.open_by_key(required_env("INSIGHTS_SPREADSHEET_ID"))
        if evergreen:
            sheet = book.worksheet(worksheets["evergreen"])
            sheet.append_row(
                build_row_by_header(
                    sheet,
                    {columns["topic"]: topic, columns["content"]: evergreen},
                    cache,
                ),
                value_input_option="USER_ENTERED",
            )
        if change:
            sheet = book.worksheet(worksheets["change_log"])
            sheet.append_row(
                build_row_by_header(
                    sheet,
                    {
                        columns["topic"]: topic,
                        columns["date"]: meeting_date
                        if meeting_date != "Unknown"
                        else datetime.now().strftime("%Y-%m-%d"),
                        columns["content"]: change,
                    },
                    cache,
                ),
                value_input_option="USER_ENTERED",
            )

    if data_insight or metrics:
        book = client.open_by_key(required_env("WORKLIST_SPREADSHEET_ID"))
        if data_insight:
            append_insight_row(book, topic, data_insight, config, cache)
        if metrics:
            append_metrics_row(book, topic, metrics, config, cache)


def append_insight_row(book, topic, insight, config, cache=None) -> None:
    sheet = book.worksheet(config["worksheets"]["insight_inbox"])
    columns = config["columns"]
    row = build_row_by_header(
        sheet,
        {columns["topic"]: topic, columns["finding"]: insight},
        cache,
    )
    sheet.append_row(row, value_input_option="USER_ENTERED")


def append_metrics_row(book, topic, metrics, config, cache=None) -> None:
    sheet = book.worksheet(config["worksheets"]["work_cards"])
    columns = config["columns"]
    values = {
        columns["topic"]: topic,
        columns["summary"]: metrics["summary"],
        columns["present_min"]: metrics["present_min"],
        columns["question_count"]: metrics["notunderstand_cnt"],
        columns["question_note"]: metrics["notunderstand_note"],
        columns["error_count"]: metrics["error_cnt"],
        columns["error_note"]: metrics["error_note"],
        columns["business_lead"]: metrics["is_business_lead"],
        columns["business_lead_note"]: metrics["business_lead_note"],
    }
    sheet.append_row(
        build_row_by_header(sheet, values, cache), value_input_option="USER_ENTERED"
    )


def generate_analysis(uploaded_file, has_data: bool) -> str:
    client = get_genai_client()

    def call() -> str:
        response = client.models.generate_content(
            model=MODEL,
            contents=[uploaded_file, build_analysis_prompt(has_data)],
            config=types.GenerateContentConfig(temperature=0.0),
        )
        if not response.text:
            raise RuntimeError("Model returned an empty response")
        return response.text

    return with_retry(call, "generation")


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


def process_file(file_path: Path) -> str:
    state = load_state()
    entry = state.get(file_path.name, {})
    if entry.get("status") == "Completed":
        print(f"Already completed: {file_path.name}")
        return "skipped"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    temporary = BASE_DIR / f".upload{file_path.suffix.lower()}"
    metadata = extract_metadata(file_path.name)
    output = OUTPUT_DIR / f"{file_path.stem}.md"
    try:
        if entry.get("status") == "Generated" and output.exists():
            print(f"Resuming external writes from checkpoint: {output.name}")
            text = output.read_text(encoding="utf-8")
        else:
            shutil.copy2(file_path, temporary)
            uploaded = upload_and_wait(temporary)
            text = generate_analysis(uploaded, metadata["has_data"])
            output.write_text(text, encoding="utf-8")
            state[file_path.name] = {"status": "Generated", "output_file": output.name}
            save_state(state)
        metrics = parse_da_work_metrics(text) if metadata["has_data"] else None
        update_google_sheets(text, metadata["date"], metadata["topic"], metrics)
        state[file_path.name].update(
            {
                "status": "Completed",
                "processed_at": time.time(),
                "size": file_path.stat().st_size,
            }
        )
        save_state(state)
        return "completed"
    except DailyQuotaExhausted:
        return "daily_quota_exhausted"
    finally:
        temporary.unlink(missing_ok=True)


def run_all() -> None:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    files = [path for path in RECORDINGS_DIR.iterdir() if path.suffix.lower() in SUPPORTED_AUDIO]
    files.sort(key=lambda path: extract_metadata(path.name)["date"], reverse=True)
    for path in files:
        if process_file(path) == "daily_quota_exhausted":
            print("Batch stopped cleanly with state intact.")
            break


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 2:
        target = RECORDINGS_DIR / sys.argv[1]
        if not target.exists():
            raise SystemExit(f"Recording not found: {target}")
        process_file(target)
    else:
        run_all()
