"""GitHub specialist sub-agent using per-tool on-demand GitHub 3LO."""

from __future__ import annotations

from google.adk.agents.llm_agent import LlmAgent
from google.adk.models import Gemini
from google.genai import types

from ..config import AgentSettings, build_gemini_model, load_settings
from ..tools.github_tools import build_github_tools


def build_github_sub_agent(
    settings: AgentSettings | None = None,
    model: Gemini | None = None,
) -> LlmAgent:
  """Builds the GitHubSubAgent bound to the configured GitHub 3LO provider."""
  resolved_settings = load_settings() if settings is None else settings
  resolved_model = (
      build_gemini_model(resolved_settings) if model is None else model
  )
  return LlmAgent(
      name="GitHubSubAgent",
      model=resolved_model,
      description=(
          "Lists the user's GitHub repositories, commits, and issues "
          "using on-demand GitHub 3LO."
      ),
      instruction=(
          "You are the GitHub Specialist. Use `list_my_repos` to find repositories, "
          "`list_repo_commits` for commit history, and `list_repo_issues` for open or closed issues."
      ),
      generate_content_config=types.GenerateContentConfig(temperature=0.0),
      tools=list(build_github_tools(resolved_settings)),
  )


github_sub_agent = build_github_sub_agent()
