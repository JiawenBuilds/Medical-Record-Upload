"""Decide whether a push to main should make a GitHub release, and build its notes.

The project's update notes are CHANGELOG.md: one entry per commit, newest first.
A heading that starts with "Tests:" or "Code:" changes nothing the person using
the program sees (the same rule as What's new at start-up). Versions follow the
existing tags, vYYYY.MM.DD, with .2, .3, ... when that day already has a release.

  python tests/release_notes.py plan --repo . --out DIR
      Write DIR/notes.md and DIR/plan.json. Prints should_release=true|false.
  python tests/release_notes.py zip --repo . --previous PREV.zip --out FILE.zip
      Build the download zip: this commit's tracked files, plus the installers
      from the previous release zip (those files are not in git).
"""
from __future__ import print_function

import argparse
import json
import os
import re
import subprocess
import sys
import zipfile

NOT_FOR_YOU = ("Tests:", "Code:")
TAG_RE = re.compile(r"^v(\d{4})\.(\d{2})\.(\d{2})(?:\.(\d+))?$")
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
ZIP_ROOT = "Medical Record Upload"
INSTALLER_PREFIXES = ("python-manager-", "tesseract-ocr-w64-setup-", "Release-")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo] + list(args), text=True)


def parse_changelog(text):
    """[{heading, date, body}] newest first. body is the lines under the heading."""
    entries = []
    current = None
    for line in text.splitlines():
        if line.startswith("## "):
            if current is not None:
                entries.append(current)
            current = {"heading": line[3:].strip(), "date": "", "lines": []}
            continue
        if current is None:
            continue
        if not current["date"] and not current["lines"] and line.strip():
            m = DATE_RE.match(line.strip())
            current["date"] = m.group(1) if m else ""
            current["lines"].append(line)
            continue
        current["lines"].append(line)
    if current is not None:
        entries.append(current)
    for entry in entries:
        while entry["lines"] and not entry["lines"][-1].strip():
            entry["lines"].pop()
        entry["body"] = "\n".join(entry["lines"]).strip("\n")
    return entries


def user_facing(heading):
    return not heading.startswith(NOT_FOR_YOU)


def parse_tag(name):
    m = TAG_RE.match(name)
    if not m:
        return None
    year, month, day, build = m.groups()
    return (int(year), int(month), int(day), int(build) if build else 1)


def format_tag(year, month, day, build):
    base = "v%04d.%02d.%02d" % (year, month, day)
    return base if build <= 1 else "%s.%d" % (base, build)


def list_version_tags(repo):
    tags = []
    for name in git(repo, "tag", "-l", "v*").splitlines():
        parsed = parse_tag(name.strip())
        if parsed:
            tags.append((parsed, name.strip()))
    tags.sort()
    return tags


def latest_tag(repo):
    tags = list_version_tags(repo)
    return tags[-1][1] if tags else None


def changelog_at(repo, rev):
    try:
        return git(repo, "show", "%s:CHANGELOG.md" % rev)
    except subprocess.CalledProcessError:
        return ""


def new_entries(current_text, previous_text):
    """Changelog entries whose headings are not in the previous changelog."""
    previous = {e["heading"] for e in parse_changelog(previous_text)} if previous_text else set()
    return [e for e in parse_changelog(current_text) if e["heading"] not in previous]


def next_version(repo, date_text):
    """Next unused vYYYY.MM.DD tag for this date, following existing tags."""
    if not date_text or not DATE_RE.match(date_text):
        raise ValueError("need a YYYY-MM-DD date to choose the version")
    year, month, day = (int(p) for p in date_text.split("-"))
    used = {parsed[3] for parsed, _name in list_version_tags(repo)
            if parsed[:3] == (year, month, day)}
    build = 1
    while build in used:
        build += 1
    return format_tag(year, month, day, build)


def commit_date(repo):
    # Author date, YYYY-MM-DD, in the commit's own timezone offset as git stores it.
    stamp = git(repo, "log", "-1", "--format=%as").strip()
    return stamp


def release_date(entries, repo):
    for entry in entries:
        if entry.get("date"):
            return entry["date"]
    return commit_date(repo)


def format_notes(entries):
    """Release body from the changelog entries, newest first."""
    parts = []
    for entry in entries:
        parts.append("## %s" % entry["heading"])
        if entry["body"]:
            parts.append(entry["body"])
        parts.append("")
    parts.append("## Installing or updating")
    parts.append("")
    parts.append("- **Already using the program from this folder?** Close it and open it again. Nothing else to do.")
    parts.append("- **New computer:** download the zip below, unzip it, and run the installers in `Setup` "
                 "(Python, Tesseract, then `setup.bat`), then use `make_shortcut.bat`.")
    parts.append("")
    return "\n".join(parts)


