#!/usr/bin/env python3
"""Trusted, separate failure notification. Never loads or executes images."""
import json
import os
from pathlib import Path
import re
import subprocess

from architectures import ACTIVE_TARGETS, TARGETS, release_month

REPOSITORY = "merlos/arch-docker-images"


def api(endpoint, payload=None):
    command = ["gh", "api", endpoint]
    if payload is None:
        command += ["--paginate", "--slurp"]
    else:
        command += ["--method", "POST", "--input", "-"]
    result = subprocess.run(command, input=None if payload is None else json.dumps(payload),
                            capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError("GitHub failure notification API failed: " + result.stderr[:1000])
    return json.loads(result.stdout)


def report(jobs, needs, month, run_id, attempt):
    raw_matrix = needs.get("prepare", {}).get("outputs", {}).get("matrix")
    matrix = json.loads(raw_matrix) if raw_matrix else {
        "include": [{"architecture": name, "blocked": TARGETS[name].get("blocked", "")}
                    for name in ACTIVE_TARGETS]}
    selected = {row["architecture"]: row for row in matrix["include"]}
    outcomes = {}
    for job in jobs:
        match = re.fullmatch(r"build \(([^)]+)\)", job["name"])
        if match and match[1] in TARGETS:
            if match[1] in outcomes:
                raise RuntimeError("duplicate architecture job in run attempt")
            outcomes[match[1]] = job
    lines = [f"## Arch image release — {month}",
             f"[Run {run_id}, attempt {attempt}](https://github.com/{REPOSITORY}/actions/runs/{run_id}/attempts/{attempt})",
             "", "| Architecture | Platform | Result | Details |",
             "| --- | --- | --- | --- |"]
    failed = []
    for name, row in selected.items():
        job = outcomes.get(name, {})
        conclusion = job.get("conclusion") or "not run"
        steps = [step["name"] for step in job.get("steps", [])
                 if step.get("conclusion") in ("failure", "cancelled", "timed_out")]
        detail = row.get("blocked") or ", ".join(steps) or (
            f"Both variants tested and uploaded ({row.get('execution', 'native')})"
            if conclusion == "success" else "See run logs")
        # Render remote step names as text, not Markdown/HTML commands or mentions.
        detail = re.sub(r"[|<>`@\r\n]", " ", detail)
        lines.append(f"| `{name}` | `{TARGETS[name]['platform']}` | {conclusion} | {detail} |")
        if conclusion != "success":
            failed.append(name)
    phases = {name: needs.get(name, {}).get("result", "not run")
              for name in ("offline", "prepare", "build", "publish")}
    lines += ["", "**Pipeline:** " + "; ".join(f"{name}: {result}" for name, result in phases.items())]
    unsuccessful = bool(failed) or any(result != "success" for result in phases.values())
    if unsuccessful:
        lines += ["", "Successful complete architecture pairs may still have been published. "
                  "Check the publication summary for actual signed digests.",
                  "", "After fixing the failed targets, backfill the **same release month**:",
                  "```sh", "gh workflow run publish.yml --ref main \\",
                  f"  -f architectures={','.join(failed) or 'all'} \\",
                  f"  -f release_month={'YYYY-MM' if month == 'unresolved' else month} \\",
                  "  -f refresh=false", "```",
                  "Existing monthly platform digests "
                  "are retained; historical backfills do not roll latest backwards."]
    return unsuccessful, "\n".join(lines) + "\n"


def main():
    if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_EVENT_NAME") not in ("push", "schedule", "workflow_dispatch")):
        raise RuntimeError("notification is restricted to trusted main-branch events")
    run_id, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    if not run_id.isdecimal() or not attempt.isdecimal():
        raise ValueError("invalid run identity")
    month = os.environ.get("RELEASE_MONTH") or "unresolved"
    if month != "unresolved":
        release_month(month)
    recipient = os.environ.get("NOTIFY_USER", "merlos")
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", recipient):
        raise ValueError("ARCH_IMAGES_NOTIFY_USER must be a GitHub username")
    pages = api(f"repos/{REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    jobs = [job for page in pages for job in page["jobs"]]
    unsuccessful, body = report(jobs, json.loads(os.environ["JOB_RESULTS"]), month, run_id, attempt)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a") as output:
            output.write(body)
    if not unsuccessful:
        print("All selected architecture pairs and publication succeeded.")
        return
    marker = f"<!-- arch-image-failure:{run_id}:{attempt} -->"
    pages = api(f"repos/{REPOSITORY}/issues?state=all&per_page=100")
    if any(marker in (issue.get("body") or "") for page in pages for issue in page
           if "pull_request" not in issue):
        print("This attempt already has a failure notification.")
        return
    issue = api(f"repos/{REPOSITORY}/issues", {
        "title": f"Arch images {month}: architecture/pipeline failures (run {run_id}, attempt {attempt})",
        "body": marker + f"\n@{recipient}\n\n" + body,
    })
    print("Failure notification: " + issue["html_url"])


if __name__ == "__main__":
    main()
