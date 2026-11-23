import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))

from dates import signature_date, sort_key  # noqa: E402


def test_signature_formats():
    assert signature_date("текст\nКоролёв В.А.\nМай 1999 г.") == "1999-05"
    assert signature_date("текст\nКиев 2004.10.31") == "2004-10-31"
    assert signature_date("текст\n15 ноября 2002 г.") == "2002-11-15"


def test_invalid_day_keeps_year_and_month():
    assert signature_date("текст\n31.09.2003 г.") == "2003-09"


def test_signature_found_before_footnotes_but_not_in_bibliography():
    tail = "\n[1]\nДлинная сноска, где упомянут 1985 г., заведомо длиннее шестидесяти символов."
    assert signature_date("текст\nКоролёв В.А.\n1998 г." + tail) == "1998"
    assert signature_date("текст\n71. Зусман А.В. «АРИЗ», 1991г.") is None


def test_partial_dates_sort_mid_period():
    assert sort_key("2003") < sort_key("2003-09") < sort_key("2003-12-01")
