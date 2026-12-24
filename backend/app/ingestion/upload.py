"""Synchronous upload validation and storage (spec 6.2).

Files are streamed to UPLOAD_DIR/<dataset_uuid>/ while size limits, the XLSX signature and
UTF-8 decoding are checked. Headers identify each logical file. The dataset, its files and
a queued ingestion job are then inserted in ONE transaction. On any failure the stored
files are removed and nothing is committed.
"""

import asyncio
import codecs
import hashlib
import json
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.api.errors import ApiError
from app.config import get_settings
from app.db import app_engine
from app.ingestion import profile_olist, profile_sales
from app.ingestion.files import XLSX_SIGNATURE, file_kind, read_header
from app.ingestion.load_sales import LOGICAL_TABLE as SALES_TABLE
from app.ingestion.profile_sales import ImportOptions, SalesFileError

CHUNK = 1024 * 1024


@dataclass
class StoredFile:
    original_filename: str
    kind: str
    path: Path
    sha256: str
    size_bytes: int
    logical_table: str | None = None


async def _store(
    upload: UploadFile, target: Path, index: int, total_so_far: int, *, utf8_only: bool = True
) -> StoredFile:
    settings = get_settings()
    filename = upload.filename or f"file{index}"
    kind = file_kind(filename)
    if kind is None:
        raise ApiError(400, "only .csv and .xlsx files are accepted", {"file": filename})

    path = target / f"upload_{index}.{kind}"
    digest = hashlib.sha256()
    decoder = (
        codecs.getincrementaldecoder("utf-8")("strict") if kind == "csv" and utf8_only else None
    )
    size = 0
    first_bytes = b""
    with path.open("wb") as out:
        while chunk := await upload.read(CHUNK):
            size += len(chunk)
            if size > settings.upload_max_file_bytes:
                raise ApiError(
                    413,
                    "file too large",
                    {"file": filename, "max_bytes": settings.upload_max_file_bytes},
                )
            if total_so_far + size > settings.upload_max_total_bytes:
                raise ApiError(
                    413,
                    "upload too large",
                    {"max_total_bytes": settings.upload_max_total_bytes},
                )
            if len(first_bytes) < 4:
                first_bytes += chunk[: 4 - len(first_bytes)]
            if decoder is not None:
                try:
                    decoder.decode(chunk)
                except UnicodeDecodeError as exc:
                    raise ApiError(400, "CSV is not valid UTF-8", {"file": filename}) from exc
            digest.update(chunk)
            out.write(chunk)
    if decoder is not None:
        try:
            decoder.decode(b"", final=True)
        except UnicodeDecodeError as exc:
            raise ApiError(400, "CSV is not valid UTF-8", {"file": filename}) from exc
    if size == 0:
        raise ApiError(400, "file is empty", {"file": filename})
    if kind == "xlsx" and first_bytes != XLSX_SIGNATURE:
        raise ApiError(400, "file is not a valid .xlsx (ZIP) file", {"file": filename})
    return StoredFile(filename, kind, path, digest.hexdigest(), size)


def _identify(stored: list[StoredFile]) -> None:
    """Assign a logical table to each file; 422 listing everything wrong or missing."""
    problems: list[dict] = []
    seen: dict[str, str] = {}
    for f in stored:
        try:
            header = read_header(f.path, f.kind)
        except Exception as exc:  # unreadable spreadsheet or CSV
            raise ApiError(400, "file could not be read", {"file": f.original_filename}) from exc
        result = profile_olist.identify(header)
        if result.not_used:
            problems.append(
                {
                    "file": f.original_filename,
                    "problem": f"not used by olist_v1 ({result.not_used})",
                }
            )
        elif result.logical_file is None and result.best_guess is not None:
            problems.append(
                {
                    "file": f.original_filename,
                    "problem": "missing columns",
                    "logical_table": result.best_guess.logical_table,
                    "missing_columns": list(result.missing_columns),
                }
            )
        elif result.logical_file is None:
            problems.append({"file": f.original_filename, "problem": "unrecognised header"})
        else:
            table = result.logical_file.logical_table
            if table in seen:
                problems.append(
                    {
                        "file": f.original_filename,
                        "problem": f"duplicate {table} file (also {seen[table]})",
                    }
                )
            seen[table] = f.original_filename
            f.logical_table = table

    missing_files = [
        {"logical_table": lf.logical_table, "expected_like": lf.example_filename}
        for lf in profile_olist.FILES
        if lf.logical_table not in seen
        and not any(p.get("logical_table") == lf.logical_table for p in problems)
    ]
    if problems or missing_files:
        raise ApiError(
            422,
            "the upload does not match the olist_v1 profile",
            {"file_problems": problems, "missing_files": missing_files},
        )


