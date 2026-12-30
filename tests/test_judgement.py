"""Analysis, eligibility, scoring and scam checks."""
import pytest

from jobassist.analysis import analyze, enrich
from jobassist.config import Matching
from jobassist.matching import match
from jobassist.models import Job, Safety
from jobassist.scam import check
from jobassist.skills import find_skills, mentions


def m(job, profile):
    return match(job, analyze(job.description, job.title), profile, Matching())


def test_sections_split_required_from_preferred(make_job):
    a = analyze(make_job().description)
    assert {"Python", "SQL", "Machine Learning", "Airflow"} <= set(a.required_skills)
    assert set(a.preferred_skills) == {"Snowflake", "Docker", "Kubernetes"}
    assert (a.min_years, a.years_verified, a.degree) == (1, True, 2)


@pytest.mark.parametrize("line,years", [
    ("3+ years of experience in data", 3), ("Minimum of five years of professional experience", 5), ("two (2) years of work experience", 2),
    ("2-4 years of experience", 2), ("0 to 3 years experience in analytics", 0), ("For over 20 years our company has been working in health", None),
    ("7+ years of engineering experience - customer-facing work is highly desirable", 7), ("5 years of frontend experience preferred", None),
    ("Bachelor's degree - preferably in Computer Science - and at least 5 years of relevant experience", 5), ("A degree plus one(1) year of experience", 1),
    ("Equity vests over 4 years of working here", None), ("You must be 18 years of age", None),
])
def test_years(line, years):
    assert analyze(f"Requirements:\n- {line}").min_years == years


def test_years_alternatives_and_minimums():
    assert analyze("Requirements:\n5+ years of experience in software\n3+ years of experience with SQL").min_years == 5
    assert analyze("Requirements:\nBS degree and 5+ years of experience\nMS degree and 2+ years of experience").min_years == 2


@pytest.mark.parametrize("text,skill,present", [
    ("Go to market strategy", "Go", False), ("Services in Go and Rust", "Go", True), ("R&D team", "R", False), ("Python, R, SQL", "R", True),
    ("You excel at details", "Excel", False), ("Advanced Excel", "Excel", True), ("JavaScript apps", "Java", False), ("C++ and C#", "C++", True),
    ("sparked interest", "Spark", False), ("storage drag", "RAG", False), ("html pages", "Machine Learning", False),
])
def test_ambiguous_skill_names(text, skill, present):
    assert mentions(text, skill) is present


def test_skill_aliases():
    assert find_skills("sklearn and k8s with Postgres") == ["Scikit-learn", "Kubernetes", "PostgreSQL"]


@pytest.mark.parametrize("line,blocked", [
    ("We are unable to sponsor visas at this time.", True), ("Must be authorized to work without sponsorship now or in the future.", True),
    ("Visa sponsorship is not available.", True), ("We do sponsor visas!", False), ("Visa sponsorship available.", False),
    ("Will you now or in the future require sponsorship?", False), ("You must be a U.S. citizen.", True),
    ("Applicants must be a U.S. citizen or permanent resident.", True), ("Must be a U.S. citizen, permanent resident, or otherwise authorized to work.", False),
    ("This position is restricted to US citizens or lawful permanent residents", True), ("This position requires U.S. person status", True), ("Build executive sponsorship, not just a platform", False),
    ("We do sponsor visas! However, we are not able to sponsor visas for every role", False), ("U.S. citizenship is not required.", False),
    ("Active Secret clearance required.", True), ("Ability to obtain a security clearance is required.", False), ("A security clearance is not required.", False),
])
def test_authorization_blockers(line, blocked, make_job, profile):
    r = m(make_job(description=make_job().description + "\n" + line), profile)
    assert (not r.eligible) is blocked
    if blocked:
        assert r.category == "Ineligible" and r.blockers[0].verified and r.blockers[0].evidence


def test_unknown_authorization_is_asked_not_guessed(make_job, profile):
    profile.work_authorization.requires_sponsorship = None
    r = m(make_job(description="We cannot sponsor visas."), profile)
    assert r.eligible and any("sponsor" in c for c in r.check_yourself)


def test_score_does_not_hide_a_blocker(make_job, profile):
    good = m(make_job(), profile)
    bad = m(make_job(description=make_job().description + "\nWe do not sponsor visas."), profile)
    assert good.category == "Strong match" and bad.score == good.score and bad.category == "Ineligible"


