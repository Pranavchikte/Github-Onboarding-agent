# GitHub Repo Onboarding Agent

A CLI agent, built with the **Claude Agent SDK**, that reads any public GitHub repository and
writes a human-readable onboarding guide for it — tech stack, project structure, setup steps, and
the files a new contributor should read first.

Point it at a repo, and instead of you spending an hour spelunking through the codebase, the
agent does it: it fetches the README, walks the file tree, selectively reads manifest and
entrypoint files, and produces a structured Markdown guide — streamed live to your terminal and
saved to disk.

```
python agent.py karpathy/micrograd
```

## How it works

The agent has no built-in filesystem, shell, or web access — it can only see a GitHub repo
through three custom tools exposed to it via an in-process **MCP server**:

| Tool | What it does |
|---|---|
| `get_repo_tree` | Fetches a filtered, size-capped file/directory listing (noise like `node_modules`, `.git`, lockfiles, and binaries is stripped out) |
| `get_readme` | Fetches the repo's README, handling filename casing/extension automatically |
| `get_file_content` | Fetches one file's contents by path, with binary detection and a size cap so large files don't blow the context window |

A system prompt instructs the agent to explore before writing: read the README, scan the tree,
then selectively pull manifest files (`package.json`, `pyproject.toml`, `go.mod`, ...), obvious
entrypoints, CI config, and Dockerfiles — then produce the guide with a fixed set of headings
(`Overview`, `Tech Stack`, `Project Structure`, `Getting Started`, `Key Files to Read First`,
`Notes & Gotchas`). Every tool call is real — nothing here is templated or guessed; if a repo has
no README or doesn't exist, the agent reports that honestly instead of hallucinating.

## Prerequisites

1. **Node.js + Claude Code CLI** — `claude-agent-sdk` shells out to the Claude Code CLI under the
   hood, so it needs to be installed and on your PATH:
   ```
   npm install -g @anthropic-ai/claude-code
   where claude
   ```
   If `where claude` comes up empty right after installing, open a new terminal (PATH updates
   need a fresh session).

2. **Python dependencies**:
   ```
   python -m venv venv
   venv\Scripts\pip install -r requirements.txt
   ```

3. **Credentials** — copy `.env.example` to `.env` and fill in:
   - `ANTHROPIC_API_KEY` — from [console.anthropic.com](https://console.anthropic.com/) (billed
     per token; not needed if you've already run `claude login` interactively).
   - `GITHUB_TOKEN` — a free GitHub personal access token (Settings → Developer settings →
     Personal access tokens). No scopes are needed for public repos. Raises the GitHub API rate
     limit from 60 requests/hour to 5,000/hour.

## Usage

```
python agent.py octocat/Hello-World
python agent.py https://github.com/karpathy/micrograd
python agent.py https://github.com/pallets/click --model sonnet
```

Options:
- `--branch <name>` — override the branch (default: repo's default branch)
- `--model <alias-or-id>` — `haiku` (default), `sonnet`, `opus`, or a full model ID
- `--output <dir>` — where to save the generated guide (default: `output/`)

The guide streams to the terminal as it's generated, and is saved to
`output/<owner>-<repo>-onboarding.md`.

## Project structure

```
agent.py              # CLI entry point: URL parsing, agent options, streaming + file save
tools/
  github_tools.py      # GitHub API client + the 3 MCP tools
  __init__.py
requirements.txt
.env.example
```

## Built with

- [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/python) (Python) — agent runtime,
  in-process MCP tool server
- [httpx](https://www.python-httpx.org/) — async GitHub REST API client
- [python-dotenv](https://github.com/theskumar/python-dotenv) — local credential loading
