"""Explicit public GETs only. Never print file contents or credentials."""
import argparse
import asyncio
import hashlib
import json
import logging

from .core.config import GitHubSettings
from .services.github import GitHubClient, GitHubError
from .services.retrieval import retrieve
from .services.source_policy import SECRET, source_lines

URL = "https://github.com/pypa/sampleproject"


async def main():
    settings = GitHubSettings()
    settings.github_max_requests = min(20, settings.github_max_requests)
    async with GitHubClient(URL, settings) as client:
        try:
            result = await retrieve(client)
            repo = result.metadata
            if (not any(f.language == "Python" for f in result.files)
                    or not result.exclusions or not result.coverage.tree_complete):
                raise GitHubError("SMOKE_COVERAGE_FAILED")
            for file in result.files:
                if (not file.sanitized or SECRET.search(file.content)
                        or file.content_hash != hashlib.sha256(file.content.encode()).hexdigest()
                        or file.line_count != source_lines(file.content)):
                    raise GitHubError("SMOKE_VALIDATION_FAILED")
            print(json.dumps(repo.model_dump(exclude={"description"}), sort_keys=True))
            print("description present", bool(repo.description), "tree entries", len(result.tree))
            print(result.coverage.model_dump_json())
            print("Python files", sum(f.language == "Python" for f in result.files),
                  "modified", sum(f.modified for f in result.files), "warnings", result.warnings)
            print("PASS")
        except GitHubError as exc:
            print("FAIL", exc.code, "retry_after", exc.retry_after)
            return 1
        finally:
            print(client.usage)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception as exc:
        raise SystemExit(f"GitHub verification failed ({type(exc).__name__})") from None
