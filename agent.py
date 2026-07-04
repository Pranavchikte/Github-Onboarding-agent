import argparse
import asyncio
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    TextBlock,
    query,
)

from tools import github_server

SYSTEM_PROMPT = """\
You are a senior software engineer producing an onboarding guide for a new engineer \
joining a project, based on a GitHub repository you have never seen before.

You must use the provided tools to explore the repository before writing any part of \
the guide. Do not guess or hallucinate file names, dependencies, or structure. If a \
tool call fails or returns an error, note the limitation in your guide rather than \
making something up.

Suggested exploration order (not rigid, but efficient):
1. Call get_readme first.
2. Call get_repo_tree to see the project layout.
3. Selectively call get_file_content on manifest/dependency files you see in the tree \
(e.g. package.json, pyproject.toml, requirements.txt, go.mod, Cargo.toml, pom.xml, \
build.gradle, Gemfile, composer.json), obvious entrypoints (e.g. main.py, app.py, \
index.js, src/main.*, cmd/*/main.go), CI config (.github/workflows/*.yml), and \
Dockerfile/docker-compose.yml if present.
You do not need to read every file; be selective and efficient.

Write the guide in Markdown with exactly these headings, in this order:
## Overview
## Tech Stack
## Project Structure
## Getting Started
## Key Files to Read First
## Notes & Gotchas

Respond with the guide itself, starting directly with "# <repo-name> — Onboarding Guide". \
Do not include a preamble like "Here is the guide" before it, and do not add any closing \
remarks after it — your entire response is saved directly to a markdown file.
"""

ALLOWED_TOOLS = [
    "mcp__github__get_repo_tree",
    "mcp__github__get_file_content",
    "mcp__github__get_readme",
]


def parse_repo_arg(raw: str) -> tuple[str, str, str | None]:
    """Parse a GitHub URL or owner/repo shorthand into (owner, repo, branch)."""
    raw = raw.strip()
    if "://" in raw:
        parsed = urlparse(raw)
        segments = [s for s in parsed.path.split("/") if s]
    else:
        segments = [s for s in raw.split("/") if s]

    if len(segments) < 2:
        raise ValueError(
            f"Could not parse '{raw}' as a GitHub repo. Expected a URL like "
            "https://github.com/owner/repo or the shorthand owner/repo."
        )

    owner, repo = segments[0], segments[1]
    repo = re.sub(r"\.git$", "", repo)

    branch = None
    if len(segments) >= 4 and segments[2] == "tree":
        branch = segments[3]

    return owner, repo, branch


def build_options(model: str) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        mcp_servers={"github": github_server},
        allowed_tools=ALLOWED_TOOLS,
        system_prompt=SYSTEM_PROMPT,
        model=model,
        permission_mode="bypassPermissions",
        max_turns=40,
    )


async def run_agent(owner: str, repo: str, branch: str | None, model: str) -> str:
    prompt = (
        f"Generate an onboarding guide for the GitHub repository {owner}/{repo}"
        + (f" on branch '{branch}'" if branch else "")
        + ". Use the available tools to explore the repository before writing anything — "
        "do not guess at its contents."
    )
    options = build_options(model)

    parts: list[str] = []
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    print(block.text, end="", flush=True)
                    parts.append(block.text)
        elif isinstance(message, ResultMessage):
            if message.subtype != "success":
                print(
                    f"\n[warning] agent run ended with subtype={message.subtype}; "
                    "the guide below may be incomplete.",
                    file=sys.stderr,
                )
    print()
    return "".join(parts)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    load_dotenv()

    parser = argparse.ArgumentParser(description="Generate an onboarding guide for a public GitHub repo.")
    parser.add_argument("repo", help="GitHub repo URL or owner/repo shorthand")
    parser.add_argument("--branch", default=None, help="Branch to use (overrides URL-parsed branch)")
    parser.add_argument("--model", default="haiku", help="Claude model alias or ID (default: haiku)")
    parser.add_argument("--output", default="output", help="Directory to save the generated guide (default: output)")
    args = parser.parse_args()

    try:
        owner, repo, url_branch = parse_repo_arg(args.repo)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    branch = args.branch or url_branch

    if not os.environ.get("GITHUB_TOKEN"):
        print(
            "[warning] GITHUB_TOKEN is not set — GitHub API calls are limited to 60/hour. "
            "See .env.example.",
            file=sys.stderr,
        )

    guide = asyncio.run(run_agent(owner, repo, branch, args.model))

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{owner}-{repo}-onboarding.md"
    output_path.write_text(guide, encoding="utf-8")
    print(f"\nSaved onboarding guide to {output_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
