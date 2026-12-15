"""Unit tests for Google Workspace 3LO tools."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from urllib.parse import parse_qs

from google.adk.auth.auth_credential import (
    AuthCredential,
    AuthCredentialTypes,
    HttpAuth,
    HttpCredentials,
    OAuth2Auth,
)
import httpx
import pytest

from digital_assistant import auth
from digital_assistant.tools import workspace_tools


def _http_cred(token: str = "ws-tok") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.HTTP,
      http=HttpAuth(scheme="bearer", credentials=HttpCredentials(token=token)),
  )


def _oauth2_cred(token: str = "ws-tok") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.OAUTH2,
      oauth2=OAuth2Auth(access_token=token),
  )


def _patch_client(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
  transport = httpx.MockTransport(handler)
  factory = lambda timeout_s=auth.DEFAULT_HTTP_TIMEOUT_S: httpx.Client(  # noqa: E731
      transport=transport, timeout=timeout_s
  )
  monkeypatch.setattr(auth, "create_http_client", factory)
  monkeypatch.setattr(workspace_tools, "create_http_client", factory)


def test_get_google_user_info(monkeypatch: pytest.MonkeyPatch) -> None:
  ctx = SimpleNamespace(user_id="alice@example.com")
  pending = workspace_tools.get_google_user_info(ctx, credential=None)  # type: ignore[arg-type]
  assert pending["status"] == "PENDING_USER_OAUTH"

  def handler(request: httpx.Request) -> httpx.Response:
    assert str(request.url) == "https://www.googleapis.com/oauth2/v3/userinfo"
    assert request.headers["Authorization"] == "Bearer g-token"
    return httpx.Response(200, json={"email": "alice@example.com", "name": "Alice"})

  _patch_client(monkeypatch, handler)
  result = workspace_tools.get_google_user_info(
      ctx, credential=_http_cred("g-token")  # type: ignore[arg-type]
  )
  assert result == {
      "status": "SUCCESS",
      "user_id": "alice@example.com",
      "profile": {"email": "alice@example.com", "name": "Alice"},
  }


def test_list_upcoming_events(monkeypatch: pytest.MonkeyPatch) -> None:
  assert workspace_tools.list_upcoming_events(None)["status"] == "PENDING_USER_OAUTH"

  def handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/calendar/v3/calendars/primary/events"
    assert request.headers["Authorization"] == "Bearer cal-tok"
    qs = parse_qs(request.url.query.decode())
    assert qs["maxResults"] == ["3"]
    assert qs["singleEvents"] == ["true"]
    assert qs["orderBy"] == ["startTime"]
    return httpx.Response(
        200,
        json={
            "items": [{
                "id": "evt-1",
                "summary": "Design Review",
                "start": {"dateTime": "2026-06-01T10:00:00Z"},
                "end": {"dateTime": "2026-06-01T10:30:00Z"},
                "location": "Room A",
                "htmlLink": "https://calendar.google.com/event?eid=1",
            }]
        },
    )

  _patch_client(monkeypatch, handler)
  result = workspace_tools.list_upcoming_events(
      _oauth2_cred("cal-tok"), max_results=3
  )
  assert result["status"] == "SUCCESS"
  assert len(result["events"]) == 1
  assert result["events"][0]["summary"] == "Design Review"


def test_create_calendar_event(monkeypatch: pytest.MonkeyPatch) -> None:
  assert (
      workspace_tools.create_calendar_event(
          None, "Sync", "2026-06-01T10:00:00Z", "2026-06-01T10:30:00Z"
      )["status"]
      == "PENDING_USER_OAUTH"
  )

  def handler(request: httpx.Request) -> httpx.Response:
    assert request.method == "POST"
    assert request.url.path == "/calendar/v3/calendars/primary/events"
    assert request.headers["Authorization"] == "Bearer cal-tok"
    return httpx.Response(
        200,
        json={
            "id": "evt-2",
            "summary": "Sync",
            "start": {"dateTime": "2026-06-01T10:00:00Z"},
            "end": {"dateTime": "2026-06-01T10:30:00Z"},
            "htmlLink": "https://calendar.google.com/event?eid=2",
        },
    )

  _patch_client(monkeypatch, handler)
  result = workspace_tools.create_calendar_event(
      _http_cred("cal-tok"),
      summary="Sync",
      start_iso="2026-06-01T10:00:00Z",
      end_iso="2026-06-01T10:30:00Z",
      description="Weekly sync",
  )
  assert result["status"] == "SUCCESS"
  assert result["event"]["id"] == "evt-2"


def test_search_drive_files_filtered_and_default_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  assert (
      workspace_tools.search_drive_files(None, "roadmap")["status"]
      == "PENDING_USER_OAUTH"
  )

  def filtered_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/drive/v3/files"
    assert request.headers["Authorization"] == "Bearer drv-tok"
    qs = parse_qs(request.url.query.decode())
    assert "Q3\\'s roadmap" in qs["q"][0]
    assert qs["pageSize"] == ["2"]
    return httpx.Response(
        200,
        json={
            "files": [{
                "id": "file-1",
                "name": "Q3's roadmap.gdoc",
                "mimeType": "application/vnd.google-apps.document",
                "webViewLink": "https://drive.google.com/file/d/file-1",
            }]
        },
    )

  _patch_client(monkeypatch, filtered_handler)
  filtered = workspace_tools.search_drive_files(
      _http_cred("drv-tok"), query="Q3's roadmap", max_results=2
  )
  assert filtered["status"] == "SUCCESS"
  assert filtered["files"][0]["id"] == "file-1"

  def list_handler(request: httpx.Request) -> httpx.Response:
    qs = parse_qs(request.url.query.decode())
    assert qs["q"] == ["trashed = false"]
    return httpx.Response(200, json={"files": []})

  _patch_client(monkeypatch, list_handler)
  unfiltered = workspace_tools.search_drive_files(_http_cred("drv-tok"))
  assert unfiltered == {"status": "SUCCESS", "query": "", "files": []}


def test_search_emails_case_insensitive_headers_and_default_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  assert (
      workspace_tools.search_emails(None, "incident")["status"]
      == "PENDING_USER_OAUTH"
  )

  def handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["Authorization"] == "Bearer mail-tok"
    if request.url.path == "/gmail/v1/users/me/messages":
      return httpx.Response(200, json={"messages": [{"id": "m-101"}]})
    if request.url.path == "/gmail/v1/users/me/messages/m-101":
      return httpx.Response(
          200,
          json={
              "id": "m-101",
              "snippet": "Deployment succeeded",
              "payload": {
                  "headers": [
                      {"name": "subject", "value": "Deploy Alert"},
                      {"name": "FROM", "value": "ci@example.com"},
                      {"name": "date", "value": "Mon, 1 Jun 2026 10:00:00 +0000"},
                  ]
              },
          },
      )
    return httpx.Response(404)

  _patch_client(monkeypatch, handler)
  result = workspace_tools.search_emails(
      _http_cred("mail-tok"), query="deploy", max_results=5
  )
  assert result["status"] == "SUCCESS"
  assert result["messages"] == [{
      "id": "m-101",
      "subject": "Deploy Alert",
      "from": "ci@example.com",
      "date": "Mon, 1 Jun 2026 10:00:00 +0000",
      "snippet": "Deployment succeeded",
  }]

  def default_list_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/gmail/v1/users/me/messages"
    qs = parse_qs(request.url.query.decode())
    assert "q" not in qs
    return httpx.Response(200, json={"messages": []})

  _patch_client(monkeypatch, default_list_handler)
  default_res = workspace_tools.search_emails(_http_cred("mail-tok"))
  assert default_res == {"status": "SUCCESS", "query": "", "messages": []}
