"""Tests for phone cleaning, Indian mobile validation, and dummy number rejection."""
import pytest
from agent.lead_classifier import clean_phone, is_dummy_phone, is_valid_indian_mobile


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("+918066556845", "8066556845"),
        ("+91 66598 61628", "6659861628"),
        ("+91-7852243703", "7852243703"),
        ("60923 43482", "6092343482"),
        ("12345 67890", "1234567890"),
        ("98765", "98765"),
        (None, ""),
    ],
)
def test_clean_phone_only_strips_allowed_tokens(raw, expected):
    assert clean_phone(raw) == expected


def test_clean_phone_does_not_strip_arbitrary_characters():
    cleaned = clean_phone("abc9876543210")
    assert cleaned == "abc9876543210"
    assert not is_valid_indian_mobile(cleaned)


@pytest.mark.parametrize(
    "phone,valid",
    [
        ("9876543211", True),
        ("6000000001", True),
        ("7123456789", True),
        ("8123456789", True),
        ("5551234567", False),
        ("1234567890", False),
        ("0000000000", False),
        ("98765", False),
        ("98765432101", False),
    ],
)
def test_indian_mobile_format(phone, valid):
    assert is_valid_indian_mobile(phone) is valid


@pytest.mark.parametrize(
    "phone,dummy",
    [
        ("9999999999", True),
        ("9876543210", True),
        ("8888888888", True),
        ("7777777777", True),
        ("9823456789", False),
    ],
)
def test_dummy_phone_detection(phone, dummy):
    assert is_dummy_phone(phone) is dummy
