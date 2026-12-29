import http.server
import os
import re
import threading
from pathlib import Path

import pytest

from jobassist.browser import Assistant, assistant
from jobassist.browser.fieldmap import decide, pick_option

HERE = Path(__file__).parent


def f(label="", **kw):
    return dict(label=label, name="", id="", type="text", autocomplete="", placeholder="", group="", options=[]) | kw


@pytest.mark.parametrize("field,value", [
    (f("First Name *"), "Jordan"), (f("Legal last name"), "Example"), (f("Full name"), "Jordan Example"), (f("Email address (required)"), "jordan@example.com"),
    (f(name="job_application[first_name]"), "Jordan"), (f("LinkedIn URL"), "https://www.linkedin.com/in/jordan-example"), (f("Location (City)"), "Austin, TX"), (f(autocomplete="tel"), "555-010-0199"),
    (f("Current company"), "Sample Retail Co"),
])
def test_known_fields(field, value, profile):
    d = decide(field, profile)
    assert (d.action, d.value) == ("fill", value)


@pytest.mark.parametrize("label", [
    "Gender", "Race/Ethnicity", "Are you a protected veteran?", "Disability status", "Will you require sponsorship?", "Are you legally authorized to work in the US?", "Are you a U.S. citizen?",
    "Date of birth", "Have you been convicted of a felony?", "I agree to the terms", "Current salary", "Do you hold a security clearance?", "What are your pronouns?", "Are you at least 18 years of age?",
])
def test_sensitive_fields_are_never_filled(label, profile):
    from jobassist.models import ApprovedAnswer
    profile.approved_answers = [ApprovedAnswer(question=label.strip("?"), answer="Yes")]
    assert decide(f(label), profile).action == "sensitive"


@pytest.mark.parametrize("label", ["Reference email", "Manager phone", "Emergency contact name", "Why us?", "Expected salary", "Company website", "State your interest", "How did you find our LinkedIn page?", "Phone country code", "Preferred first name"])
def test_lookalike_fields_are_left_alone(label, profile):
    assert decide(f(label), profile).action == "unclear"


def test_uploads_and_options(profile):
    assert decide(f("Resume/CV", type="file"), profile).action == "upload"
    assert decide(f("Cover letter", type="file"), profile).action == "unclear"
    assert pick_option(["Texas", "Utah"], "TX") == "Texas" and pick_option(["Yes, now", "Yes, later"], "Yes") is None


def test_code_has_no_way_to_submit():
    src = (Path(assistant.__file__)).read_text()
    assert [x.strip() for x in src.splitlines() if ".click(" in x] == ["opts.nth(names.index(opt)).click(timeout=4000)"]  # only an entry in a drop-down list
    assert ".press(" not in src and "Enter" not in src.split('"""', 2)[2] and ".dispatch_event" not in src and "get_by_role" not in src


@pytest.fixture
def site():
    hits = []

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=str(HERE / "fixtures"))

        def do_GET(self):
            hits.append(self.path)
            super().do_GET()

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", hits
    s.shutdown()


@pytest.fixture
def helper(tmp_path):
    try:
        a = Assistant(tmp_path / "b", headless=True, allow_local=True).__enter__()
    except Exception as e:
        if os.environ.get("REQUIRE_BROWSER"):
            raise
        pytest.skip(f"no browser: {e}")
    yield a
    a.__exit__()


def test_form_is_filled_but_never_sent(site, helper, make_job, profile, tmp_path):
    url, hits = site
    pdf = tmp_path / "resume.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    job = make_job(url=f"{url}/apply.html")
    page = helper.open(job.url)
    assert helper.verify(page, job).ok
    r = helper.fill(page, job, profile, pdf)
    val = lambda n: page.locator(f'[name="{n}"]').first.input_value()
    assert (val("first"), val("last"), val("email"), val("state"), val("country")) == ("Jordan", "Example", "jordan@example.com", "Texas", "United States")
    assert val("phone") == "999"  # what was already there is kept
    assert val("urls[LinkedIn]").endswith("jordan-example")
    assert page.locator('[name="resume"]').evaluate("e => e.files[0].name") == "resume.pdf"
    assert page.locator('[name=hear][value="2"]').is_checked()
    assert val("ref_email") == "" and val("why") == "" and val("gender") == "Choose"
    assert page.locator("[name=q1]:checked, [name=ok]:checked").count() == 0
    assert page.locator('[name="cover"]').evaluate("e => e.files.length") == 0
    assert any("sponsorship" in x for x in r.yours) and "Gender" in r.yours and any("Why" in x and "(required)" in x for x in r.unclear)
    assert not any("submitted" in h for h in hits) and page.url == job.url
    assert helper.fill(page, job, profile, pdf).filled == []  # a second pass changes nothing
    page.locator("button").click()  # your own click still works afterwards
    page.wait_for_url("**/submitted**")


def test_wrong_page_closed_job_and_sign_in(site, helper, make_job, profile):
    url, _ = site
    page = helper.open(f"{url}/apply.html")
    assert not helper.verify(page, make_job(title="Nurse Practitioner")).ok
    page.set_content("<h1>Data Scientist at Acme</h1><p>This job is no longer available</p>")
    assert any("closed" in p for p in helper.verify(page, make_job()).problems)
    page.set_content("<label>Email<input name=email></label><input type=password>")
    r = helper.fill(page, make_job(), profile, None)
    assert "sign in" in r.stop and page.locator("[name=email]").input_value() == ""
    helper.allow_local = False
    assert "not a known hiring site" in helper.fill(page, make_job(), profile, None).stop
