"""Health monitor for the Earthcraft pipeline and services."""

import os
import re
import json
import urllib.request

USER_AGENT = "earthcraft-monitor/1.0 (+https://github.com/EricSpencer00/earthcraft)"
import urllib.error
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple, List, Dict, Any

import layers


class MonitorReport:
    """Tracks health check results and generates issue reports."""

    def __init__(self):
        self.checks: Dict[str, Tuple[bool, str]] = {}

    def add_check(self, name: str, passed: bool, message: str) -> None:
        """Record a check result."""
        self.checks[name] = (passed, message)

    def is_healthy(self) -> bool:
        """Return True if all checks passed."""
        return all(passed for passed, _ in self.checks.values())

    def get_failures(self) -> List[str]:
        """Return list of failure reasons."""
        return [msg for passed, msg in self.checks.values() if not passed]

    def get_summary(self) -> str:
        """Generate a short summary of the results."""
        if self.is_healthy():
            return "All checks pass"
        failures = self.get_failures()
        return failures[0] if failures else "Unknown failure"

    def print_report(self) -> None:
        """Print detailed report to stdout."""
        print("\n=== Earthcraft Health Monitor Report ===\n")
        for name, (passed, message) in self.checks.items():
            status = "✓ PASS" if passed else "✗ FAIL"
            print(f"{status}: {name}")
            if message:
                print(f"  {message}")
        print()
        if self.is_healthy():
            print("Overall: HEALTHY")
        else:
            print(f"Overall: UNHEALTHY ({len(self.get_failures())} failures)")
            for failure in self.get_failures():
                print(f"  - {failure}")
        print()


def fetch_json(url: str, headers: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    """Fetch JSON from a URL, return None on failure."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        with urllib.request.urlopen(req, timeout=10) as response:
            data = response.read()
            return json.loads(data)
    except (urllib.error.URLError, json.JSONDecodeError, Exception):
        return None


def fetch_url(url: str, headers: Optional[Dict[str, str]] = None) -> Tuple[Optional[int], Optional[str]]:
    """Fetch a URL and return (status_code, body). Returns (None, None) on error."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        with urllib.request.urlopen(req, timeout=10) as response:
            data = response.read()
            return response.status, data.decode('utf-8', errors='ignore')
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, Exception):
        return None, None


HF_DATASET = "EricSpencer00/earthcraft"
HF_API = f"https://huggingface.co/api/datasets/{HF_DATASET}"
HF_RESOLVE = f"https://huggingface.co/datasets/{HF_DATASET}/resolve/main"
SHARD_SUFFIX = "-shard-"  # hf_store.py opens <dataset>-shard-2, -3, ... when one reaches 1,000,000 files
TILE_DIR_RE = re.compile(rf"(?:{re.escape(layers.EARTH)}/x-?\d+/z-?\d+|{re.escape(layers.CHICAGO)})/-?\d+_-?\d+")


def dataset_repos() -> List[str]:
    """The dataset and its shards, newest first."""
    repos = [HF_DATASET]
    for number in range(2, 100):
        name = f"{HF_DATASET}{SHARD_SUFFIX}{number}"
        status, _ = fetch_url(f"https://huggingface.co/api/datasets/{name}")
        if status != 200:
            break
        repos.append(name)
    return repos[::-1]


def newest_tile_commit() -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
    """(repo, commit, error) for the newest tile commit, looking in the newest shard first."""
    for repo in dataset_repos():
        data = fetch_json(f"https://huggingface.co/api/datasets/{repo}/commits/main")
        commits = data if isinstance(data, list) else (data or {}).get("commits") or []
        if not commits:
            return None, None, f"Cannot fetch HF commits for {repo}"
        for commit in commits:
            if commit.get("title", "").startswith("Generate tiles/atlas/"):
                return repo, commit, None
    return None, None, "No tile-generation commits found"


