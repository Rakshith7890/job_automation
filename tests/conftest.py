from datetime import timedelta
from pathlib import Path

import pytest

from jobassist.config import load_profile, load_settings
from jobassist.models import Job, utcnow
from jobassist.tracker import Tracker

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def profile():
    return load_profile(ROOT / "config/profile.example.yaml")


@pytest.fixture
def settings(tmp_path):
    s = load_settings(ROOT / "config/settings.yaml")
    s.private_dir = tmp_path / "private"
    return s


@pytest.fixture
def tracker():
    t = Tracker(":memory:")
    yield t
    t.close()


JD = """About the role
You will build forecasting models that reduce waste for grocery stores.
Requirements:
- 1+ years of professional experience with Python and SQL
- Bachelor's degree in Computer Science or a related field
- Experience with machine learning and Airflow
Nice to have:
- Snowflake, Docker or Kubernetes
"""


@pytest.fixture
def make_job():
    def make(**kw):
        base = dict(source="greenhouse", source_id="1", title="Data Scientist", company="Acme", location="Austin, TX",
                    posted_at=utcnow() - timedelta(hours=3), description=JD, url="https://boards.greenhouse.io/acme/jobs/1", employment_type="full-time")
        return Job(**(base | kw))
    return make
