import re
import string
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import polars as pl
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from polars.exceptions import InvalidOperationError

from data_upload_template.cleanup import (
    ColumnNameError,
    clean_column_names,
    clean_name,
    str_to_bool,
    str_to_date,
    str_to_datetime,
    str_to_float,
    str_to_int,
)

# --- clean_name -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("  First  Name ", "first_name"),
        ("\t\n first \t\n name ", "first_name"),
        ("firstName", "first_name"),
        ("FirstName", "first_name"),
        ("HTTPStatus Code", "http_status_code"),
        ("customer ID", "customer_id"),
        ("order2Date", "order2_date"),
        ("first-name", "first_name"),
        ("first _ name", "first_name"),
        ("first_name", "first_name"),
        ("_id", "id"),
        ("Size (kg)", "size_kg"),
        ("Growth %", "growth"),
        ("Größe", "größe"),
        ("Gro\u0308ße", "größe"),
        ("storlekÅr", "storlek_år"),
        ("nivåMax", "nivå_max"),
        ("a\u2212b", "a_b"),
        ("a \u2013 b", "a_b"),
        ("   ", ""),
    ],
)
def test_clean_name(name: str, expected: str) -> None:
    assert clean_name(name) == expected
    assert clean_name(expected) == expected


@given(st.text())
@example("aİb")
def test_clean_name_rules(name: str) -> None:
    cleaned = clean_name(name)
    assert re.fullmatch(r"(?:[^\W_]+(?:_[^\W_]+)*)?", cleaned)
    assert cleaned == cleaned.lower()
    assert clean_name(cleaned) == cleaned


# --- clean_column_names ---------------------------------------------------------------


def test_clean_column_names() -> None:
    df = pl.DataFrame({" First Name ": ["Ada"], "Size (kg)": [1]})
    assert clean_column_names(df).to_dict(as_series=False) == {
        "first_name": ["Ada"],
        "size_kg": [1],
    }


@pytest.mark.parametrize(
    ("columns", "invalid", "clashing"),
    [
        (["name", " % ", "#"], [" % ", "#"], {}),
        (
            ["First Name", "age", "firstName"],
            [],
            {"first_name": ["First Name", "firstName"]},
        ),
        (["%", "Age", "age"], ["%"], {"age": ["Age", "age"]}),
    ],
)
def test_clean_column_names_rejects(
    columns: list[str], invalid: list[str], clashing: dict[str, list[str]]
) -> None:
    with pytest.raises(ColumnNameError) as error:
        clean_column_names(pl.DataFrame({column: [1] for column in columns}))
    assert error.value.invalid_columns == invalid
    assert error.value.clashing_columns == clashing


def test_clean_column_names_keeps_lazy_frames_lazy() -> None:
    lf = clean_column_names(pl.LazyFrame({" First Name ": ["Ada"]}))
    assert isinstance(lf, pl.LazyFrame)
    assert lf.collect().to_dict(as_series=False) == {"first_name": ["Ada"]}


# --- str_to_* helpers -----------------------------------------------------------------


type Convert = Callable[..., pl.Expr]


def convert(function: Convert, text: str | None, *args: Any, **kwargs: Any) -> Any:
    df = pl.DataFrame({"a": [text]}, schema={"a": pl.String})
    return df.select(function(pl.col("a"), *args, **kwargs)).item()


_THOUSANDS = {",": [".", " ", " ", " ", "'", "’"], ".": [",", " ", "'"]}
_NEGATIVE = ["-{}", "−{}", "–{}", "- {}", "{}-", "({})"]


def convert_all(
    function: Callable[..., pl.Expr], texts: list[str], **kwargs: Any
) -> list[Any]:
    """Converts several texts at once, which is faster for generated inputs."""
    df = pl.DataFrame({"a": texts}, schema={"a": pl.String})
    return df.select(function(pl.col("a"), **kwargs)).to_series().to_list()


