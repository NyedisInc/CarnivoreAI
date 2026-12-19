
from __future__ import annotations

import asyncio
import re
from typing import Any, Mapping, Optional, Tuple

PROOF_RE = re.compile(r"^proof: landed ([0-9a-f]{7,40})\b", re.MULTILINE)
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
MAX_TEST_CHARS = 300
TRUNKS: Tuple[str, ...] = ("origin/master", "origin/main", "master", "main")
GIT_TIMEOUT_S = 15.0


class ProofError(ValueError):
    pass


def proof_line(proof: Optional[Mapping[str, Any]]) -> str:
    if proof is None:
        return ""
    if not isinstance(proof, Mapping):
        raise ProofError("proof is {sha, test, issue}: the landing sha, the test command you ran, the issue number")
    sha = str(proof.get("sha") or "").strip().lower()
    if not SHA_RE.match(sha):
        raise ProofError("proof.sha is the landing commit on master: 7 to 40 hex characters")
    parts = [f"proof: landed {sha}"]
    test = " ".join(str(proof.get("test") or "").split())
    if len(test) > MAX_TEST_CHARS:
        raise ProofError(f"proof.test is the test command you ran, at most {MAX_TEST_CHARS} characters")
    if test:
        parts.append(f"test: {test}")
    issue = proof.get("issue")
    if issue is not None:
        if type(issue) is not int or issue < 1:
            raise ProofError("proof.issue is the issue number, a positive whole number")
        parts.append(f"issue #{issue}")
    return "; ".join(parts)


def landed_sha(text: str) -> Optional[str]:
    found = PROOF_RE.findall(text or "")
    return found[-1] if found else None


async def _git(repo: str, *args: str) -> int:
    try:
        proc = await asyncio.create_subprocess_exec("git", "-C", repo, *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return 125
    try:
        return await asyncio.wait_for(proc.wait(), GIT_TIMEOUT_S)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 125


async def refusal(text: str, repo: Optional[str]) -> Optional[str]:
    sha = landed_sha(text)
    if sha is None:
        return None
    if not repo:
        return f"the proof sha {sha} cannot be checked: the reporting agent has no repository"
    trunk = None
    for ref in TRUNKS:
        if await _git(repo, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") == 0:
            trunk = ref
            break
    if trunk is None:
        return f"the proof sha {sha} cannot be checked: no master or main branch in {repo}"
    if await _git(repo, "cat-file", "-e", f"{sha}^{{commit}}") != 0:
        return f"the proof sha {sha} is not a commit in {repo}; reject the report or have the agent land it first"
    if await _git(repo, "merge-base", "--is-ancestor", sha, trunk) != 0:
        return f"the proof sha {sha} is not on {trunk}; reject the report or have the agent land it first"
    return None
