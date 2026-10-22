from datetime import date

from dates import add_months, age_in_years


def test_add_months_clamps_to_month_end():
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)


def test_age_on_birthday():
    assert age_in_years(date(1990, 6, 15), date(2020, 6, 15)) == 30


def test_age_day_before_birthday_across_leap_years():
    assert age_in_years(date(2000, 2, 29), date(2024, 2, 28)) == 23
