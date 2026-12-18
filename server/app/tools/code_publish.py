"""A code proposal opened as a pull request.

A change manage_code could only propose (code_tools: an unattended turn has
nobody to keep it) also becomes a pull request, where the settings of
manage_code hold a GitHub token. Without one the proposal stays the local
patch it always was.

In a temporary folder: fetch the commit the installed code was copied from,
apply the patch, commit on a new branch, push the branch, open the pull
request. Never the user's checkout (update.sh wants it clean), never the
default branch, never a merge. A patch that does not apply to that commit,
because the installed code was changed after the install, is not published.
The fetch is shallow, so the fork must already hold that commit: a fork on
GitHub does.

git is needed only here: the working copy and its patches work without it.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

GIT_HOST = "https://github.com"
API = "https://api.github.com"
GIT_TIMEOUT = 180
# How much of what git said an error quotes.
GIT_ERROR_LENGTH = 300
API_TIMEOUT = 30
TITLE_LENGTH = 120
_REPO = re.compile(r"^[A-Za-z0-9][\w.-]*/[\w.-]+$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")


class NotPublished(Exception):
    """Why no pull request was opened: one line, for the model and the user."""


def _git_env(token: str) -> dict[str, str]:
    """git with the token in a header, not in the URL (a URL shows in the
    process list and in error messages), and with none of the user's own git
    settings: no signing, no hooks, no credential helper."""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    identity = {f"GIT_{role}_{field}": value
                for role in ("AUTHOR", "COMMITTER")
                for field, value in (("NAME", "MyAgent"), ("EMAIL", "myagent@noreply.invalid"))}
    return {**os.environ, **identity,
            "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"http.{GIT_HOST}/.extraheader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}


def _git(folder: str, env: dict, *args: str) -> None:
    try:
        run = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True,
                             text=True, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise NotPublished(f"git {args[0]} took more than {GIT_TIMEOUT} s") from None
    if run.returncode:
        said = "; ".join(line.strip() for line in run.stderr.splitlines() if line.strip())
        raise NotPublished(f"git {args[0]} failed: {said[-GIT_ERROR_LENGTH:] or run.returncode}")


def _api(token: str, method: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        API + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "myagent"})
    try:
        with urllib.request.urlopen(request, timeout=API_TIMEOUT) as answer:
            return json.loads(answer.read())
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("message", "")
        except (ValueError, AttributeError):
            detail = ""
        raise NotPublished(f"GitHub answered {error.code} {detail}".strip()) from None
    except (OSError, ValueError) as error:
        raise NotPublished(f"GitHub did not answer: {error}") from None


def _open_pull_request(token: str, repo: str, head: str, title: str, commit: str) -> str:
    base = _api(token, "GET", f"/repos/{repo}")["default_branch"]
    pull = _api(token, "POST", f"/repos/{repo}/pulls", {
        "title": title, "head": head, "base": base,
        "body": "Proposed by a MyAgent installation: an agent made this change with nobody "
                "there to try it. It passed the syntax checks and a test start of the "
                f"server.\n\nBase commit: {commit}"})
    return pull["html_url"]


def publish(patch: Path, commit: str, reason: str, settings: dict) -> str:
    """Open the pull request of a saved proposal and return its URL.
    ``settings`` are those of manage_code (its tool.json ``config``)."""
    token = settings["github_token"]
    repo = settings.get("github_repo", "")
    fork = settings.get("github_fork") or repo
    for name in (repo, fork):
        if not _REPO.match(name):
            raise NotPublished(f"'{name}' is not a repository (owner/name)")
    if not _COMMIT.match(commit):
        raise NotPublished("the installed code does not say which commit it is")
    if not shutil.which("git"):
        raise NotPublished("git is not installed")
    # git apply would skip the line and publish the change without that file.
    if any(line.startswith("Binary files ") for line in patch.read_text().splitlines()):
        raise NotPublished("the change holds a binary file")
    branch = f"myagent-{patch.stem}"
    env = _git_env(token)
    with tempfile.TemporaryDirectory(prefix="myagent-publish-") as folder:
        _git(folder, env, "init", "-q")
        _git(folder, env, "fetch", "-q", "--depth", "1", f"{GIT_HOST}/{repo}.git", commit)
        _git(folder, env, "checkout", "-q", "-b", branch, "FETCH_HEAD")
        _git(folder, env, "apply", "--index", str(patch))
        _git(folder, env, "commit", "-q", "-m", reason)
        _git(folder, env, "push", "-q", f"{GIT_HOST}/{fork}.git", f"HEAD:refs/heads/{branch}")
    title = (reason.splitlines() or [branch])[0][:TITLE_LENGTH]
    try:
        return _open_pull_request(token, repo, f"{fork.split('/')[0]}:{branch}", title, commit)
    except NotPublished as why:
        raise NotPublished(f"branch {branch} is on {fork}, but {why}") from None
