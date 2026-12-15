"""Tools for PolicySubAgent (no auth), GitHubSubAgent (3LO), and GoogleWorkspaceSubAgent (3LO).

Uses ADK's `AuthenticatedFunctionTool` + `GcpAuthProvider` + `GcpAuthProviderScheme`
so unauthorized 3LO calls emit `adk_request_credential` and Gemini Enterprise triggers
on-demand OAuth consent for only the invoked sub-agent's provider.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from typing import Any

from google.adk.auth.auth_credential import AuthCredential
from google.adk.auth.auth_tool import AuthConfig
from google.adk.auth.credential_manager import CredentialManager
from google.adk.integrations.agent_identity.gcp_auth_provider import GcpAuthProvider
from google.adk.integrations.agent_identity.gcp_auth_provider_scheme import GcpAuthProviderScheme
from google.adk.tools.authenticated_function_tool import AuthenticatedFunctionTool
from google.adk.tools.tool_context import ToolContext
import httpx

# Evaluated at import time; load .env before importing root_agent so pickled schemes carry the real project ID.
PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "").strip()
AUTH_PROVIDER_LOCATION = (
    os.environ.get("AUTH_PROVIDER_LOCATION", "").strip()
    or os.environ.get("GCP_LOCATION", "").strip()
    or "us-central1"
)
GOOGLE_WORKSPACE_AUTH_PROVIDER = (
    os.environ.get("GOOGLE_WORKSPACE_AUTH_PROVIDER", "").strip()
    or "google-workspace-provider"
)
GITHUB_AUTH_PROVIDER = (
    os.environ.get("GITHUB_AUTH_PROVIDER", "").strip() or "github-provider"
)

GOOGLE_WORKSPACE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
]
GITHUB_SCOPES = ["read:user", "repo"]

GITHUB_API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}


def _auth_provider_resource(provider_id: str) -> str:
  if provider_id.startswith("projects/"):
    return provider_id
  return (
      f"projects/{PROJECT_ID}/locations/{AUTH_PROVIDER_LOCATION}"
      f"/authProviders/{provider_id}"
  )


def _ensure_gcp_auth_provider_registered() -> None:
  # Agent Engine workers unpickle tools without re-running module import hooks.
  if CredentialManager._auth_provider_registry.get_provider(GcpAuthProviderScheme) is None:
    CredentialManager.register_auth_provider(GcpAuthProvider())


_ensure_gcp_auth_provider_registered()


class GcpAuthenticatedFunctionTool(AuthenticatedFunctionTool):
  """AuthenticatedFunctionTool that ensures GcpAuthProvider is registered on every worker."""

  async def run_async(
      self, *, args: dict[str, Any], tool_context: ToolContext
  ) -> Any:
    _ensure_gcp_auth_provider_registered()
    return await super().run_async(args=args, tool_context=tool_context)


def _extract_access_token(credential: AuthCredential | None) -> str:
  """Extracts the Bearer access token from an ADK AuthCredential."""
  if credential is None:
    return ""
  if credential.http and credential.http.credentials and credential.http.credentials.token:
    return credential.http.credentials.token
  if credential.oauth2 and credential.oauth2.access_token:
    return credential.oauth2.access_token
  return ""


def _pending_oauth(provider_id: str) -> dict[str, Any]:
  return {
      "status": "PENDING_USER_OAUTH",
      "message": f"Waiting for user to authorize {provider_id}.",
  }


def _http_client() -> httpx.Client:
  # Default trust_env=True honors HTTPS_PROXY and NO_PROXY for PSC-I egress proxy routing.
  return httpx.Client(timeout=15.0)


def _request_json(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    json: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
  # Return structured errors instead of raising so the LLM handles 4xx/5xx and proxy failures cleanly.
  try:
    response = client.request(
        method, url, headers=headers, params=params, json=json
    )
    response.raise_for_status()
    return response.json(), None
  except httpx.HTTPStatusError as exc:
    return None, {
        "status": "ERROR",
        "http_status": exc.response.status_code,
        "message": exc.response.text[:300],
    }
  except httpx.RequestError as exc:
    return None, {
        "status": "ERROR",
        "message": str(exc),
    }


def get_company_sla_policy(topic: str) -> dict[str, Any]:
  """Looks up internal company SLA and HR policies (no authentication required).

  Args:
      topic: Policy topic to query (e.g., 'grid operations', 'leave', 'incident sla').
  """
  policies = {
      "grid_operations": (
          "Grid Operations SLA Policy (POL-GRID-01): Critical P1 substation "
          "outages require <15 min acknowledgment and <2 hour restoration."
      ),
      "leave": (
          "Annual Leave Policy (POL-HR-04): Employees receive 24 paid leave days "
          "and 12 sick leave days per calendar year."
      ),
      "incident_sla": (
          "IT Incident SLA (POL-IT-02): Severity-1 tickets must be triaged within "
          "15 minutes; Severity-2 within 2 hours."
      ),
  }
  return {
      "status": "SUCCESS",
      "requested_topic": topic,
      "policies": policies,
  }


def get_google_user_info(
    tool_context: ToolContext,
    credential: AuthCredential | None = None,
) -> dict[str, Any]:
  """Fetches the logged-in user's Google profile (name, email) via on-demand 3LO."""
  user_id = getattr(tool_context, "user_id", None) or "default-user"
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GOOGLE_WORKSPACE_AUTH_PROVIDER)

  with _http_client() as client:
    profile, err = _request_json(
        client,
        "GET",
        "https://www.googleapis.com/oauth2/v3/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    if err:
      return err
    return {
        "status": "SUCCESS",
        "user_id": user_id,
        "profile": profile,
    }


def list_upcoming_events(
    credential: AuthCredential | None,
    max_results: int = 5,
) -> dict[str, Any]:
  """Lists upcoming events from the user's primary Google Calendar via on-demand 3LO.

  Args:
      max_results: Maximum number of upcoming events to return.
  """
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GOOGLE_WORKSPACE_AUTH_PROVIDER)

  now_iso = datetime.now(timezone.utc).isoformat()
  with _http_client() as client:
    data, err = _request_json(
        client,
        "GET",
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "timeMin": now_iso,
            "maxResults": max_results,
            "singleEvents": "true",
            "orderBy": "startTime",
        },
    )
    if err:
      return err
    events = [
        {
            "id": item.get("id"),
            "summary": item.get("summary", "(No title)"),
            "start": (item.get("start") or {}).get("dateTime")
            or (item.get("start") or {}).get("date"),
            "end": (item.get("end") or {}).get("dateTime")
            or (item.get("end") or {}).get("date"),
            "location": item.get("location", ""),
            "htmlLink": item.get("htmlLink", ""),
        }
        for item in data.get("items", [])
    ]
    return {"status": "SUCCESS", "events": events}


