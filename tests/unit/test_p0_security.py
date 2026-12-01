"""P0 security regression tests: secrets, auth, CORS, input handling, rate limits, AppleScript."""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


# --- secrets ---------------------------------------------------------------
def test_no_real_api_keys_committed():
    pattern = re.compile(r"nvapi-[A-Za-z0-9_-]{40,}|sk-or-v1-[A-Za-z0-9]{40,}")
    skip = {".git", "node_modules", ".venv", ".next"}
    offenders = []
    for path in REPO.rglob("*"):
        if path.is_dir() or skip & set(path.parts) or path.suffix in {".png", ".jpg", ".pdf"}:
            continue
        try:
            if pattern.search(path.read_text(errors="ignore")):
                offenders.append(str(path.relative_to(REPO)))
        except OSError:
            pass
    assert offenders == []


def test_llm_key_has_no_default(monkeypatch):
    import importlib
    import backend.config as cfg
    monkeypatch.delenv("MEMORA_LLM_API_KEY", raising=False)
    monkeypatch.setenv("MEMORA_LLM_PROVIDER", "nvidia")
    reloaded = importlib.reload(cfg)
    try:
        assert reloaded.LLM_API_KEY == ""
        assert reloaded.LLM_BASE_URL == "https://integrate.api.nvidia.com/v1"
    finally:
        monkeypatch.undo()
        importlib.reload(cfg)


# --- boot + auth -----------------------------------------------------------
def test_health_is_public(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "healthy"


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}, {"X-API-Key": ""}])
def test_api_rejects_missing_or_bad_key(client, headers):
    assert client.get("/api/v1/memory/", headers=headers).status_code == 401


def test_api_accepts_valid_key(client, auth):
    r = client.get("/api/v1/memory/", headers=auth)
    assert r.status_code == 200
    assert "total_documents" in r.json()


def test_every_api_route_is_protected(client):
    from backend.app import app
    unprotected = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        method = sorted(getattr(route, "methods", {"GET"}))[0]
        url = re.sub(r"\{[^}]+\}", "x", path)
        if client.request(method, url).status_code != 401:
            unprotected.append(f"{method} {path}")
    assert unprotected == []


def test_fails_closed_when_key_unset(client, monkeypatch):
    from backend import security
    monkeypatch.setattr(security, "API_KEY", "")
    assert client.get("/api/v1/memory/", headers={"X-API-Key": "anything"}).status_code == 503


def test_auth_disabled_allows_local_dev(client, monkeypatch):
    from backend import security
    monkeypatch.setattr(security, "AUTH_DISABLED", True)
    assert client.get("/api/v1/memory/").status_code == 200