def test_experience_gap_and_phd(make_job, profile):
    assert not m(make_job(description="Requirements:\n8+ years of experience in data science"), profile).eligible
    assert not m(make_job(description="Requirements:\nPhD in Statistics"), profile).eligible
    assert m(make_job(description="Requirements:\nMaster's or PhD in Statistics"), profile).eligible


def test_years_limit(make_job, profile):
    cfg = Matching(max_required_years=2)
    three = analyze_and_match("Requirements:\n- 3+ years of experience in data science", make_job, profile, cfg)
    assert not three.eligible and "your limit is 2" in three.blockers[0].text
    assert analyze_and_match("Requirements:\n- 2+ years of experience in data science", make_job, profile, cfg).eligible


def test_no_sponsorship_ranks_lower(make_job, profile):
    w = profile.work_authorization
    w.requires_sponsorship, w.authorized_until, w.student_authorization = True, "2099-01", True
    text = "Requirements:\n- Python\nVisa sponsorship is not available for this role."
    plain, lower = (analyze_and_match(text, make_job, profile, Matching(no_sponsorship_penalty=n)) for n in (0, 15))
    assert lower.eligible and abs(plain.score - lower.score - 15) < 0.11


def analyze_and_match(text, make_job, profile, cfg):
    job = make_job(description=text)
    return match(job, analyze(text), profile, cfg)


def test_missing_skills_are_named(make_job, profile):
    r = m(make_job(description="Requirements:\nScala and Kubernetes and Python"), profile)
    assert {x.text for x in r.missing} >= {"Scala", "Kubernetes"} and "Python" not in {x.text for x in r.missing}


def test_weights_are_applied(make_job, profile):
    r = m(make_job(), profile)
    assert r.score == round(sum(r.parts[k] * r.weights[k] for k in r.parts), 1)


@pytest.mark.parametrize("text", [
    "A registration fee of $50 applies.", "You will purchase a laptop and we will reimburse you.", "Salary is paid in Bitcoin.",
    "We will mail you a check to deposit.", "Please send your bank account details.", "Do not worry, just pay the training fee.",
])
def test_scams_are_caught(text, make_job):
    r = check(make_job(description=text))
    assert r.safety is Safety.SUSPICIOUS and r.reasons


@pytest.mark.parametrize("text", [
    "We will never ask you to pay an application fee.", "Beware of fraud: we do not ask for bank account details.",
    "Perks include gift cards on your birthday.", "Build fraud models for a cryptocurrency exchange.", "We pay well and value our deposits team.",
    "Improve Social Security benefits systems.",
])
def test_honest_posts_are_not_flagged(text, make_job):
    assert check(make_job(description=text)).safety is Safety.OK


def test_links(make_job):
    assert check(make_job(url="https://bit.ly/x")).safety is Safety.SUSPICIOUS
    assert check(make_job(url="https://acme-careers.xyz/1")).safety is Safety.CAUTION
    assert check(make_job(url="https://careers.acme.com/1")).safety is Safety.OK
    assert check(make_job(url="https://greenhouse.io.evil.com/1")).safety is Safety.CAUTION


def test_html_list_items_are_not_mistaken_for_headings():
    from jobassist.normalize import html_to_text
    t = html_to_text("<h3>Preferred qualifications</h3><ul><li><p>Experience with Spark</p></li><li>Kafka</li></ul>")
    assert t.splitlines() == ["Preferred qualifications", "- Experience with Spark", "- Kafka"]
    assert analyze(t).preferred_skills == ["Spark", "Kafka"]


@pytest.mark.parametrize("line,blocked", [
    ("Active US security clearance, or eligibility and willingness to obtain one", False), ("Active Top Secret clearance with eligibility and willingness to obtain SCI", True),
    ("An active TS/SCI clearance, or eligibility to obtain one.", False), ("This role will require an active TS security clearance", True),
])
def test_clearance_you_can_obtain_later(line, blocked, make_job, profile):
    r = m(make_job(description=line), profile)
    assert (not r.eligible) is blocked
    if not blocked:
        assert any("clearance" in c for c in r.check_yourself)


