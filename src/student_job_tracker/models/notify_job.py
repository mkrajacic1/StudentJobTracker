from dataclasses import dataclass
from datetime import datetime
from typing import Literal


@dataclass
class NotifyJob:
    status: Literal["modified", "new"]
    last_modified: datetime
    category_type: Literal["custom", "tracked"]
    category: str
    company_name: str
    job_title: str
    hourly_rate: str
    work_start: str
    work_end: str
    slug: str
