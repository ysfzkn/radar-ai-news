"""The admin deploy workflow is checked by reading the file; it cannot be run here."""

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "deploy-admin.yml"
SECRETS = {"CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"}


def load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def steps() -> list[dict]:
    return load()["jobs"]["deploy"]["steps"]


def run_index(command: str) -> int:
    return next(i for i, s in enumerate(steps()) if s.get("run") == command)


def test_it_deploys_on_admin_changes_to_main_and_by_hand():
    data = load()
    on = data.get("on", data.get(True))
    assert on["push"]["branches"] == ["main"]
    assert "admin/**" in on["push"]["paths"]
    assert "workflow_dispatch" in on


def test_it_only_reads_the_repository_and_never_cancels_a_running_deploy():
    data = load()
    assert data["permissions"] == {"contents": "read"}
    assert data["concurrency"] == {"group": "deploy-admin", "cancel-in-progress": False}


def test_tests_then_migrations_then_the_deploy_script():
    tests = run_index("npm test")
    migrate = run_index("npx wrangler d1 migrations apply radar --remote")
    # `npm run deploy`, never a bare `wrangler deploy`: the script passes the Access values,
    # without which the admin screen closes.
    deploy = run_index("npm run deploy")
    assert run_index("npm run typecheck") < tests < migrate < deploy


def test_only_the_cloudflare_steps_see_the_secrets():
    for step in steps():
        text = yaml.safe_dump(step)
        if "secrets." not in text:
            continue
        assert set(step["env"]) == SECRETS
        assert "uses" not in step


def test_actions_are_pinned_and_checkout_keeps_no_token():
    for step in steps():
        if "uses" in step:
            ref = step["uses"].split("@", 1)[1]
            assert len(ref) == 40, step["uses"]
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False
