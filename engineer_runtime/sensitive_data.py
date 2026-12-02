"""Conservative, non-mutating detection of sensitive-looking source text.

For presentation and model prompts only. This is NOT a comprehensive PII
classifier and must not be treated as a production data-loss-prevention tool.

Known boundary: matching applies to text only. Digits stored as a number
(a phone number loaded into an int64 column) are not matched here, so a
column whose name carries no signal is not redacted in previews, while the
same digits written as text are. Widening this to numeric cells would redact
any column holding 13-19 digit values, which covers ordinary large
identifiers and would empty the previews people use to check their own data.
The narrower risk is accepted because the paths that leave the session are
closed independently: cleaning_planner_agent sends no values to a model at
all, and column name protection in cleaning_policy.is_identifier covers
plainly named contact fields whatever their dtype.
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
