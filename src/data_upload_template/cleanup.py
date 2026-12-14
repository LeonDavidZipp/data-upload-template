import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from typing import Literal

import polars as pl
from polars._typing import PolarsDataType, PolarsTemporalType

_LOWER = "a-zß-öø-ÿ"
_UPPER = "A-ZÀ-ÖØ-Þ"
_WORD_BOUNDARY = re.compile(
    rf"(?<=[{_LOWER}0-9])(?=[{_UPPER}])|(?<=[{_UPPER}])(?=[{_UPPER}][{_LOWER}])"
)
_SEPARATORS = re.compile(r"[\W_]+")

type DecimalMark = Literal[",", "."]

# Hyphens, dashes and minus signs that look like "-".
_DASHES = r"[\u2010-\u2015\u2212]"
_BOOLEANS = dict.fromkeys(
    ("true", "t", "yes", "y", "1", "wahr", "w", "ja", "j", "sant"), True
) | dict.fromkeys(
    ("false", "f", "no", "n", "0", "falsch", "nein", "nej", "falskt"), False
)


class ColumnNameError(ValueError):
    """Raised when column names cannot be cleaned into usable, unique names.

    Attributes:
        invalid_columns: The original names that have no letters or digits to
            make a name from.
        clashing_columns: A mapping from each cleaned name shared by several
            columns to their original names.
    """

    def __init__(
        self, invalid_columns: list[str], clashing_columns: dict[str, list[str]]
    ) -> None:
        """Initializes the error.

        Args:
            invalid_columns: The original names that could not be cleaned.
            clashing_columns: The original names that share a cleaned name,
                grouped by that name.
        """
        self.invalid_columns = invalid_columns
        self.clashing_columns = clashing_columns
        super().__init__(
            f"invalid column names: {invalid_columns}, "
            f"clashing column names: {clashing_columns}"
        )


def clean_name(name: str) -> str:
    """Converts a column name to snake case.

    Each run of characters other than letters and digits becomes a single
    underscore, and none are left at the start or end.

    Args:
        name: The name to clean, for example ``"  Size  (kg) "``.

    Returns:
        The cleaned name, for example ``"size_kg"``. Empty if the name has no
        letters or digits.
    """
    name = unicodedata.normalize("NFKC", name)
    name = _WORD_BOUNDARY.sub("_", name)
    return _SEPARATORS.sub("_", name).strip("_").lower()


def clean_column_names[F: (pl.DataFrame, pl.LazyFrame)](df: F) -> F:
    """Converts all column names of a data frame to snake case.

    A lazy frame stays lazy: only its column names are resolved, the data is
    not collected.

    Args:
        df: The eager or lazy data frame whose columns to rename.

    Returns:
        The same kind of frame with cleaned column names and unchanged data.

    Raises:
        ColumnNameError: If a cleaned name is empty or shared by several columns.
    """
    originals: defaultdict[str, list[str]] = defaultdict(list)
    for column in df.collect_schema().names():
        originals[clean_name(column)].append(column)

    invalid = originals.pop("", [])
    clashing = {name: cols for name, cols in originals.items() if len(cols) > 1}
    if invalid or clashing:
        raise ColumnNameError(invalid, clashing)

    return df.rename({cols[0]: name for name, cols in originals.items()})


def str_to_float(
    e: pl.Expr,
    dtype: PolarsDataType = pl.Float32,
    *,
    decimal: DecimalMark = ",",
    strict: bool = True,
) -> pl.Expr:
    """Converts text to decimal numbers, using German notation by default.

    Thousands may be grouped with the other mark, spaces or apostrophes, but
    only in groups of three: ``"1.234,5"`` is 1234.5, while ``"1.5"`` is
    rejected rather than read as 15. Negative numbers may be written as
    ``"-5"``, ``"5-"`` or ``"(5)"``, with any kind of minus sign. Blank text
    becomes null.

    Args:
        e: The text column to convert.
        dtype: The float or decimal type to convert to.
        decimal: The decimal mark the column uses. It cannot be detected:
            ``"1.234"`` is 1234 in German but 1.234 in English notation.
        strict: Whether collecting raises on invalid text. If ``False``, invalid
            text becomes null.

    Returns:
        The converted column.
    """
    fraction = "(?:D[0-9]*)?(?:[eE][+-]?[0-9]+)?"
    return _clean_number(e, decimal, fraction).cast(dtype, strict=strict)


def str_to_int(
    e: pl.Expr,
    dtype: PolarsDataType = pl.Int32,
    *,
    decimal: DecimalMark = ",",
    strict: bool = True,
) -> pl.Expr:
    """Converts text to whole numbers, using German notation by default.

    Accepts the same notation as :func:`str_to_float`. A fraction is allowed
    only if it is zero: ``"5,00"`` is 5, while ``"5,5"`` is rejected.

    Args:
        e: The text column to convert.
        dtype: The integer type to convert to.
        decimal: The decimal mark the column uses.
        strict: Whether collecting raises on invalid text or numbers that do
            not fit the type. If ``False``, they become null.

    Returns:
        The converted column.
    """
    number = _clean_number(e, decimal, "(?:D0*)?")
    return number.str.replace(r"^(-?[0-9]+)\.0*$", "$1").cast(dtype, strict=strict)


