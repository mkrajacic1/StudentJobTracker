from textwrap import dedent
from typing import Any

import requests
from requests import JSONDecodeError, RequestException

from student_job_tracker.core.config import TELEGRAM_BOT_CHAT_ID, TELEGRAM_BOT_TOKEN
from student_job_tracker.models.notify_job import NotifyJob

SEND_MESSAGE_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"

SC_BASE_LINK = "https://www.sczg.unizg.hr/poslovi"

TIMEOUT_DURATION = 5

JOB_POSTING_STATUS_NOTIFY = {"modified": "🔄 Ažuriran oglas!", "new": "🚀 NOVI OGLAS!"}

JOB_CATEGORY_TYPE = {"custom": "✨", "tracked": "⚙️"}


class TelegramError(Exception):
    """General class for Telegram bot related exceptions"""


# raises a TelegramError exception if the message wasn't sent properly
def check_response_status(response_json: Any) -> None:
    status = response_json["ok"]
    if not status:
        failure_description = response_json["description"]
        error_code = response_json["error_code"]
        exc = TelegramError("Unsuccessful Telegram message")
        exc.add_note(f"{error_code}: {failure_description}")
        raise exc


def send_notification(se: requests.Session, message_text: str) -> None:
    data = {"chat_id": TELEGRAM_BOT_CHAT_ID, "text": message_text}
    try:
        response = se.post(SEND_MESSAGE_API, json=data, timeout=TIMEOUT_DURATION)
        check_response_status(response.json())
        response.raise_for_status()
    except JSONDecodeError:
        exc = TelegramError(
            "Error occurred trying to decode Telegram response body for notification message"
        )
        exc.add_note(f"Message text in the notification: {message_text}")
        raise exc from None
    except RequestException:
        exc = TelegramError("Error occurred attempting to send a notification message")
        exc.add_note(f"Message text in the notification: {message_text}")
        raise exc from None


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
    # sort jobs so that most recently modified postings appear first
    notify_jobs.sort(key=lambda job: job.last_modified, reverse=True)
    with requests.Session() as se:
        for job in notify_jobs:
            message_text = construct_job_message(job)
            send_notification(se, message_text)


def alert_notify(alert_message: str) -> None:
    alert_message = f"⚠️ System alert ⚠️\n\n{alert_message}"
    with requests.Session() as se:
        send_notification(se, alert_message)


def success_notify() -> None:
    success_message = "✅ Uspješno obavljen pregled oglasa!"
    with requests.Session() as se:
        send_notification(se, success_message)
