from pathlib import PurePath
from typing import BinaryIO

import polars as pl
from fastapi import UploadFile


class UnsupportedFileTypeError(ValueError):
    """Raised when a file's extension is not one that can be read.

    Attributes:
        filename: The file's name, or ``None`` if it was uploaded without one.
    """

    def __init__(self, filename: str | None) -> None:
        """Initializes the error.

        Args:
            filename: The file's name, or ``None`` if it has none.
        """
        self.filename = filename
        super().__init__(f"unsupported file type: {filename}")


def scan_file(file: UploadFile) -> pl.LazyFrame:
    """Opens an uploaded table, choosing the reader by the file's extension.

    CSV and TSV columns are all read as text, because guessing their types would
    misread German numbers such as ``"1.234"``. Convert them with the
    ``str_to_*`` functions. The other formats keep the types they store.

    Excel and JSON files are read into memory right away, and only the first
    sheet of an Excel file is read. Everything else is read on ``collect()``,
    which must happen before the upload is closed at the end of the request.

    Args:
        file: The uploaded file.

    Returns:
        The file's contents as a lazy frame.

    Raises:
        UnsupportedFileTypeError: If the extension is missing or not supported.
    """
    source = file.file
    source.seek(0)
    match PurePath(file.filename or "").suffix.lower():
        case ".csv":
            separator = _detect_separator(source)
            return pl.scan_csv(source, separator=separator, infer_schema=False)
        case ".tsv":
            return pl.scan_csv(source, separator="\t", infer_schema=False)
        case ".parquet":
            return pl.scan_parquet(source)
        case ".arrow" | ".feather" | ".ipc":
            return pl.scan_ipc(source)
        case ".ndjson" | ".jsonl":
            return pl.scan_ndjson(source)
        case ".json":
            return pl.read_json(source.read()).lazy()
        case ".xlsx" | ".xls":
            return pl.read_excel(source.read()).lazy()
        case _:
            raise UnsupportedFileTypeError(file.filename)


# def scan_files()


def _detect_separator(source: BinaryIO) -> str:
    """Returns the separator that occurs most often in a CSV file's first line."""
    header = source.readline()
    source.seek(0)
    return max(";,\t|", key=lambda separator: header.count(separator.encode()))
