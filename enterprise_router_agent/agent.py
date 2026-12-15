"""Enterprise Router Agent definition (routing and sub-agent wiring)."""

import os

from google.adk.agents.llm_agent import LlmAgent
from google.adk.models import Gemini
from google.genai import types

from .tools import (
    create_calendar_event_tool,
    google_user_info_tool,
    list_my_repos_tool,
    list_repo_commits_tool,
    list_repo_issues_tool,
    list_upcoming_events_tool,
    search_drive_files_tool,
    search_emails_tool,
)

# Override regional Agent Runtime location so Gemini 3 preview models route to the global endpoint.
MODEL = Gemini(
    model=os.environ.get("GEMINI_MODEL", "").strip() or "gemini-3-flash-preview",
    client_kwargs={
        "vertexai": True,
        "location": os.environ.get("GEMINI_LOCATION", "").strip() or "global",
    },
)

google_sub_agent = LlmAgent(
    name="GoogleWorkspaceSubAgent",
    model=MODEL,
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
    tools=[
        google_user_info_tool,
        list_upcoming_events_tool,
        create_calendar_event_tool,
        search_drive_files_tool,
        search_emails_tool,
    ],
)

github_sub_agent = LlmAgent(
    name="GitHubSubAgent",
    model=MODEL,
    description=(
        "Lists the user's GitHub repositories, commits, and issues using on-demand GitHub 3LO."
    ),
    instruction=(
        "You are the GitHub Specialist. Use `list_my_repos` to find repositories, "
        "`list_repo_commits` for commit history, and `list_repo_issues` for open or closed issues."
    ),
    generate_content_config=types.GenerateContentConfig(temperature=0.0),
    tools=[
        list_my_repos_tool,
        list_repo_commits_tool,
        list_repo_issues_tool,
    ],
)

root_agent = LlmAgent(
    name="EnterpriseRouterAgent",
    model=MODEL,
    description="Routes queries to GitHubSubAgent or GoogleWorkspaceSubAgent.",
    instruction=(
        "You are the Enterprise Router Agent.\n"
        "1. Route questions about GitHub repositories, commits, or issues "
        "to `GitHubSubAgent`.\n"
        "2. Route questions about the user's Google profile, Calendar events, "
        "Google Drive files, or Gmail messages to `GoogleWorkspaceSubAgent`."
    ),
    generate_content_config=types.GenerateContentConfig(temperature=0.0),
    # Use sub_agents (transfer_to_agent), not AgentTool: AgentTool swallows adk_request_credential events and breaks on-demand 3LO consent.
    sub_agents=[github_sub_agent, google_sub_agent],
)
