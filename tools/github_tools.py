import base64
import binascii
import os
from typing import Any

import httpx

from claude_agent_sdk import create_sdk_mcp_server, tool

GITHUB_API_BASE = "https://api.github.com"

EXCLUDED_DIR_PARTS = {
    ".git", "node_modules", "dist", "build", "venv", ".venv", "env",
    "__pycache__", ".pytest_cache", "target", "vendor", ".idea", ".vscode",
    ".next", "coverage", ".mypy_cache", "bin", "obj", ".terraform",
}
EXCLUDED_FILENAMES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
    "Cargo.lock", "Gemfile.lock", "composer.lock", ".DS_Store",
}
EXCLUDED_FILE_SUFFIXES = (".min.js", ".min.css", ".map", ".pyc", ".so", ".dll", ".dylib")
BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".woff",
    ".woff2", ".ttf", ".eot", ".pdf", ".zip", ".tar", ".gz", ".7z",
    ".mp4", ".mp3", ".wav", ".exe", ".dll", ".so", ".class", ".jar", ".bin",
}

MAX_TREE_ENTRIES = 300
MAX_FILE_BYTES = 50_000
CONTENTS_API_SIZE_LIMIT = 1_000_000


def _headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _text_result(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}]}


def _error_result(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "is_error": True}


def _is_excluded_path(path: str) -> bool:
    parts = path.split("/")
    filename = parts[-1]
    if any(part in EXCLUDED_DIR_PARTS for part in parts[:-1]):
        return True
    if filename in EXCLUDED_FILENAMES:
        return True
    if filename.endswith(EXCLUDED_FILE_SUFFIXES):
        return True
    return False


def _is_binary_path(path: str) -> bool:
    lower = path.lower()
    return any(lower.endswith(ext) for ext in BINARY_EXTENSIONS)


def _describe_http_error(resp: httpx.Response, owner: str, repo: str) -> str:
    if resp.status_code == 404:
        return f"Repository, branch, or path not found: {owner}/{repo}."
    if resp.status_code == 403:
        if resp.headers.get("X-RateLimit-Remaining") == "0":
            return (
                "GitHub API rate limit exceeded. Set GITHUB_TOKEN in .env to raise the "
                "limit from 60/hr to 5,000/hr, or wait for the limit to reset."
            )
        return f"GitHub API request forbidden (403) for {owner}/{repo}."
    return f"GitHub API request failed with status {resp.status_code} for {owner}/{repo}."


@tool(
    "get_repo_tree",
    "Get a filtered, size-capped file/directory listing for a GitHub repository. "
    "Call this early (after get_readme) to understand the project's layout before reading files.",
    {"owner": str, "repo": str, "branch": str},
)
async def get_repo_tree(args: dict[str, Any]) -> dict[str, Any]:
    owner, repo, branch = args["owner"], args["repo"], args.get("branch") or "HEAD"
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{branch}"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers=_headers(), params={"recursive": "1"})
    except httpx.RequestError as exc:
        return _error_result(f"Network error contacting GitHub: {exc}")

    if resp.status_code != 200:
        return _error_result(_describe_http_error(resp, owner, repo))

    try:
        data = resp.json()
    except ValueError:
        return _error_result("GitHub returned an unparseable response for the repo tree.")

    tree = data.get("tree", [])
    paths = [entry["path"] for entry in tree if entry.get("type") == "blob"]
    filtered = [p for p in paths if not _is_excluded_path(p)]

    total = len(filtered)
    shown = sorted(filtered)[:MAX_TREE_ENTRIES]
    lines = list(shown)
    if total > MAX_TREE_ENTRIES:
        lines.append(f"... and {total - MAX_TREE_ENTRIES} more files not shown")
    if data.get("truncated"):
        lines.append(
            "NOTE: GitHub truncated this tree response (repo exceeds API size limits); "
            "this listing is incomplete."
        )

    if not lines:
        return _text_result("No files found in this repository (after filtering noise directories).")

    return _text_result("\n".join(lines))


@tool(
    "get_file_content",
    "Fetch the text content of one file from the repository by path. "
    "Binary files are skipped; large files are truncated to ~50KB.",
    {"owner": str, "repo": str, "path": str, "branch": str},
)
async def get_file_content(args: dict[str, Any]) -> dict[str, Any]:
    owner, repo, path = args["owner"], args["repo"], args["path"]
    branch = args.get("branch") or "HEAD"

    if _is_binary_path(path):
        return _text_result(f"Skipped '{path}': binary file, not shown.")

    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{path}"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers=_headers(), params={"ref": branch})
    except httpx.RequestError as exc:
        return _error_result(f"Network error contacting GitHub: {exc}")

    if resp.status_code != 200:
        return _error_result(_describe_http_error(resp, owner, repo))

    try:
        data = resp.json()
    except ValueError:
        return _error_result("GitHub returned an unparseable response for this file.")

    if isinstance(data, list):
        return _error_result(f"'{path}' is a directory, not a file. Use get_repo_tree to list its contents.")

    if data.get("size", 0) > CONTENTS_API_SIZE_LIMIT:
        return _error_result(f"'{path}' is too large ({data['size']} bytes) to fetch via this tool.")

    encoded = data.get("content", "")
    try:
        raw = base64.b64decode(encoded)
    except (binascii.Error, ValueError):
        return _error_result(f"Could not decode content for '{path}'.")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _text_result(f"Skipped '{path}': binary content, not shown.")

    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        truncated = text.encode("utf-8")[:MAX_FILE_BYTES].decode("utf-8", errors="ignore")
        return _text_result(f"{truncated}\n\n[truncated: file exceeds {MAX_FILE_BYTES} bytes]")

    return _text_result(text)


@tool(
    "get_readme",
    "Fetch the repository's README (handles filename casing/extension variations automatically).",
    {"owner": str, "repo": str, "branch": str},
)
async def get_readme(args: dict[str, Any]) -> dict[str, Any]:
    owner, repo = args["owner"], args["repo"]
    branch = args.get("branch") or "HEAD"

    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/readme"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers=_headers(), params={"ref": branch})
    except httpx.RequestError as exc:
        return _error_result(f"Network error contacting GitHub: {exc}")

    if resp.status_code == 404:
        return _text_result("No README found in this repository.")
    if resp.status_code != 200:
        return _error_result(_describe_http_error(resp, owner, repo))

    try:
        data = resp.json()
    except ValueError:
        return _error_result("GitHub returned an unparseable response for the README.")

    encoded = data.get("content", "")
    try:
        raw = base64.b64decode(encoded)
    except (binascii.Error, ValueError):
        return _error_result("Could not decode README content.")

    text = raw.decode("utf-8", errors="replace")
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        truncated = text.encode("utf-8")[:MAX_FILE_BYTES].decode("utf-8", errors="ignore")
        return _text_result(f"{truncated}\n\n[truncated: README exceeds {MAX_FILE_BYTES} bytes]")

    return _text_result(text)


github_server = create_sdk_mcp_server(
    name="github",
    version="1.0.0",
    tools=[get_repo_tree, get_file_content, get_readme],
)
