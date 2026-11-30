"""Conservative, non-mutating detection of sensitive-looking source text.

For presentation and model prompts only. This is NOT a comprehensive PII
classifier and must not be treated as a production data-loss-prevention tool.
"""
import re

EMAIL = re.compile(r"(?i)\b[a-z0-9_.+-]+@[a-z0-9-]+(?:\.[a-z]{2,})+\b")
SSN = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
PHONE = re.compile(r"(?<!\w)\+?\d(?:[\s().-]*\d){9,13}(?!\w)")
CARD = re.compile(r"(?<!\d)\d{13,19}(?!\d)")


def has_sensitive_text(value) -> bool:
    if not isinstance(value, str):
        return False
    return any(pattern.search(value) for pattern in (EMAIL, SSN, PHONE, CARD))
