"""Repository identity for RivPilot tooling during the canonical transfer."""
import os

REPO = 'mcflycodes/RivPilot'
ALLOWED_REPOS = frozenset((REPO, 'RivPilot/RivPilot'))


def resolve_repo() -> str:
  repo = os.environ.get('GITHUB_REPOSITORY') or REPO
  if repo not in ALLOWED_REPOS:
    raise ValueError(f'unsupported GITHUB_REPOSITORY for RivPilot release: {repo}')
  return repo
