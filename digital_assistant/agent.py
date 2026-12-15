"""Root router agent wiring GitHubSubAgent and GoogleWorkspaceSubAgent."""

from __future__ import annotations

from google.adk.agents.llm_agent import LlmAgent
from google.genai import types

from .config import AgentSettings, build_gemini_model, load_settings
from .sub_agents.github_agent import build_github_sub_agent
from .sub_agents.workspace_agent import build_workspace_sub_agent


def build_root_agent(settings: AgentSettings | None = None) -> LlmAgent:
  """Builds DigitalAssistant with GitHub and Google Workspace sub-agents."""
  resolved_settings = load_settings() if settings is None else settings
  model = build_gemini_model(resolved_settings)
  return LlmAgent(
      name="DigitalAssistant",
      model=model,
      description="Routes queries to GitHubSubAgent or GoogleWorkspaceSubAgent.",
      # Refuse out-of-scope prompts at the root to prevent unnecessary sub-agent transfers and stray 3LO prompts.
      instruction=(
          "You are the Digital Assistant. You ONLY handle requests related to "
          "GitHub (repositories, commits, issues) and Google Workspace "
          "(user profile, Google Calendar events, Google Drive files, Gmail messages).\n"
          "1. Route questions about GitHub repositories, commits, or issues "
          "to `GitHubSubAgent`.\n"
          "2. Route questions about the user's Google profile, Calendar events, "
          "Google Drive files, or Gmail messages to `GoogleWorkspaceSubAgent`.\n"
          "3. For any request outside GitHub or Google Workspace (such as general "
          "trivia, coding help, weather, or unrelated tools), politely decline "
          "directly without transferring to any sub-agent, and briefly explain "
          "that you can only assist with GitHub (repos, commits, issues) and "
          "Google Workspace (profile, Calendar, Drive, Gmail)."
      ),
      generate_content_config=types.GenerateContentConfig(temperature=0.0),
      # Use sub_agents (transfer_to_agent), not AgentTool: AgentTool swallows adk_request_credential events and breaks on-demand 3LO consent.
      sub_agents=[
          build_github_sub_agent(resolved_settings, model=model),
          build_workspace_sub_agent(resolved_settings, model=model),
      ],
  )


MODEL = build_gemini_model()
root_agent = build_root_agent()
