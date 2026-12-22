"""One invented person goes through the whole app: key, CV, preferences, jobs, scoring, CV, form, meeting.
No model, no network. Run by tests/test_desktop.py with JP_HOME set. PDFs and forms use the installed Microsoft Edge."""

import json
import time
import zipfile
from pathlib import Path

import pytest
import yaml

import jp
from jp import apply_assist, cv, db, files, llm, pdfs, persona, research, score, tailor
from jp.desktop import api as api_mod
from jp.desktop import interviews, keys, setup, usage

FORMS = Path(__file__).parent.parent / "fixtures" / "forms"
CV_TEXT = """Maya Lindqvist
Customer Support Manager
maya@example.com  +46 70 000 00 00  Malmö, Sweden  linkedin.com/in/maya-example
Profile
Support leader with 9 years in software companies. Builds calm teams and clear processes.
Experience
Support Manager, Nordlys Software, Malmö, 2021-03 to present
Led a team of 14 agents in 3 countries.
Cut first reply time from 9 hours to 2 hours in one year.
Introduced Zendesk and wrote the knowledge base.
Support Agent, Havbris AB, 2016 to 2021
Answered 40 tickets a day by email and phone.
Skills: Zendesk, Intercom, Jira, onboarding, quality reviews
Education: BSc Media and Communication, Malmö University, 2016
Languages: Swedish (native), English (C1)
"""
ok = lambda t: {"text": t, "warn": ""}  # noqa: E731
READ = setup.CV(
    name="Maya Lindqvist", email="maya@example.com", phone="+46 70 000 00 00", city="Malmö", country_code="SE",
    links=["linkedin.com/in/maya-example"], language="en", headline="Customer Support Manager",
    summary="Support leader with 9 years in software companies. Builds calm teams and clear processes.",
    jobs=[setup.Job(title="Support Manager", company="Nordlys Software", location="Malmö", start="2021-03", end="present", contract=False,
                    bullets=["Led a team of 14 agents in 3 countries.", "Cut first reply time from 9 hours to 2 hours in one year.",
                             "Introduced Zendesk and wrote the knowledge base.", "Saved 250,000 euros with Salesforce."]),
          setup.Job(title="Support Agent", company="Havbris AB", location="", start="2016", end="2021", contract=False,
                    bullets=["Answered 40 tickets a day by email and phone."])],
    skills=["Tools: Zendesk, Intercom, Jira"], projects=[], education=["BSc Media and Communication, Malmö University, 2016"],
    languages="Swedish (native), English (C1)", has_degree=True, topics=[["Customer support", "helpdesk"], ["Zendesk"]],
    about="A support manager with 9 years of experience.", suggested_titles=["Senior Customer Support Manager", "Head of Support"])
POSTING = "Customer Support Manager. You lead our support team in Zendesk. " + "We care about clear writing and calm people. " * 12


@pytest.fixture(scope="module")
def api():
    return api_mod.Api()


def good(r):
    assert r["ok"], r
    return r["data"]


def finish(api):
    for _ in range(600):
        t = good(api.state())["task"]
        if not t["running"]:
            assert not t["error"], t["error"]
            return t["result"]
        time.sleep(0.1)
    raise AssertionError("task never ended")


def test_uses_its_own_folder_only():
    assert jp.DESKTOP and jp.SECRETS == jp.ROOT / "secrets" and ".jp" not in str(jp.SECRETS)
    assert llm.backend() == "sdk"  # never a Claude login


def test_key_is_sealed(api, monkeypatch):
    assert good(api.state())["step"] == "key"
    monkeypatch.setattr(keys, "check", lambda k: None if k.startswith("sk-ant") else "bad key")
    assert api.set_key("nope") == {"ok": False, "error": "bad key"}
    good(api.set_key("  sk-ant-test-\n123 "))
    assert keys.load() == "sk-ant-test-123" == llm.api_key()
    assert b"sk-ant" not in keys.FILE.read_bytes()
    assert good(api.state())["step"] == "cv"


def test_docx_and_scans(tmp_path):
    f = tmp_path / "cv.docx"
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    paras = "".join(f"<w:p><w:r><w:t>{l}</w:t></w:r></w:p>" for l in CV_TEXT.splitlines())
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body>{paras}</w:body></w:document>')
    assert "Led a team of 14 agents" in setup.cv_text(f)
    (tmp_path / "empty.txt").write_text("scan", encoding="utf-8")
    with pytest.raises(ValueError, match="almost no text"):
        setup.cv_text(tmp_path / "empty.txt")


