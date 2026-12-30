"""Release notes come from CHANGELOG.md; a merge with no user-facing entry is skipped."""
import os, sys, json, tempfile, zipfile, subprocess, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("rn", os.path.join(HERE, "release_notes.py"))
rn = importlib.util.module_from_spec(spec); spec.loader.exec_module(rn)

ok = True
def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name)
    ok = ok and bool(cond)

SAMPLE = """# Changelog

## Last names printed as one word are found in SIS
2026-12-22

- A last name printed as one word is found.

## A quieter log
2026-12-16 · `f6d623a`

- The log is quieter.
"""

def write_repo(folder, changelog, tag=None, tag_changelog=None):
    os.makedirs(folder, exist_ok=True)
    subprocess.check_call(["git", "init", "-q"], cwd=folder)
    subprocess.check_call(["git", "config", "user.email", "test@example.com"], cwd=folder)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=folder)
    path = os.path.join(folder, "CHANGELOG.md")
    if tag:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(tag_changelog if tag_changelog is not None else changelog)
        subprocess.check_call(["git", "add", "CHANGELOG.md"], cwd=folder)
        subprocess.check_call(["git", "commit", "-q", "-m", "tagged"], cwd=folder)
        subprocess.check_call(["git", "tag", tag], cwd=folder)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(changelog)
    subprocess.check_call(["git", "add", "CHANGELOG.md"], cwd=folder)
    # Allow an empty follow-up commit when the changelog did not change.
    subprocess.check_call(["git", "commit", "-q", "--allow-empty", "-m", "head"], cwd=folder)
    return folder

check("user-facing heading", rn.user_facing("SIS sign-in can be saved"))
check("Tests: heading is not user-facing", not rn.user_facing("Tests: replace a real date"))
check("Code: heading is not user-facing", not rn.user_facing("Code: split the program"))
check("tag v2026.12.22 parses", rn.parse_tag("v2026.12.22") == (2026, 12, 22, 1))
check("tag v2026.12.16.20 parses", rn.parse_tag("v2026.12.16.20") == (2026, 12, 16, 20))
check("plain name is not a version tag", rn.parse_tag("release") is None)
check("first release of a day has no .1 suffix", rn.format_tag(2026, 12, 29, 1) == "v2026.12.29")
check("second release of a day is .2", rn.format_tag(2026, 12, 29, 2) == "v2026.12.29.2")

entries = rn.parse_changelog(SAMPLE)
check("changelog headings newest first",
      [e["heading"] for e in entries] == ["Last names printed as one word are found in SIS", "A quieter log"])
check("entry date is read", entries[0]["date"] == "2026-12-22")
check("entry body keeps the bullets", "last name printed as one word" in entries[0]["body"])

root = tempfile.mkdtemp(prefix="release_notes_")

# Unreleased user-facing entry -> release, version from that entry's date.
repo = write_repo(
    os.path.join(root, "user"),
    SAMPLE.replace("## Last names", "## SIS sign-in can be saved\n2026-12-29\n\n- Settings can save the sign-in.\n\n## Last names"),
    tag="v2026.12.22",
    tag_changelog=SAMPLE,
)
plan = rn.plan_release(repo)
check("user-facing changelog entry since the last tag -> release", plan["should_release"] is True)
check("version follows the entry date and the vYYYY.MM.DD tags", plan["tag"] == "v2026.12.29")
check("notes come from the new changelog entry",
      "SIS sign-in can be saved" in plan["notes"] and "Settings can save the sign-in." in plan["notes"])
check("already released entries are not repeated", "A quieter log" not in plan["notes"])
check("notes keep the installing section from earlier releases", "Installing or updating" in plan["notes"])

# Only a Code: entry -> no release.
code_log = SAMPLE.replace("## Last names", "## Code: GitHub releases are made on main\n2026-12-29\n\n- Workflow only.\n\n## Last names")
repo = write_repo(os.path.join(root, "code"), code_log, tag="v2026.12.22", tag_changelog=SAMPLE)
plan = rn.plan_release(repo)
check("a Code: changelog entry alone does not make a release", plan["should_release"] is False)

