from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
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


@dataclass(frozen=True, slots=True)
class ScannedFile:
    """A file that was opened successfully.

    Attributes:
        filename: The file's name, or a generated one if it has none.
        frame: The file's contents.
    """

    filename: str
    frame: pl.LazyFrame


@dataclass(frozen=True, slots=True)
class ScanFailure:
    """A file that could not be opened.

    Attributes:
        filename: The file's name, or a generated one if it has none.
        error: Why it could not be opened.
    """

    filename: str
    error: Exception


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


def scan_files(
    files: Iterable[UploadFile], *, max_workers: int | None = None
) -> tuple[list[ScannedFile], list[ScanFailure]]:
    """Opens several uploaded tables in parallel threads.

    A file that cannot be opened does not raise and does not affect the others;
    it is returned as a failure instead. Files are opened as in
    :func:`scan_file`, and their columns are resolved to find broken files early.

    Rows are still only read on ``collect()``, so that can raise for files
    returned as successful, for example if a CSV row has too many fields.

    Args:
        files: The uploaded files.
        max_workers: The most files to open at once. If omitted, Python chooses
            based on the number of processors.

    Returns:
        The opened files and the failures, each in the order given.
    """
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        results = list(executor.map(_try_scan_file, files))
    return (
        [result for result in results if isinstance(result, ScannedFile)],
        [result for result in results if isinstance(result, ScanFailure)],
    )


def _try_scan_file(file: UploadFile) -> ScannedFile | ScanFailure:
    """Opens a file and resolves its columns, returning any error."""
    filename = file.filename or f"unknown_file_{datetime.now(UTC):%Y%m%d_%H%M%S_%f}"
    try:
        frame = scan_file(file)
        frame.collect_schema()
    except Exception as error:
        return ScanFailure(filename, error)
    return ScannedFile(filename, frame)


def _detect_separator(source: BinaryIO) -> str:
    """Returns the separator that occurs most often in a CSV file's first line."""
    header = source.readline()
    source.seek(0)
    return max(";,\t|", key=lambda separator: header.count(separator.encode()))