@st.composite
def written_numbers(
    draw: st.DrawFn, decimal: str, whole: bool, unambiguous: bool = False
) -> tuple[str, Decimal]:
    """Draws a number and one of the ways people write it.

    Args:
        draw: Draws values from strategies.
        decimal: The decimal mark to write the number with.
        whole: Whether the number must be whole; its fraction is then zeros.
        unambiguous: Whether the text must also be impossible to read with the
            other decimal mark, as "1.5" is in German but "1.234" is not.
    """
    integer = draw(
        st.one_of(st.just(0), st.integers(1, 999), st.integers(1000, 10**15))
    )
    sizes = [1, 2, 4] if unambiguous else [0, 1, 2, 4]
    if whole:
        fraction = "0" * draw(st.sampled_from(sizes))
    else:
        size = draw(st.integers(int(unambiguous), 6))
        fraction = draw(st.text(string.digits, min_size=size, max_size=size))

    text = str(integer)
    grouped = integer >= 1000 and draw(st.booleans())
    if grouped:
        separator = draw(st.sampled_from(_THOUSANDS[decimal]))
        text = f"{integer:,}".replace(",", separator)
    if unambiguous and len(fraction) == 3 and integer > 0 and not grouped:
        fraction += draw(st.text(string.digits, min_size=1, max_size=3))
    if fraction:
        text += decimal + fraction

    value = Decimal(f"{integer}.{fraction or 0}")
    if draw(st.booleans()):
        text = draw(st.sampled_from(_NEGATIVE)).format(text)
        value = -value
    elif draw(st.booleans()):
        text = "+" + text
    if draw(st.booleans()):
        text = f"  {text}\t"
    return text, value


# --- str_to_float ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,5", 1.5),
        ("1234,5", 1234.5),
        ("1.234,5", 1234.5),
        ("1.234.567,25", 1234567.25),
        ("1.234", 1234.0),
        ("1 234,5", 1234.5),
        ("1 234,5", 1234.5),
        ("1 234,5", 1234.5),
        ("1'234,5", 1234.5),
        ("1’234,5", 1234.5),
        ("-1,5", -1.5),
        ("−1,5", -1.5),
        ("–1,5", -1.5),
        ("- 1,5", -1.5),
        ("1,5-", -1.5),
        ("(1,5)", -1.5),
        ("+1,5", 1.5),
        ("1,5E-03", 0.0015),
        ("  1,5\t", 1.5),
        ("0", 0.0),
        ("5,", 5.0),
        # Only valid with the other decimal mark
        ("1.5", 1.5),
        ("-1.50", -1.5),
        ("0.123", 0.123),
        ("1234.567", 1234.567),
        ("1,234.5", 1234.5),
        ("1,234,567", 1234567.0),
        ("", None),
        ("", None),
        ("  ", None),
        (None, None),
    ],
)
def test_german_float(text: str | None, expected: float | None) -> None:
    assert convert(str_to_float, text, pl.Float64) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.5", 1.5),
        ("1.234", 1.234),
        ("1,234.5", 1234.5),
        ("1,234", 1234.0),
        ("1'234.5", 1234.5),
        ("1,5", 1.5),
        ("1.234,5", 1234.5),
    ],
)
def test_english_float(text: str, expected: float) -> None:
    assert convert(str_to_float, text, pl.Float64, decimal=".") == expected


@given(
    st.sampled_from([",", "."]).flatmap(
        lambda decimal: st.tuples(
            st.just(decimal),
            st.lists(written_numbers(decimal, whole=False), max_size=20),
        )
    )
)
def test_float_round_trip(case: tuple[str, list[tuple[str, Decimal]]]) -> None:
    decimal, numbers = case
    texts = [text for text, _ in numbers]
    parsed = convert_all(str_to_float, texts, dtype=pl.Float64, decimal=decimal)
    assert parsed == [float(value) for _, value in numbers], texts


@given(
    st.sampled_from([",", "."]).flatmap(
        lambda decimal: st.tuples(
            st.just(decimal),
            st.lists(
                written_numbers(decimal, whole=False, unambiguous=True), max_size=20
            ),
        )
    )
)
def test_float_in_the_other_notation(
    case: tuple[str, list[tuple[str, Decimal]]],
) -> None:
    written_with, numbers = case
    texts = [text for text, _ in numbers]
    other = "." if written_with == "," else ","
    parsed = convert_all(str_to_float, texts, dtype=pl.Float64, decimal=other)
    assert parsed == [float(value) for _, value in numbers], texts


# --- str_to_int -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.234", 1234),
        ("1,234", 1234),
        ("5,00", 5),
        ("5.00", 5),
        ("0,000", 0),
        ("100", 100),
        ("-1.000,0", -1000),
        ("", None),
    ],
)
def test_int(text: str, expected: int | None) -> None:
    assert convert(str_to_int, text) == expected