def newest_tile_dir(commit_id: str, repo: str = HF_DATASET) -> Optional[str]:
    """Dataset path of a tile written by this commit, read from the head of its diff."""
    if not commit_id:
        return None
    try:
        req = urllib.request.Request(f"https://huggingface.co/api/datasets/{repo}/compare/{commit_id}~1..{commit_id}",
                                     headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as response:
            head = response.read(65536).decode("utf-8", "replace")
    except Exception:
        return None
    match = TILE_DIR_RE.search(head)
    return match.group(0) if match else None


def check_pipeline_freshness(report: MonitorReport) -> None:
    """Check that the pipeline published a tile commit within 3 hours."""
    _, newest, error = newest_tile_commit()
    if error:
        report.add_check("Pipeline freshness", False, error)
        return

    commit_date_str = (newest.get("date") or newest.get("created_at", ""))
    if not commit_date_str:
        report.add_check("Pipeline freshness", False, "Cannot parse commit date")
        return

    try:
        # Parse ISO format date
        commit_date = datetime.fromisoformat(commit_date_str.replace("Z", "+00:00"))
        now = datetime.now(commit_date.tzinfo) if commit_date.tzinfo else datetime.utcnow()
        age = now - commit_date
        three_hours = timedelta(hours=3)

        if age > three_hours:
            report.add_check(
                "Pipeline freshness",
                False,
                f"Latest tile commit is {int(age.total_seconds() / 3600)} hours old"
            )
            return

        report.add_check(
            "Pipeline freshness",
            True,
            f"Latest tile commit: {age.total_seconds() / 3600:.1f} hours ago"
        )
    except Exception as e:
        report.add_check("Pipeline freshness", False, f"Date parsing error: {str(e)}")
        return


def check_new_ground(report: MonitorReport, now: Optional[datetime] = None) -> None:
    """Check that a place nobody had built was finished in the last 24 hours. Rebuilding old pages does not count."""
    newest, read = "", 0
    for name in ("ledger", "breadth-ledger"):
        for repo in dataset_repos():  # newest shard first: its copy is the current one
            data = fetch_json(f"https://huggingface.co/datasets/{repo}/resolve/main/{layers.EARTH}/{name}.json")
            if data:
                read += 1
                newest = max([newest, *(e.get("first_built_utc") or "" for e in data.get("pages", {}).values())])
                break
    if not read:
        report.add_check("New ground", False, "Cannot read the page ledgers")
        return
    if not newest:
        report.add_check("New ground", False, "No new place since first_built_utc was added on 2026-12-23")
        return
    hours = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(newest)).total_seconds() / 3600
    report.add_check("New ground", hours <= 24, f"Newest new place finished {hours:.0f} hours ago")


def check_hf_integrity(report: MonitorReport) -> None:
    """Check HuggingFace tile integrity by sampling the newest tile."""
    repo, newest, error = newest_tile_commit()
    if error:
        report.add_check("HF integrity", False, error.replace("tile-generation", "tile"))
        return

    tile_dir = newest_tile_dir(newest.get("id", ""), repo)
    if not tile_dir:
        report.add_check("HF integrity", False, "Cannot find a tile in the newest commit")
        return
    resolve = f"https://huggingface.co/datasets/{repo}/resolve/main"
    tile_match = tile_dir.split("/", 3)[-1]

    tile_json_url = f"{resolve}/{tile_dir}/tile.json"
    tile_data = fetch_json(tile_json_url)

    if not tile_data or "files" not in tile_data:
        report.add_check("HF integrity", False, f"Cannot fetch tile.json for {tile_match}")
        return

    # Spot check: verify one file's sha256
    files = tile_data.get("files", [])
    if not files:
        report.add_check("HF integrity", False, "No files in tile.json")
        return

    test_file = files[0]
    file_path = test_file.get("path")
    expected_sha256 = test_file.get("sha256")

    if not file_path or not expected_sha256:
        report.add_check("HF integrity", False, "Malformed tile.json entries")
        return

    # tile.json paths are dataset-relative; hash the raw bytes.
    file_url = f"{resolve}/{file_path}"
    try:
        req = urllib.request.Request(file_url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as response:
            body = response.read()
    except Exception:
        body = None

    if body is None:
        report.add_check("HF integrity", False, f"Cannot download {file_path}")
        return

    actual_sha256 = hashlib.sha256(body).hexdigest()

    if actual_sha256.lower() != expected_sha256.lower():
        report.add_check(
            "HF integrity",
            False,
            f"SHA256 mismatch for {file_path}"
        )
        return

    report.add_check(
        "HF integrity",
        True,
        f"Verified {file_path} in tile {tile_match}"
    )


def check_ci_health(report: MonitorReport, token: str) -> None:
    """Check that all workflows' latest runs are not failed."""
    headers = {"Authorization": f"token {token}"} if token else {}
    url = "https://api.github.com/repos/EricSpencer00/earthcraft/actions/runs?branch=main&per_page=50"
    data = fetch_json(url, headers)

    if not data or "workflow_runs" not in data:
        report.add_check("CI health", False, "Cannot fetch workflow runs")
        return

    runs = data.get("workflow_runs", [])
    if not runs:
        report.add_check("CI health", False, "No workflow runs found")
        return

    # Group runs by workflow and find latest completed
    latest_by_workflow = {}
    for run in runs:
        workflow_name = run.get("name", "unknown")
        if workflow_name == "Health monitor":  # its own failures must not keep it failing
            continue
        conclusion = run.get("conclusion")
        status = run.get("status")

        if workflow_name not in latest_by_workflow:
            latest_by_workflow[workflow_name] = run
        elif status == "completed" and latest_by_workflow[workflow_name].get("status") != "completed":
            latest_by_workflow[workflow_name] = run

    # Check for failures
    failed_workflows = []
    for workflow, run in latest_by_workflow.items():
        conclusion = run.get("conclusion")
        if conclusion == "failure":
            failed_workflows.append(workflow)

    if failed_workflows:
        report.add_check(
            "CI health",
            False,
            f"Failed workflows: {', '.join(failed_workflows)}"
        )
        return

    report.add_check(
        "CI health",
        True,
        f"All {len(latest_by_workflow)} workflows healthy"
    )


def check_site_up(report: MonitorReport) -> None:
    """Check that the site is accessible."""
    urls = [
        ("https://ericspencer.us/earthcraft/", "main site"),
        ("https://ericspencer.us/earthcraft/blocks.html", "blocks page"),
    ]

    all_ok = True
    for url, name in urls:
        status, _ = fetch_url(url)
        if status != 200:
            report.add_check(f"Site up ({name})", False, f"HTTP {status}")
            all_ok = False

    if all_ok:
        report.add_check("Site up", True, "Both endpoints reachable")


def get_open_monitor_issue(token: str) -> Optional[Dict[str, Any]]:
    """Find the open monitor issue, if it exists."""
    headers = {"Authorization": f"token {token}"} if token else {}
    url = "https://api.github.com/repos/EricSpencer00/earthcraft/issues?labels=monitor&state=open&per_page=1"
    data = fetch_json(url, headers)

    if data and isinstance(data, list) and len(data) > 0:
        return data[0]
    return None


def ensure_monitor_label(token: str) -> None:
    """Ensure the 'monitor' label exists."""
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }
    url = "https://api.github.com/repos/EricSpencer00/earthcraft/labels/monitor"

    # Check if label exists
    status, _ = fetch_url(url, headers)
    if status == 200:
        return  # Label exists

    # Create label
    try:
        data = json.dumps({
            "name": "monitor",
            "color": "ff9999",
            "description": "Health monitor alerts"
        }).encode('utf-8')

        req = urllib.request.Request(
            "https://api.github.com/repos/EricSpencer00/earthcraft/labels",
            data=data,
            headers=headers,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            pass
    except Exception:
        pass  # Label creation failed, continue anyway


def open_issue(token: str, title: str, body: str) -> Optional[int]:
    """Open a new issue, return issue number or None."""
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }

    data = json.dumps({
        "title": title,
        "body": body,
        "labels": ["monitor"]
    }).encode('utf-8')

    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/EricSpencer00/earthcraft/issues",
            data=data,
            headers=headers,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            result = json.loads(response.read())
            return result.get("number")
    except Exception as e:
        print(f"Failed to open issue: {e}")
        return None


