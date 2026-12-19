from datetime import datetime
from typing import Any, Literal

import yaml
from psycopg import DatabaseError
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool, PoolTimeout

from student_job_tracker.core.config import ROOT_DIR
from student_job_tracker.models.category import JobCategory
from student_job_tracker.models.job import JobPosting
from student_job_tracker.models.notify_job import NotifyJob
from student_job_tracker.repositories import jobs
from student_job_tracker.services import telegram
from student_job_tracker.services.gemini_decisions import (
    GeminiAPIError,
    gemini_categorize_job,
    get_gemini_client,
)
from student_job_tracker.services.telegram import TelegramError

CUSTOM_CATEGORIES_FILE = "custom-categories.yaml"


class DatabaseServiceError(Exception):
    """Exception class for database related errors"""


class TrackerError(Exception):
    """A general exception class for tracker service errors"""


class NotificationError(Exception):
    """Exception class for notification layer errors"""


class LLMServiceError(Exception):
    """Exception class for all errors related to the LLM categorization service"""


class LLMJobProcessor:
    CONFIDENCE_THRESHOLD = 0.7
    UNCERTAIN_MESSAGE = "Neodređena - provjeriti"

    def __init__(
        self, client, custom_categories, category_names, other_category, categorize
    ):
        self.client = client
        self.custom_categories = custom_categories
        self.category_names = category_names
        self.other_category = other_category
        self.categorize_method = categorize

    def interpret_result(self, result: dict[str, Any]) -> str | None:
        if result["confidence"] >= self.CONFIDENCE_THRESHOLD:
            result_category = result["category"]
            return (
                self.category_names[result_category]
                if result_category != self.other_category
                else None
            )

        return self.UNCERTAIN_MESSAGE

    def categorize(self, job) -> str | None:
        try:
            llm_result = self.categorize_method(
                self.client, job, self.custom_categories
            )
        except GeminiAPIError as exc:
            self.close_client()
            raise LLMServiceError(
                "Error occurred trying to categorize jobs using the LLM service"
            ) from exc

        category = self.interpret_result(llm_result)
        return category

    def close_client(self) -> None:
        try:
            self.client.close()
        except Exception as exc:
            raise LLMServiceError(
                "Error occurred trying to close the LLM API client"
            ) from exc


def prepare_notify_job(
    job: JobPosting,
    status: Literal["new", "modified"],
    category_type: Literal["custom", "tracked"],
    category: str,
) -> NotifyJob:
    return NotifyJob(
        status=status,
        last_modified=job.last_modified,
        category_type=category_type,
        category=category,
        company_name=job.company_name,
        job_title=job.job_title,
        hourly_rate=job.hourly_rate,
        work_start=job.work_start,
        work_end=job.work_end,
        slug=job.slug,
    )


def select_notify_jobs(
    jobs: list[JobPosting],
    tracked_categories: dict[int, str],
    job_status: Literal["modified", "new"],
    notify_jobs: list[NotifyJob],
    llm_processor: LLMJobProcessor | None,
) -> None:
    for job in jobs:
        if job.category_id in tracked_categories:
            notify_jobs.append(
                prepare_notify_job(
                    job, job_status, "tracked", tracked_categories[job.category_id]
                )
            )
        elif llm_processor is not None:
            llm_category = llm_processor.categorize(job)
            if llm_category is not None:
                notify_jobs.append(
                    prepare_notify_job(job, job_status, "custom", llm_category)
                )


def get_tracked_categories(pool: ConnectionPool) -> dict[int, str]:
    try:
        with pool.connection() as conn:
            tracked_categories = jobs.fetch_categories_status(conn)
    except PoolTimeout as exc:
        raise DatabaseServiceError(
            "Unable to get connection from the pool while updating job state"
        ) from exc
    except DatabaseError as exc:
        raise DatabaseServiceError(
            "A database error occurred trying to fetch tracked categories"
        ) from exc

    return {
        category["category_id"]: category["category_name"]
        for category in tracked_categories
        if category["tracked_status"]
    }


def create_llm_processor(
    custom_categories: list[dict[str, Any]], other_category: dict[str, str]
) -> LLMJobProcessor:
    try:
        client = get_gemini_client()
    except GeminiAPIError as exc:
        raise LLMServiceError("Error occurred trying to open a LLM API client") from exc

    custom_names = {}
    clean_custom_categories = {}
    for cat in custom_categories:
        if not cat["enabled"]:
            continue

        custom_names[cat["id"]] = cat["name"]
        clean_custom_categories[cat["id"]] = cat["description"]
    clean_custom_categories[other_category["id"]] = other_category["description"]
    other_name = other_category["id"]

    return LLMJobProcessor(
        client=client,
        custom_categories=clean_custom_categories,
        category_names=custom_names,
        other_category=other_name,
        categorize=gemini_categorize_job,
    )


