"""Tests for chronological cross-source duplicate detection."""
import pandas as pd
from agent.lead_classifier import LeadClassifier


def _make_row(lead_id, date, time, source, name, phone, course="MBA", msg="What is the fee structure?"):
    return {
        "Lead ID": lead_id,
        "Date": date,
        "Time": time,
        "Source": source,
        "Name": name,
        "Phone": phone,
        "Email": "user@example.com",
        "City": "Pune",
        "Course Interested": course,
        "Message": msg,
    }


def test_cross_source_duplicate_chronological_order():
    # Intentionally unsorted input; L0001 is earlier than L0002
    df = pd.DataFrame(
        [
            _make_row("L0002", "2026-11-17", "09:00", "Meta Lead Form", "Rahul", "9123456789"),
            _make_row("L0001", "2026-11-16", "11:00", "Google Search – Brand", "Rahul Reddy", "+91 91234 56789"),
        ]
    )
    out = LeadClassifier(model_router=None).classify(df)
    by_id = out.set_index("Lead ID")
    assert by_id.loc["L0001", "Label"] == "Valid"
    assert by_id.loc["L0001", "Interest"] == "Warm"
    assert by_id.loc["L0002", "Label"] == "Duplicate"
    assert by_id.loc["L0002", "Interest"] == ""
    assert "L0001" in by_id.loc["L0002", "Classification Reason"]


def test_junk_lead_does_not_cause_later_real_lead_to_become_duplicate():
    df = pd.DataFrame(
        [
            _make_row("L0001", "2026-11-16", "09:00", "Meta Lead Form", "test", "9123456789"),
            _make_row("L0002", "2026-11-16", "10:00", "Meta Lead Form", "Aarav Kulkarni", "9123456789"),
        ]
    )
    out = LeadClassifier(model_router=None).classify(df)
    by_id = out.set_index("Lead ID")
    assert by_id.loc["L0001", "Label"] == "Junk"
    assert by_id.loc["L0002", "Label"] == "Valid"
