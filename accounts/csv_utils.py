"""Spreadsheet-safe CSV cells.

Excel/Sheets run a cell that starts with = + - @ as a formula. Text typed by staff or by strangers (product names,
supplier names, failed sign-in usernames) must never do that, so such text gets a leading apostrophe. Numbers,
plain "-" placeholders and ordinary negative numbers are left alone.
"""


def safe_cell(value):
    if not isinstance(value, str):
        return value
    first = value[:1]
    if first in ("=", "+", "@", "\t", "\r"):
        return "'" + value
    if first == "-" and len(value) > 1:
        try:
            float(value.replace(",", ""))
            return value                       # an ordinary negative number
        except ValueError:
            return "'" + value
    return value


def safe_row(values):
    return [safe_cell(v) for v in values]