# --- CORS ------------------------------------------------------------------
def test_cors_allows_only_listed_origins(client):
    ok = client.options("/api/v1/memory/", headers={
        "Origin": "https://memora.bar", "Access-Control-Request-Method": "GET"})
    bad = client.options("/api/v1/memory/", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "https://memora.bar"
    assert "access-control-allow-origin" not in bad.headers
    assert ok.headers.get("access-control-allow-credentials") != "true"


# --- query input -----------------------------------------------------------
NORMAL_QUESTIONS = [
    "What's the budget (in $) for Q3?",
    "Who's working on R&D?",
    "What did Rahul say in the earlier message?",
    "When's the deadline for Atlas or Orion's launch?",
    "Summarize my notes from now on",
    "What is the project id (internal)?",
]


@pytest.mark.parametrize("q", NORMAL_QUESTIONS)
def test_normal_questions_pass_unchanged(q):
    from backend.security import validate_query
    assert validate_query(q) == q


@pytest.mark.parametrize("q", ["", "   ", "\x00"])
def test_empty_query_rejected(q):
    from backend.security import validate_query
    with pytest.raises(ValueError):
        validate_query(q)


def test_overlong_query_rejected():
    from backend.config import MAX_QUERY_LENGTH
    from backend.security import validate_query
    with pytest.raises(ValueError):
        validate_query("a" * (MAX_QUERY_LENGTH + 1))


def test_query_route_passes_text_through_unescaped(client, auth, monkeypatch):
    from backend.services import query as query_service
    seen = {}

    def fake_query(text, user_id=None):
        seen["text"] = text
        return {"status": "likely_current", "answer": "ok"}

    monkeypatch.setattr(query_service, "query", fake_query)
    q = "What's the budget (in $) for R&D?"
    r = client.post("/api/v1/query/", json={"query": q}, headers=auth)
    assert r.status_code == 200
    assert seen["text"] == q


def test_query_service_rejects_empty_without_llm():
    from backend.services.query import query
    assert query("   ")["status"] == "rejected"


def test_query_route_empty_is_400(client, auth):
    r = client.post("/api/v1/query/", json={"query": "  "}, headers=auth)
    assert r.status_code == 400


def test_sanitize_response_redacts_secrets():
    from backend.security import sanitize_response
    out = sanitize_response("key nvapi-" + "a" * 30 + " and Bearer " + "b" * 30)
    assert "nvapi-" not in out and "b" * 30 not in out


# --- rate limiting ---------------------------------------------------------
def test_rate_limit_window_slides(monkeypatch):
    from backend import security
    monkeypatch.setattr(security, "RATE_LIMIT_MAX", 2)
    monkeypatch.setattr(security, "RATE_LIMIT_WINDOW_S", 60)
    assert security.check_rate_limit("ip", now=0)[0]
    assert security.check_rate_limit("ip", now=1)[0]
    allowed, retry = security.check_rate_limit("ip", now=2)
    assert not allowed and retry > 0
    assert security.check_rate_limit("other-ip", now=2)[0]
    assert security.check_rate_limit("ip", now=61)[0]


def test_query_route_returns_429(client, auth, monkeypatch):
    from backend import security
    from backend.services import query as query_service
    monkeypatch.setattr(security, "RATE_LIMIT_MAX", 2)
    monkeypatch.setattr(query_service, "query", lambda t, u=None: {"status": "ok"})
    codes = [client.post("/api/v1/query/", json={"query": "hi"}, headers=auth).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_client_id_ignores_forwarded_for_by_default(client, auth, monkeypatch):
    from backend import security
    from backend.services import query as query_service
    monkeypatch.setattr(security, "RATE_LIMIT_MAX", 1)
    monkeypatch.setattr(query_service, "query", lambda t, u=None: {"status": "ok"})
    first = client.post("/api/v1/query/", json={"query": "hi"}, headers={**auth, "X-Forwarded-For": "1.1.1.1"})
    spoofed = client.post("/api/v1/query/", json={"query": "hi"}, headers={**auth, "X-Forwarded-For": "2.2.2.2"})
    assert (first.status_code, spoofed.status_code) == (200, 429)


# --- AppleScript injection -------------------------------------------------
PAYLOAD = '" & (do shell script "touch /tmp/pwned") & "'


@pytest.mark.parametrize("action_type,params", [
    ("calendar_event", {"start_date": "1/1/2027", "end_date": "1/1/2027", "location": PAYLOAD, "attendees": [PAYLOAD]}),
    ("reminder", {"notes": PAYLOAD, "list": PAYLOAD}),
    ("email_draft", {"body": PAYLOAD, "recipient": PAYLOAD}),
    ("note", {"content": PAYLOAD, "notebook": PAYLOAD}),
])
def test_applescript_values_never_enter_script_source(monkeypatch, action_type, params):
    from backend.services import action_executor as ae
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(ae.subprocess, "run", fake_run)
    result = ae.ActionExecutor.execute(ae.ActionContext(action_type=action_type, target=PAYLOAD, parameters=params))
    assert result["success"]
    cmd = calls[0]
    assert cmd[:2] == ["osascript", "-e"]
    script, argv = cmd[2], cmd[3:]
    assert "do shell script" not in script
    assert PAYLOAD in argv
