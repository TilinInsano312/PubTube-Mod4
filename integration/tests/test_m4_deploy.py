import json
from unittest.mock import Mock

import pytest

from scripts.ops import deploy as cd

SHA = "a" * 40


def test_only_successful_push(monkeypatch):
    run = {"event": "push", "head_sha": SHA, "head_branch": "develop", "conclusion": "success"}
    monkeypatch.setattr(cd, "github", lambda _: {"workflow_runs": [run]})
    assert cd.candidate() == SHA
    for key, value in (("event", "pull_request"), ("head_branch", "main"), ("conclusion", None),
                       ("conclusion", "failure"), ("head_sha", "invalid")):
        with monkeypatch.context() as ctx:
            ctx.setitem(run, key, value)
            assert cd.candidate() is None


def test_require_consistent_oci_revision_and_digest():
    ref = cd.REPO + "@sha256:" + "b" * 64
    image = {"Config": {"Labels": {"org.opencontainers.image.revision": SHA}}, "RepoDigests": [ref]}
    assert cd.image_ref(image, SHA) == ref
    with pytest.raises(RuntimeError):
        cd.image_ref(image, "c" * 40)
    image["RepoDigests"] = ["other/repo@sha256:" + "b" * 64]
    with pytest.raises(RuntimeError):
        cd.image_ref(image, SHA)


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "STATE", tmp_path)
    monkeypatch.setattr(cd, "ACTIVE", tmp_path / "images.json")
    monkeypatch.setattr(cd, "PENDING", tmp_path / "pending.json")
    monkeypatch.setattr(cd, "backup", Mock())
    monkeypatch.setattr(cd, "run", Mock())
    monkeypatch.setattr(cd, "check", Mock())
    return tmp_path


def test_rollback_quarantines_failed_revision(isolated):
    cd.check.side_effect = [RuntimeError("health failed"), None]
    old, new = {"old": 1}, {"new": 1}
    with pytest.raises(RuntimeError, match="health failed"):
        cd.deploy(SHA, old, new)
    assert json.loads(cd.ACTIVE.read_text()) == old
    assert not cd.PENDING.exists()
    assert json.loads((isolated / "failed.json").read_text()) == SHA
    cd.check.assert_called_with(old)


def test_interrupted_rollback_is_retried_before_network(isolated):
    cd.check.side_effect = RuntimeError("interrupted")
    with pytest.raises(RuntimeError):
        cd.deploy(SHA, {"old": 1}, {"new": 1})
    assert cd.PENDING.exists()
    cd.check.side_effect = None
    cd.main()
    assert not cd.PENDING.exists()
    assert json.loads(cd.ACTIVE.read_text()) == {"old": 1}


def test_only_approved_services_are_recreated(isolated):
    cd.deploy(SHA, {"old": 1}, {"new": 1})
    updates = [c.args for c in cd.run.call_args_list if "up" in c.args]
    assert [args[-1] for args in updates] == ["dashboard-api", "notifications-service", "gateway"]
    assert all("--no-deps" in args and "--wait" in args for args in updates)
    assert not cd.PENDING.exists()
    assert json.loads(cd.ACTIVE.read_text()) == {"new": 1}


def test_backup_failure_leaves_running_version_untouched(isolated):
    cd.backup.side_effect = RuntimeError("backup")
    with pytest.raises(RuntimeError, match="backup"):
        cd.deploy(SHA, {}, {})
    cd.run.assert_not_called()
    assert not cd.PENDING.exists()
