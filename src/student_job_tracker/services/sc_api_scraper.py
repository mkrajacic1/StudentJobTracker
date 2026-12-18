import json
import time
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from typing import Any

import requests
from bs4 import BeautifulSoup
from requests import JSONDecodeError, RequestException, Session

from student_job_tracker.models.category import JobCategory
from student_job_tracker.models.job import JobPosting

REFERER = "https://www.sczg.unizg.hr/"
SC_ROOT_URL = "https://www.sczg.unizg.hr/"
SC_JOBS_URL_SUFFIX = "hr/poslovi.json"
SUBSEQUENT_PAGES = "https://www.sczg.unizg.hr/wp-json/wp/v2/jobs"
TIMEOUT_DURATION = 5
TIME_BETWEEN_REQUESTS = 1


class ScraperError(Exception):
    """A general exception class for the scraper module"""


# HTML parser implemented because some of the scraped job data comes in HTML format
class MyHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def get_text(self) -> str:
        return " ".join(self.parts)


def text_from_html(html: str) -> str:
    parser = MyHTMLParser()
    parser.feed(html)
    text = parser.get_text()
    text = unicodedata.normalize("NFC", text)
    text = " ".join(text.split())
    return text


def parse_job(job: dict) -> JobPosting:
    job_id = job["id"]
    published_at = datetime.fromisoformat(job["date"].strip())
    last_modified = datetime.fromisoformat(job["modified"].strip())
    slug = job["slug"].strip()

    meta_data = job["meta"]
    title = meta_data["title"].strip()
    category_id = meta_data["type"]
    company_name = meta_data["company_name"]
    contact = text_from_html(meta_data["contact_student"].strip())
    location = meta_data["city"].strip()
    work_start = meta_data["work_start"].strip()
    work_end = meta_data["work_end"].strip()
    job_hourly_rate = meta_data["payment_rate"].strip()
    work_hours = meta_data["work_hours"].strip()
    description = text_from_html(meta_data["description"].strip())
    applicant_profile = text_from_html(meta_data["whyme"].strip())
    required_skills = meta_data["skills"].strip()
    preferred_skills = meta_data["labels"].strip()
    expires = datetime.fromisoformat(meta_data["active_until"].strip())

    return JobPosting(
        job_id=job_id,
        published_at=published_at,
        last_modified=last_modified,
        expires=expires,
        slug=slug,
        job_title=title,
        category_id=category_id,
        company_name=company_name,
        contact=contact,
        work_location=location,
        work_start=work_start,
        work_end=work_end,
        hourly_rate=job_hourly_rate,
        work_hours=work_hours,
        job_description=description,
        applicant_profile=applicant_profile,
        required_skills=required_skills,
        preferred_skills=preferred_skills,
    )


def parse_jobs(jobs: list[dict]) -> list[JobPosting]:
    return [parse_job(job) for job in jobs]


def parse_category(category: dict) -> JobCategory:
    category_id = category["id"]
    slug = category["slug"].strip()
    category_name = category["name"].strip()

    return JobCategory(category_id=category_id, slug=slug, category_name=category_name)


def parse_categories(categories: list[dict]) -> list[JobCategory]:
    return [parse_category(category) for category in categories]


def scrape_categories(initial_jobs_data: Any) -> list[JobCategory]:
    try:
        categories = initial_jobs_data["pageProps"]["categories"]
    except KeyError as exc:
        raise ScraperError(
            "Categories key was not found in the initial jobs data json"
        ) from exc

    try:
        all_categories = parse_categories(categories)
    except KeyError as exc:
        raise ScraperError("Invalid key in a job category dictionary") from exc
    except (ValueError, TypeError) as exc:
        raise ScraperError(
            "Invalid value encountered while parsing job categories"
        ) from exc

    return all_categories