def insert_records(
    owner_user_id: int,
    name: str,
    profile: str,
    dataset_uuid: str,
    stored: list[StoredFile],
    *,
    currency: str = "BRL",
    import_options: dict | None = None,
) -> tuple[int, int]:
    """Insert the dataset, its files and a queued job in one transaction."""
    try:
        with app_engine().begin() as conn:
            dataset_id = conn.execute(
                text(
                    "INSERT INTO meta.datasets (owner_user_id, name, source_profile, status, "
                    "currency, import_options) VALUES (:owner, :name, :profile, 'uploaded', "
                    ":currency, CAST(:options AS jsonb)) RETURNING dataset_id"
                ),
                {
                    "owner": owner_user_id,
                    "name": name,
                    "profile": profile,
                    "currency": currency,
                    "options": json.dumps(import_options) if import_options else None,
                },
            ).scalar_one()
            for f in stored:
                conn.execute(
                    text(
                        "INSERT INTO meta.dataset_files (dataset_id, logical_table, "
                        "original_filename, storage_path, sha256, size_bytes) "
                        "VALUES (:ds, :lt, :orig, :path, :sha, :size)"
                    ),
                    {
                        "ds": dataset_id,
                        "lt": f.logical_table,
                        "orig": f.original_filename,
                        "path": f"{dataset_uuid}/{f.path.name}",
                        "sha": f.sha256,
                        "size": f.size_bytes,
                    },
                )
            job_id = conn.execute(
                text(
                    "INSERT INTO meta.ingestion_jobs (dataset_id, status) "
                    "VALUES (:ds, 'queued') RETURNING job_id"
                ),
                {"ds": dataset_id},
            ).scalar_one()
    except IntegrityError as exc:
        if "uq_datasets_owner_name" in str(exc.orig):
            raise ApiError(409, "a dataset with this name already exists", {"name": name}) from exc
        raise
    return dataset_id, job_id


def _options(mapping: str) -> ImportOptions:
    try:
        return ImportOptions.model_validate_json(mapping)
    except ValidationError as exc:
        details = [{"field": ".".join(map(str, e["loc"])), "problem": e["msg"]}
                   for e in exc.errors()]  # fmt: skip
        raise ApiError(422, "the column mapping is not valid", {"errors": details}) from exc


def _check(f: StoredFile, options: ImportOptions) -> dict[str, Any]:
    lines = profile_sales.read_lines(f.path, f.kind, options, "preview")
    return profile_sales.check(lines, get_settings().sales_max_bad_row_rate)


def _preview(f: StoredFile, options: ImportOptions | None, sheet: str | None) -> dict[str, Any]:
    table = profile_sales.open_table(f.path, f.kind, options.sheet if options else sheet)
    notes: list[str] = []
    if options is None:
        options, notes = profile_sales.suggest(table)
    problems = profile_sales.mapping_problems(options, table.columns)
    return {
        "file": f.original_filename,
        "sheets": table.sheets,
        "columns": [
            {"name": name, "samples": list(dict.fromkeys(values))[:3]}
            for name, values in zip(table.columns, table.samples, strict=True)
        ],
        "mapping": options.model_dump(),
        "currency": profile_sales.guess_currency(table),
        "notes": notes,
        "mapping_problems": problems,
        "check": None if problems else _check(f, options),
    }


async def preview_sales_file(
    file: UploadFile, mapping: str | None, sheet: str | None
) -> dict[str, Any]:
    """Suggest a column mapping (or check the given one) without storing anything."""
    options = _options(mapping) if mapping else None
    with tempfile.TemporaryDirectory() as folder:
        stored = await _store(file, Path(folder), 0, 0, utf8_only=False)
        try:
            return await asyncio.to_thread(_preview, stored, options, sheet)
        except SalesFileError as exc:
            raise ApiError(422, str(exc), {"file": stored.original_filename}) from exc
        except Exception as exc:  # unreadable spreadsheet or CSV
            raise ApiError(
                400, "file could not be read", {"file": stored.original_filename}
            ) from exc


def _accept_sales(stored: list[StoredFile], options: ImportOptions) -> None:
    """Refuse a file the job would reject anyway, while the user can still fix the mapping."""
    f = stored[0]
    try:
        result = _check(f, options)
    except SalesFileError as exc:
        raise ApiError(422, str(exc), {"file": f.original_filename}) from exc
    except Exception as exc:
        raise ApiError(400, "file could not be read", {"file": f.original_filename}) from exc
    if result["blocking"]:
        raise ApiError(422, result["blocking"], {"file": f.original_filename})
    f.logical_table = SALES_TABLE


async def handle_upload(
    owner_user_id: int,
    name: str,
    profile: str,
    files: list[UploadFile],
    mapping: str | None = None,
    currency: str | None = None,
) -> tuple[int, int]:
    settings = get_settings()
    name = name.strip()
    if not name:
        raise ApiError(422, "name is required")
    supported = [profile_olist.PROFILE_NAME, profile_sales.PROFILE_NAME]
    if profile not in supported:
        raise ApiError(422, "unsupported profile", {"supported": supported})
    if not files:
        raise ApiError(422, "no files uploaded")
    if len(files) > settings.upload_max_files:
        raise ApiError(400, "too many files", {"max_files": settings.upload_max_files})
    options: ImportOptions | None = None
    if profile == profile_sales.PROFILE_NAME:
        if len(files) != 1:
            raise ApiError(422, "upload one sales file at a time")
        if not mapping:
            raise ApiError(422, "the column mapping is required")
        if currency not in profile_sales.CURRENCIES:
            raise ApiError(422, "choose a currency", {"supported": list(profile_sales.CURRENCIES)})
        options = _options(mapping)

    dataset_uuid = uuid.uuid4().hex
    target = Path(settings.upload_dir) / dataset_uuid
    target.mkdir(parents=True, exist_ok=False)
    try:
        stored: list[StoredFile] = []
        total = 0
        for index, upload in enumerate(files):
            f = await _store(upload, target, index, total, utf8_only=options is None)
            total += f.size_bytes
            stored.append(f)
        if options is not None:
            await asyncio.to_thread(_accept_sales, stored, options)
        else:
            _identify(stored)
        for f in stored:
            final = target / f"{f.logical_table}.{f.kind}"
            f.path.rename(final)
            f.path = final
        if options is None:
            return insert_records(owner_user_id, name, profile, dataset_uuid, stored)
        return insert_records(
            owner_user_id, name, profile, dataset_uuid, stored,
            currency=currency, import_options=options.model_dump(),
        )  # fmt: skip
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