def plan_release(repo):
    """What the workflow should do for HEAD."""
    repo = os.path.abspath(repo)
    head = git(repo, "rev-parse", "HEAD").strip()
    current = open(os.path.join(repo, "CHANGELOG.md"), encoding="utf-8").read()
    previous_tag = latest_tag(repo)
    previous_text = changelog_at(repo, previous_tag) if previous_tag else ""
    added = new_entries(current, previous_text)
    facing = [e for e in added if user_facing(e["heading"])]

    # This commit already has a version tag: do not publish again.
    tagged_here = [name for _parsed, name in list_version_tags(repo)
                   if git(repo, "rev-list", "-n", "1", name).strip() == head]
    if tagged_here:
        return {
            "should_release": False,
            "reason": "this commit is already tagged %s" % tagged_here[0],
            "tag": tagged_here[0],
            "previous_tag": previous_tag,
            "notes": "",
            "headings": [],
        }
    if not facing:
        reason = ("no new user-facing CHANGELOG entries since %s" % previous_tag
                  if previous_tag else "no user-facing CHANGELOG entries")
        return {
            "should_release": False,
            "reason": reason,
            "tag": "",
            "previous_tag": previous_tag,
            "notes": "",
            "headings": [e["heading"] for e in added],
        }
    tag = next_version(repo, release_date(facing, repo))
    return {
        "should_release": True,
        "reason": "new user-facing CHANGELOG entries since %s" % (previous_tag or "the start"),
        "tag": tag,
        "previous_tag": previous_tag,
        "notes": format_notes(facing),
        "headings": [e["heading"] for e in facing],
    }


def tracked_files(repo):
    names = git(repo, "ls-files", "-z").split("\0")
    out = []
    for name in names:
        if not name:
            continue
        if name == ".github" or name.startswith(".github/"):
            continue
        out.append(name)
    return out


def installer_members(previous_zip):
    """Installer paths inside the previous release zip, under Setup/."""
    found = []
    with zipfile.ZipFile(previous_zip) as z:
        for name in z.namelist():
            base = name.rsplit("/", 1)[-1]
            if "/Setup/" in name.replace("\\", "/") and base.startswith(INSTALLER_PREFIXES):
                found.append(name)
    return found


def build_zip(repo, previous_zip, out_path):
    repo = os.path.abspath(repo)
    members = installer_members(previous_zip)
    bases = [m.rsplit("/", 1)[-1] for m in members]
    missing = [prefix for prefix in INSTALLER_PREFIXES
               if not any(b.startswith(prefix) for b in bases)]
    if missing:
        raise SystemExit("previous release zip is missing Setup installers: %s" % ", ".join(missing))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as out:
        for name in tracked_files(repo):
            path = os.path.join(repo, name)
            if os.path.isfile(path):
                out.write(path, "%s/%s" % (ZIP_ROOT, name.replace("\\", "/")))
        with zipfile.ZipFile(previous_zip) as prev:
            for member in members:
                base = member.rsplit("/", 1)[-1]
                out.writestr("%s/Setup/%s" % (ZIP_ROOT, base), prev.read(member))
    return out_path


def write_plan(repo, out_dir):
    plan = plan_release(repo)
    os.makedirs(out_dir, exist_ok=True)
    notes_path = os.path.join(out_dir, "notes.md")
    plan_path = os.path.join(out_dir, "plan.json")
    with open(notes_path, "w", encoding="utf-8") as fh:
        fh.write(plan["notes"])
    saved = dict(plan)
    saved["notes_path"] = notes_path
    with open(plan_path, "w", encoding="utf-8") as fh:
        json.dump(saved, fh, indent=2)
        fh.write("\n")
    print("should_release=%s" % ("true" if plan["should_release"] else "false"))
    print("reason=%s" % plan["reason"])
    if plan["tag"]:
        print("tag=%s" % plan["tag"])
    if plan["previous_tag"]:
        print("previous_tag=%s" % plan["previous_tag"])
    github_out = os.environ.get("GITHUB_OUTPUT")
    if github_out:
        with open(github_out, "a", encoding="utf-8") as fh:
            fh.write("should_release=%s\n" % ("true" if plan["should_release"] else "false"))
            fh.write("tag=%s\n" % plan["tag"])
            fh.write("previous_tag=%s\n" % (plan["previous_tag"] or ""))
            fh.write("notes_path=%s\n" % notes_path)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd")
    plan = sub.add_parser("plan")
    plan.add_argument("--repo", default=".")
    plan.add_argument("--out", required=True)
    zip_cmd = sub.add_parser("zip")
    zip_cmd.add_argument("--repo", default=".")
    zip_cmd.add_argument("--previous", required=True)
    zip_cmd.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if args.cmd == "plan":
        return write_plan(args.repo, args.out)
    if args.cmd == "zip":
        build_zip(args.repo, args.previous, args.out)
        print(args.out)
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