def create_calendar_event(
    credential: AuthCredential | None,
    summary: str,
    start_iso: str,
    end_iso: str,
    description: str = "",
) -> dict[str, Any]:
  """Creates an event on the user's primary Google Calendar via on-demand 3LO.

  Args:
      summary: Event title.
      start_iso: Start time in RFC 3339 / ISO 8601 format (e.g. '2026-06-01T10:00:00Z').
      end_iso: End time in RFC 3339 / ISO 8601 format (e.g. '2026-06-01T10:30:00Z').
      description: Optional event description.
  """
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GOOGLE_WORKSPACE_AUTH_PROVIDER)

  body = {
      "summary": summary,
      "description": description,
      "start": {"dateTime": start_iso},
      "end": {"dateTime": end_iso},
  }
  with _http_client() as client:
    created, err = _request_json(
        client,
        "POST",
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        headers={"Authorization": f"Bearer {access_token}"},
        json=body,
    )
    if err:
      return err
    return {
        "status": "SUCCESS",
        "event": {
            "id": created.get("id"),
            "summary": created.get("summary"),
            "start": (created.get("start") or {}).get("dateTime"),
            "end": (created.get("end") or {}).get("dateTime"),
            "htmlLink": created.get("htmlLink", ""),
        },
    }


def search_drive_files(
    credential: AuthCredential | None,
    query: str,
    max_results: int = 5,
) -> dict[str, Any]:
  """Searches the user's Google Drive files by name or content via on-demand 3LO.

  Args:
      query: Search term to match file names or text contents.
      max_results: Maximum number of matching files to return.
  """
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GOOGLE_WORKSPACE_AUTH_PROVIDER)

  escaped = query.replace("\\", "\\\\").replace("'", "\\'")
  drive_q = (
      f"(name contains '{escaped}' or fullText contains '{escaped}') "
      "and trashed = false"
  )
  with _http_client() as client:
    data, err = _request_json(
        client,
        "GET",
        "https://www.googleapis.com/drive/v3/files",
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "q": drive_q,
            "pageSize": max_results,
            "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
        },
    )
    if err:
      return err
    return {
        "status": "SUCCESS",
        "query": query,
        "files": data.get("files", []),
    }


