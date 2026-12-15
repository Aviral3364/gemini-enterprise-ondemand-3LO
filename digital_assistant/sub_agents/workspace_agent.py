"""Google Workspace specialist sub-agent using per-tool on-demand Google 3LO."""

from __future__ import annotations

from google.adk.agents.llm_agent import LlmAgent
from google.adk.models import Gemini
from google.genai import types

from ..config import AgentSettings, build_gemini_model, load_settings
from ..tools.workspace_tools import build_workspace_tools


def build_workspace_sub_agent(
    settings: AgentSettings | None = None,
    model: Gemini | None = None,
) -> LlmAgent:
  """Builds the GoogleWorkspaceSubAgent bound to the configured Workspace 3LO provider."""
  resolved_settings = load_settings() if settings is None else settings
  resolved_model = (
      build_gemini_model(resolved_settings) if model is None else model
  )
  return LlmAgent(
      name="GoogleWorkspaceSubAgent",
      model=resolved_model,
      description=(
          "Accesses the user's Google profile, Calendar events, Drive files, "
          "and Gmail messages using on-demand Google 3LO."
      ),
      instruction=(
          "You are the Google Workspace Specialist. Use `get_google_user_info` for profile details, "
          "`list_upcoming_events` and `create_calendar_event` for Calendar, "
          "`search_drive_files` for Drive, and `search_emails` for Gmail."
      ),
      generate_content_config=types.GenerateContentConfig(temperature=0.0),
      tools=list(build_workspace_tools(resolved_settings)),
  )


google_workspace_sub_agent = build_workspace_sub_agent()
