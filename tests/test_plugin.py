"""Consistency checks for the repo-miro-sync plugin.

The plugin is instructions and a JSON template, with no program code. These
tests catch the ways such a plugin breaks: metadata Claude cannot load, a
manifest template that disagrees with the skill or the docs, and safety rules
lost in an edit. They do not run the skills against a live Miro board.
"""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
SKILL_NAMES = ["document-repo-on-miro", "repo-miro-sync"]
TEMPLATE = SKILLS / "repo-miro-sync/references/miro-sync.template.json"
PROPOSAL = ROOT / "docs/sync-proposal.md"
ARTIFACT_COUNT = 11


def read(path):
    return path.read_text(encoding="utf-8")


def load_skill(name):
    """Return a skill's (frontmatter, body)."""
    match = re.match(r"---\n(.*?)\n---\n(.*)", read(SKILLS / name / "SKILL.md"), re.S)
    assert match, f"{name}/SKILL.md must start with YAML frontmatter"
    return yaml.safe_load(match[1]), match[2]


@pytest.fixture(scope="module")
def plugin():
    return json.loads(read(ROOT / ".claude-plugin/plugin.json"))


@pytest.fixture(scope="module")
def template():
    return json.loads(read(TEMPLATE))


# Plugin metadata


def test_plugin_metadata(plugin):
    assert plugin["name"] == "repo-miro-sync"
    assert re.fullmatch(r"\d+\.\d+\.\d+", plugin["version"])
    assert plugin["description"].strip()
    assert plugin["license"] == "MIT"
    assert read(ROOT / "LICENSE").startswith("MIT License")


def test_every_skill_folder_is_covered_and_described_in_the_readme():
    folders = sorted(p.name for p in SKILLS.iterdir() if p.is_dir())
    assert folders == SKILL_NAMES
    for name in folders:
        assert f"**{name}**" in read(ROOT / "README.md")


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_skill_frontmatter(name):
    meta, body = load_skill(name)
    # The skill name must match its folder. 64 and 1024 are the format's limits.
    assert meta["name"] == name
    assert re.fullmatch(r"[a-z0-9-]{1,64}", name)
    assert 0 < len(meta["description"]) <= 1024
    assert body.strip()


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_files_a_skill_points_to_exist(name):
    _, body = load_skill(name)
    for reference in re.findall(r"references/[\w./-]*\w", body):
        assert (SKILLS / name / reference).is_file(), reference


# Sync manifest template


def test_template_has_the_fields_the_sync_skill_uses(template):
    assert set(template) == {
        "board", "repo", "branch", "lastSyncedCommit", "lastSyncedAt", "artifacts",
    }
    for artifact in template["artifacts"]:
        assert set(artifact) == {"id", "owner", "source", "widget", "hash"}


def test_template_artifacts_are_unique_and_stay_inside_docs(template):
    artifacts = template["artifacts"]
    assert len(artifacts) == ARTIFACT_COUNT
    assert len({a["id"] for a in artifacts}) == ARTIFACT_COUNT
    assert len({a["source"] for a in artifacts}) == ARTIFACT_COUNT
    for artifact in artifacts:
        assert artifact["source"].startswith("docs/")
        assert ".." not in artifact["source"]


def test_template_holds_placeholders_not_real_board_data(template):
    assert "[BOARD_ID]" in template["board"]
    assert template["repo"] == "[OWNER]/[REPO]"
    assert template["lastSyncedCommit"] == "[SHORT_SHA]"
    assert template["lastSyncedAt"] == "[ISO_TIMESTAMP]"
    for artifact in template["artifacts"]:
        assert (artifact["widget"], artifact["hash"]) == ("[WIDGET_ID]", "[SHA256]")


def test_owner_values_match_the_rules_in_the_sync_skill(template):
    _, body = load_skill("repo-miro-sync")
    documented = set(re.findall(r"^   - ([\w-]+):", body, re.M))
    assert documented == {"repo", "repo-pr", "miro"}
    assert {a["owner"] for a in template["artifacts"]} == documented


def test_merged_sync_pull_request_does_not_count_as_a_change():
    # lastSyncedCommit is always older than the merge of the sync pull request
    # that records it, so comparing commits alone never reports "No changes".
    _, body = load_skill("repo-miro-sync")
    step_two = re.search(r"^2\. .*", body, re.M)[0]
    assert "Leave out miro-sync.json" in step_two
    assert "still matches its manifest hash" in step_two
    assert "report No changes and stop" in step_two


def test_documentation_skill_lists_the_same_number_of_artifacts():
    _, body = load_skill("document-repo-on-miro")
    step_two = body.split("STEP 2:")[1].split("STEP 3:")[0]
    numbers = [int(n) for n in re.findall(r"^(\d+)\. ", step_two, re.M)]
    assert numbers == list(range(1, ARTIFACT_COUNT + 1))
    assert "builds eleven artifacts" in read(ROOT / "README.md")


# docs/sync-proposal.md


def test_proposal_shows_the_same_manifest_as_the_template(template):
    text = read(PROPOSAL)
    shown, _ = json.JSONDecoder().raw_decode(text[text.index("{"):])
    assert shown == template


def test_proposed_workflow_is_valid_and_ignores_manifest_only_changes():
    block = re.search(r"^name: Miro sync\n.*?(?=^Notes:)", read(PROPOSAL), re.S | re.M)
    workflow = yaml.safe_load(block[0])
    push = workflow[True]["push"]  # YAML 1.1 reads the key `on` as True
    assert push == {"branches": ["main"], "paths-ignore": ["miro-sync.json"]}
    assert workflow["jobs"]["sync"]["steps"]


# Safety rules. The approval checks guard the wording fixed in v0.1.1 (f2ef827).


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_skills_do_not_tell_claude_to_skip_approvals(name):
    _, body = load_skill(name)
    for phrase in (
        r"without asking me",
        r"rather than asking for (ordinary )?tool permission",
        r"you have my permission",
        r"(skip|bypass|ignore)\w* (\w+ )?(permission|approval)",
    ):
        assert not re.search(phrase, body, re.I), phrase


@pytest.mark.parametrize(
    "name, rule",
    [
        ("document-repo-on-miro", "My own permission settings decide which actions need my approval."),
        ("document-repo-on-miro", "Always ask me before deleting anything"),
        ("document-repo-on-miro", "Never change the repo. Read only."),
        ("document-repo-on-miro", "Never print or copy secrets"),
        ("repo-miro-sync", "Never push to the default branch."),
        ("repo-miro-sync", "Never delete files, branches, board items or data without asking"),
        ("repo-miro-sync", "Never print or copy secrets or real personal data."),
        ("repo-miro-sync", "do not overwrite either side"),
    ],
)
def test_safety_rules_promised_in_the_readme_are_present(name, rule):
    _, body = load_skill(name)
    assert rule in body
