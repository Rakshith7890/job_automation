"""Adapters, clean-up, duplicates, the tracker and config."""
from datetime import timedelta

import pytest
import requests
import yaml

from jobassist.config import ConfigError, Redact, Source, load_profile, load_settings, load_sources
from jobassist.discovery import discover, role_of, why_skip
from jobassist.http import Http, SourceError
from jobassist.models import Status, utcnow
from jobassist.normalize import clean_url, html_to_text, in_us, parse_date, parse_salary
from jobassist.sources import ADAPTERS, fetch
from jobassist.tracker import TrackerError, csv_safe

D = "<p>Requirements:</p><ul><li>Python and SQL</li></ul><p>Pay: $90,000 - $120,000</p>"


class FakeHttp:
    """Answers with each provider's documented response shape. No network."""

    def __init__(self, fail=()):
        self.fail, self.calls = fail, []

    def json(self, url, method="GET", params=None, json=None):
        self.calls.append(url)
        if any(f in url for f in self.fail):
            raise SourceError("down")
        if "greenhouse" in url:
            esc = D.replace("<", "&lt;").replace(">", "&gt;")
            return {"jobs": [{"id": 1, "title": "Data Scientist", "location": {"name": "Austin, TX"}, "absolute_url": "https://boards.greenhouse.io/acme/jobs/1?gh_src=x",
                              "content": esc, "first_published": "2026-12-28T10:00:00-05:00", "updated_at": "2026-12-29T10:00:00-05:00", "requisition_id": "R1"},
                             {"id": 2, "title": None}], "meta": {"total": 2}}
        if "lever" in url:
            return [{"id": "a", "text": "Data Engineer", "createdAt": 1798500000000, "hostedUrl": "https://jobs.lever.co/acme/a", "categories": {"location": "NYC", "commitment": "Full-time"},
                     "descriptionPlain": "Hi", "lists": [{"text": "Requirements", "content": "<li>SQL</li>"}], "workplaceType": "hybrid", "salaryRange": {"min": 1e5, "max": 2e5, "currency": "USD", "interval": "per-year-salary"}}]
        if "ashby" in url:
            return {"jobs": [{"id": "x", "title": "AI Engineer", "location": "San Francisco", "publishedAt": "2026-12-28T00:00:00Z", "isListed": True, "jobUrl": "https://jobs.ashbyhq.com/acme/x", "employmentType": "FullTime",
                              "descriptionHtml": D, "compensation": {"summaryComponents": [{"compensationType": "Salary", "minValue": 1e5, "maxValue": 1.5e5, "currencyCode": "USD", "interval": "1 YEAR"}]}},
                             {"title": "Hidden", "isListed": False, "jobUrl": "https://jobs.ashbyhq.com/acme/y"}]}
        if "smartrecruiters" in url:
            if url.endswith("/postings"):
                return {"totalFound": 1, "content": [{"id": "9", "name": "Data Analyst", "refNumber": "REF9", "releasedDate": "2026-12-28T00:00:00Z", "location": {"city": "Austin", "region": "TX", "country": "us"}, "typeOfEmployment": {"label": "Full-time"}}]}
            return {"postingUrl": "https://jobs.smartrecruiters.com/acme/9", "jobAd": {"sections": {"qualifications": {"title": "Qualifications", "text": D}}}}
        if "myworkdayjobs" in url:
            if method == "POST":
                return {"total": 1, "jobPostings": [{"title": "Data Scientist", "externalPath": "/job/Austin/DS_1", "postedOn": "Posted Today"}]}
            return {"jobPostingInfo": {"title": "Data Scientist", "jobReqId": "JR1", "location": "US, TX, Austin", "startDate": "2026-12-28", "timeType": "Full time", "jobDescription": D, "externalUrl": "https://acme.wd1.myworkdayjobs.com/x/job/Austin/DS_1"}}
        if "amazon" in url:
            return {"jobs": [{"id_icims": "77", "title": "Data Engineer", "job_path": "/en/jobs/77/x", "posted_date": "December 28, 2026", "normalized_location": "Seattle, Washington, USA", "basic_qualifications": "SQL", "preferred_qualifications": "Scala", "description": "x"}]}
        if "remoteok" in url:
            return [{"legal": "terms"}, {"id": "5", "position": "Data Engineer", "company": "Zed", "date": "2026-12-28T00:00:00+00:00", "description": D, "url": "https://remoteok.com/remote-jobs/5", "salary_min": 0, "salary_max": 0}]
        if "remotive" in url:
            return {"jobs": [{"id": 6, "title": "Data Analyst", "company_name": "Yak", "candidate_required_location": "USA", "publication_date": "2026-12-28T00:00:00", "job_type": "full_time", "salary": "$80k - $100k", "description": D, "url": "https://remotive.com/remote-jobs/data/6"}]}
        return {"data": [{"slug": "s", "title": "Data Engineer", "company_name": "Ber", "location": "Berlin", "remote": False, "created_at": 1798500000, "job_types": [], "description": D, "url": "https://www.arbeitnow.com/jobs/s"}], "links": {"next": None}}

    def page(self, url):
        return '<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"JobPosting","title":"Data Scientist","datePosted":"2026-12-28","employmentType":["FULL_TIME"],"jobLocation":{"address":{"addressLocality":"Austin","addressRegion":"TX","addressCountry":"US"}},"description":"&lt;p&gt;Python&lt;/p&gt;"}]}</script>'