def str_to_bool(e: pl.Expr, *, strict: bool = True) -> pl.Expr:
    """Converts text such as ``"ja"`` or ``"FALSE"`` to booleans.

    Understands German, English and Swedish words, their first letters, and 1
    and 0, in any case. Blank text becomes null.

    Args:
        e: The text column to convert.
        strict: Whether collecting raises on other text. If ``False``, other
            text becomes null.

    Returns:
        The converted column.
    """
    text = _clean_text(e).str.to_lowercase()
    if strict:
        return text.replace_strict(_BOOLEANS, return_dtype=pl.Boolean)
    return text.replace_strict(_BOOLEANS, default=None, return_dtype=pl.Boolean)


def str_to_date(
    e: pl.Expr,
    formats: Sequence[str] = ("%d.%m.%Y", "%Y-%m-%d"),
    *,
    strict: bool = True,
    allow_small_years: bool = False,
) -> pl.Expr:
    """Converts text to dates, by default ``"31.12.2026"`` or ``"2026-12-31"``.

    Blank text becomes null. Slashes are not accepted by default, because
    ``"01/02/2026"`` can be in January or February, and neither are two-digit
    years. Pass the matching format to allow them.

    Args:
        e: The text column to convert.
        formats: The formats to try in order, in strftime notation.
        strict: Whether collecting raises on text that fits no format. If
            ``False``, such text becomes null.
        allow_small_years: Whether to accept years before 1000. By default they
            are treated as invalid, because ``"01.02.24"`` would be read as the
            year 24 rather than 2024.

    Returns:
        The converted column.
    """
    return _str_to_temporal(e, pl.Date(), formats, strict, allow_small_years)


_FORMATS = (
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%Y-%m-%d %H:%M:%S%.f",
    "%Y-%m-%dT%H:%M:%S%.f",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d",
)


def str_to_datetime(
    e: pl.Expr,
    formats: Sequence[str] = _FORMATS,
    *,
    strict: bool = True,
    allow_small_years: bool = False,
) -> pl.Expr:
    """Converts text to datetimes, by default in German or ISO notation.

    A date without a time becomes midnight, and blank text becomes null. The
    result has no time zone; set one with ``.dt.replace_time_zone(...)``.

    Args:
        e: The text column to convert.
        formats: The formats to try in order, in strftime notation.
        strict: Whether collecting raises on text that fits no format. If
            ``False``, such text becomes null.
        allow_small_years: Whether to accept years before 1000. By default they
            are treated as invalid, because ``"01.02.24"`` would be read as the
            year 24 rather than 2024.

    Returns:
        The converted column.
    """
    return _str_to_temporal(e, pl.Datetime(), formats, strict, allow_small_years)


def _clean_text(e: pl.Expr) -> pl.Expr:
    """Trims text, unifies lookalike characters and turns blanks into null."""
    text = (
        e.str.normalize("NFKC")
        .str.strip_chars()
        .str.replace_all(_DASHES, "-")
        .str.replace_all("[’‘´`]", "'")
    )
    return pl.when(text != pl.lit("")).then(text).otherwise(None)


def _clean_number(e: pl.Expr, decimal: DecimalMark, fraction: str) -> pl.Expr:
    """Rewrites number text such as ``"1.234,50-"`` as ``"-1234.50"``.

    Text that is not a valid number gets a note appended, so that casting it
    fails with a helpful message instead of producing a wrong number.

    Args:
        e: The text to rewrite.
        decimal: The decimal mark the text uses.
        fraction: A pattern for what may follow the integer part, in which
            ``D`` stands for the decimal mark.
    """
    mark = re.escape(decimal)
    thousands = "." if decimal == "," else ","
    separators = (re.escape(thousands), " ", "'")
    groups = "|".join(rf"(?:{sep}[0-9]{{3}})+" for sep in separators)
    number = rf"(?:[0-9]+|[0-9]{{1,3}}(?:{groups}))" + fraction.replace("D", mark)
    valid = rf"^(?:[+-]? ?{number}|{number} ?-|\({number}\))$"

    text = _clean_text(e)
    negative = text.str.contains(r"^-|-$|^\(")
    digits = (
        text.str.strip_chars("+-() ")
        .str.replace_all(rf"[{re.escape(thousands)} ']", "")
        .str.replace(decimal, ".", literal=True)
    )
    return (
        pl.when(text.str.contains(valid))
        .then(pl.when(negative).then(pl.lit("-") + digits).otherwise(digits))
        .otherwise(text + pl.lit(f" (expected decimal mark '{decimal}')"))
    )


def _str_to_temporal(
    e: pl.Expr,
    dtype: PolarsTemporalType,
    formats: Sequence[str],
    strict: bool,
    allow_small_years: bool,
) -> pl.Expr:
    """Parses text with the first format that fits it."""
    text = _clean_text(e)
    attempts = [text.str.strptime(dtype, format, strict=False) for format in formats]
    if not allow_small_years:
        # "%Y" also accepts two digits and reads "01.02.24" as the year 24.
        attempts = [pl.when(a.dt.year() >= 1000).then(a) for a in attempts]
    parsed = pl.coalesce(attempts)
    if not strict:
        return parsed
    rejected = pl.when(parsed.is_null()).then(
        text + pl.lit(f" (expected one of {list(formats)})")
    )
    return pl.coalesce(parsed, rejected.str.strptime(dtype, formats[0], strict=True))
