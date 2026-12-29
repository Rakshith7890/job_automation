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
def test_resume_is_one_page_readable_and_true(profile, make_job, settings):
    job = make_job()
    r = make_resume(profile, job, analyze(job.description, job.title), settings)
    info = inspect_pdf(r.pdf)
    assert r.pages == info.pages == 1
    for s in ("Jordan Example", "jordan@example.com", "reducing forecast error by 14%", "PROJECTS", "EDUCATION"):
        assert s in info.text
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
    assert make_resume(profile, job, analyze(job.description), settings).pages == 1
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