SRC = {t: Source(type=t, company="Acme", board="acme", host="acme.wd1.myworkdayjobs.com", site="x", urls=["https://acme.com/jobs/1"]) for t in ADAPTERS}


@pytest.mark.parametrize("kind", sorted(ADAPTERS))
def test_every_adapter_reads_its_format(kind):
    jobs = fetch(FakeHttp(), SRC[kind])
    assert len(jobs) == 1  # malformed and hidden postings are dropped
    j = jobs[0]
    assert j.title and j.company and j.posted_at and j.url.startswith("https://") and "<" not in j.description
    if kind in ("greenhouse", "ashby", "workday"):
        assert j.salary_max and j.salary_currency == "USD"


def test_all_named_sources_exist():
    assert {"greenhouse", "lever", "ashby", "workday", "smartrecruiters", "amazon", "remoteok", "remotive", "arbeitnow", "careers_page"} == set(ADAPTERS)


def test_unexpected_format_is_a_clear_error():
    class Odd(FakeHttp):
        def json(self, *a, **k):
            return {"message": "moved"}
    with pytest.raises(SourceError, match="unexpected format"):
        fetch(Odd(), SRC["greenhouse"])


@pytest.mark.parametrize("place,us", [
    ("Austin, TX", True), ("New York", True), ("US, CA, Santa Clara", True), ("Remote - US", True), ("Remote", None), ("", None), ("London", False), ("Toronto, ON, Canada", False),
    ("Hyderabad, India", False), ("London; New York, NY", True), ("Dublin, CA", False), ("Remote (Europe)", False), ("Bengaluru", False), ("Albuquerque, New Mexico", True), ("Paris or London", False),
])
def test_places(place, us):
    assert in_us(place) is us


def test_dates_and_pay():
    now = utcnow()
    assert parse_date(1798500000000) == parse_date(1798500000)
    assert parse_date("Posted 3 Days Ago", now) == now - timedelta(days=3)
    assert parse_date("Posted 30+ Days Ago", now) < now - timedelta(days=30)
    assert parse_date("nonsense") is None
    assert parse_salary("pays $90k-$120k")[:2] == (90000, 120000)
    assert parse_salary("$45 - $60 per hour")[3] == "hour"
    assert parse_salary("raised $200 million; $5,000 to $10,000 bonus") is None


def test_addresses_and_html():
    assert clean_url("https://www.a.com/jobs/1/apply/?utm_source=x") == clean_url("https://a.com/jobs/1")
    assert clean_url("https://a.com/j?gh_jid=1") != clean_url("https://a.com/j?gh_jid=2")
    assert html_to_text("&lt;p&gt;A &amp;amp; B&lt;/p&gt;&lt;script&gt;x&lt;/script&gt;") == "A & B"


@pytest.mark.parametrize("title,role", [
    ("Machine Learning Engineer, Ads", "Machine Learning Engineer"), ("ML Engineer", "Machine Learning Engineer"), ("BI Engineer", "Business Intelligence Engineer"),
    ("Software Engineering Manager", None), ("GenAI Engineer", "Generative AI Engineer"), ("Account Executive", None), ("Software Developer", "Software Engineer"),
    ("Data Center Electrical Engineer", None), ("Analog Design Engineer, AI for Chip Design", None), ("Data Platform Engineer", "Data Engineer"), ("AI/ML Engineer", "Machine Learning Engineer"),
])
def test_roles(title, role, settings):
    assert role_of(title, settings.search.target_roles) == role


