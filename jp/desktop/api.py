"""Everything the window can ask for. The page calls these methods; each answers {ok, data} or {ok: False, error}.

Slow work (reading a CV, searching, scoring, preparing, filling a form) runs one at a time on a worker thread; the page
polls `state()`. No method submits an application, sends a message or opens LinkedIn on its own.
"""

from __future__ import annotations

import functools
import json
import os
import re
import threading
import traceback
from datetime import date
from pathlib import Path

from jp import DATA, OUT, db, llm, persona, score
from jp.desktop import PRIVACY_URL, SUPPORT_URL, __version__, interviews, keys, setup, usage

# CV: what the person confirmed. DRAFT: a CV that was read and waits for their ticks; it never replaces CV by itself.
CV, DRAFT, PREFS = DATA / "cv.json", DATA / "cv_draft.json", DATA / "preferences.json"
LOG = DATA / "app.log"
SHOWN = ("new", "review", "apply", "prepped", "applied", "interview", "offer", "rejected", "withdrawn", "skip")
CONSOLE = "https://platform.claude.com/settings/keys"

os.environ.setdefault("JP_SCORE_MODEL", llm.FAST_MODEL)  # scoring runs on many jobs: the cheaper model


class Problem(ValueError):
    """Something to tell the person in plain words."""


def explain(e: Exception) -> str:
    if isinstance(e, (Problem, ValueError)) and not isinstance(e, UnicodeError) and type(e).__name__ in ("Problem", "ValueError"):
        return str(e)
    text = f"{type(e).__name__}: {e}"
    low = text.lower()
    for words, msg in (
        (("credit balance", "billing"), "Your Anthropic account has no credit left. Add credit in the Anthropic Console, then try again."),
        (("authenticationerror", "api key file missing"), "Your API key is missing or no longer works. Paste a new one in Settings."),
        (("ratelimiterror", "overloaded"), "Anthropic is busy or your account reached its limit. Wait a few minutes and try again."),
        (("apiconnection", "connecterror", "err_internet", "getaddrinfo"), "No internet connection. Check it and try again."),
        (("msedge", "executable doesn't exist", "is not found at"), "JP needs Microsoft Edge to make PDFs and fill forms. Install or repair Edge, then try again."),
        (("claims guard",), "The CV was stopped because a line could not be traced to what you confirmed. Try again; if it repeats, check your CV in Settings."),
    ):
        if any(w in low for w in words):
            return msg
    if type(e).__name__ == "HandOver":
        return str(e)[:1].upper() + str(e)[1:]
    return f"Something went wrong ({text[:200]}). Details are in the log (Settings)."


def _log(e: Exception) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"\n{db.now()}  {''.join(traceback.format_exception(e))}")
    except OSError:
        pass


def answer(fn):
    @functools.wraps(fn)
    def wrapped(*a, **k):
        try:
            return {"ok": True, "data": fn(*a, **k)}
        except Exception as e:
            if type(e).__name__ not in ("Problem", "ValueError"):
                _log(e)
            return {"ok": False, "error": explain(e)}
    return wrapped


def hopeless(e: Exception) -> bool:
    """True when every further model call would fail the same way: no credit, bad key, limit reached, no connection."""
    return isinstance(e, llm.LLMError) and bool(re.search(
        r"credit balance|usage limit|AuthenticationError|PermissionDeniedError|RateLimitError|APIConnectionError|API key file missing", str(e)))


