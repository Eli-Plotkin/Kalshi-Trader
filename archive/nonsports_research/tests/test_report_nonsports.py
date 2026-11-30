"""Tests for report_nonsports: completeness detection, headline logic, table rendering."""

from __future__ import annotations

import pandas as pd

from report_nonsports import (
    build_report,
    completed_series,
    headline,
    md_table,
    missing_series,
    summary_line,
)

LOG = """\
== KXHIGHNY (weather) since=all stride=1
  KXHIGHNY: 500/900 markets, 3000 rows, 0 failed
  KXHIGHNY: done. 5400 rows written, 0 markets failed (re-run to retry)
== KXHIGHCHI (weather) since=all stride=1
  KXHIGHCHI: 500/900 markets, 3000 rows, 0 failed
"""


def res(nominated=0, passed=0, tested=10):
    verdict = pd.DataFrame({
        "family": ["weather"] * nominated,
        "holdout_pass": [True] * passed + [False] * (nominated - passed),
    })
    return {"train": pd.DataFrame({"x": range(tested)}),
            "nominated": pd.DataFrame({"x": range(nominated)}), "verdict": verdict}


def test_completed_series_reads_only_done_lines():
    assert completed_series(LOG) == {"KXHIGHNY"}


def test_missing_series_flags_unfinished_and_never_started():
    assert missing_series(LOG, ["KXHIGHNY", "KXHIGHCHI", "KXINX"]) == ["KXHIGHCHI", "KXINX"]
    assert missing_series("", ["KXHIGHNY"]) == ["KXHIGHNY"]


def test_headline_edge_when_a_nominated_cell_passes_holdout():
    status, text = headline(res(nominated=3, passed=1))
    assert status == "EDGE" and "1 of 10" in text and "weather" in text


def test_headline_no_edge_when_nominees_fail_holdout():
    status, text = headline(res(nominated=3, passed=0))
    assert status == "NO_EDGE" and "none held up" in text


def test_headline_no_edge_when_nothing_nominated():
    status, text = headline(res(nominated=0))
    assert status == "NO_EDGE" and "None of 10" in text


def test_headline_no_data():
    assert headline(None)[0] == "NO_DATA"


def test_summary_line_marks_incomplete_and_stays_short():
    line = summary_line("NO_EDGE", "x" * 400, ["KXINX", "KXWTI"])
    assert "INCOMPLETE DATA (2 series missing)" in line
    assert len(line) <= 190


def test_report_leads_with_incomplete_banner():
    text = build_report(None, ["KXINX"], "2026-11-06")
    assert text.index("INCOMPLETE DATA") < text.index("## Bottom line")
    assert "NO_DATA" in text


def test_md_table_renders_header_floats_and_empty():
    df = pd.DataFrame({"a": [1], "b": [0.12345]})
    out = md_table(df)
    assert out.splitlines()[0] == "| a | b |"
    assert "0.123" in out
    assert md_table(pd.DataFrame()) == "_none_"
