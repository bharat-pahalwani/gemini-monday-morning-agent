"""Track 1, Monday Morning Agent: summarises a GitHub pull request for a reviewer."""

import json
import urllib.error
import urllib.request

from google.adk.agents import Agent

GITHUB_API = "https://api.github.com"


def _get(url: str):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "gemini4-build-day"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def get_pull_request(repo: str, number: int) -> dict:
    """Fetches a public GitHub pull request: its title, description and changed files.

    Args:
        repo: The repository as "owner/name", for example "google/adk-python".
        number: The pull request number.

    Returns:
        A dict with the title, author, description and each changed file with a short patch,
        or an error message.
    """
    try:
        pr = _get(f"{GITHUB_API}/repos/{repo}/pulls/{number}")
        files = _get(f"{GITHUB_API}/repos/{repo}/pulls/{number}/files?per_page=50")
    except urllib.error.HTTPError as e:
        return {"error": f"GitHub returned {e.code} for {repo}#{number}"}
    return {
        "title": pr["title"],
        "author": pr["user"]["login"],
        "description": (pr.get("body") or "")[:4000],
        "files": [
            {
                "path": f["filename"],
                "additions": f["additions"],
                "deletions": f["deletions"],
                "patch": (f.get("patch") or "")[:3000],
            }
            for f in files
        ],
    }


root_agent = Agent(
    name="monday_morning",
    model="gemini-4-hydrogen",
    description="Summarises a GitHub pull request so a reviewer can catch up in a minute.",
    instruction=(
        "You help engineers review pull requests quickly. When the user gives a PR "
        "(a link like github.com/owner/repo/pull/123, or a repo and number), call "
        "get_pull_request. Then reply with: a two-line summary, the key changes per file, "
        "and anything risky a reviewer should look at. Never invent code that is not in the patch."
    ),
    tools=[get_pull_request],
)
