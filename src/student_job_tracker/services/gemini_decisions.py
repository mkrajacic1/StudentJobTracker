from textwrap import dedent
from typing import Any

from google import genai
from google.genai import errors

from student_job_tracker.core.config import GEMINI_API_KEY
from student_job_tracker.models.job import JobPosting

API_VERSION = "v1beta"

MODEL_NAME = "gemini-decision-2"

QUESTION = "kategorija"
INSTRUCTIONS = "Kojoj kategoriji posla pripada oglas prema opisu?"


class GeminiAPIError(Exception):
    """General exception class for Gemini API related errors"""


def get_gemini_client() -> genai.Client:
    try:
        return genai.Client(
            http_options={"api_version": API_VERSION}, api_key=GEMINI_API_KEY
        )
    except errors.APIError as exc:
        raise GeminiAPIError(
            "Error occurred trying to open a Gemini API client"
        ) from exc


def extract_job_input(job_posting: JobPosting) -> str:
    title = job_posting.job_title
    description = job_posting.job_description
    profile = job_posting.applicant_profile
    required_skills = job_posting.required_skills
    preffered_skills = job_posting.preferred_skills

    job_input = f"""
        Naziv pozicije: {title}.
        Opis posla: {description}.
        Opis prikladnog kandidata: {profile}.
        Tražene vještine: {required_skills}.
        Poželjne vještine: {preffered_skills}.
        Početak posla: {job_posting.work_start}
        Završetak posla: {job_posting.work_end}
    """

    return dedent(job_input).strip()


def gemini_categorize_job(
    gemini_client: genai.Client,
    job_posting: JobPosting,
    custom_categories: dict[str, str],
) -> dict[str, Any]:
    job_input = extract_job_input(job_posting)
    try:
        result = gemini_client.decisions.create(
            model=MODEL_NAME,
            input=job_input,
            questions={
                QUESTION: {
                    "type": "choice",
                    "instructions": INSTRUCTIONS,
                    "criteria": custom_categories,
                }
            },
        )
    except errors.APIError as exc:
        raise GeminiAPIError(
            "Error occurred while calling the Gemini API for job categorization"
        ) from exc

    try:
        answer = result.answers[QUESTION]
        return {"confidence": answer.confidence, "category": answer.choice}
    except (AttributeError, KeyError) as exc:
        raise GeminiAPIError(
            "Error occurred trying to interpret the GeminiAPI response"
        ) from exc