# Changelog unchanged -> no release.
repo = write_repo(os.path.join(root, "same"), SAMPLE, tag="v2026.12.22", tag_changelog=SAMPLE)
plan = rn.plan_release(repo)
check("unchanged changelog does not make a release", plan["should_release"] is False)

# Same day already tagged -> .2
day_log = SAMPLE.replace("## Last names", "## Another user-facing fix\n2026-12-22\n\n- Fixed.\n\n## Last names")
repo = write_repo(os.path.join(root, "same_day"), day_log, tag="v2026.12.22", tag_changelog=SAMPLE)
plan = rn.plan_release(repo)
check("a second release on the same day uses .2", plan["should_release"] and plan["tag"] == "v2026.12.22.2")

# Commit already tagged.
repo = write_repo(os.path.join(root, "tagged"), SAMPLE, tag="v2026.12.22", tag_changelog=SAMPLE)
subprocess.check_call(["git", "tag", "-d", "v2026.12.22"], cwd=repo)
subprocess.check_call(["git", "tag", "v2026.12.22"], cwd=repo)  # points at HEAD, changelog unchanged
plan = rn.plan_release(repo)
check("a commit that already has the version tag is not released again",
      plan["should_release"] is False and "already tagged" in plan["reason"])

# Zip: tracked files plus installers copied from the previous zip; no .github, no app/data.
repo = os.path.join(root, "ziprepo")
os.makedirs(os.path.join(repo, "app", "data"))
os.makedirs(os.path.join(repo, ".github", "workflows"))
os.makedirs(os.path.join(repo, "Setup"))
subprocess.check_call(["git", "init", "-q"], cwd=repo)
open(os.path.join(repo, "README.md"), "w").write("readme\n")
open(os.path.join(repo, "app", "data", "site.json"), "w").write("secret\n")
open(os.path.join(repo, ".github", "workflows", "release.yml"), "w").write("name: Release\n")
open(os.path.join(repo, ".gitignore"), "w").write("app/data/\n")
subprocess.check_call(["git", "add", "README.md", ".gitignore", ".github/workflows/release.yml"], cwd=repo)
subprocess.check_call(["git", "-c", "user.email=test@example.com", "-c", "user.name=Test",
                       "commit", "-q", "-m", "files"], cwd=repo)
prev = os.path.join(root, "prev.zip")
with zipfile.ZipFile(prev, "w") as z:
    z.writestr("Medical Record Upload/Setup/python-manager-26.2.msix", b"py")
    z.writestr("Medical Record Upload/Setup/tesseract-ocr-w64-setup-5.5.3.exe", b"tess")
    z.writestr("Medical Record Upload/Setup/Release-26.09.0-0.zip", b"pop")
    z.writestr("Medical Record Upload/README.md", b"old")
out = os.path.join(root, "out.zip")
rn.build_zip(repo, prev, out)
with zipfile.ZipFile(out) as z:
    names = set(z.namelist())
    readme = z.read("Medical Record Upload/README.md")
check("zip has the program folder and current README",
      "Medical Record Upload/README.md" in names and readme == b"readme\n")
check("zip copies the previous installers",
      "Medical Record Upload/Setup/python-manager-26.2.msix" in names
      and "Medical Record Upload/Setup/tesseract-ocr-w64-setup-5.5.3.exe" in names
      and "Medical Record Upload/Setup/Release-26.09.0-0.zip" in names)
check("zip leaves out workflow files and local patient data",
      not any(n.startswith("Medical Record Upload/.github/") for n in names)
      and "Medical Record Upload/app/data/site.json" not in names)

# plan CLI writes notes and plan.json
out_dir = os.path.join(root, "plan-out")
repo = write_repo(
    os.path.join(root, "cli"),
    SAMPLE.replace("## Last names", "## SIS sign-in can be saved\n2026-12-29\n\n- Settings can save the sign-in.\n\n## Last names"),
    tag="v2026.12.22",
    tag_changelog=SAMPLE,
)
code = rn.main(["plan", "--repo", repo, "--out", out_dir])
saved = json.load(open(os.path.join(out_dir, "plan.json"), encoding="utf-8"))
check("plan command writes notes for the workflow",
      code == 0 and saved["should_release"] and saved["tag"] == "v2026.12.29"
      and "SIS sign-in" in open(os.path.join(out_dir, "notes.md"), encoding="utf-8").read())

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