def fetch_paginated_jobs(se: Session, total_pages: int) -> list[Any]:
    se.headers.update({"Referer": REFERER})
    paginated_jobs = []
    for page_num in range(2, total_pages + 1):
        time_ms = round(time.time_ns() / 1000000)
        page_params = {
            "per_page": 30,
            "page": page_num,
            "timestamp": time_ms,
            "allowed_sc": "true",
            "orderby": "modified",
            "filter_by_date": "true",
            "order": "desc",
        }
        try:
            page_response = se.get(
                SUBSEQUENT_PAGES, timeout=TIMEOUT_DURATION, params=page_params
            )
            page_response.raise_for_status()
        except RequestException as exc:
            raise ScraperError(
                f"An error occurred trying to fetch the {page_num}. page of jobs"
            ) from exc

        try:
            paginated_jobs.append(page_response.json())
        except JSONDecodeError as exc:
            raise ScraperError(
                f"Unable to decode response json from {page_num}. page of jobs"
            ) from exc

        if page_num != total_pages:
            time.sleep(TIME_BETWEEN_REQUESTS)

    return paginated_jobs


def fetch_initial_jobs_data(se: Session, initial_jobs_url: str) -> Any:
    se.headers.update({"Referer": REFERER})
    try:
        initial_jobs_response = se.get(initial_jobs_url, timeout=TIMEOUT_DURATION)
        initial_jobs_response.raise_for_status()
    except RequestException as exc:
        raise ScraperError(
            "An error occurred trying to fetch the initial jobs page"
        ) from exc

    try:
        initial_jobs_data = initial_jobs_response.json()
    except JSONDecodeError as exc:
        raise ScraperError("Unable to decode initial jobs data json") from exc

    return initial_jobs_data


# scrapes the up-to-date NextJS buildId to craft a functioning API endpoint URL
def scrape_initial_jobs_url(root_document: str) -> str:
    soup = BeautifulSoup(root_document, "html.parser")
    next_data = soup.find(id="__NEXT_DATA__")
    if next_data is None:
        raise ScraperError("__NEXT_DATA__ not found in root jobs document")
    next_data = next_data.get_text()

    try:
        next_data = json.loads(next_data)
        build_id = next_data["buildId"]
    except json.JSONDecodeError as exc:
        raise ScraperError(
            "An error occurred trying to decode json from the '__NEXT_DATA__' script"
        ) from exc
    except KeyError as exc:
        raise ScraperError("Key 'buildId' not found in the next_data json") from exc

    return f"{SC_ROOT_URL}_next/data/{build_id}/{SC_JOBS_URL_SUFFIX}"


def fetch_root_document(se: Session) -> str:
    try:
        root_response = se.get(SC_ROOT_URL, timeout=TIMEOUT_DURATION)
        root_response.raise_for_status()
    except RequestException as exc:
        raise ScraperError(
            "An error occurred trying to fetch the SC root document"
        ) from exc

    return root_response.text


def fetch_initial_jobs_url(se: Session) -> str:
    root_document = fetch_root_document(se)
    initial_jobs_url = scrape_initial_jobs_url(root_document)

    return initial_jobs_url


def scrape_initial_jobs_data(se: Session) -> Any:
    initial_jobs_url = fetch_initial_jobs_url(se)
    initial_jobs_data = fetch_initial_jobs_data(se, initial_jobs_url)

    return initial_jobs_data


# sleep intervals added between API calls to scrape politely
def scrape() -> tuple[list[JobPosting], list[JobCategory]]:
    with requests.Session() as se:
        initial_jobs_data = scrape_initial_jobs_data(se)

        try:
            total_pages = int(initial_jobs_data["pageProps"]["totalPages"])
        except KeyError as exc:
            raise ScraperError(
                "Total pages key was not found in the initial jobs data json"
            ) from exc
        except (ValueError, TypeError) as exc:
            raise ScraperError(
                "Wrong value for number of total job pages; expected int"
            ) from exc

        time.sleep(TIME_BETWEEN_REQUESTS)
        paginated_jobs = fetch_paginated_jobs(se, total_pages)

    all_categories = scrape_categories(initial_jobs_data)

    try:
        initial_jobs = initial_jobs_data["pageProps"]["initialJobs"]
    except KeyError as exc:
        raise ScraperError(
            "Initial jobs list key was not found in the jobs data json"
        ) from exc

    # need to flatten the jobs list to 1-D before parsing
    paginated_jobs = [job for job_list in paginated_jobs for job in job_list]
    try:
        all_jobs = parse_jobs(initial_jobs) + parse_jobs(paginated_jobs)
    except KeyError as exc:
        raise ScraperError("Invalid key encountered while parsing jobs") from exc
    except (ValueError, TypeError) as exc:
        raise ScraperError("Invalid value encountered while parsing jobs") from exc

    return all_jobs, all_categories
