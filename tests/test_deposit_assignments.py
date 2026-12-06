import csv
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def generate(output, per_variant):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.deposit_assignments",
            "--n-per-variant",
            str(per_variant),
            "--output",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_schedule_is_balanced_numbered_and_preserved_on_retry(tmp_path):
    path = tmp_path / "assignment.csv"
    first = generate(path, 12)
    assert first.returncode == 0, first.stderr
    content = path.read_bytes()
    assert hashlib.sha256(content).hexdigest() in first.stdout
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        assert reader.fieldnames == ["slot", "variant"]
    assert [int(row["slot"]) for row in rows] == list(range(1, 25))
    assert sorted(row["variant"] for row in rows) == ["A"] * 12 + ["B"] * 12

    second = generate(path, 6)
    assert second.returncode != 0
    assert path.read_bytes() == content


def test_invalid_size_leaves_no_file(tmp_path):
    path = tmp_path / "assignment.csv"
    result = generate(path, 0)
    assert result.returncode == 2
    assert "от 1 до 10 000" in result.stderr
    assert not path.exists()


def check_issued(assignments, issued, *options):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.deposit_assignments",
            "--assignments",
            str(assignments),
            "--check-issued",
            str(issued),
            *options,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_check_issued_uses_empty_template_and_reports_in_progress_without_writing(tmp_path):
    assignments = tmp_path / "assignments.csv"
    issued = tmp_path / "issued.csv"
    plan = b"slot,variant\n1,B\n2,A\n3,A\n4,B\n"
    assignments.write_bytes(plan)
    template = (ROOT / "docs/deposit-pilot/issued-template.csv").read_bytes()
    issued.write_bytes(template)
    unchecked = check_issued(assignments, issued)
    assert unchecked.returncode == 2 and "--assignment-sha256" in unchecked.stderr
    checksum = hashlib.sha256(plan).hexdigest()
    empty = check_issued(assignments, issued, "--assignment-sha256", checksum)
    assert empty.returncode == 0 and "Следующая позиция по регистру: 1" in empty.stdout

    receipts = template + b"1,assisted,\n2,,1\n3,offline,0\n"
    issued.write_bytes(receipts)
    checked = check_issued(assignments, issued, "--assignment-sha256", checksum)

    assert checked.returncode == 0, checked.stderr
    assert f"SHA-256 {checksum}" in checked.stdout
    assert "A · выдано 2 из 2 · в анализе 1 · пропусков 0 · ответов без группы 1" in checked.stdout
    assert "B · выдано 1 из 2 · в анализе 0 · пропусков 1 · ответов без группы 0" in checked.stdout
    assert "Согласованная контрольная сумма совпала" in checked.stdout
    assert "Следующая позиция по регистру: 4" in checked.stdout
    assert assignments.read_bytes() == plan and issued.read_bytes() == receipts


@pytest.mark.parametrize(
    ("rows", "checksum", "message"),
    [
        ("1,assisted,1\n1,offline,0\n", None, "позиция повторяется"),
        ("2,assisted,1\n", None, "без пропусков позиций"),
        ("1,assisted,1\n", "0" * 64, "отличается от зафиксированного"),
    ],
)
def test_check_issued_rejects_bad_rows_or_changed_plan(tmp_path, rows, checksum, message):
    assignments = tmp_path / "assignments.csv"
    issued = tmp_path / "issued.csv"
    assignments.write_text("slot,variant\n1,A\n2,B\n", encoding="utf-8")
    issued.write_text("slot,segment,decision\n" + rows, encoding="utf-8")
    checksum = checksum or hashlib.sha256(assignments.read_bytes()).hexdigest()
    result = check_issued(assignments, issued, "--assignment-sha256", checksum)
    assert result.returncode == 2
    assert message in result.stderr
    assert not result.stdout