@pytest.mark.parametrize("change,why", [
    ({}, None), ({"title": "Senior Data Scientist"}, "level"), ({"title": "Data Scientist III"}, "level"), ({"title": "Staff+ Software Engineer"}, "level"), ({"title": "Software Engineer (m/w/d)", "location": ""}, "location"), ({"title": "Chef"}, "role"), ({"location": "Berlin, Germany"}, "location"),
    ({"employment_type": "internship"}, "employment type"), ({"posted_at": utcnow() - timedelta(days=9)}, "date"), ({"posted_at": None}, None), ({"source": "arbeitnow", "location": "Dietlikon"}, "location"), ({"location": "Dietlikon"}, None),
])
def test_filters(change, why, make_job, settings):
    assert why_skip(make_job(**change), settings.search) == why


def add(tr, job, profile, settings):
    from jobassist.discovery import record
    return record(job, profile, settings, tr)


def test_duplicates(make_job, tracker, profile, settings):
    a, new = add(tracker, make_job(requisition_id="R1"), profile, settings)
    assert new
    same = [make_job(url="https://boards.greenhouse.io/acme/jobs/1?utm=1"), make_job(url="https://acme.com/z", requisition_id="r1"),
            make_job(source="remotive", company="Acme, Inc.", title="Data Scientist (Remote)", location="Austin", url="https://remotive.com/1")]
    assert [add(tracker, j, profile, settings) for j in same] == [(a, False)] * 3
    assert add(tracker, make_job(url="https://boards.greenhouse.io/acme/jobs/2", source_id="2", requisition_id="R2"), profile, settings)[1]
    assert add(tracker, make_job(url="https://boards.greenhouse.io/acme/jobs/3", source_id="3", requisition_id="", location="Boston, MA"), profile, settings)[1]


def test_rerun_keeps_your_changes(make_job, tracker, profile, settings):
    jid, _ = add(tracker, make_job(), profile, settings)
    tracker.set_status(jid, Status.APPLIED, confirmed_by_user=True, follow_up_days=7)
    tracker.note(jid, "called")
    n = len(tracker.events())
    add(tracker, make_job(description="We cannot sponsor visas."), profile, settings)
    r = tracker.get(jid)
    assert (r.status, r.notes, len(tracker.events())) == (Status.APPLIED, "called", n) and r.follow_up


def test_applied_needs_confirmation_and_blocks_repeats(make_job, tracker, profile, settings):
    jid, _ = add(tracker, make_job(), profile, settings)
    with pytest.raises(TrackerError):
        tracker.set_status(jid, Status.APPLIED)
    assert tracker.why_not_apply(jid, 30) is None
    tracker.set_status(jid, Status.APPLIED, confirmed_by_user=True)
    assert "already applied" in tracker.why_not_apply(jid, 30)
    other, _ = add(tracker, make_job(title="Data Engineer", url="https://boards.greenhouse.io/acme/jobs/9", source_id="9"), profile, settings)
    assert "waiting period" in tracker.why_not_apply(other, 30)
    assert tracker.why_not_apply(other, 30, {"ACME Inc": 0}) is None


def test_history_cannot_be_rewritten(make_job, tracker, profile, settings):
    add(tracker, make_job(), profile, settings)
    with pytest.raises(Exception, match="history"):
        tracker.db.execute("DELETE FROM events")


def test_suspicious_and_ineligible_get_their_status(make_job, tracker, profile, settings):
    a, _ = add(tracker, make_job(description="Pay the registration fee."), profile, settings)
    b, _ = add(tracker, make_job(company="B", url="https://b.com/1", description="No visa sponsorship: we do not sponsor."), profile, settings)
    assert tracker.get(a).status is Status.SUSPICIOUS and tracker.get(b).status is Status.INELIGIBLE
    assert tracker.why_not_apply(a, 0) and tracker.why_not_apply(b, 0)


def test_one_broken_source_does_not_stop_the_rest(tracker, profile, settings):
    settings.search.max_age_days = 90
    http = FakeHttp(fail=["lever"])
    rep = discover(settings, list(SRC.values()), profile, tracker, http)
    assert list(rep.failed) == ["lever:acme"] and rep.new and rep.skipped["location"] == 1
    again = discover(settings, list(SRC.values()), profile, tracker, http)
    assert again.new == [] and len(tracker.rows()) == len(rep.new)


def test_resting_source(tracker, profile, settings):
    src = [Source(type="remotive", min_hours_between_runs=6)]
    http = FakeHttp()
    discover(settings, src, profile, tracker, http)
    assert discover(settings, src, profile, tracker, http).resting == ["remotive"] and len(http.calls) == 1


