import shutil
from types import SimpleNamespace

import pytest

from jobassist.analysis import analyze
from jobassist.config import ConfigError
from jobassist.facts import faithful_rewrite, unsupported
from jobassist.models import Achievement
from jobassist.resume import ResumeError, make_resume
from jobassist.resume.build import file_stem, plain, tex
from jobassist.resume.pdf import inspect_pdf

latex = pytest.mark.skipif(not shutil.which("pdflatex"), reason="LaTeX is not installed")


def test_special_characters_are_escaped():
    assert tex("50% of R&D_1 {x} \\input{/etc/passwd} $5 #1") == r"50\% of R\&D\_1 \{x\} \textbackslash{}input\{/etc/passwd\} \$5 \#1"
    assert plain("“São” – ok…") == '"São" - ok...'
    with pytest.raises(ResumeError, match="font"):
        plain("名")


@latex
def test_resume_fits_the_page_limit_and_is_readable_and_true(profile, make_job, settings):
    job = make_job()
    r = make_resume(profile, job, analyze(job.description, job.title), settings)
    info = inspect_pdf(r.pdf)
    assert r.pages == info.pages <= 2 and info.length <= settings.resume.max_pages + 0.02
    for s in ("Jordan Example", "jordan@example.com", "reducing forecast error by 14%", "PROJECTS", "EDUCATION"):
        assert s in " ".join(info.text.split())
    at = [info.text.index(h) for h in ("SUMMARY", "EDUCATION", "SKILLS", "EXPERIENCE", "PROJECTS")]
    assert at == sorted(at)
    assert "Kubernetes" in r.not_yours and "Kubernetes" not in info.text
    assert r.coverage >= 0.8 and not unsupported(info.text.replace(profile.contact.phone, ""), profile)


@latex
def test_relevant_projects_are_chosen(profile, make_job, settings):
    settings.resume.projects = 1
    a = analyze("Requirements:\n- RAG, LangChain and LLMs")
    assert "Policy Question Answering" in make_resume(profile, make_job(), a, settings).tex
    b = analyze("Requirements:\n- Kafka, Spark and PostgreSQL")
    assert "Streaming Taxi" in make_resume(profile, make_job(), b, settings).tex


@latex
def test_long_profile_is_trimmed_to_one_page(profile, make_job, settings):
    e = profile.experience[0]
    profile.experience = [e.model_copy(update={"company": f"Company {i}", "achievements": e.achievements * 2}) for i in range(5)]
    settings.resume.bullets_per_job = 8
    job = make_job()
    assert make_resume(profile, job, analyze(job.description), settings).pages <= 2
    profile.experience = profile.experience * 6
    with pytest.raises(ResumeError, match="fit"):
        make_resume(profile, job, analyze(job.description), settings)


@latex
def test_awkward_text_survives(profile, make_job, settings):
    profile.contact.first_name, profile.contact.last_name = "José", "Núñez-O'Brien"
    profile.experience[0].achievements[0].text = "Cut costs by 30% & saved $5K using C# / F_score > 0.9 {beta} ~ \\write18{ls}"
    r = make_resume(profile, make_job(), analyze("Requirements:\n- XGBoost"), settings)
    assert "José" in inspect_pdf(r.pdf).text


def test_invented_facts_are_caught(profile):
    assert unsupported("Improved revenue by 45% with Kubernetes", profile) == ["the number 45", "Kubernetes"]
    assert not unsupported("Reduced forecast error by 14% with XGBoost", profile)
    o = "Built 9 Tableau dashboards used weekly"
    assert faithful_rewrite("Created 9 Tableau dashboards used every week", o, [])
    for bad in ("Built 12 Tableau dashboards", "Built 9 Tableau and Looker dashboards", "Built Tableau dashboards", "Built nine Tableau dashboards for ten teams"):
        assert not faithful_rewrite(bad, o, [])


def fake_client(answer, stop="end_turn"):
    sent = {}

    def parse(**kw):
        sent.update(kw)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(stop_reason=stop, parsed_output=SimpleNamespace(bullets=answer))
    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse))), sent


def test_ai_is_off_by_default_and_needs_two_switches(settings):
    from jobassist.llm import reword
    items, a = [Achievement(text="Built 9 dashboards")], analyze("")
    client, sent = fake_client(["x"])
    assert reword(items, a, settings.llm, client) is items and not sent
    settings.llm.enabled = True
    with pytest.raises(ConfigError):
        reword(items, a, settings.llm, client)
    assert not sent