@given(
    st.sampled_from([",", "."]).flatmap(
        lambda decimal: st.tuples(
            st.just(decimal),
            st.lists(written_numbers(decimal, whole=True), max_size=20),
        )
    )
)
def test_int_round_trip(case: tuple[str, list[tuple[str, Decimal]]]) -> None:
    decimal, numbers = case
    texts = [text for text, _ in numbers]
    parsed = convert_all(str_to_int, texts, dtype=pl.Int64, decimal=decimal)
    assert parsed == [int(value) for _, value in numbers], texts


# --- str_to_bool ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (" Ja ", True),
        ("WAHR", True),
        ("1", True),
        ("nein", False),
        ("", None),
        ("0", False),
        ("true", True),
        ("True", True),
        ("false", False),
        ("False", False),
    ],
)
def test_bool(text: str, expected: bool | None) -> None:
    assert convert(str_to_bool, text) is expected


# --- str_to_date and str_to_datetime --------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("01.02.2026", date(2026, 2, 1)),
        ("1.2.2026", date(2026, 2, 1)),
        ("01.02.24", date(2024, 2, 1)),
        ("01/02/2026", date(2026, 2, 1)),
        ("01/02/24", date(2024, 2, 1)),
        ("01.02.69", date(2069, 2, 1)),
        ("01.02.70", date(1970, 2, 1)),
        ("2026-02-01", date(2026, 2, 1)),
        ("2026–02–01", date(2026, 2, 1)),
        ("", None),
    ],
)
def test_date(text: str, expected: date | None) -> None:
    assert convert(str_to_date, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("01.02.2026 13:45", datetime(2026, 2, 1, 13, 45)),
        ("01.02.2026 13:45:10", datetime(2026, 2, 1, 13, 45, 10)),
        ("2026-02-01T13:45:10.5", datetime(2026, 2, 1, 13, 45, 10, 500000)),
        ("01.02.2026", datetime(2026, 2, 1)),
        ("01.02.24 13:45", datetime(2024, 2, 1, 13, 45)),
        ("01/02/2026 13:45", datetime(2026, 2, 1, 13, 45)),
        ("01.02.2013 13:45", datetime(2013, 2, 1, 13, 45)),
    ],
)
def test_datetime(text: str, expected: datetime) -> None:
    assert convert(str_to_datetime, text) == expected


def test_small_years() -> None:
    allowed = {"allow_small_years": True}
    assert convert(str_to_date, "01.02.0800", **allowed) == date(800, 2, 1)
    assert convert(str_to_date, "01.02.24", **allowed) == date(24, 2, 1)
    assert convert(str_to_datetime, "01.02.0800 13:45", **allowed) == datetime(
        800, 2, 1, 13, 45
    )
    with pytest.raises(InvalidOperationError):
        convert(str_to_date, "01.02.0800")


def test_us_dates() -> None:
    assert convert(str_to_date, "01/02/2026", ["%m/%d/%Y"]) == date(2026, 1, 2)


_FORMATS = ["%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d"]
_TWO_DIGIT_FORMATS = ["%d.%m.%y", "%d/%m/%y"]


@given(
    st.lists(
        st.one_of(
            st.tuples(st.dates(date(1000, 1, 1)), st.sampled_from(_FORMATS)),
            st.tuples(
                st.dates(date(1970, 1, 1), date(2069, 12, 31)),
                st.sampled_from(_TWO_DIGIT_FORMATS),
            ),
        ),
        max_size=20,
    )
)
def test_date_round_trip(dates: list[tuple[date, str]]) -> None:
    texts = [day.strftime(format) for day, format in dates]
    assert convert_all(str_to_date, texts) == [day for day, _ in dates], texts


# --- invalid text in every str_to_* function ------------------------------------------


@pytest.mark.parametrize(
    ("function", "text"),
    [
        (str_to_float, "1.23.456"),
        (str_to_float, "1 2"),
        (str_to_float, "12 %"),
        (str_to_float, "abc"),
        (str_to_float, "-"),
        (str_to_float, "-5-"),
        (str_to_int, "5,5"),
        (str_to_int, "5,000"),
        (str_to_int, "3000000000"),
        (str_to_bool, "vielleicht"),
        (str_to_date, "31.02.2026"),
        (str_to_date, "01/13/2026"),
    ],
)
def test_invalid_text(function: Convert, text: str) -> None:
    with pytest.raises(InvalidOperationError):
        convert(function, text)
    assert convert(function, text, strict=False) is None
