"""
Utility to normalize numeric values extracted from papers (ranges,
uncertainty notation, inequality notation, etc.) into a single float.
"""

import re

RANGE_RX = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:[.,]\d+)?)\s*(?:nm)?\s*$", re.I)

def parse_range(value):
    """'98-110', '98 – 110 nm', '98 to 110' -> (98.0, 110.0); anything else -> None."""
    if not isinstance(value, str):
        return None
    m = RANGE_RX.match(value)
    return (float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", "."))) if m else None

def normalize_numeric_value(value):
    """
    Normalize numeric values extracted from papers.

    Rules:
    - "10-15"      -> 12.5
    - "-15±0.1"    -> -15.0
    - "15 ± 0.2"   -> 15.0
    - "4<"         -> 4.000001
    - "<4"         -> 3.999999
    - "3>"         -> 2.999999
    - ">3"         -> 3.000001
    - "15"         -> 15.0

    Returns float or the original value if it cannot be parsed.
    """

    if value is None:
        return None

    if isinstance(value, (int, float)):
        return float(value)

    s = (
    str(value)
    .strip()
    .replace(",", ".")
    .replace("–", "-")
    .replace("—", "-")
    .replace("−", "-")
)

    # Remove trailing units/symbols
    s = re.sub(r"[%a-zA-Zµμ³²/]+$", "", s).strip()
    print(f"Normalizing numeric value: {value} -> {s}")
    # ± uncertainty
    if "±" in s:
        s = s.split("±")[0].strip()

    # Range: 10-15
    # (avoid negative numbers)
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)", s)
    if m:
        a = float(m.group(1))
        b = float(m.group(2))
        return (a + b) / 2
    
    # >3
    m = re.fullmatch(r">\s*(-?\d+(?:\.\d+)?)", s)
    if m:
        return float(m.group(1)) + 1e-6

    # <3
    m = re.fullmatch(r"<\s*(-?\d+(?:\.\d+)?)", s)
    if m:
        return float(m.group(1)) - 1e-6

    # 3>
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*>", s)
    if m:
        return float(m.group(1)) - 1e-6

    # 3<
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*<", s)
    if m:
        return float(m.group(1)) + 1e-6


    # Plain number
    try:
        return float(s)
    except ValueError:
        return value