def test_phrasing_from_real_postings():
    a = analyze("In this role, you will:\n- Use Kafka\nYou might thrive in this role if you:\n- Have 5+ years of software experience, ideally with Rust\n- Know Python\nStrong candidates may also have:\n- Scala")
    assert (a.min_years, a.years_verified) == (5, True) and a.required_skills == ["Python"] and a.preferred_skills == ["Rust", "Scala"] and a.mentioned_skills == ["Kafka"]
    assert analyze("Requirements:\n- MS plus 6 years, or BS plus 8 years, of experience").min_years == 6
    long = "The team began long ago and has worked with public agencies on hard problems for 15+ years of experience in the field. " * 3
    assert analyze(long).min_years is None
    assert not analyze("Requirements:\n- PhD or equivalent research experience").degree_verified


def test_thin_postings_are_not_strong_matches(make_job, profile):
    r = m(make_job(description="Requirements:\nPython"), profile)
    assert r.category != "Strong match" and r.parts["skills"] < 0.85


@pytest.mark.parametrize("line,blocked", [
    ("Visa sponsorship is not available for this position", False), ("Work authorization is required (CPT/OPT is accepted) - visa sponsorship is unavailable", False),
    ("Authorization to work in the United States without current or future visa sponsorship.", True), ("We cannot consider candidates on OPT or CPT.", True),
    ("Know CPT codes, not just ICD-10", False),
    ("Employment is contingent on either verifying U.S. Person status (e.g. U.S. citizen, U.S. permanent resident) or obtaining any necessary license", False),
    ("Opt in to our newsletter, not required", False),
])
def test_working_now_without_sponsorship_but_needing_it_later(line, blocked, make_job, profile):
    w = profile.work_authorization
    w.authorized_until, w.student_authorization = "2099-01", True
    r = m(make_job(description=line), profile)
    assert (not r.eligible) is blocked
    if "available" in line:
        assert any("2099-01" in c for c in r.check_yourself)
        w.authorized_until = "2020-01"
        assert not m(make_job(description=line), profile).eligible


def test_anywhere_in_the_us(make_job, profile):
    profile.preferences.locations = []
    assert m(make_job(location="Boise, ID"), profile).parts["preferences"] == 1


def test_network_skills_are_recognised():
    from jobassist.skills import find_skills
    got = set(find_skills("Configure Cisco Catalyst switches, FortiGate firewalls, LACP trunks, 802.1X with RADIUS, WAN links and OSPF"))
    assert {"Cisco", "Fortinet", "Firewalls", "EtherChannel", "802.1X", "LAN/WAN", "OSPF"} <= got
    assert not {"LAN/WAN", "NAT", "Cisco"} & set(find_skills("A plan to be a catalyst for change, wan or nat"))


def test_other_roles_need_a_close_match(profile, settings):
    from jobassist.matching import close_match
    def close(text):
        job = Job(source="x", source_id="1", title="Engineer", company="A", url="https://a.com/1", location="Austin, TX", description=text)
        a = enrich(job)
        return close_match(match(job, a, profile, settings.matching), a, profile, settings.matching)
    assert close("Requirements:\n- Python, SQL, Airflow and Snowflake\n- Docker")
    assert not close("Requirements:\n- Python\n- Rust, Scala, Go, Kubernetes and Terraform")
    assert not close("Requirements:\n- Python, SQL, Airflow and Snowflake\n- U.S. citizenship is required")
    wants_a_year = "Requirements:\n- 1+ years of experience with Python, SQL, Airflow and Snowflake\n- Docker"
    assert close(wants_a_year)
    for e in profile.experience:  # the same skills, but only from courses and projects
        e.counts_as_professional = False
    assert not close(wants_a_year)


def test_years_far_from_the_word_experience():
    a = analyze("Basic qualifications:\n- 4+ years of automation scripting using Python, Bash, Shell and/or Perl, or a similar language experience")
    assert a.min_years == 4 and a.years_verified


def test_seven_or_more_years():
    a = analyze("Requirements:\n- Seven or more years of experience in network security engineering")
    assert a.min_years == 7 and a.years_verified


def test_years_instead_of_a_degree_are_not_a_firm_minimum():
    a = analyze("Basic Qualifications:\n- Bachelor's Degree in Engineering, or at least 6 years of experience in network engineering")
    assert not a.years_verified


def test_at_a_minimum_heading_means_required():
    a = analyze("At a minimum, we would like you to have:\n- 5 years of direct experience in a network security role\nIt's preferred if you have:\n- Python")
    assert a.min_years == 5 and a.years_verified and a.preferred_skills == ["Python"]
