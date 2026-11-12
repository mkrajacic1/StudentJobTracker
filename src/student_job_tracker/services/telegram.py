from textwrap import dedent
from typing import Any

import requests
from requests import JSONDecodeError, RequestException

from student_job_tracker.core.config import TELEGRAM_BOT_CHAT_ID, TELEGRAM_BOT_TOKEN
from student_job_tracker.models.notify_job import NotifyJob

SEND_MESSAGE_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"

SC_BASE_LINK = "https://www.sczg.unizg.hr/poslovi"

TIMEOUT_DURATION = 5

JOB_POSTING_STATUS_NOTIFY = {"modified": "🔄 Ažuriran oglas!", "new": "⚡ NOVI OGLAS!"}

JOB_CATEGORY_TYPE = {"custom": "✨", "tracked": "⚙️"}


class TelegramError(Exception):
    """General class for Telegram bot related exceptions"""


# raises a TelegramError exception if the message wasn't sent properly
def check_response_status(response_json: Any) -> None:
    status = response_json["ok"]
    if not status:
        failure_description = response_json["description"]
        exc = TelegramError("Unsuccessful Telegram message")
        exc.add_note(failure_description)
        raise exc


def send_notification(se: requests.Session, message_text: str) -> None:
    data = {"chat_id": TELEGRAM_BOT_CHAT_ID, "text": message_text}
    response = se.post(SEND_MESSAGE_API, json=data, timeout=TIMEOUT_DURATION)
    response.raise_for_status()
    check_response_status(response.json())


def construct_job_message(job: NotifyJob) -> str:
    posting_status = JOB_POSTING_STATUS_NOTIFY[job.status]
    category_type = JOB_CATEGORY_TYPE[job.category_type]
    link = f"{SC_BASE_LINK}/{job.slug}"

    message = f"""
        {posting_status}\n
        Kategorija: {job.category} {category_type}\n
        Poslodavac: {job.company_name}\n
        Posao: {job.job_title}\n
        Satnica: {job.hourly_rate}\n
        Početak rada: {job.work_start if job.work_start else "Nije navedeno"}
        Završetak rada: {job.work_end if job.work_end else "Nije navedeno"}\n
        Poveznica: {link}
    """

    return dedent(message)


# message data is sent via JSON in the request body
def jobs_updates_notify(notify_jobs: list[NotifyJob]) -> None:
    try:
        # sort jobs so that most recently modified postings appear first
        notify_jobs.sort(key=lambda job: job.last_modified, reverse=True)
        with requests.Session() as se:
            for job in notify_jobs:
                message_text = construct_job_message(job)
                send_notification(se, message_text)
    except JSONDecodeError as exc:
        raise TelegramError(
            "Error occurred trying to decode Telegram response body for notification"
        ) from exc
    except RequestException as exc:
        raise TelegramError(
            "An error occurred attempting to send a notification via Telegram bot"
        ) from exc


def alert_notify(alert_message: str) -> None:
    alert_message = f"⚠️ System alert ⚠️\n\n{alert_message}"
    data = {"chat_id": TELEGRAM_BOT_CHAT_ID, "text": alert_message}
    try:
        response = requests.post(SEND_MESSAGE_API, json=data, timeout=TIMEOUT_DURATION)
        response.raise_for_status()
        check_response_status(response.json())
    except JSONDecodeError as exc:
        raise TelegramError(
            "Error occurred trying to decode Telegram response body for warning message"
        ) from exc
    except RequestException as exc:
        raise TelegramError(
            "Error occurred attempting to send a warning message"
        ) from exc


def success_notify() -> None:
    success_message = "🟢 Uspješno obavljen pregled oglasa!"
    data = {"chat_id": TELEGRAM_BOT_CHAT_ID, "text": success_message}
    try:
        response = requests.post(SEND_MESSAGE_API, json=data, timeout=TIMEOUT_DURATION)
        response.raise_for_status()
        check_response_status(response.json())
    except JSONDecodeError as exc:
        raise TelegramError(
            "Error occurred trying to decode Telegram response body for success message"
        ) from exc
    except RequestException as exc:
        raise TelegramError(
            "Error occurred attempting to send a success message"
        ) from exc
