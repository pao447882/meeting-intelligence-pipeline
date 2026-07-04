"""Backfill auditable question lists without touching human-owned work cards."""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import gspread
from google.genai import types
from gspread.utils import rowcol_to_a1

from pipeline import (
    BASE_DIR,
    MODEL,
    OUTPUT_DIR,
    RECORDINGS_DIR,
    DailyQuotaExhausted,
    count_note_bullets,
    extract_metadata,
    get_genai_client,
    load_config,
    required_env,
    with_retry,
)


NOTE_PROMPT = """You are a business analyst for the company.
Listen to the entire meeting and return exactly one fenced JSON object containing
notunderstand_cnt and notunderstand_note.

Count ONLY questions from other attendees to the presenter about the data or analysis
being presented. Exclude every other agenda topic. Put each counted question on a separate
timestamped line starting with "- ". Use an empty string when there are no questions.
"""


def parse_note_json(text: str):
    match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    if not match:
        return None
    try:
        raw_text = re.sub(r",\s*([}\]])", r"\1", match.group(1))
        raw = json.loads(raw_text, strict=False)
        note = str(raw.get("notunderstand_note", "") or "")
        return {
            "notunderstand_cnt": count_note_bullets(
                note, "notunderstand_cnt", raw["notunderstand_cnt"]
            ),
            "notunderstand_note": note,
        }
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        print(f"WARNING: malformed note JSON ({error}); row not changed.")
        return None


def generate_note(uploaded_file) -> str:
    client = get_genai_client()

    def call() -> str:
        response = client.models.generate_content(
            model=MODEL,
            contents=[uploaded_file, NOTE_PROMPT],
            config=types.GenerateContentConfig(temperature=0.0),
        )
        if not response.text:
            raise RuntimeError("Model returned an empty response")
        return response.text

    return with_retry(call, "question-note generation")


def get_note_from_audio(audio_path: Path):
    client = get_genai_client()
    temporary = BASE_DIR / f".note-upload{audio_path.suffix.lower()}"
    try:
        shutil.copy2(audio_path, temporary)
        uploaded = with_retry(lambda: client.files.upload(file=str(temporary)), "file upload")
        while uploaded.state.name == "PROCESSING":
            time.sleep(5)
            uploaded = with_retry(
                lambda: client.files.get(name=uploaded.name), "file status check"
            )
        if uploaded.state.name == "FAILED":
            return None
        return parse_note_json(generate_note(uploaded))
    finally:
        temporary.unlink(missing_ok=True)


def patch_markdown(markdown_path: Path, result: dict) -> None:
    if not markdown_path.exists():
        return
    text = markdown_path.read_text(encoding="utf-8")
    match = re.search(
        r"(# DA_Work_Metrics\s*```json\s*)(.*?)(\s*```)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if not match:
        return
    try:
        payload = json.loads(
            re.sub(r",\s*([}\]])", r"\1", match.group(2)), strict=False
        )
    except json.JSONDecodeError:
        return
    payload.update(result)
    replacement = (
        match.group(1)
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + match.group(3)
    )
    markdown_path.write_text(
        text[: match.start()] + replacement + text[match.end() :], encoding="utf-8"
    )


def main() -> None:
    config = load_config()
    columns = config["columns"]
    audio_by_topic = {
        extract_metadata(path.name)["topic"]: path
        for path in RECORDINGS_DIR.iterdir()
        if path.suffix.lower() in {".wav", ".m4a", ".mp3"}
        and "_data_" in path.name.lower()
    }
    credentials = BASE_DIR / "credentials.json"
    client = gspread.service_account(filename=str(credentials))
    sheet = client.open_by_key(required_env("WORKLIST_SPREADSHEET_ID")).worksheet(
        config["worksheets"]["work_cards"]
    )
    rows = sheet.get_all_values()
    headers = rows[0]
    indexes = {name: headers.index(column) for name, column in columns.items() if column in headers}
    required = {"card_id", "topic", "question_count", "question_note"}
    if not required.issubset(indexes):
        raise RuntimeError(f"Missing required configured columns: {required - indexes.keys()}")

    for row_number, row in enumerate(rows[1:], start=2):
        value = lambda key: (row[indexes[key]] if len(row) > indexes[key] else "").strip()
        if value("card_id"):
            continue
        topic = value("topic")
        if not topic or not value("question_count") or value("question_note"):
            continue
        audio_path = audio_by_topic.get(topic)
        if not audio_path:
            continue
        try:
            result = get_note_from_audio(audio_path)
        except DailyQuotaExhausted:
            print("Daily quota exhausted - batch stopped cleanly; resume tomorrow.")
            return
        if result is None:
            continue
        updates = [
            {
                "range": rowcol_to_a1(row_number, indexes["question_count"] + 1),
                "values": [[result["notunderstand_cnt"]]],
            },
            {
                "range": rowcol_to_a1(row_number, indexes["question_note"] + 1),
                "values": [[result["notunderstand_note"]]],
            },
        ]
        sheet.batch_update(updates, value_input_option="USER_ENTERED")
        patch_markdown(OUTPUT_DIR / f"{audio_path.stem}.md", result)


if __name__ == "__main__":
    main()
