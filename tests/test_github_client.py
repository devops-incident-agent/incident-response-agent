import httpx
import pytest

from agent_system.integrations.github_client import GitHubClient, GitHubClientError


def test_get_commits_includes_changed_files():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "abc123",
                        "html_url": "https://github.com/example/repo/commit/abc123",
                        "commit": {
                            "message": "Fix checkout errors\n\nDetails",
                            "author": {"name": "Ahmad", "date": "2026-12-10T10:00:00Z"},
                            "committer": {"date": "2026-12-10T10:01:00Z"},
                        },
                    }
                ],
            )
        return httpx.Response(
            200,
            json={
                "files": [
                    {
                        "filename": "demo_app/main.py",
                        "status": "modified",
                        "additions": 3,
                        "deletions": 1,
                        "changes": 4,
                    }
                ]
            },
        )

    client = GitHubClient(
        owner="example",
        repo="repo",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    commits = client.get_commits(limit=1)

    assert commits[0]["sha"] == "abc123"
    assert commits[0]["message"] == "Fix checkout errors"
    assert commits[0]["changed_files"][0]["filename"] == "demo_app/main.py"


def test_missing_repository_configuration_is_explicit(monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    for name in ("GITHUB_REPOSITORY", "GITHUB_OWNER", "GITHUB_REPO"):
        monkeypatch.delenv(name, raising=False)

    client = GitHubClient(owner="", repo="", client=httpx.Client())

    with pytest.raises(GitHubClientError, match="repository is not configured"):
        client.get_commits()