def load_custom_categories() -> tuple[bool, list[dict[str, Any]], dict[str, str]]:
    custom_categories_path = f"{ROOT_DIR}/{CUSTOM_CATEGORIES_FILE}"
    try:
        with open(custom_categories_path, encoding="utf-8") as setup:
            setup = yaml.safe_load(setup)
    except yaml.YAMLError as exc:
        raise TrackerError(
            f"Error occurred trying to parse {CUSTOM_CATEGORIES_FILE} file"
        ) from exc
    except OSError as exc:
        raise TrackerError(
            f"Error occurred trying to open {CUSTOM_CATEGORIES_FILE} file"
        ) from exc

    use_llm = setup["llm_enabled"]
    categories = setup["custom_categories"]
    other_category = setup["other"]

    return use_llm, categories, other_category


def notify_new_modified_jobs(
    pool: ConnectionPool, new_jobs: list[JobPosting], modified_jobs: list[JobPosting]
) -> None:
    use_llm, custom_categories, other_category = load_custom_categories()

    llm_processor = None
    if use_llm:
        llm_processor = create_llm_processor(custom_categories, other_category)

    tracked_categories = get_tracked_categories(pool)
    notify_jobs = []
    select_notify_jobs(new_jobs, tracked_categories, "new", notify_jobs, llm_processor)
    select_notify_jobs(
        modified_jobs, tracked_categories, "modified", notify_jobs, llm_processor
    )

    if llm_processor is not None:
        llm_processor.close_client()

    try:
        telegram.jobs_updates_notify(notify_jobs)
    except TelegramError as exc:
        raise NotificationError(
            "Error occurred trying to send job updates notifications"
        ) from exc


def find_deleted_jobs(
    jobs_from_snapshot: list[DictRow], scraped_jobs: set[int]
) -> list[int]:
    deleted_jobs = []
    for job in jobs_from_snapshot:
        job_id = job["job_id"]
        if job_id not in scraped_jobs:
            deleted_jobs.append(job_id)

    return deleted_jobs


def find_new_and_modified_jobs(
    job_postings: list[JobPosting], snapshot_jobs_last_modified: dict[int, datetime]
) -> tuple[list[JobPosting], list[JobPosting]]:
    new_jobs, modified_jobs = [], []
    for job in job_postings:
        if job.job_id not in snapshot_jobs_last_modified:
            new_jobs.append(job)
        elif job.last_modified != snapshot_jobs_last_modified[job.job_id]:
            modified_jobs.append(job)

    return new_jobs, modified_jobs


def track_jobs(pool: ConnectionPool, job_postings: list[JobPosting]):
    scraped_jobs_ids = {job.job_id for job in job_postings}
    try:
        with pool.connection() as conn:
            db_snapshot_jobs = jobs.fetch_jobs_modified_time(conn)
    except PoolTimeout as exc:
        raise DatabaseServiceError(
            "Unable to get connection from the pool while updating job state"
        ) from exc
    except DatabaseError as exc:
        raise DatabaseServiceError(
            "A database error occurred trying to update job state"
        ) from exc

    deleted_jobs = find_deleted_jobs(db_snapshot_jobs, scraped_jobs_ids)
    snapshot_jobs_last_modified = {
        job["job_id"]: job["last_modified"] for job in db_snapshot_jobs
    }

    new_jobs, modified_jobs = find_new_and_modified_jobs(
        job_postings, snapshot_jobs_last_modified
    )

    notify_new_modified_jobs(pool, new_jobs, modified_jobs)

    try:
        with pool.connection() as conn:
            jobs.delete_jobs(conn, deleted_jobs)
            jobs.modify_jobs(conn, modified_jobs)
            jobs.insert_jobs(conn, new_jobs)
    except PoolTimeout as exc:
        raise DatabaseServiceError(
            "Unable to get connection from the pool while updating job state"
        ) from exc
    except DatabaseError as exc:
        raise DatabaseServiceError(
            "A database error occurred trying to update job state"
        ) from exc


def compare_categories(
    scraped_categories: list[JobCategory], db_categories: list[JobCategory]
) -> list[JobCategory]:
    db_categories_by_id = {category.category_id: category for category in db_categories}
    scraped_categories_by_id = {
        category.category_id: category for category in scraped_categories
    }

    if db_categories_by_id.keys() != scraped_categories_by_id.keys():
        raise TrackerError("Job category IDs changed!")

    modified_categories = []
    for id, scraped_category in scraped_categories_by_id.items():
        db_category = db_categories_by_id[id]
        if (
            scraped_category.slug != db_category.slug
            or scraped_category.category_name != db_category.category_name
        ):
            modified_categories.append(scraped_category)

    return modified_categories


def monitor_categories(pool: ConnectionPool, scraped_categories: list[JobCategory]):
    try:
        with pool.connection() as conn:
            # populate categories table in case of an empty database
            if not jobs.categories_count(conn):
                jobs.populate_categories(conn, scraped_categories)
                return

            db_categories = jobs.fetch_categories(conn)
            modified_categories = compare_categories(scraped_categories, db_categories)
            if modified_categories:
                alert_message = f"Sljedeće kategorije poslova su promijenjene (ID): {', '.join([str(category.category_id) for category in modified_categories])}."
                telegram.alert_notify(alert_message)
                jobs.modify_categories(conn, modified_categories)
    except PoolTimeout as exc:
        raise DatabaseServiceError(
            "Unable to get connection from the pool while monitoring job categories"
        ) from exc
    except DatabaseError as exc:
        raise DatabaseServiceError(
            "A database error occurred trying to monitor possible category changes"
        ) from exc