def test_cv_import_marks_what_is_not_in_the_cv(api, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "structured", lambda *a, **k: READ)
    f = tmp_path / "cv.txt"
    f.write_text(CV_TEXT, encoding="utf-8")
    api._read_cv(f)
    assert finish(api) == "cv"
    d = good(api.get_cv())
    warned = [b["text"] for j in d["jobs"] for b in j["bullets"] if b["warn"]]
    assert warned == ["Saved 250,000 euros with Salesforce."]


def test_save_cv_and_preferences(api):
    d = good(api.get_cv())
    for line in [d["headline"], d["summary"], d["languages"], *d["skills"], *d["education"], *[b for j in d["jobs"] for b in j["bullets"]]]:
        line["ok"] = not line["warn"]
    assert good(api.save_cv(d)) == {"confirmed": 9, "total": 10}
    assert good(api.state())["step"] == "preferences"
    p = good(api.get_preferences())
    assert "Head of Support" in p["titles"]
    assert not api.save_preferences({"titles": ""})["ok"]
    good(api.save_preferences({**p, "titles": "Senior Customer Support Manager, Support Lead", "avoid": "intern", "country": "Sweden", "country_code": "SE",
                               "pay_amount": "50 000", "pay_currency": "EUR", "pay_per": "year", "work_rights": ["EU"], "places": "Copenhagen"}))
    assert good(api.state())["step"] == "ready"
    t = yaml.safe_load(setup.TARGETS.read_text(encoding="utf-8"))
    assert t["title_filter"]["include"] == ["customer support manager", "support lead"] and t["himalayas"]["country"] == "SE"
    assert "Maya Lindqvist" in persona.prompt("score") and "{" not in persona.prompt("letter", language="English")
    assert persona.get()["variants"] == ["main"]  # the generic persona, nothing left from a developer's own


def test_a_new_cv_file_waits_for_its_ticks(api, monkeypatch, tmp_path):
    """Reading another file must not touch what was confirmed, and its country comes from the preferences."""
    monkeypatch.setattr(llm, "structured", lambda *a, **k: READ)
    f = tmp_path / "new.txt"
    f.write_text(CV_TEXT, encoding="utf-8")
    api._read_cv(f)
    finish(api)
    assert "ok" not in good(api.get_cv())["headline"]                       # the draft, still to be ticked
    good(api.save_preferences(good(api.get_preferences())))
    assert "14 agents" in score.resume_context()                             # confirmed claims survive
    good(api.discard_draft())
    d = good(api.get_cv())
    assert d["headline"]["ok"]
    d.pop("country")
    good(api.save_cv(d))
    assert "Sweden" in yaml.safe_load(setup.LAYOUT.read_text(encoding="utf-8"))["location_line"]["en"]


@pytest.mark.parametrize("text,value", [("50 000", 50000), ("50.000", 50000), ("50,000", 50000), ("1200,50", 1200.5), ("1,200.50", 1200.5), ("1.200,50", 1200.5),
                                        ("1.250.000", 1250000), ("35.5", 35.5), ("600", 600)])
def test_amounts(text, value):
    assert setup.amount(text) == value


def test_amount_refuses_words():
    with pytest.raises(ValueError):
        setup.amount("about 50k")


def test_names_on_forms():
    assert setup.split_name("Maya Anna Lindqvist") == ("Maya Anna", "Lindqvist")
    assert setup.split_name("Ana García López", "García López") == ("Ana", "García López")
    assert setup.split_name("Björk") == ("Björk", "")


def test_unconfirmed_claims_never_render():
    assert "250,000" not in score.resume_context() and "14 agents" in score.resume_context()


def test_pay_rule():
    app = score.applicant()
    assert score.rules("Support Manager", "Salary 30,000 EUR per year", app)[0]
    assert not score.rules("Support Manager", "Salary 60,000 EUR per year", app)[0]
    assert score.rules("Software Engineer", "Bachelor's degree is required.", app)[0] == []