class Task:
    def __init__(self, kind: str, title: str, total: int = 0):
        self.kind, self.title, self.total = kind, title, total
        self.done = 0
        self.line = ""
        self.running, self.error, self.result = True, None, None
        self.cancel = threading.Event()

    def view(self) -> dict:
        return {k: getattr(self, k) for k in ("kind", "title", "total", "done", "line", "running", "error", "result")}


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class Api:
    def __init__(self, window=None):
        self._window = window
        self._task: Task | None = None
        self._lock = threading.Lock()
        self._meter = usage.Meter()
        self._form = threading.Event()
        self._form_action = "done"
        llm.usage_hooks[:] = [self._meter.hook]

    # ---- plumbing (underscore: not visible to the page)
    def _start(self, kind: str, title: str, work, total: int = 0) -> dict:
        with self._lock:
            if self._task and self._task.running:
                raise Problem(f"JP is still busy: {self._task.title}. Wait for it to finish, or stop it.")
            t = self._task = Task(kind, title, total)

        def run():
            try:
                t.result = work(t)
            except Exception as e:
                _log(e)
                t.error = explain(e)
            finally:
                self._meter.pending = 0.0
                t.running = False

        threading.Thread(target=run, daemon=True, name=f"jp-{kind}").start()
        return t.view()

    def _con(self):
        return db.connect()

    def _pick(self, kinds: tuple[str, ...]) -> Path | None:
        import webview

        found = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False, file_types=kinds)
        return Path(found[0]) if found else None

    def _step(self) -> str:
        if not keys.FILE.exists() or keys.load() is None:
            return "key"
        if not setup.RESUME.exists():
            return "cv"
        return "ready" if setup.TARGETS.exists() and setup.APPLICANT.exists() else "preferences"

    # ---- app
    @answer
    def state(self):
        return {"version": __version__, "step": self._step(), "task": self._task.view() if self._task else None,
                "usage": usage.summary(), "name": persona.name(), "links": {"support": bool(SUPPORT_URL), "privacy": bool(PRIVACY_URL)},
                "notes": {"installed": interviews.exe() is not None, "consented": interviews.consented()}}

    @answer
    def stop_task(self):
        if self._task:
            self._task.cancel.set()
            self._form_action = "done"
            self._form.set()

    @answer
    def dismiss_task(self):
        if self._task and not self._task.running:
            self._task = None

    @answer
    def open_url(self, url: str):
        if not re.match(r"https?://", url or "", re.I):
            raise Problem("That is not a web address.")
        os.startfile(url)

    @answer
    def open_console(self):
        os.startfile(CONSOLE)

    @answer
    def open_link(self, which: str):
        """Our own support and privacy addresses, by name: the page never supplies them."""
        url = {"support": SUPPORT_URL, "privacy": PRIVACY_URL}.get(which)
        if not url:
            raise Problem("This version has no address for that.")
        os.startfile(url)

    @answer
    def open_data_folder(self):
        os.startfile(DATA.parent)

    # ---- setup
    @answer
    def set_key(self, key: str):
        key = re.sub(r"\s+", "", key or "")
        if not key:
            raise Problem("Paste your API key first.")
        bad = keys.check(key)
        if bad:
            raise Problem(bad)
        keys.save(key)

    @answer
    def forget_key(self):
        keys.forget()

    @answer
    def import_cv(self):
        path = self._pick(("CV files (*.pdf;*.docx;*.txt;*.md)",))
        return self._read_cv(path) if path else None

    def _read_cv(self, path: Path) -> dict:
        text = setup.cv_text(path)

        def work(t: Task):
            t.line = "Reading your CV. This takes about a minute."
            cv = setup.read_cv(text)
            self._meter.done("import")
            _write_json(DRAFT, cv)
            return "cv"
        return self._start("import", "Reading your CV", work)

    @answer
    def get_cv(self):
        return _read_json(DRAFT, None) or _read_json(CV, None)

    @answer
    def discard_draft(self):
        """Leaving the review of a new file without saving keeps the confirmed CV."""
        if CV.exists():
            DRAFT.unlink(missing_ok=True)

    @answer
    def save_cv(self, cv: dict):
        prefs = _read_json(PREFS, None)
        if prefs:  # a newly read file does not know the country chosen in the preferences
            cv["country"] = prefs.get("country") or cv.get("country") or ""
        counts = setup.save_cv(cv)
        _write_json(CV, cv)
        DRAFT.unlink(missing_ok=True)
        if prefs and setup.APPLICANT.exists():  # name, links and summary also live in the preferences files
            setup.save_preferences(prefs, cv)
        return counts

    @answer
    def get_preferences(self):
        cv = _read_json(CV, {})
        return _read_json(PREFS, None) or {
            "titles": ", ".join(cv.get("suggested_titles", [])), "about": cv.get("about", ""),
            "country_code": cv.get("country_code", ""), "has_degree": cv.get("has_degree", False), "modes": ["remote", "hybrid", "on-site"]}

    @answer
    def save_preferences(self, p: dict):
        cv = _read_json(CV, None)
        if not cv:
            raise Problem("Add your CV first.")
        cv["country"] = p.get("country") or ""
        setup.save_preferences(p, cv)
        setup.save_cv(cv)  # the CV's contact line shows the country
        _write_json(CV, cv)
        _write_json(PREFS, p)

    @answer
    def companies(self):
        return [{"name": c["name"], "ats": c["ats"], "mine": bool(c.get("mine"))} for c in setup.current_companies()]

    @answer
    def add_company(self, name: str, url: str):
        return setup.add_company(name or "", url or "")

    # ---- jobs
    @answer
    def jobs(self, status: str = "", text: str = ""):
        con = self._con()
        try:
            counts = dict(con.execute("SELECT status, COUNT(*) FROM jobs WHERE dup_of IS NULL GROUP BY status").fetchall())
            sql = ("SELECT job_id, company, role, location, status, score, source, follow_up_on, full_text, created_at FROM jobs "
                   "WHERE dup_of IS NULL")
            args: list = []
            if status == "open":
                sql += " AND status IN ('new', 'review', 'apply', 'prepped')"
            elif status:
                sql += " AND status = ?"
                args.append(status)
            if text.strip():
                sql += " AND (company LIKE ? OR role LIKE ? OR location LIKE ?)"
                args += [f"%{text.strip()}%"] * 3
            rows = con.execute(sql + " ORDER BY COALESCE(score, -1) DESC, job_id DESC LIMIT 400", args).fetchall()
            unscored = con.execute("SELECT COUNT(*) FROM jobs WHERE score IS NULL AND status = 'new' AND dup_of IS NULL").fetchone()[0]
            due = [r[0] for r in con.execute("SELECT job_id FROM jobs WHERE status = 'applied' AND follow_up_on <= ?", (date.today().isoformat(),))]
            return {"jobs": [dict(r) for r in rows], "counts": {s: counts.get(s, 0) for s in SHOWN}, "unscored": unscored, "due": due}
        finally:
            con.close()

    @answer
    def job(self, job_id: int):
        from jp import rate
        from jp.apply_assist import detect_ats

        con = self._con()
        try:
            j = dict(db.get_job(con, int(job_id)))
            pay = rate.find(j["posting_text"])
            folder = Path(j["out_dir"]) if j["out_dir"] else None
            files = sorted(f.name for f in folder.iterdir() if f.suffix in (".pdf", ".md")
                           and f.name not in ("score.md", "tailor_log.md", "CV.md")) if folder and folder.is_dir() else []
            link = j["apply_url"] or j["url"] or ""
            return {**{k: j[k] for k in ("job_id", "company", "role", "location", "status", "score", "posting_text", "full_text",
                                         "applied_on", "follow_up_on", "notes", "source", "posted_at")},
                    "url": j["url"] or link, "form": detect_ats(link) if link else "", "pay": pay.text if pay else "",
                    "why": _read_json(folder / "score.json", None) if folder else None, "files": files,
                    "why_rules": self._rule_reasons(folder)}
        finally:
            con.close()

    @staticmethod
    def _rule_reasons(folder: Path | None) -> list[str]:
        """Deal-breakers and flags from score.md, the only place that has the ones found without the model."""
        try:
            md = (folder / "score.md").read_text(encoding="utf-8")
        except (OSError, TypeError):
            return []
        m = re.search(r"## Deal-breakers\n(.*?)(?:\n\n|\Z)", md, re.S)
        return [l[2:] for l in m[1].splitlines() if l.startswith("- ")] if m else []

    @answer
    def add_job(self, d: dict):
        from jp.intake import manual

        text, url = (d.get("text") or "").strip(), (d.get("url") or "").strip()
        if len(text) < 200:
            raise Problem("Paste the whole job description (at least a few paragraphs).")
        if url and not re.match(r"https?://", url, re.I):
            raise Problem("The link should start with https://")
        g_role, g_company = manual.guess_role_company(text, {})
        role, company = (d.get("role") or "").strip() or g_role, (d.get("company") or "").strip() or g_company
        if not company or not role:
            raise Problem("Fill in the job title and the company.")
        con = self._con()
        try:
            ref, before = db.url_key(url) or db.text_ref(company, role, text[:2000]), {}
            for r in con.execute("SELECT job_id, posting_text FROM jobs"):
                before[r["job_id"]] = r["posting_text"]
            jid, created = db.add_job(con, source="manual", source_ref=ref, company=company, role=role, url=url or None, posting_text=text, full_text=1)
            changed = not created and before.get(jid) != text
            if changed:  # the newest text counts, and an old score was about the old one
                j = db.get_job(con, jid)
                fields = {"posting_text": text, "full_text": 1}
                if j["status"] in ("new", "skip", "review", "apply"):
                    fields |= {"score": None, "decision": None, "status": "new"}
                db.update_job(con, jid, **fields)
            return {"job_id": jid, "created": created, "changed": changed}
        finally:
            con.close()

    @answer
    def import_job_file(self):
        path = self._pick(("Job alert email or saved posting (*.eml;*.pdf;*.html;*.htm;*.txt)",))
        return self._job_file(path) if path else None

    def _job_file(self, path: Path) -> dict:
        from jp.intake import manual

        text, hints = manual.read_file(path)
        con = self._con()
        try:
            cards = manual.alert_jobs(text, hints)
            if cards:
                return {"cards": len(cards), "new": sum(db.add_job(con, **c)[1] for c in cards)}
        finally:
            con.close()
        role, company = manual.guess_role_company(text, hints)
        return {"fill": {"text": text, "url": hints.get("url") or "", "role": role or "", "company": company or ""}}

    @answer
    def set_status(self, job_id: int, status: str):
        con = self._con()
        try:
            db.set_status(con, int(job_id), status)
        finally:
            con.close()

    @answer
    def find_jobs(self):
        from jp import dupes
        from jp.intake import ats

        def work(t: Task):
            con = self._con()
            try:
                before = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
                for line in ats.pull_all(con):
                    t.done += 1
                    t.line = re.sub(r"\s+", " ", line)[:120]
                    if t.cancel.is_set():
                        break
                dupes.mark(con)
                new = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] - before
                return f"{new} new job{'' if new == 1 else 's'} found."
            finally:
                con.close()
        n = len([c for c in setup.current_companies() if c.get("enabled", True)])
        return self._start("find", "Looking for new jobs", work, n + 2)

    @answer
    def score_jobs(self, ids: list | None = None, limit: int = 25):
        con = self._con()
        try:
            todo = [int(i) for i in ids] if ids else [r[0] for r in con.execute(
                "SELECT job_id FROM jobs WHERE score IS NULL AND status = 'new' AND dup_of IS NULL ORDER BY full_text DESC, job_id DESC LIMIT ?",
                (max(1, min(int(limit), 100)),))]
        finally:
            con.close()
        if not todo:
            raise Problem("There are no new jobs to score.")

        def work(t: Task):
            con = self._con()
            try:
                app, resume = score.applicant(), score.resume_context()
                good, lost, failed = 0, 0, None
                for jid in todo:
                    if t.cancel.is_set():
                        break
                    j = db.get_job(con, jid)
                    t.line = f"{j['company'] or ''}: {j['role'] or ''}"
                    try:
                        good += score.score_job(con, jid, app=app, resume=resume)[0] in ("APPLY", "REVIEW")
                        self._meter.done("score")
                    except Exception as e:
                        _log(e)
                        failed = e
                        lost += 1
                        if hopeless(e):
                            raise
                    t.done += 1
                if failed and lost == t.done:
                    raise failed
                return f"{t.done - lost} scored, {good} worth a look." + (f" {lost} failed: {explain(failed)}" if failed else "")
            finally:
                con.close()
        return self._start("score", "Scoring jobs against your profile", work, len(todo))

    @answer
    def prepare(self, job_id: int, letter: bool = False):
        from jp import research, tailor

        con = self._con()
        try:
            j = db.get_job(con, int(job_id))
        finally:
            con.close()
        if not j["full_text"]:
            raise Problem("Only the alert email is known for this job. Open the posting, copy its text, and add it here first.")

        def work(t: Task):
            con = self._con()
            try:
                if j["score"] is None:
                    t.line = "Scoring the job first"
                    score.score_job(con, j["job_id"])
                    self._meter.done("score")
                if t.cancel.is_set():
                    return "Stopped."
                t.done, t.line, note = 1, "Reading up on the company", ""
                try:
                    research.brief(con, j["job_id"])
                except Exception as e:  # useful, not essential
                    if hopeless(e):
                        raise
                    _log(e)
                    note = " The company brief failed; the CV is fine."
                if t.cancel.is_set():
                    return "Stopped."
                t.done, t.line = 2, "Choosing what to put first and making the PDF"
                p = tailor.prepare(con, j["job_id"], letter=bool(letter))
                self._meter.done("prep")
                if p.letter_problems:
                    note += " The cover letter said something your CV does not support, so it was not turned into a PDF."
                if db.get_job(con, j["job_id"])["status"] in ("new", "skip", "review", "apply"):
                    db.set_status(con, j["job_id"], "prepped")
                t.done = 3
                return "Your CV is ready." + note
            finally:
                con.close()
        return self._start("prep", f"Preparing your CV for {j['company']}", work, 3)

    @answer
    def fill_form(self, job_id: int, url: str = ""):
        from jp import apply_assist as aa

        url = (url or "").strip()
        if url and not re.match(r"https?://", url, re.I):
            raise Problem("The form's address should start with https://")
        con = self._con()
        try:
            j = db.get_job(con, int(job_id))
        finally:
            con.close()
        if aa.detect_ats(url or j["apply_url"] or j["url"] or "") in ("himalayas", "rwfa", "linkedin"):
            raise Problem("This job is listed on a job board. Open the posting, click Apply there yourself, and when the employer's own form "
                          "opens, paste its address here." if not url else "JP does not fill LinkedIn or job-board pages. Paste the employer's own form.")
        self._form.clear()

        def hold(page, rep):
            t = self._task
            t.result = {"filled": rep.filled, "attached": rep.attached, "drafted": rep.drafted, "left": rep.left_for_you}
            t.line = "Check every field in the Edge window, then press Submit there yourself."
            t.done = 1
            while not self._form.is_set():
                try:
                    page.wait_for_timeout(400)
                    if not page.context.pages:
                        return "done"
                except Exception:  # the window was closed; another tab of the form may still be open
                    try:
                        page = page.context.pages[-1]
                    except Exception:
                        return "done"
            self._form.clear()
            t.line, t.done = "Filling this page", 0
            return self._form_action

        def work(t: Task):
            t.line = "Opening the form in Microsoft Edge"
            con = self._con()
            try:
                rep = aa.run(con, j["job_id"], url=url or None, hold=hold)
                return {"filled": rep.filled, "attached": rep.attached, "drafted": rep.drafted, "left": rep.left_for_you}
            finally:
                con.close()
        return self._start("form", f"Application form: {j['company']}", work, 1)

    @answer
    def form_action(self, action: str):
        self._form_action = "next" if action == "next" else "done"
        self._form.set()

    # ---- files
    def _folder(self, job_id: int) -> Path:
        from jp.paths import job_dir

        con = self._con()
        try:
            return job_dir(con, db.get_job(con, int(job_id)))
        finally:
            con.close()

    @answer
    def open_file(self, job_id: int, name: str):
        f = self._folder(job_id) / Path(name).name
        if f.suffix not in (".pdf", ".md") or not f.is_file():
            raise Problem("That file is gone.")
        os.startfile(f)

    @answer
    def read_file(self, job_id: int, name: str):
        f = self._folder(job_id) / Path(name).name
        if f.suffix != ".md" or not f.is_file():
            raise Problem("That file is gone.")
        return f.read_text(encoding="utf-8")[:200_000]

    @answer
    def open_folder(self, job_id: int = 0):
        OUT.mkdir(parents=True, exist_ok=True)
        os.startfile(self._folder(job_id) if job_id else OUT)

    # ---- interviews
    @answer
    def meetings(self):
        con = self._con()
        try:
            jobs = [dict(r) for r in con.execute("SELECT job_id, company, role FROM jobs WHERE status IN ('applied', 'interview', 'offer', 'prepped') "
                                                 "ORDER BY status = 'interview' DESC, updated_at DESC LIMIT 200")]
        finally:
            con.close()
        return {"meetings": interviews.listing(), "jobs": jobs}

    @answer
    def confirm_recording(self):
        interviews.consent()

    @answer
    def start_notes(self):
        interviews.start()

    @answer
    def link_meeting(self, name: str, job_id: int):
        interviews.link(name, int(job_id), self._folder(job_id))
        con = self._con()
        try:
            if db.get_job(con, int(job_id))["status"] in ("applied", "prepped"):
                db.set_status(con, int(job_id), "interview")
        finally:
            con.close()