def comment_on_issue(token: str, issue_number: int, comment: str) -> None:
    """Add a comment to an issue."""
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }

    data = json.dumps({"body": comment}).encode('utf-8')

    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/EricSpencer00/earthcraft/issues/{issue_number}/comments",
            data=data,
            headers=headers,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            pass
    except Exception as e:
        print(f"Failed to comment on issue: {e}")


def close_issue(token: str, issue_number: int) -> None:
    """Close an issue."""
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }

    data = json.dumps({"state": "closed"}).encode('utf-8')

    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/EricSpencer00/earthcraft/issues/{issue_number}",
            data=data,
            headers=headers,
            method="PATCH"
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            pass
    except Exception as e:
        print(f"Failed to close issue: {e}")


def manage_issue(token: str, report: MonitorReport) -> None:
    """Open, comment, or close issue based on health status."""
    existing_issue = get_open_monitor_issue(token)

    if report.is_healthy():
        if existing_issue:
            issue_num = existing_issue.get("number")
            comment_on_issue(token, issue_num, "All checks pass")
            close_issue(token, issue_num)
            print(f"Closed issue #{issue_num}")
    else:
        ensure_monitor_label(token)
        summary = report.get_summary()
        title = f"Monitor: {summary}"

        if existing_issue:
            issue_num = existing_issue.get("number")
            failures = "\n".join(f"- {f}" for f in report.get_failures())
            comment_on_issue(token, issue_num, f"Health check failed:\n{failures}")
            print(f"Commented on issue #{issue_num}")
        else:
            failures = "\n".join(f"- {f}" for f in report.get_failures())
            body = f"Health monitor detected issues:\n\n{failures}\n\nRun workflow to retry."
            issue_num = open_issue(token, title, body)
            if issue_num:
                print(f"Opened issue #{issue_num}")


def main():
    """Run all health checks."""
    report = MonitorReport()

    # Run checks
    check_pipeline_freshness(report)
    check_new_ground(report)
    check_hf_integrity(report)

    token = os.environ.get("GITHUB_TOKEN", "")
    check_ci_health(report, token)
    check_site_up(report)

    # Print report
    report.print_report()

    # Manage issue
    if token:
        manage_issue(token, report)
    else:
        print("Warning: GITHUB_TOKEN not set, skipping issue management")

    # Exit with status
    exit(0 if report.is_healthy() else 1)


if __name__ == "__main__":
    main()
