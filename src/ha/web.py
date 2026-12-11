"""FastAPI app: server-rendered pages, POST-redirect-GET forms, a tiny JSON layer for the
instant next-joke swap. The whole rater flow works with JavaScript off.

Security axioms (MVP, invited raters on this machine only):
  * the server binds 127.0.0.1 (cli.py); /lab refuses non-loopback clients too;
  * every POST refuses cross-site requests (Origin / Sec-Fetch-Site), so a web page open
    in the same browser cannot press "Run critics" and spend money;
  * raters are anonymous: a random id in an HttpOnly cookie, created only via an invite;
  * an invite code is a capability: /join/<code> to rate, /submit/<code> to send jokes
    (submit.py). A revoked code does neither. No IP address is logged (cli.py turns
    uvicorn's access log off) and the submit rate limit is keyed by the code alone.
"""

from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.templating import Jinja2Templates

from . import analysis, config, critics, db, generators, jobs, known, rating, reveal, submit
from .claude_client import ClaudeClient
from .engines.claude_engine import ClaudeEngine
from .engines.llama_engine import LlamaServerEngine

HERE = Path(__file__).parent
COOKIE = "ha_rater"
LOOPBACK = {"127.0.0.1", "::1", "testclient"}

QUIPS = [
    "Pace yourself. Comedy is a marathon with worse snacks.",
    "Your taste is being recorded. Lovingly.",
    "Halfway to knowing yourself a little too well.",
    "The robots are taking notes on you. Kidding. Mostly.",
    "Almost there. The reveal has opinions.",
]
TOASTS = {
    "1": "Groan logged.", "2": "Meh, noted.", "3": "Heh. Counted.", "4": "Ha! Counted.", "5": "Medic!",
    "didnt": "Noted: didn't land. That's data too.", "skip": "Skipped. No judgement.",
    "report": "Reported. Thank you.",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    with db.session() as conn:
        db.migrate(conn)
        critics.sync_versions(conn)
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# DNS-rebinding guard: a hostile page could point its own domain at 127.0.0.1 and then be
# "same-origin" with us. Only our own host names are served. "testserver" = TestClient.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


# --- template helpers -------------------------------------------------------------------

def _num(v) -> str:
    return f"{v:,}" if v is not None else "\u2013"


def _tok(v) -> str:
    if v is None:
        return "\u2013"
    if v >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if v >= 1000:
        return f"{v / 1000:.0f}k"
    return str(v)


def _usd(v, places=2) -> str:
    if v is None:
        return "\u2013"
    return f"${v:.{places}f}"


def _signed(v, places=2) -> str:
    if v is None:
        return "\u2013"
    return f"{v:+.{places}f}".replace("-", "\u2212")


def _pct(score) -> str:
    """Marker position on a 1..5 axis."""
    return f"{(score - 1) / 4 * 100:.1f}%"


def _engine_label(engine: str) -> str:
    return {
        "seed:gutenberg": "human seed (PD)",
        "llama:qwen-abliterated": "qwen-abl Q6_K",
        "llama:qwen-stock": "qwen-stock Q6_K",
    }.get(engine, engine.replace(":", " "))


templates.env.filters.update(num=_num, tok=_tok, usd=_usd, signed=_signed, pct=_pct, engine_label=_engine_label)


def _ctx(request: Request, conn, page: str, **kw) -> dict:
    demo = db.get_meta(conn, "demo") == "1"
    demo_critics = db.get_meta(conn, "demo_critics") == "1"
    return {"request": request, "page": page, "demo": demo, "demo_critics": demo_critics, **kw}


# --- guards -----------------------------------------------------------------------------

def same_site_only(request: Request) -> None:
    if request.method != "POST":
        return
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "cross-site request refused")
    origin = request.headers.get("origin")
    # Same-origin: the Origin must equal this request's own scheme://host:port. The Host
    # header itself is vetted by TrustedHostMiddleware, so this works on any port.
    if origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}":
        raise HTTPException(403, "cross-origin request refused")