class Resp:
    def __init__(self, code, body=b"{}", url="https://a.com/", headers=None):
        self.status_code, self.body, self.url, self.headers = code, body, url, headers or {}

    def iter_content(self, n):
        yield self.body


class Sess:
    def __init__(self, *answers):
        self.answers, self.headers, self.n = list(answers), {}, 0

    def request(self, *a, **k):
        self.n += 1
        x = self.answers.pop(0)
        if isinstance(x, Exception):
            raise x
        return x


def test_http_retries_then_gives_up():
    s = Sess(Resp(503), requests.ConnectionError(), Resp(200))
    assert Http(session=s, sleep=lambda t: None).request("GET", "https://a.com/").status_code == 200 and s.n == 3
    with pytest.raises(SourceError, match="404"):
        Http(session=Sess(Resp(404)), sleep=lambda t: None).request("GET", "https://a.com/")


def test_linkedin_is_blocked_even_through_a_redirect():
    with pytest.raises(SourceError, match="blocked"):
        Http(session=Sess()).json("https://www.linkedin.com/jobs")
    with pytest.raises(SourceError, match="blocked"):
        Http(session=Sess(Resp(200, url="https://www.linkedin.com/x")), sleep=lambda t: None).json("https://a.com/")


def test_config_errors_say_where_but_not_what(tmp_path):
    from conftest import ROOT
    d = yaml.safe_load((ROOT / "config/profile.example.yaml").read_text())
    d["contact"]["phone"] = ["555-secret"]
    d["experience"][0]["start"] = "June"
    f = tmp_path / "p.yaml"
    f.write_text(yaml.safe_dump(d))
    with pytest.raises(ConfigError) as e:
        load_profile(f)
    assert "contact.phone" in str(e.value) and "experience.0.start" in str(e.value) and "secret" not in str(e.value)
    s = tmp_path / "s.yaml"
    s.write_text("search: {target_roles: [x]}\nmatching: {weights: {skills: 90}}")
    with pytest.raises(ConfigError, match="100"):
        load_settings(s)


def test_shipped_sources_are_valid():
    from conftest import ROOT
    assert all(s.type in ADAPTERS for s in load_sources(ROOT / "config/sources.yaml"))


def test_logs_hide_private_values():
    out = Redact.clean("jo@x.com 555-010-0199 api_key=abc123 sk-ant-abcdefghijk")
    assert "jo@" not in out and "0199" not in out and "abc123" not in out and "sk-ant" not in out


def test_csv_cannot_run_formulas(make_job, tracker, profile, settings, tmp_path):
    assert csv_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)" and csv_safe(-5) == "-5"
    add(tracker, make_job(title="=Data Scientist"), profile, settings)
    assert tracker.export_csv(tmp_path / "x.csv") == 1 and "'=Data Scientist" in (tmp_path / "x.csv").read_text("utf-8-sig")


def test_a_site_that_says_slow_down_is_left_alone():
    from jobassist.http import RateLimited

    class Busy(FakeHttp):
        def json(self, url, method="GET", **k):
            if method == "POST":
                self.calls.append(url)
                return {"jobPostings": [{"title": "Data Scientist", "externalPath": f"/job/{i}"} for i in range(20)]}
            self.calls.append(url)
            raise RateLimited("slow down")
    http = Busy()
    with pytest.raises(RateLimited):
        fetch(http, SRC["workday"])
    assert len(http.calls) == 2


def test_unwanted_titles_cost_no_extra_requests():
    http = FakeHttp()
    assert fetch(http, SRC["workday"], lambda t: False) == [] and len(http.calls) == 1


@pytest.mark.parametrize("title, role", [("Network Engineer", "Network Engineer"), ("Networking Engineer II", "Network Engineer"),
    ("Network Security Engineer", "Network Security Engineer"), ("Network Success Manager", None), ("System Administrator", "Systems Administrator")])
def test_network_roles(title, role):
    assert role_of(title, ["Network Engineer", "Network Security Engineer", "Systems Administrator"]) == role


def test_greenhouse_reads_cities_kept_in_a_separate_field():
    class H:
        def json(self, url, **kw):
            return {"jobs": [dict(id=1, title="Network Engineer", location={"name": "Hybrid"}, content="x", absolute_url="https://a.com/1",
                                  metadata=[{"name": "Job Posting Location", "value": ["Austin, US", "London, UK"]}])]}
    j = fetch(H(), Source(type="greenhouse", company="A", board="a"))[0]
    assert j.location == "Austin, US; London, UK" and j.workplace == "hybrid"
