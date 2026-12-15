"""Google Workspace REST API tools protected by per-tool on-demand Google 3LO."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from google.adk.auth.auth_credential import AuthCredential
from google.adk.tools.tool_context import ToolContext

from ..auth import (
    GcpAuthenticatedFunctionTool,
    build_auth_config,
    create_http_client,
    extract_access_token,
    pending_oauth_response,
    request_json,
)
from ..config import AgentSettings, load_settings

WORKSPACE_SCOPES: tuple[str, ...] = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
)


def get_google_user_info(
    tool_context: ToolContext,
    credential: AuthCredential | None = None,
) -> dict[str, Any]:
  """Fetches the logged-in user's Google profile (name, email)."""
  user_id = getattr(tool_context, "user_id", None) or "default-user"
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(
        load_settings().google_workspace_auth_provider
    )

  profile, error = request_json(
      "GET",
      "https://www.googleapis.com/oauth2/v3/userinfo",
      access_token=access_token,
  )
  if error:
    return error
  return {"status": "SUCCESS", "user_id": user_id, "profile": profile}


def list_upcoming_events(
    credential: AuthCredential | None,
    max_results: int = 5,
) -> dict[str, Any]:
  """Lists upcoming events from the user's primary Google Calendar.

  Args:
    credential: User OAuth credential injected by GcpAuthenticatedFunctionTool.
    max_results: Maximum number of upcoming events to return.
  """
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(
        load_settings().google_workspace_auth_provider
    )

  now_iso = datetime.now(timezone.utc).isoformat()
  payload, error = request_json(
      "GET",
      "https://www.googleapis.com/calendar/v3/calendars/primary/events",
      access_token=access_token,
      params={
          "timeMin": now_iso,
          "maxResults": max_results,
          "singleEvents": "true",
          "orderBy": "startTime",
      },
  )
  if error:
    return error

  events = [
      {
          "id": event_item.get("id"),
          "summary": event_item.get("summary", "(No title)"),
          "start": (event_item.get("start") or {}).get("dateTime")
          or (event_item.get("start") or {}).get("date"),
          "end": (event_item.get("end") or {}).get("dateTime")
          or (event_item.get("end") or {}).get("date"),
          "location": event_item.get("location", ""),
          "htmlLink": event_item.get("htmlLink", ""),
      }
      for event_item in payload.get("items", [])
  ]
  return {"status": "SUCCESS", "events": events}


def create_calendar_event(
    credential: AuthCredential | None,
    summary: str,
    start_iso: str,
    end_iso: str,
    description: str = "",
) -> dict[str, Any]:
  """Creates an event on the user's primary Google Calendar.

  Args:
    credential: User OAuth credential injected by GcpAuthenticatedFunctionTool.
    summary: Event title.
    start_iso: Start time in RFC 3339 / ISO 8601 format.
    end_iso: End time in RFC 3339 / ISO 8601 format.
    description: Optional event description.
  """
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(
        load_settings().google_workspace_auth_provider
    )

  created, error = request_json(
      "POST",
      "https://www.googleapis.com/calendar/v3/calendars/primary/events",
      access_token=access_token,
      json_body={
          "summary": summary,
          "description": description,
          "start": {"dateTime": start_iso},
          "end": {"dateTime": end_iso},
      },
  )
  if error:
    return error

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
    query: str = "",
    max_results: int = 5,
) -> dict[str, Any]:
  """Searches or lists the user's Google Drive files.

  Args:
    credential: User OAuth credential injected by GcpAuthenticatedFunctionTool.
    query: Optional search term matching file names or text (empty lists recent files).
    max_results: Maximum number of matching files to return.
  """
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(
        load_settings().google_workspace_auth_provider
    )

  stripped = query.strip()
  if stripped:
    escaped = stripped.replace("\\", "\\\\").replace("'", "\\'")
    drive_query = (
        f"(name contains '{escaped}' or fullText contains '{escaped}') "
        "and trashed = false"
    )
  else:
    drive_query = "trashed = false"

  payload, error = request_json(
      "GET",
      "https://www.googleapis.com/drive/v3/files",
      access_token=access_token,
      params={
          "q": drive_query,
          "pageSize": max_results,
          "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
      },
  )
  if error:
    return error
  return {"status": "SUCCESS", "query": query, "files": payload.get("files", [])}


def search_emails(
    credential: AuthCredential | None,
    query: str = "",
    max_results: int = 5,
) -> dict[str, Any]:
  """Searches or lists the user's Gmail messages and returns headers and snippets.

  Args:
    credential: User OAuth credential injected by GcpAuthenticatedFunctionTool.
    query: Optional Gmail search query (empty lists recent messages).
    max_results: Maximum number of messages to fetch.
  """
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(
        load_settings().google_workspace_auth_provider
    )

  list_params: dict[str, Any] = {"maxResults": max_results}
  if query.strip():
    list_params["q"] = query.strip()

  with create_http_client() as client:
    list_payload, error = request_json(
        "GET",
        "https://gmail.googleapis.com/gmail/v1/users/me/messages",
        access_token=access_token,
        params=list_params,
        client=client,
    )
    if error:
      return error

    messages: list[dict[str, Any]] = []
    for message_ref in list_payload.get("messages", []):
      message_id = message_ref.get("id")
      if not message_id:
        continue
      # Fetch headers and snippets only to keep full email bodies out of LLM context.
      message_data, message_error = request_json(
          "GET",
          f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}",
          access_token=access_token,
          params={
              "format": "metadata",
              "metadataHeaders": ["Subject", "From", "Date"],
          },
          client=client,
      )
      if message_error:
        return message_error
      header_map = {
          header["name"].lower(): header.get("value", "")
          for header in (message_data.get("payload") or {}).get("headers", [])
          if "name" in header
      }
      messages.append({
          "id": message_id,
          "subject": header_map.get("subject", ""),
          "from": header_map.get("from", ""),
          "date": header_map.get("date", ""),
          "snippet": message_data.get("snippet", ""),
      })

  return {"status": "SUCCESS", "query": query, "messages": messages}


def build_workspace_tools(
    settings: AgentSettings | None = None,
) -> tuple[GcpAuthenticatedFunctionTool, ...]:
  """Wraps all Google Workspace functions with the configured Workspace 3LO AuthConfig."""
  resolved_settings = load_settings() if settings is None else settings
  tool_functions = (
      get_google_user_info,
      list_upcoming_events,
      create_calendar_event,
      search_drive_files,
      search_emails,
  )
  return tuple(
      GcpAuthenticatedFunctionTool(
          func=tool_fn,
          auth_config=build_auth_config(
              resolved_settings.google_workspace_auth_provider,
              WORKSPACE_SCOPES,
              settings=resolved_settings,
          ),
      )
      for tool_fn in tool_functions
  )


WORKSPACE_TOOLS = build_workspace_tools()
(
    google_user_info_tool,
    list_upcoming_events_tool,
    create_calendar_event_tool,
    search_drive_files_tool,
    search_emails_tool,
) = WORKSPACE_TOOLS
