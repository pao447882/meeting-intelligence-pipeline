"""Fail closed when a publish candidate contains private identifiers or artifacts."""

from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import py_compile
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENCODED_DENYLIST = (
    "YjJ3",
    "QjJX",
    "ZmluZHRlbXA=",
    "ZmluZFRFTVA=",
    "REhVQg==",
    "REh1Yg==",
    "MTVwMFVyZ3ZVT3lLdE15ZnplQmZZdU1QR29tS2o1a2NYYW43Z2hXWGwzT2M=",
    "MXBNalFtbTZqcVJzQ3NfVlR4cXF5VHVGWkhMRDFsY0xENURTWU9BNGN2Zms=",
    "YWR2YW5jZS13YXZlbGV0LTQ5OTEwNS1xMQ==",
    "Z29vZ2xlLXNoZWV0LWFwaUA=",
    "MWl3TzMwN3dqdkxEV2JEaFp1dDJydHVKTTdsVU9Kdm5iUmhTSFFzRjNaTUk=",
    "MVBDaUNpSzZQY0ZqMDNHRWRvVnNaeWxqcGlOc25RTTFidUZIWTNNaU56aEE=",
    "UEtlbm55",
    "4LmA4LiE4LiZ4LiZ4Li14LmI",
    "4Lie4Lij4Li04LiB4LmE4LiX4Lii",
    "V2FvdA==",
    "QjJXXw==",
    "4Lit4Lix4LmI4LiH4LmA4Lib4Liy",
    "MTAwWQ==",
    "RmlsbFJhdGU=",
    "RmlsbHJhdGU=",
    "ZmlsbCByYXRlIOC4leC4gQ==",
)
FORBIDDEN_NAMES = {"credentials.json", ".env", "pipeline_state.json"}
FORBIDDEN_SUFFIXES = {".wav", ".m4a", ".mp3"}
SKIP_PARTS = {".git", "__pycache__", ".pytest_cache", ".venv"}


def repository_files():
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in SKIP_PARTS for part in path.parts):
            continue
        yield path


def check_tree() -> list[str]:
    errors: list[str] = []
    denylist = [base64.b64decode(value).decode("utf-8") for value in ENCODED_DENYLIST]
    for path in repository_files():
        relative = path.relative_to(ROOT)
        if path.name in FORBIDDEN_NAMES or path.suffix.lower() in FORBIDDEN_SUFFIXES:
            errors.append(f"forbidden artifact: {relative}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            errors.append(f"unexpected binary file: {relative}")
            continue
        for pattern in denylist:
            if pattern in text:
                errors.append(f"private pattern found in {relative}: {pattern!r}")
    return errors


def compile_python() -> list[str]:
    errors: list[str] = []
    for path in ROOT.rglob("*.py"):
        if any(part in SKIP_PARTS for part in path.parts):
            continue
        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as error:
            errors.append(str(error))
    return errors


def load_pipeline_module():
    spec = importlib.util.spec_from_file_location("portfolio_pipeline", ROOT / "pipeline.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def parser_tests() -> list[str]:
    errors: list[str] = []
    pipeline = load_pipeline_module()
    mismatch = '''# DA_Work_Metrics
```json
{
  "summary": "synthetic",
  "present_min": 2,
  "notunderstand_cnt": 9,
  "notunderstand_note": "- (0:10) one\n- (0:20) two",
  "error_cnt": 4,
  "error_note": "- (0:30) corrected",
}
```
'''
    parsed = pipeline.parse_da_work_metrics(mismatch)
    if not parsed or parsed["notunderstand_cnt"] != 2 or parsed["error_cnt"] != 1:
        errors.append("parser did not derive counts from bullet lists")

    empty = '''```json
{"summary":"none","present_min":1,"notunderstand_cnt":0,
"notunderstand_note":"","error_cnt":0,"error_note":""}
```'''
    parsed_empty = pipeline.parse_da_work_metrics(empty)
    if not parsed_empty or parsed_empty["notunderstand_cnt"] != 0:
        errors.append("parser failed empty-note response")

    sample = (ROOT / "examples" / "sample_meeting_summary.md").read_text(encoding="utf-8")
    sample_metrics = pipeline.parse_da_work_metrics(sample)
    if not sample_metrics:
        errors.append("synthetic sample did not parse")
    else:
        expected = {
            "present_min": 12.5,
            "notunderstand_cnt": 3,
            "error_cnt": 1,
        }
        for key, value in expected.items():
            if sample_metrics[key] != value:
                errors.append(f"synthetic sample {key} was {sample_metrics[key]!r}, expected {value!r}")

    if pipeline.parse_da_work_metrics("# DA_Work_Metrics\n```json\n{broken}\n```") is not None:
        errors.append("malformed JSON was not rejected")
    return errors


def commit_count() -> int:
    result = subprocess.run(
        [
            "git",
            "-c",
            f"safe.directory={ROOT.as_posix()}",
            "rev-list",
            "--count",
            "HEAD",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return 0
    return int(result.stdout.strip())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--allow-no-commit",
        action="store_true",
        help="require a pristine zero-commit repository during pre-publish review",
    )
    args = parser.parse_args()
    errors = check_tree() + compile_python() + parser_tests()
    commits = commit_count()
    expected = 0 if args.allow_no_commit else 1
    if commits != expected:
        errors.append(f"expected {expected} commit(s), found {commits}")
    if errors:
        print("SANITIZATION FAILED")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"SANITIZATION PASSED: clean tree, parser tests green, {commits} commit(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
