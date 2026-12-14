from typing import TypeVar

import dataframely as dy
import polars as pl
from dataframely.filter_result import FilterResult

S = TypeVar("S", bound=dy.Schema)


def validate_against_schema(
    df: pl.DataFrame, schema: type[S], cast: bool = False
) -> FilterResult[S]:
    return schema.filter(df, cast=cast)