def test_ai_wording_is_dropped_when_it_changes_a_fact(settings):
    from jobassist.llm import reword
    settings.llm.enabled = settings.llm.allow_candidate_data = True
    items, a = [Achievement(text="Built 9 dashboards"), Achievement(text="Cut cost by 5%")], analyze("")
    client, sent = fake_client(["Created 9 dashboards", "Cut cost by 50%"])
    assert [x.text for x in reword(items, a, settings.llm, client)] == ["Created 9 dashboards", "Cut cost by 5%"]
    assert "example.com" not in str(sent)
    for c in (fake_client(["only one"]), fake_client([], "refusal"), fake_client(RuntimeError("network"))):
        assert reword(items, a, settings.llm, c[0]) == items


def test_file_names_are_safe(profile, make_job):
    assert file_stem(profile, make_job(company="../../A&B", title="Data/ML: Eng"), 4, 2) == "Jordan_Example_A_B_Data_ML_Eng_4_v2"


def test_coursework_is_labelled_and_never_called_professional(profile, make_job, settings):
    from jobassist.analysis import enrich
    from jobassist.matching import match
    from jobassist.resume.build import summary
    p = profile.model_copy(deep=True)
    p.studied = ["5G", "OSPF"]
    job = make_job(title="5G Network Engineer", description="Requirements:\n- Experience with 5G and OSPF")
    a = enrich(job)
    s = summary(p, a)
    assert "Coursework and lab knowledge of 5G and OSPF" in s and "experience in" not in s
    known = match(job, a, p, settings.matching).parts["skills"]
    p.studied = []
    unknown = match(job, a, p, settings.matching).parts["skills"]
    p.skills["Network"] = ["5G", "OSPF"]
    assert unknown < known < match(job, a, p, settings.matching).parts["skills"]


def test_projects_go_first_for_the_titles_you_choose(profile, make_job, settings):
    from jobassist.analysis import enrich
    from jobassist.resume.build import _Plan
    p = profile.model_copy(deep=True)
    p.projects[-2].highlight_for = ["Network Analyst"]
    a = enrich(make_job())
    assert _Plan(p, a, settings, title="Junior Network Analyst").work[0][0].name == p.projects[-2].name
    marked = p.projects[0].name
    p.projects[0].highlight_for = ["Data Scientist"]
    settings.resume.projects = len(p.projects)
    names = [x.name for x, _ in _Plan(p, a, settings, title="Junior Network Analyst").work if x.kind == "project"]
    assert marked not in names or names[-1] == marked


def test_chosen_lines_cover_different_skills():
    from jobassist.models import Achievement
    from jobassist.resume.build import _best
    a, b, c = (Achievement(text=t, skills=k) for t, k in (("One", ["Python", "SQL"]), ("Two", ["Python", "SQL"]), ("Three", ["Docker"])))
    assert _best([a, b, c], {"Python": 3, "SQL": 3, "Docker": 3}, 2) == [a, c]
    b.always = True
    assert _best([a, b, c], {"Python": 3, "SQL": 3, "Docker": 3}, 2) == [b, c]


@latex
def test_your_own_summary_is_used_and_checked(profile, make_job, settings):
    from jobassist.analysis import enrich
    job = make_job()
    a = enrich(job)
    assert "Loves tidy data." in " ".join(make_resume(profile, job, a, settings, own_summary="Loves tidy data.").tex.split())
    with pytest.raises(ResumeError):
        make_resume(profile, job, a, settings, own_summary="Expert in Kubernetes with 12 years of experience.")


def test_later_skill_groups_appear_only_when_asked(profile, make_job, settings):
    from jobassist.analysis import enrich
    from jobassist.resume.build import _Plan, _render
    p = profile.model_copy(deep=True)
    p.skills = {f"Group {i}": ["Excel"] for i in range(5)} | {"Containers": ["Kubernetes"]}
    def tex_for(text):
        a = enrich(make_job(description=text))
        return _render(p, a, _Plan(p, a, settings))[0]
    assert "Containers" in tex_for("Requirements:\n- Kubernetes") and "Containers" not in tex_for("Requirements:\n- SQL")