def local_only(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in LOOPBACK:
        raise HTTPException(404)


def get_conn():
    conn = db.connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def rater_of(request: Request, conn) -> str | None:
    rid = request.cookies.get(COOKIE)
    return rid if rating.rater_exists(conn, rid) else None


# --- rater pages ------------------------------------------------------------------------

def _progress_view(p: rating.Progress) -> dict:
    pos = p.position
    return {
        "position": pos, "to_go": p.to_go, "round_done": p.round_done, "reveal_ready": p.reveal_ready,
        "quip": QUIPS[min((pos - 1) // 4, len(QUIPS) - 1)],
    }


@app.get("/", response_class=HTMLResponse)
def rate_page(request: Request, conn=Depends(get_conn)):
    rid = rater_of(request, conn)
    if not rid:
        return templates.TemplateResponse(request, "gate.html", _ctx(request, conn, "rate", code=None))
    imp = rating.current_impression(conn, rid)
    p = rating.progress(conn, rid)
    return templates.TemplateResponse(request, "rate.html", _ctx(
        request, conn, "rate", token=imp[0] if imp else None, joke=imp[1] if imp else None,
        prog=_progress_view(p), reasons=rating.REPORT_REASONS))


@app.get("/join/{code}", response_class=HTMLResponse)
def join_page(code: str, request: Request, conn=Depends(get_conn)):
    ok = conn.execute("SELECT 1 FROM invites WHERE code = ? AND revoked = 0", (code,)).fetchone()
    return templates.TemplateResponse(request, "gate.html", _ctx(request, conn, "rate", code=code if ok else None,
                                                                  bad_code=not ok))


# --- friends submit jokes (submit.py) -----------------------------------------------------

FLASH = {
    "active": ("On the stage!", "It's in the pool now. Raters get it blind, with no name on it. You never get your own jokes to rate."),
    "held_known": ("Held at the door.", "It looks like a joke the world already has; the reason is in your list below. If it really is yours, the host can let it through."),
    "held_denylist": ("Held for a look.", "It has a word on our hold list. The host will check it before anyone sees it."),
    "duplicate": ("Great minds.", "We already have that one, word for word, so it wasn't saved again."),
    "blocked": ("Not saved.", "It trips our one hard line: nothing sexual involving minors, ever. The text was dropped, not stored."),
    "classic": ("Filed under classics.", "Thanks! It goes on the classics shelf and never plays as a human original."),
    "classic_duplicate": ("Already on the shelf.", "Someone already filed that classic. Good taste runs in the group."),
}
FORM_ERRORS = {
    "empty": "The stage is empty. Type a joke first.",
    "too_long": f"That's a short story. Keep it under {config.MAX_JOKE_CHARS} characters.",
    "claim": "One question first: was it yours, or a classic?",
}


def _submit_page(request: Request, conn, code: str, status: int = 200, **kw) -> Response:
    ok = submit.valid_invite(conn, code)
    return templates.TemplateResponse(request, "submit.html", _ctx(
        request, conn, "submit", code=code if ok else None, bad_code=not ok,
        entries=submit.my_entries(conn, code) if ok else [], sent=submit.entry_count(conn, code) if ok else 0,
        max_chars=config.MAX_JOKE_CHARS,
        flash=kw.pop("flash", None), **kw), status_code=status if ok else 404)


@app.get("/submit/{code}", response_class=HTMLResponse)
def submit_page(code: str, request: Request, conn=Depends(get_conn)):
    return _submit_page(request, conn, code, flash=FLASH.get(request.query_params.get("r", "")))


@app.post("/submit/{code}", dependencies=[Depends(same_site_only)])
def submit_joke(code: str, request: Request, text: str = Form(""), claim: str = Form(""), conn=Depends(get_conn)):
    if not submit.valid_invite(conn, code):
        return _submit_page(request, conn, code)
    keep = {"text": text[:2000], "claim": claim if claim in submit.CLAIMS else ""}
    try:
        submit.check_form(text, claim)
    except submit.FormError as e:
        return _submit_page(request, conn, code, 400, error=FORM_ERRORS[str(e)], keep=keep)
    if not submit.LIMITER.allow(code):
        mins = max(1, round(submit.LIMITER.retry_after(code) / 60))
        msg = (f"Slow down, headliner. That's {config.SUBMIT_MAX_PER_WINDOW} jokes this hour from this link; "
               f"the next slot opens in about {mins} minute{'' if mins == 1 else 's'}. Your joke is still in the box.")
        return _submit_page(request, conn, code, 429, error=msg, keep=keep)
    try:
        res = submit.submit(conn, code, text, claim)
    except sqlite3.IntegrityError:
        # The same text arrived in two requests at once and the other one won the unique key.
        # Start over once: now it is a plain duplicate, recorded as one.
        conn.rollback()
        res = submit.submit(conn, code, text, claim)
    return RedirectResponse(f"/submit/{code}?r={res.outcome}", status_code=303)


@app.post("/join/{code}", dependencies=[Depends(same_site_only)])
def join(code: str, request: Request, conn=Depends(get_conn)):
    rid = rater_of(request, conn) or rating.join(conn, code)
    if not rid:
        return RedirectResponse(f"/join/{code}", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(COOKIE, rid, max_age=3600 * 24 * 365, httponly=True, samesite="lax")
    return resp


def _after_action(request: Request, conn, rid: str, toast: str, scored_now: bool) -> Response:
    p = rating.progress(conn, rid)
    reveal_now = scored_now and p.round_done == 0 and p.scored > 0
    if "application/json" not in request.headers.get("accept", ""):
        return RedirectResponse("/reveal" if reveal_now else "/", status_code=303)
    nxt = None if reveal_now else rating.current_impression(conn, rid)
    conn.commit()
    return JSONResponse({
        "toast": toast, "reveal_now": reveal_now,
        "next": {"token": nxt[0], "text": nxt[1]} if nxt else None,
        "progress": _progress_view(p),
    })


@app.post("/rate", dependencies=[Depends(same_site_only)])
def rate(request: Request, token: str = Form(...), action: str = Form(...), conn=Depends(get_conn)):
    rid = rater_of(request, conn)
    if not rid:
        raise HTTPException(403, "invite only")
    try:
        rating.answer(conn, rid, token, action)
    except rating.BadToken:
        return _after_action(request, conn, rid, "That one was already counted.", False)
    except ValueError:
        raise HTTPException(400, "bad action")
    return _after_action(request, conn, rid, TOASTS.get(action, "Counted."), action in {"1", "2", "3", "4", "5"})


@app.post("/report", dependencies=[Depends(same_site_only)])
def report(request: Request, token: str = Form(...), reason: str = Form(...), conn=Depends(get_conn)):
    rid = rater_of(request, conn)
    if not rid:
        raise HTTPException(403, "invite only")
    try:
        rating.report(conn, rid, token, reason)
    except rating.BadToken:
        return _after_action(request, conn, rid, "That one was already counted.", False)
    except ValueError:
        raise HTTPException(400, "bad reason")
    return _after_action(request, conn, rid, TOASTS["report"], False)


@app.get("/reveal", response_class=HTMLResponse)
def reveal_page(request: Request, conn=Depends(get_conn)):
    rid = rater_of(request, conn)
    if not rid:
        return templates.TemplateResponse(request, "gate.html", _ctx(request, conn, "reveal", code=None))
    rv = reveal.build(conn, rid)
    return templates.TemplateResponse(request, "reveal.html", _ctx(request, conn, "reveal", rv=rv))


# --- lab --------------------------------------------------------------------------------

def _generators(conn) -> list[dict]:
    out = [{"value": "claude:sonnet", "label": "Claude sonnet", "ok": True, "why": ""},
           {"value": "claude:haiku", "label": "Claude haiku", "ok": True, "why": ""}]
    for src, label in (("qwen-abliterated", "Local qwen, abliterated"), ("qwen-stock", "Local qwen, stock")):
        ok, why = LlamaServerEngine(src).available()
        out.append({"value": f"llama:{src}", "label": label, "ok": ok, "why": why})
    return out


@app.get("/lab", response_class=HTMLResponse, dependencies=[Depends(local_only)])
def lab_page(request: Request, conn=Depends(get_conn)):
    stats = analysis.joke_stats(conn)
    rows, ceiling, n_holdout = analysis.leaderboard(conn, stats)
    focus = next((r for r in rows if r.rho is not None), None) or next((r for r in rows if r.scored_total), None)
    return templates.TemplateResponse(request, "lab.html", _ctx(
        request, conn, "lab",
        tiles=analysis.tiles(conn, stats), lb=rows, ceiling=ceiling, n_holdout=n_holdout,
        focus=focus,
        disagree=analysis.disagreements(conn, focus.cv_id, stats) if focus else [],
        mono=analysis.monoculture(conn, focus.cv_id, stats) if focus else {"rows": [], "top_n": 0},
        cost=analysis.cost_summary(conn), batches=analysis.batches(conn), gpu=analysis.gpu_status(conn),
        gens=_generators(conn), recent=jobs.RECENT[:3], grade_min=config.GRADE_MIN_N, min_pairs=config.LEADERBOARD_MIN_PAIRS,
        review_n=len(analysis.review_queue(conn)), known_n=len(known.held_list(conn)),
        invites=submit.invites_overview(conn), per_source=submit.source_counts(conn),
        classics_n=submit.classics_count(conn), unchecked_n=len(submit.unchecked(conn)),
        base_url=f"{request.url.scheme}://{request.headers.get('host', '')}",
        config_submit_max=config.SUBMIT_MAX_PER_WINDOW,
    ))


@app.post("/lab/invites", dependencies=[Depends(local_only), Depends(same_site_only)])
def lab_new_invite(label: str = Form(""), conn=Depends(get_conn)):
    label = " ".join(label.split())
    if not label or len(label) > config.INVITE_LABEL_MAX:
        raise HTTPException(400, f"a label of 1-{config.INVITE_LABEL_MAX} characters: who is it for?")
    rating.create_invite(conn, label)
    return RedirectResponse("/lab#friends", status_code=303)


@app.post("/lab/invites/{code}/revoke", dependencies=[Depends(local_only), Depends(same_site_only)])
def lab_revoke_invite(code: str, conn=Depends(get_conn)):
    submit.revoke(conn, code)
    return RedirectResponse("/lab#friends", status_code=303)


@app.post("/lab/submissions/claude-check", dependencies=[Depends(local_only), Depends(same_site_only)])
def lab_check_submissions(conn=Depends(get_conn)):
    n = len(submit.unchecked(conn))
    if n:
        jobs.submit("claude", f"known check (Claude) on {n} friend joke{'' if n == 1 else 's'}",
                    lambda c: submit.claude_check(c, ClaudeClient(c)))
    return RedirectResponse("/lab#friends", status_code=303)


@app.post("/lab/critics/run", dependencies=[Depends(local_only), Depends(same_site_only)])
def lab_run_critics(limit: int = Form(25), conn=Depends(get_conn)):
    ids = critics.sync_versions(conn)
    limit = max(1, min(limit, 200))

    def work(c):
        client = ClaudeClient(c)
        for cv_id in ids:
            critics.run_critic(c, client, cv_id, limit=limit)

    jobs.submit("claude", f"critic run ({len(ids)} critics, up to {limit} jokes each)", work)
    return RedirectResponse("/lab", status_code=303)


@app.post("/lab/batches/run", dependencies=[Depends(local_only), Depends(same_site_only)])
def lab_run_batch(generator: str = Form(...), count: int = Form(20), conn=Depends(get_conn)):
    count = max(1, min(count, 1000))
    kind, _, name = generator.partition(":")
    if kind == "claude" and name in {"haiku", "sonnet", "opus"}:
        queue = "claude"
        make = lambda c: ClaudeEngine(c, model=name)  # noqa: E731
    elif kind == "llama" and name in {"qwen-abliterated", "qwen-stock"}:
        queue = "gpu"
        make = lambda c: LlamaServerEngine(name)  # noqa: E731
    else:
        raise HTTPException(400, "unknown generator")
    # known_client: the Claude layer of the known-joke check, one call per batch (known.py)
    jobs.submit(queue, f"batch {generator} x{count}",
                lambda c: generators.run_batch(c, make(c), count, known_client=ClaudeClient(c)))
    return RedirectResponse("/lab", status_code=303)


@app.post("/lab/gpu/stop", dependencies=[Depends(local_only), Depends(same_site_only)])
def lab_stop(conn=Depends(get_conn)):
    jobs.RECENT.insert(0, generators.stop_gpu_batch(conn))
    return RedirectResponse("/lab", status_code=303)


@app.get("/lab/review", response_class=HTMLResponse, dependencies=[Depends(local_only)])
def review_page(request: Request, conn=Depends(get_conn)):
    return templates.TemplateResponse(request, "review.html", _ctx(
        request, conn, "lab", queue=analysis.review_queue(conn), reasons=rating.REPORT_REASONS,
        known=known.held_list(conn), fuzzy_min=config.KNOWN_FUZZY_MIN,
        claude_min=config.KNOWN_CLAUDE_MIN_CONFIDENCE))


@app.post("/lab/review/{joke_id}/{decision}", dependencies=[Depends(local_only), Depends(same_site_only)])
def review_decide(joke_id: int, decision: str, conn=Depends(get_conn)):
    if decision == "approve":
        # A known-joke hold is released only through /lab/known/<id>/release, which records it.
        conn.execute("UPDATE jokes SET status = 'active', hold_reason = NULL WHERE id = ? AND status IN ('held', 'hidden') "
                     "AND COALESCE(hold_reason, '') != 'known'", (joke_id,))
        conn.execute("UPDATE reports SET resolved = 'approved' WHERE joke_id = ? AND resolved IS NULL", (joke_id,))
    elif decision == "remove":
        conn.execute("UPDATE jokes SET status = 'removed' WHERE id = ?", (joke_id,))
        conn.execute("UPDATE reports SET resolved = 'removed' WHERE joke_id = ? AND resolved IS NULL", (joke_id,))
    else:
        raise HTTPException(400, "approve or remove")
    return RedirectResponse("/lab/review", status_code=303)


@app.post("/lab/known/{joke_id}/release", dependencies=[Depends(local_only), Depends(same_site_only)])
def known_release(joke_id: int, note: str = Form(""), conn=Depends(get_conn)):
    """'It's actually original': back to active, and the decision is recorded (known.py)."""
    if not known.release(conn, joke_id, note):
        raise HTTPException(409, "not held as a known joke")
    return RedirectResponse("/lab/review#known", status_code=303)