def fake_model(system, prompt, schema, **kw):
    if schema is tailor.Tailoring:
        return schema(emphasis=[], rewrites=[
            tailor.Rewrite(claim_id="c4", text="Led a support team of 14 agents in 3 countries.", why="posting"),
            tailor.Rewrite(claim_id="c5", text="Cut first reply time from 9 hours to 1 hour.", why="nicer"),
            tailor.Rewrite(claim_id="c9", text="MSc Media and Communication, Malmö University, 2016", why="nicer")])
    if schema is research.Brief:
        c = research.Cited(text="They sell software.", sources=["https://example.com"])
        return schema(summary="A company.", what_they_are_doing=[c], why_hiring_this_role=[c], talking_points=["x"], questions_to_ask=["y"])
    if schema is tailor.Letter:
        return schema(greeting="Dear team,", paragraphs=["I led a team of 14 agents in 3 countries."], sign_off="Kind regards,", cited_claim_ids=["c4"])
    if schema is apply_assist.Answers:
        return schema(answers=["I led a team of 14 agents."] * prompt.count("\n1. "), cited_claim_ids=["c4"])
    assert issubclass(schema, score.Assessment)
    return schema(score=81, decision="APPLY", matched=["Zendesk"], missing_must_haves=[], deal_breakers=[], flags=[], cv_variant="main", language="en",
                  cover_letter_requested=False, posting_keywords=["support"], reasoning="Fits.")


def test_add_score_prepare(api, monkeypatch):
    monkeypatch.setattr(llm, "structured", fake_model)
    monkeypatch.setattr(research, "site_pages", lambda *a, **k: [])
    assert not api.add_job({"text": "too short"})["ok"]
    jid = good(api.add_job({"text": POSTING, "role": "Customer Support Manager", "company": "Acme", "url": "https://boards.greenhouse.io/acme/jobs/1"}))["job_id"]
    good(api.score_jobs())
    assert "1 worth a look" in finish(api)
    assert good(api.job(jid))["score"] == 81
    good(api.prepare(jid, True))
    assert finish(api) == "Your CV is ready."
    j = good(api.job(jid))
    pdf = next(f for f in j["files"] if f.startswith("CV - "))
    assert pdf == "CV - Maya Lindqvist - Acme - Customer Support Manager.pdf" and any(f.startswith("Cover letter") for f in j["files"])
    text = pdfs.text(api._folder(jid) / pdf)
    assert "Led a support team of 14 agents" in text and "Malmö, Sweden" in text and "Havbris AB" in text
    assert "to 2 hours" in text and "1 hour." not in text      # a changed number is refused
    assert "BSc Media" in text and "MSc" not in text           # education is never rephrased
    assert "250,000" not in text
    assert j["status"] == "prepped"
    assert not api.open_file(jid, "../../secrets/anthropic_api_key.dpapi")["ok"]


def test_known_job_takes_the_new_text(api):
    new = POSTING + " Now with a night shift."
    r = good(api.add_job({"text": new, "role": "Customer Support Manager", "company": "Acme", "url": "https://boards.greenhouse.io/acme/jobs/1"}))
    assert (r["job_id"], r["created"], r["changed"]) == (1, False, True)
    j = good(api.job(1))
    assert j["posting_text"].endswith("night shift.") and j["status"] == "prepped"
    assert not good(api.add_job({"text": new, "role": "Customer Support Manager", "company": "Acme", "url": "https://boards.greenhouse.io/acme/jobs/1"}))["changed"]


def test_only_real_dead_ends_stop_a_run(api, monkeypatch):
    assert not api_mod.hopeless(llm.LLMError("no complete answer about turkey"))
    assert api_mod.hopeless(llm.LLMError("API error: AuthenticationError: 401")) and api_mod.hopeless(llm.LLMError("API key file missing: x"))
    ids = [good(api.add_job({"text": f"{n} " + POSTING, "role": f"Lead {n}", "company": n}))["job_id"] for n in ("Alder", "Birch")]
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise llm.LLMError("answer did not match the schema")
        return fake_model(*a, **k)
    monkeypatch.setattr(llm, "structured", flaky)
    good(api.score_jobs(ids))
    assert finish(api).startswith("1 scored, 1 worth a look. 1 failed")


def test_form_is_filled_and_never_sent(monkeypatch):
    monkeypatch.setattr(llm, "structured", fake_model)
    con = db.connect()
    seen = {}

    def hold(page, rep):
        seen.update(first=page.eval_on_selector("#first_name", "e => e.value"), cv=page.eval_on_selector("#resume", "e => e.files[0].name"),
                    sent=page.evaluate("window.__submitted"), auth=page.eval_on_selector("#q_auth", "e => e.value"),
                    us=page.eval_on_selector("#q_sponsor", "e => e.value"))
        return "done"
    apply_assist.run(con, 1, url=(FORMS / "greenhouse.html").as_uri(), headless=True, hold=hold)
    assert seen == {"first": "Maya", "cv": "CV - Maya Lindqvist - Acme - Customer Support Manager.pdf", "sent": None, "auth": "Yes", "us": "Yes"}


