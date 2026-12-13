"""CSV import: stream to disk, parse in chunks, report duplicates and errors."""

from __future__ import annotations

import csv
import itertools
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from anyio import to_thread
from fastapi import UploadFile
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import NotFoundError, ValidationFailedError
from app.db.session import get_sessionmaker
from app.models.customer import Customer, CustomerConsent, CustomerTag
from app.models.import_job import ImportJob, ImportRowError
from app.repositories.import_repo import ImportJobRepository
from app.services.audit import Actor, record_audit

logger = logging.getLogger(__name__)

_email = TypeAdapter(EmailStr)
CHANNELS = ("email", "sms", "push")
CONSENT_VALUES = ("granted", "revoked")
MAX_FILE_NAME = 255


def _clean(value: str, limit: int) -> str | None:
    text = " ".join(value.split())
    return text[:limit] or None


def _parse_tags(value: str) -> list[str]:
    parts = value.replace("|", ";").split(";")
    cleaned: dict[str, None] = {}
    for part in parts:
        tag = " ".join(part.strip().lower().split())
        if tag:
            cleaned[tag[:50]] = None
    return list(cleaned)[:50]


class ImportService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ImportJobRepository(session)

    @property
    def storage(self) -> Path:
        return Path(get_settings().import_storage_dir)

    async def create_job(self, upload: UploadFile, actor: Actor | None) -> ImportJob:
        settings = get_settings()
        self.storage.mkdir(parents=True, exist_ok=True)
        job_id = uuid.uuid4()
        path = self.storage / f"{job_id}.csv"
        limit = settings.import_max_bytes

        def _copy() -> int:
            total = 0
            with path.open("wb") as out:
                while True:
                    block = upload.file.read(1024 * 1024)
                    if not block:
                        break
                    total += len(block)
                    if total > limit:
                        raise ValueError("The file is larger than the allowed size.")
                    out.write(block)
            return total

        try:
            await to_thread.run_sync(_copy)
        except ValueError as exc:
            path.unlink(missing_ok=True)
            raise ValidationFailedError(
                "The uploaded file is too large.", code="IMPORT_FILE_TOO_LARGE"
            ) from exc

        job = ImportJob(
            id=job_id,
            filename=Path(upload.filename or "upload.csv").name[:MAX_FILE_NAME],
            status="queued",
            created_by=actor.id if actor else None,
        )
        self.session.add(job)
        await self.session.flush()
        record_audit(
            self.session,
            actor=actor,
            action="create",
            target_type="import_job",
            target_id=job.id,
            changes={"filename": job.filename},
        )
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def get(self, job_id: uuid.UUID) -> ImportJob:
        job = await self.repo.get(job_id)
        if job is None:
            raise NotFoundError("Import job not found.", code="IMPORT_JOB_NOT_FOUND")
        return job

    async def list_jobs(self, *, limit: int = 50) -> list[ImportJob]:
        return await self.repo.list_all(limit=limit)

    async def error_report(self, job_id: uuid.UUID) -> Path:
        job = await self.get(job_id)
        if not job.error_report_path:
            raise NotFoundError("This import has no error rows.", code="NO_ERROR_REPORT")
        path = Path(job.error_report_path)
        if not await to_thread.run_sync(path.exists):
            raise NotFoundError("The error report file is gone.", code="ERROR_REPORT_MISSING")
        return path

    async def process(self, job_id: uuid.UUID) -> None:
        settings = get_settings()
        job = await self.repo.get(job_id)
        if job is None:
            logger.warning("import_job_missing", extra={"job_id": str(job_id)})
            return

        job.status = "running"
        job.started_at = datetime.now(UTC)
        await self.session.commit()

        source = self.storage / f"{job.id}.csv"
        errors_path = self.storage / f"{job.id}.errors.csv"
        counters = {"total": 0, "created": 0, "duplicate": 0, "error": 0}
        seen: set[str] = set()
        error_file: TextIO | None = None

        try:
            if not source.exists():
                raise ValidationFailedError(
                    "The uploaded file is missing.", code="IMPORT_FILE_MISSING"
                )

            error_file = errors_path.open("w", newline="", encoding="utf-8")
            writer = csv.writer(error_file)
            writer.writerow(["row_number", "email", "kind", "message"])

            with source.open("r", newline="", encoding="utf-8-sig") as handle:
                reader = csv.reader(handle)
                header = await to_thread.run_sync(lambda: next(reader, None))
                if header is None:
                    raise ValidationFailedError("The CSV file is empty.", code="IMPORT_EMPTY_FILE")

                columns = [name.strip().lower() for name in header]
                if "email" not in columns:
                    raise ValidationFailedError(
                        "The CSV needs an 'email' column.", code="IMPORT_MISSING_EMAIL_COLUMN"
                    )

                # Row 1 is the header, so data starts at a spreadsheet row number of 2.
                row_number = 2
                while True:
                    chunk = await to_thread.run_sync(
                        lambda: list(itertools.islice(reader, settings.import_chunk_size))
                    )
                    if not chunk:
                        break
                    await self._process_chunk(
                        job, columns, chunk, row_number, seen, counters, writer
                    )
                    row_number += len(chunk)
                    job.total_rows = counters["total"]
                    job.created_rows = counters["created"]
                    job.duplicate_rows = counters["duplicate"]
                    job.error_rows = counters["error"]
                    await self.session.commit()

            if error_file is not None:
                error_file.close()
                error_file = None

            has_report = bool(counters["error"] or counters["duplicate"])
            if not has_report:
                errors_path.unlink(missing_ok=True)

            job.status = "completed"
            job.error_report_path = str(errors_path) if has_report else None
            job.finished_at = datetime.now(UTC)
            job.total_rows = counters["total"]
            job.created_rows = counters["created"]
            job.duplicate_rows = counters["duplicate"]
            job.error_rows = counters["error"]
            await self.session.commit()
        except Exception as exc:
            await self.session.rollback()
            if error_file is not None:
                error_file.close()
            errors_path.unlink(missing_ok=True)
            job = await self.repo.get(job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)[:500]
                job.finished_at = datetime.now(UTC)
                job.total_rows = counters["total"]
                job.created_rows = counters["created"]
                job.duplicate_rows = counters["duplicate"]
                job.error_rows = counters["error"]
                await self.session.commit()
            logger.warning(
                "import_failed", extra={"job_id": str(job_id), "reason": str(exc)}, exc_info=True
            )

    async def _process_chunk(
        self,
        job: ImportJob,
        columns: list[str],
        rows: list[list[str]],
        first_row_number: int,
        seen: set[str],
        counters: dict[str, int],
        writer: Any,
    ) -> None:
        valid: list[dict[str, Any]] = []
        invalid: list[tuple[int, str | None, str]] = []

        for offset, row in enumerate(rows):
            number = first_row_number + offset
            if not any(cell.strip() for cell in row):
                continue
            counters["total"] += 1
            record, problem = self._parse_row(columns, row)
            if problem is not None:
                invalid.append((number, record.get("email"), problem))
            else:
                valid.append({**record, "_row": number})

        existing = await self.repo.existing_emails([item["email"] for item in valid])
        duplicates: list[tuple[int, str, str]] = []

        for item in valid:
            email = item["email"]
            if email in seen:
                duplicates.append((item["_row"], email, "Duplicate email earlier in this file."))
                counters["duplicate"] += 1
                continue
            seen.add(email)
            if email in existing:
                duplicates.append((item["_row"], email, "A live customer already uses this email."))
                counters["duplicate"] += 1
                continue
            self.session.add(self._build_customer(item))
            counters["created"] += 1

        counters["error"] += len(invalid)
        report_rows = [(number, email, "invalid", message) for number, email, message in invalid]
        report_rows += [
            (number, email, "duplicate", message) for number, email, message in duplicates
        ]
        await self._store_error_rows(job.id, report_rows)
        for number, email, kind, message in report_rows:
            writer.writerow([number, email or "", kind, message])

        await self.session.flush()

    def _parse_row(self, columns: list[str], row: list[str]) -> tuple[dict[str, Any], str | None]:
        values: dict[str, str] = {}
        for index, name in enumerate(columns):
            if index < len(row):
                text = row[index].strip()
                if text:
                    values[name] = text

        raw_email = values.get("email", "")
        if not raw_email:
            return {"email": None}, "The email column is empty."
        try:
            email = str(_email.validate_python(raw_email)).lower()
        except ValidationError:
            return {"email": raw_email.lower()[:320]}, "This email address is not valid."

        record: dict[str, Any] = {
            "email": email,
            "first_name": _clean(values.get("first_name", ""), 100),
            "last_name": _clean(values.get("last_name", ""), 100),
            "phone": _clean(values.get("phone", ""), 32),
            "tags": _parse_tags(values.get("tags", "")),
            "consents": {},
            "custom_attributes": {},
        }

        for channel in CHANNELS:
            value = values.get(f"{channel}_consent", "").lower()
            if not value:
                continue
            if value not in CONSENT_VALUES:
                return record, f"{channel}_consent must be granted or revoked."
            record["consents"][channel] = value

        for name, value in values.items():
            if name.startswith("custom."):
                key = name.split(".", 1)[1]
                if not key or len(key) > 40 or not key.replace("_", "").isalnum():
                    return record, "Custom attribute names may use letters, numbers and underscore."
                record["custom_attributes"][key] = value[:500]

        return record, None

    @staticmethod
    def _build_customer(record: dict[str, Any]) -> Customer:
        customer = Customer(
            email=record["email"],
            first_name=record["first_name"],
            last_name=record["last_name"],
            phone=record["phone"],
            custom_attributes=record["custom_attributes"],
        )
        for tag in record["tags"]:
            customer.tags.append(CustomerTag(tag=tag))
        for channel, status in record["consents"].items():
            customer.consents.append(
                CustomerConsent(channel=channel, status=status, source="csv_import")
            )
        return customer

    async def _store_error_rows(
        self, job_id: uuid.UUID, rows: list[tuple[int, str | None, str, str]]
    ) -> None:
        for number, email, kind, message in rows:
            self.session.add(
                ImportRowError(
                    job_id=job_id,
                    row_number=number,
                    email=email[:320] if email else None,
                    kind=kind,
                    message=message[:500],
                )
            )


async def process_import_job(job_id: uuid.UUID) -> None:
    """Background entry point. Owns its session."""
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        await ImportService(session).process(job_id)
