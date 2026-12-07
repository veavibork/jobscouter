"""In-memory stand-in for the GitHub Issues API."""


class FakeGitHub:
    def __init__(self) -> None:
        self.issues: dict[int, dict] = {}
        self.next_number = 1
        self.list_calls: list[tuple[str, str | None]] = []

    def add(
        self, body: str, state: str = "open", title: str = "jobscouter: 1 new (2026-12-06)"
    ) -> int:
        n = self.next_number
        self.next_number += 1
        self.issues[n] = {"number": n, "title": title, "body": body, "state": state}
        return n

    def list_digest_issues(self, state: str, since: str | None = None) -> list[dict]:
        self.list_calls.append((state, since))
        return [dict(i) for i in self.issues.values() if i["state"] == state]

    def create_issue(self, title: str, body: str) -> int:
        return self.add(body, title=title)

    def close_issue(self, number: int) -> None:
        self.issues[number]["state"] = "closed"
