"""Adapters for public job APIs.

To add a source, write a function that takes (http, source, want), yields a dict per job, and decorate it.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup
from pydantic import ValidationError

from ..config import Source
from ..http import Http, RateLimited, SourceError
from ..models import Job
from ..normalize import employment_type, html_to_text, parse_date, parse_salary, workplace_of

log = logging.getLogger(__name__)
Want = Callable[[str], bool]  # is a job with this title worth a request of its own?
ADAPTERS: dict[str, Callable[[Http, Source, Want], Iterator[dict]]] = {}


def adapter(name: str):
    def wrap(fn):
        ADAPTERS[name] = fn
        return fn
    return wrap


def fetch(http: Http, src: Source, want: Want = lambda title: True) -> list[Job]:
    """All jobs from one source. A malformed posting is skipped and does not lose the others."""
    if src.type not in ADAPTERS:
        raise SourceError(f"unknown source type {src.type!r}; choose from {', '.join(sorted(ADAPTERS))}")
    jobs, bad = [], 0
    try:
        for raw in ADAPTERS[src.type](http, src, want):
            try:
                if not want(str(raw.get("title") or "")):
                    raw["description"] = ""  # it will be left out by its title, so don't spend time reading it
                jobs.append(_finish(raw, src))
            except (ValidationError, TypeError, ValueError, AttributeError):
                bad += 1
    except RateLimited as e:
        if not jobs:
            raise
        log.warning("%s asked for fewer requests, so only %d of its postings were read this time (%s)", src.label, len(jobs), e)
    except (KeyError, TypeError, AttributeError, IndexError) as e:
        if not jobs:
            raise SourceError(f"{src.label} sent an unexpected format ({type(e).__name__})") from None
        log.warning("%s stopped early: unexpected format", src.label)
    if bad:
        log.warning("%s: skipped %d malformed postings", src.label, bad)
        if not jobs:
            raise SourceError(f"{src.label}: none of its {bad} postings could be read")
    return jobs


def _finish(raw: dict, src: Source) -> Job:
    raw = {k: v for k, v in raw.items() if v is not None}
    raw["source"] = src.type
    raw["source_id"] = str(raw.get("source_id", ""))
    raw["requisition_id"] = str(raw.get("requisition_id", ""))
    raw.setdefault("company", src.company or src.board)
    raw["description"] = html_to_text(raw.get("description", ""))
    raw["posted_at"] = parse_date(raw.get("posted_at"))
    raw["employment_type"] = employment_type(raw.get("employment_type", "")) or employment_type(raw["title"])
    raw["workplace"] = workplace_of(str(raw.get("workplace", "")), raw.get("location", ""), raw["title"])
    if not raw.get("salary_min") and not raw.get("salary_max") and (pay := parse_salary(raw["description"])):
        raw["salary_min"], raw["salary_max"], raw["salary_currency"], raw["salary_interval"] = pay
    return Job.model_validate(raw)


def _need(src: Source, *fields: str) -> None:
    for f in fields:
        if not getattr(src, f):
            raise SourceError(f"{src.label} needs `{f}` in the sources file")


@adapter("greenhouse")
def greenhouse(http: Http, src: Source, want: Want):
    _need(src, "board")
    data = http.json(f"https://boards-api.greenhouse.io/v1/boards/{quote(src.board)}/jobs?content=true")
    for j in data["jobs"]:
        place, work = (j.get("location") or {}).get("name") or "", ""
        if re.fullmatch(r"\W*(hybrid|in.?office|on.?site|distributed|flexible|remote)?\W*", place, re.I):
            # Some companies put the way of working here and the cities in a field of their own
            for m in j.get("metadata") or []:
                if "location" in str(m.get("name")).lower() and m.get("value"):
                    v = m["value"]
                    place, work = "; ".join(map(str, v)) if isinstance(v, list) else str(v), place
                    break
        yield dict(source_id=j.get("id"), title=j.get("title"), location=place, workplace=work,
                   # updated_at changes on every edit, so it is only a fallback for the posting date
                   posted_at=j.get("first_published") or j.get("updated_at"), description=j.get("content") or "",
                   url=j.get("absolute_url"), requisition_id=j.get("requisition_id") or "")


@adapter("lever")
def lever(http: Http, src: Source, want: Want):
    _need(src, "board")
    for j in http.json(f"https://api.lever.co/v0/postings/{quote(src.board)}?mode=json"):
        cat, pay = j.get("categories") or {}, j.get("salaryRange") or {}
        lists = "".join(f"<h3>{x.get('text', '')}:</h3><ul>{x.get('content', '')}</ul>" for x in j.get("lists") or [])
        body = f"<div>{j.get('description') or j.get('descriptionPlain') or ''}</div>{lists}<div>{j.get('additional') or j.get('additionalPlain') or ''}</div>"
        yield dict(source_id=j.get("id"), title=j.get("text"), posted_at=j.get("createdAt"), description=body,
                   location="; ".join(cat.get("allLocations") or [cat.get("location") or ""]),
                   employment_type=cat.get("commitment") or "", workplace=j.get("workplaceType") or "",
                   salary_min=pay.get("min"), salary_max=pay.get("max"), salary_currency=pay.get("currency") or "",
                   salary_interval="hour" if "hour" in (pay.get("interval") or "") else "year" if pay else "", url=j.get("hostedUrl"))


@adapter("ashby")
def ashby(http: Http, src: Source, want: Want):
    _need(src, "board")
    data = http.json(f"https://api.ashbyhq.com/posting-api/job-board/{quote(src.board)}?includeCompensation=true")
    for j in data["jobs"]:
        if j.get("isListed") is False:
            continue
        pay = next((c for c in (j.get("compensation") or {}).get("summaryComponents") or [] if c.get("compensationType") == "Salary"), {})
        places = [j.get("location") or "", *((x or {}).get("location") or "" for x in j.get("secondaryLocations") or [])]
        country = (((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
        if country and country not in places[0]:
            places[0] = f"{places[0]}, {country}".strip(", ")
        yield dict(source_id=j.get("id") or (j.get("jobUrl") or "").rstrip("/").split("/")[-1], title=j.get("title"),
                   location="; ".join(x for x in places if x), posted_at=j.get("publishedAt"),
                   description=j.get("descriptionHtml") or j.get("descriptionPlain") or "",
                   employment_type=j.get("employmentType") or "", workplace=j.get("workplaceType") or ("remote" if j.get("isRemote") else ""),
                   salary_min=pay.get("minValue"), salary_max=pay.get("maxValue"), salary_currency=pay.get("currencyCode") or "",
                   salary_interval="hour" if "HOUR" in (pay.get("interval") or "") else "year" if pay else "", url=j.get("jobUrl"))


@adapter("smartrecruiters")
def smartrecruiters(http: Http, src: Source, want: Want):
    _need(src, "board")
    base, seen = f"https://api.smartrecruiters.com/v1/companies/{quote(src.board)}/postings", set()
    for q in src.search or [""]:
        offset = 0
        while len(seen) < src.max_results and offset < 1000:
            page = http.json(base, params={"q": q, "country": "us", "limit": 100, "offset": offset})
            rows = page["content"]
            for r in rows:
                if r["id"] in seen or len(seen) >= src.max_results or not want(r.get("name") or ""):
                    continue
                seen.add(r["id"])
                loc = r.get("location") or {}
                try:
                    d = http.json(f"{base}/{quote(str(r['id']))}")
                except RateLimited:
                    raise
                except SourceError as e:
                    log.warning("%s: one posting could not be read (%s)", src.label, e)
                    continue
                parts = ((d.get("jobAd") or {}).get("sections") or {}).values()
                yield dict(source_id=r["id"], title=r.get("name"), requisition_id=r.get("refNumber") or "", posted_at=r.get("releasedDate"),
                           location=", ".join(x for x in (loc.get("city"), loc.get("region"), (loc.get("country") or "").upper()) if x),
                           workplace="remote" if loc.get("remote") else "hybrid" if loc.get("hybrid") else "",
                           employment_type=(r.get("typeOfEmployment") or {}).get("label") or "",
                           description="".join(f"<h3>{p.get('title', '')}:</h3>{p.get('text', '')}" for p in parts if p),
                           url=d.get("postingUrl") or f"https://jobs.smartrecruiters.com/{src.board}/{r['id']}")
            offset += len(rows)
            if not rows or offset >= page.get("totalFound", 0):
                break


@adapter("workday")
def workday(http: Http, src: Source, want: Want):
    _need(src, "host", "board", "site")
    base, seen = f"https://{src.host}/wday/cxs/{quote(src.board)}/{quote(src.site)}", set()
    for q in src.search or [""]:
        offset = 0
        while len(seen) < src.max_results and offset < 200:
            page = http.json(f"{base}/jobs", "POST", json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q})
            rows = page["jobPostings"]
            for r in rows:
                path = r.get("externalPath")
                if not path or path in seen or len(seen) >= src.max_results or not want(r.get("title") or ""):
                    continue
                seen.add(path)
                try:
                    d = http.json(base + path)["jobPostingInfo"]
                except RateLimited:
                    raise
                except (SourceError, KeyError) as e:
                    log.warning("%s: one posting could not be read (%s)", src.label, e)
                    continue
                yield dict(source_id=path, title=d.get("title") or r.get("title"), requisition_id=d.get("jobReqId") or "",
                           location="; ".join(x for x in [d.get("location"), *(d.get("additionalLocations") or [])] if x) or r.get("locationsText") or "",
                           posted_at=d.get("startDate") or r.get("postedOn"), employment_type=d.get("timeType") or "",
                           workplace=d.get("remoteType") or "", description=d.get("jobDescription") or "",
                           url=d.get("externalUrl") or f"https://{src.host}/{src.site}{path}")
            offset += len(rows)
            # `total` is only reliable on the first page, so an empty or short page ends the loop
            if len(rows) < 20:
                break


@adapter("amazon")
def amazon(http: Http, src: Source, want: Want):
    seen = set()
    for q in src.search or [""]:
        data = http.json("https://www.amazon.jobs/en/search.json", params={
            "base_query": q, "result_limit": min(100, src.max_results), "offset": 0, "sort": "recent", "normalized_country_code[]": "USA"})
        for j in data["jobs"]:
            if j.get("id_icims") in seen:
                continue
            seen.add(j.get("id_icims"))
            body = (f"{j.get('description') or ''}<h3>Basic qualifications:</h3>{j.get('basic_qualifications') or ''}"
                    f"<h3>Preferred qualifications:</h3>{j.get('preferred_qualifications') or ''}")
            yield dict(source_id=j.get("id_icims"), requisition_id=j.get("id_icims") or "", title=j.get("title"), company="Amazon",
                       location=j.get("normalized_location") or j.get("location") or "", posted_at=j.get("posted_date"),
                       employment_type=j.get("job_schedule_type") or "", description=body, url=urljoin("https://www.amazon.jobs", j.get("job_path") or ""))


@adapter("remoteok")
def remoteok(http: Http, src: Source, want: Want):
    for j in http.json("https://remoteok.com/api"):
        if not j.get("position"):
            continue  # the first entry is their terms of use: link back and credit them, which the dashboard does
        yield dict(source_id=j.get("id"), title=j["position"], company=j.get("company"), location=j.get("location") or "", workplace="remote",
                   posted_at=j.get("date") or j.get("epoch"), description=j.get("description") or "", url=j.get("url"),
                   salary_min=j.get("salary_min") or None, salary_max=j.get("salary_max") or None,
                   salary_currency="USD" if j.get("salary_max") else "", salary_interval="year" if j.get("salary_max") else "")


@adapter("remotive")
def remotive(http: Http, src: Source, want: Want):
    for j in http.json("https://remotive.com/api/remote-jobs")["jobs"]:
        pay = parse_salary(j.get("salary") or "") or (None, None, "", "")
        yield dict(source_id=j.get("id"), title=j.get("title"), company=j.get("company_name"), location=j.get("candidate_required_location") or "",
                   workplace="remote", posted_at=j.get("publication_date"), employment_type=j.get("job_type") or "",
                   description=j.get("description") or "", url=j.get("url"),
                   salary_min=pay[0], salary_max=pay[1], salary_currency=pay[2], salary_interval=pay[3])


@adapter("arbeitnow")
def arbeitnow(http: Http, src: Source, want: Want):
    for page in range(1, 4):
        data = http.json("https://www.arbeitnow.com/api/job-board-api", params={"page": page})
        for j in data["data"]:
            yield dict(source_id=j.get("slug"), title=j.get("title"), company=j.get("company_name"), location=j.get("location") or "",
                       workplace="remote" if j.get("remote") else "", posted_at=j.get("created_at"),
                       employment_type=" ".join(j.get("job_types") or []), description=j.get("description") or "", url=j.get("url"))
        if not (data.get("links") or {}).get("next"):
            break


def _ld_jobs(node):
    if isinstance(node, list):
        for n in node:
            yield from _ld_jobs(n)
    elif isinstance(node, dict):
        kinds = node.get("@type")
        if "JobPosting" in (kinds if isinstance(kinds, list) else [kinds]):
            yield node
        yield from _ld_jobs(node.get("@graph"))


@adapter("careers_page")
def careers_page(http: Http, src: Source, want: Want):
    """A company's own page that carries the standard schema.org JobPosting data search engines read."""
    _need(src, "company", "urls")
    for url in src.urls:
        for tag in BeautifulSoup(http.page(url), "html.parser").find_all("script", type="application/ld+json"):
            try:
                data = json.loads(tag.string or "")
            except ValueError:
                continue
            for j in _ld_jobs(data):
                places = j.get("jobLocation") or []
                places = places if isinstance(places, list) else [places]
                adr = [(x.get("address") or {}) for x in places if isinstance(x, dict)]
                loc = "; ".join(", ".join(str(a.get(k)) for k in ("addressLocality", "addressRegion", "addressCountry") if isinstance(a.get(k), str)) for a in adr if isinstance(a, dict))
                ident, kind = j.get("identifier"), j.get("employmentType")
                pay = (j.get("baseSalary") or {}) if isinstance(j.get("baseSalary"), dict) else {}
                val = pay.get("value") if isinstance(pay.get("value"), dict) else {}
                yield dict(source_id=url, title=j.get("title"), company=src.company, location=loc, posted_at=j.get("datePosted"),
                           requisition_id=str(ident.get("value") or "") if isinstance(ident, dict) else str(ident or ""),
                           employment_type=" ".join(kind) if isinstance(kind, list) else kind or "",
                           workplace="remote" if j.get("jobLocationType") == "TELECOMMUTE" else "",
                           salary_min=val.get("minValue"), salary_max=val.get("maxValue"), salary_currency=pay.get("currency") or "",
                           salary_interval=str(val.get("unitText") or "").lower(), description=j.get("description") or "", url=urljoin(url, j.get("url") or url))