def test_alert_email_with_windows_newlines(api):
    raw = (Path(__file__).parent.parent / "fixtures" / "linkedin_alert.txt").read_text(encoding="utf-8")
    f = jp.ROOT / "alert.eml"
    f.write_bytes(("From: jobalerts-noreply@linkedin.com\nSubject: jobs\nContent-Type: text/plain; charset=utf-8\n\n" + raw).replace("\r\n", "\n").replace("\n", "\r\n").encode())
    d = api._job_file(f)
    assert d["cards"] > 1 and d["new"] == d["cards"]


def test_titles_lose_their_level_but_not_their_meaning():
    assert setup.search_titles(["Senior Recruiter", "Head of Support", "Lead Data Analyst", "Sr. Project Manager"]) \
        == ["recruiter", "head of support", "data analyst", "project manager"]


def test_job_boards():
    b = setup.board_from_url
    assert b("https://job-boards.greenhouse.io/acme/jobs/12") == {"ats": "greenhouse", "token": "acme"}
    assert b("https://jobs.eu.lever.co/acme") == {"ats": "lever", "token": "acme", "region": "eu"}
    assert b("https://acme.wd3.myworkdayjobs.com/en-US/Careers/job/x") == {"ats": "workday", "token": "acme.wd3/Careers"}
    assert b("https://www.linkedin.com/company/acme") is None


def test_meetings(api, monkeypatch, tmp_path):
    interviews.FOLDER.mkdir(parents=True)
    (interviews.FOLDER / "2026-12-20 1400 Acme intro.md").write_text("---\nyogurt-id: a\n---\n# Acme intro", encoding="utf-8")
    m = good(api.meetings())
    assert m["meetings"][0]["title"] == "Acme intro" and m["meetings"][0]["time"] == "14:00"
    good(api.link_meeting("2026-12-20 1400 Acme intro.md", 1))
    assert "meeting_2026-12-20.md" in good(api.job(1))["files"] and good(api.job(1))["status"] == "interview"
    second = "2026-12-20 1700 Acme again.md"
    (interviews.FOLDER / second).write_text("# Acme again", encoding="utf-8")
    for name in (second, "2026-12-20 1400 Acme intro.md", second):          # linking again refreshes its own copy only
        good(api.link_meeting(name, 1))
    assert "again" in good(api.read_file(1, "meeting_2026-12-20_2.md")) and "intro" in good(api.read_file(1, "meeting_2026-12-20.md"))
    assert "meeting_2026-12-20_3.md" not in good(api.job(1))["files"]
    # JP Notes: refuses without the notice, and keeps settings the person already has
    exe = tmp_path / "JP Notes.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("JP_NOTES_EXE", str(exe))
    assert "recording notice" in api.start_notes()["error"]
    good(api.confirm_recording())
    started = []
    monkeypatch.setattr(interviews.subprocess, "Popen", lambda *a, **k: started.append(a))
    settings = interviews.profile() / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"theme": "dark"}', encoding="utf-8")
    good(api.start_notes())
    s = json.loads(settings.read_text(encoding="utf-8"))
    assert started and s["theme"] == "dark" and s["autoExportFolder"] == str(interviews.FOLDER)


def test_cost_estimate():
    from types import SimpleNamespace as N

    u = N(input_tokens=10_000, output_tokens=1_000, server_tool_use=N(web_search_requests=2))
    assert usage.cost(llm.FAST_MODEL, u) == pytest.approx(0.05)
    m = usage.Meter()
    for _ in range(3):
        m.hook(llm.FAST_MODEL, u)
        m.done("score")
    assert usage.summary()["each"]["score"] == pytest.approx(0.05) and usage.summary()["month"] == 0.15


def test_nothing_personal_or_unsafe_reaches_the_page(api):
    assert not api.open_url("file:///C:/Windows")["ok"] and not api.open_url("javascript:alert(1)")["ok"]
    assert "credit" in api_mod.explain(llm.LLMError("API error: BadRequestError: Your credit balance is too low"))
    assert files.deliverable("CV", None, None) == "CV - Maya Lindqvist.pdf" and cv.PROFILES.parent == jp.DATA


def test_another_apps_package_is_not_ours():
    """This test may run inside some Store app's identity (a terminal, an editor); jp from a checkout is still not packaged."""
    assert jp.store_package() is None and interviews.profile().name == "JP Notes"