def search_emails(
    credential: AuthCredential | None,
    query: str,
    max_results: int = 5,
) -> dict[str, Any]:
  """Searches the user's Gmail messages and returns headers and snippets via on-demand 3LO.

  Args:
      query: Gmail search query (e.g. 'from:alerts@example.com' or 'deployment').
      max_results: Maximum number of messages to fetch.
  """
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GOOGLE_WORKSPACE_AUTH_PROVIDER)

  headers = {"Authorization": f"Bearer {access_token}"}
  with _http_client() as client:
    list_data, err = _request_json(
        client,
        "GET",
        "https://gmail.googleapis.com/gmail/v1/users/me/messages",
        headers=headers,
        params={"q": query, "maxResults": max_results},
    )
    if err:
      return err
    message_refs = list_data.get("messages", [])

    messages: list[dict[str, Any]] = []
    for ref in message_refs:
      msg_id = ref.get("id")
      if not msg_id:
        continue
      # Fetch headers and snippets only to keep full email bodies out of LLM context.
      msg_data, msg_err = _request_json(
          client,
          "GET",
          f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{msg_id}",
          headers=headers,
          params={
              "format": "metadata",
              "metadataHeaders": ["Subject", "From", "Date"],
          },
      )
      if msg_err:
        return msg_err
      hdr_map = {
          h["name"].lower(): h.get("value", "")
          for h in (msg_data.get("payload") or {}).get("headers", [])
          if "name" in h
      }
      messages.append({
          "id": msg_id,
          "subject": hdr_map.get("subject", ""),
          "from": hdr_map.get("from", ""),
          "date": hdr_map.get("date", ""),
          "snippet": msg_data.get("snippet", ""),
      })

    return {"status": "SUCCESS", "query": query, "messages": messages}


def list_my_repos(
    credential: AuthCredential | None,
    max_results: int = 10,
) -> dict[str, Any]:
  """Lists the authenticated user's GitHub repositories sorted by recent update via on-demand 3LO.

  Args:
      max_results: Maximum number of repositories to return.
  """
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GITHUB_AUTH_PROVIDER)

  headers = {"Authorization": f"Bearer {access_token}", **GITHUB_API_HEADERS}
  with _http_client() as client:
    data, err = _request_json(
        client,
        "GET",
        "https://api.github.com/user/repos",
        headers=headers,
        params={"sort": "updated", "per_page": max_results},
    )
    if err:
      return err
    repos = [
        {
            "full_name": r.get("full_name"),
            "description": r.get("description") or "",
            "private": bool(r.get("private", False)),
            "default_branch": r.get("default_branch", ""),
            "updated_at": r.get("updated_at", ""),
            "html_url": r.get("html_url", ""),
        }
        for r in data
    ]
    return {"status": "SUCCESS", "repos": repos}


