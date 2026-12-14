from collections.abc import Callable
from io import BytesIO
from tempfile import SpooledTemporaryFile

import polars as pl
import pytest
from fastapi import UploadFile

from data_upload_template.scanning import UnsupportedFileTypeError, scan_file

DF = pl.DataFrame({"name": ["Ada", "Bob"], "size": [1, 2]})


def upload(filename: str | None, data: bytes) -> UploadFile:
    """Wraps data like FastAPI does, with the position left at the end."""
    file = SpooledTemporaryFile()
    file.write(data)
    return UploadFile(file, filename=filename)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("extension", "write"),
    [
        ("parquet", DF.write_parquet),
        ("PARQUET", DF.write_parquet),
        ("arrow", DF.write_ipc),
        ("feather", DF.write_ipc),
        ("ndjson", DF.write_ndjson),
        ("jsonl", DF.write_ndjson),
        ("json", DF.write_json),
        ("xlsx", DF.write_excel),
    ],
)
def test_typed_formats(extension: str, write: Callable[[BytesIO], object]) -> None:
    buffer = BytesIO()
    write(buffer)
    lf = scan_file(upload(f"data.{extension}", buffer.getvalue()))
    assert isinstance(lf, pl.LazyFrame)
    assert lf.collect().equals(DF)


@pytest.mark.parametrize(
    ("filename", "text"),
    [
        ("data.csv", "name;size\nGröße;1.234,5\n"),
        ("data.csv", 'name,size\nGröße,"1.234,5"\n'),
        ("data.csv", "name|size\nGröße|1.234,5\n"),
        ("data.csv", "﻿name;size\r\nGröße;1.234,5\r\n"),
        ("data.v2.CSV", "name\tsize\nGröße\t1.234,5\n"),
        ("data.tsv", "name\tsize\nGröße\t1.234,5\n"),
    ],
)
def test_text_formats_stay_text(filename: str, text: str) -> None:
    df = scan_file(upload(filename, text.encode())).collect()
    assert df.to_dict(as_series=False) == {"name": ["Größe"], "size": ["1.234,5"]}


def test_single_column_csv_with_decimal_commas() -> None:
    df = scan_file(upload("data.csv", b"size\n1,5\n")).collect()
    assert df.to_dict(as_series=False) == {"size": ["1,5"]}


@pytest.mark.parametrize("filename", ["data.pdf", "data", "csv", "", None])
def test_unsupported(filename: str | None) -> None:
    with pytest.raises(UnsupportedFileTypeError) as error:
        scan_file(upload(filename, b"a\n1\n"))
    assert error.value.filename == filename