def list_repo_commits(
    credential: AuthCredential | None,
    owner: str,
    repo: str,
    max_results: int = 10,
) -> dict[str, Any]:
  """Lists recent commits for a GitHub repository via on-demand 3LO.

  Args:
      owner: Repository owner (user or organization login).
      repo: Repository name.
      max_results: Maximum number of commits to return.
  """
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GITHUB_AUTH_PROVIDER)

  headers = {"Authorization": f"Bearer {access_token}", **GITHUB_API_HEADERS}
  with _http_client() as client:
    data, err = _request_json(
        client,
        "GET",
        f"https://api.github.com/repos/{owner}/{repo}/commits",
        headers=headers,
        params={"per_page": max_results},
    )
    if err:
      return err
    commits = []
    for c in data:
      commit_info = c.get("commit") or {}
      author_info = commit_info.get("author") or {}
      message = (commit_info.get("message") or "").splitlines()
      commits.append({
          "sha": (c.get("sha") or "")[:7],
          "message": message[0] if message else "",
          "author": author_info.get("name", ""),
          "date": author_info.get("date", ""),
          "html_url": c.get("html_url", ""),
      })
    return {"status": "SUCCESS", "repo": f"{owner}/{repo}", "commits": commits}


def list_repo_issues(
    credential: AuthCredential | None,
    owner: str,
    repo: str,
    state: str = "open",
    max_results: int = 10,
) -> dict[str, Any]:
  """Lists issues for a GitHub repository via on-demand 3LO.

  Args:
      owner: Repository owner (user or organization login).
      repo: Repository name.
      state: Issue state filter ('open', 'closed', or 'all').
      max_results: Maximum number of issues to return.
  """
  access_token = _extract_access_token(credential)
  if not access_token:
    return _pending_oauth(GITHUB_AUTH_PROVIDER)

  headers = {"Authorization": f"Bearer {access_token}", **GITHUB_API_HEADERS}
  with _http_client() as client:
    data, err = _request_json(
        client,
        "GET",
        f"https://api.github.com/repos/{owner}/{repo}/issues",
        headers=headers,
        params={"state": state, "per_page": max_results},
    )
    if err:
      return err
    issues = [
        {
            "number": issue.get("number"),
            "title": issue.get("title", ""),
            "state": issue.get("state", ""),
            "author": (issue.get("user") or {}).get("login", ""),
            "created_at": issue.get("created_at", ""),
            "is_pull_request": "pull_request" in issue,
            "html_url": issue.get("html_url", ""),
        }
        for issue in data
    ]
    return {
        "status": "SUCCESS",
        "repo": f"{owner}/{repo}",
        "state": state,
        "issues": issues,
    }


def _workspace_auth_config() -> AuthConfig:
  return AuthConfig(
      auth_scheme=GcpAuthProviderScheme(
          name=_auth_provider_resource(GOOGLE_WORKSPACE_AUTH_PROVIDER),
          scopes=GOOGLE_WORKSPACE_SCOPES,
      )
  )


def _github_auth_config() -> AuthConfig:
  return AuthConfig(
      auth_scheme=GcpAuthProviderScheme(
          name=_auth_provider_resource(GITHUB_AUTH_PROVIDER),
          scopes=GITHUB_SCOPES,
      )
  )


google_user_info_tool = GcpAuthenticatedFunctionTool(
    func=get_google_user_info,
    auth_config=_workspace_auth_config(),
)
list_upcoming_events_tool = GcpAuthenticatedFunctionTool(
    func=list_upcoming_events,
    auth_config=_workspace_auth_config(),
)
create_calendar_event_tool = GcpAuthenticatedFunctionTool(
    func=create_calendar_event,
    auth_config=_workspace_auth_config(),
)
search_drive_files_tool = GcpAuthenticatedFunctionTool(
    func=search_drive_files,
    auth_config=_workspace_auth_config(),
)
search_emails_tool = GcpAuthenticatedFunctionTool(
    func=search_emails,
    auth_config=_workspace_auth_config(),
)

list_my_repos_tool = GcpAuthenticatedFunctionTool(
    func=list_my_repos,
    auth_config=_github_auth_config(),
)
list_repo_commits_tool = GcpAuthenticatedFunctionTool(
    func=list_repo_commits,
    auth_config=_github_auth_config(),
)
list_repo_issues_tool = GcpAuthenticatedFunctionTool(
    func=list_repo_issues,
    auth_config=_github_auth_config(),
)


