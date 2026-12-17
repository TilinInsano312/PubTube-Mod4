import base64
import hashlib
import io
import json
from unittest.mock import Mock

import pytest

from scripts.ops import deploy as cd

SHA = "a" * 40
OLD = "b" * 40
NEWER = "c" * 40
IMAGE_ID = "sha256:" + "f" * 64


@pytest.mark.parametrize("module", [cd.M1, cd.M2, cd.M3, cd.M4])
def test_only_successful_push_from_expected_workflow_and_repository(monkeypatch, module):
    push = {"event": "push", "head_sha": SHA, "head_branch": module.branch,
            "head_repository": {"full_name": module.repository},
            "status": "completed", "conclusion": "success"}
    github = Mock(return_value={"workflow_runs": [push]})
    monkeypatch.setattr(cd, "github", github)
    assert cd.candidate(module) == SHA
    requested, path = github.call_args.args
    assert requested.repository == module.repository
    assert path.startswith(f"/actions/workflows/{module.workflow}/runs?branch={module.branch}&event=push")
    assert ("status=success" in path) == (module != cd.M4)
    for key, value in (("event", "pull_request"), ("head_branch", "main"),
                       ("conclusion", "failure"), ("status", "in_progress"), ("head_sha", "invalid"),
                       ("head_repository", {"full_name": "fork/repo"})):
        with monkeypatch.context() as ctx:
            ctx.setitem(push, key, value)
            assert cd.candidate(module) is None


def registry_fixture(monkeypatch, module, tag, *, omit_arm=False, revision=SHA, bad_digest=False):
    responses = {}

    def response(path, value):
        raw = json.dumps(value).encode()
        checksum = "sha256:" + hashlib.sha256(raw).hexdigest()
        responses[path.replace("{digest}", checksum)] = (raw, checksum)
        return {"size": len(raw), "digest": checksum}

    manifests = []
    for arch in cd.ARCHES:
        if arch == "arm64" and omit_arm:
            continue
        config = response("blobs/{digest}", {
            "architecture": arch, "os": "linux", "rootfs": {"diff_ids": [IMAGE_ID]},
            "config": {"Labels": {cd.REVISION: revision, cd.SOURCE: f"https://github.com/{module.repository}"}},
        })
        manifest = response("manifests/{digest}", {
            "schemaVersion": 2, "mediaType": cd.MANIFEST_TYPES[0],
            "config": config, "layers": [{"digest": IMAGE_ID}],
        })
        manifests.append({**manifest, "mediaType": cd.MANIFEST_TYPES[0], "platform": {"os": "linux", "architecture": arch}})
        if bad_digest:
            # The registry can lie about content, even while echoing the requested digest.
            raw, checksum = responses[f"blobs/{config['digest']}"]
            responses[f"blobs/{config['digest']}"] = raw.replace(b"linux", b"other"), checksum
    index = response(f"manifests/{tag}", {
        "schemaVersion": 2, "mediaType": cd.INDEX_TYPES[0], "manifests": manifests,
    })

    def urlopen(request, **kwargs):
        if isinstance(request, str):
            return io.BytesIO(b'{"token":"token"}')
        path = request.full_url.split(f"/v2/{module.repository.lower()}/", 1)[1]
        raw, checksum = responses[path]
        stream = io.BytesIO(raw)
        stream.headers = {"Docker-Content-Digest": checksum}
        return stream

    monkeypatch.setattr(cd, "urlopen", urlopen)
    return index["digest"]


def test_registry_verifies_multiarch_index_and_returns_only_digest_references(monkeypatch):
    tag = f"sha-{SHA}"
    index_digest = registry_fixture(monkeypatch, cd.M3, tag)
    ref, configs = cd.registry(cd.M3, tag, SHA)
    assert ref == f"{cd.M3.image}@{index_digest}"
    assert set(configs) == {"arm64", "amd64"}
    assert all(cd.DIGEST.fullmatch(platform["config"]) and cd.DIGEST.fullmatch(platform["manifest"])
               for platform in configs.values())


@pytest.mark.parametrize(("options", "error"), [
    ({"revision": OLD}, "OCI source/revision"),
    ({"revision": None}, "OCI source/revision"),
    ({"omit_arm": True}, "linux/arm64"),
    ({"bad_digest": True}, "Invalid registry digest"),
])
def test_reject_invalid_registry_content(monkeypatch, options, error):
    registry_fixture(monkeypatch, cd.M1, "develop", **options)
    with pytest.raises(RuntimeError, match=error):
        cd.registry(cd.M1, "develop", SHA)


def specs(module, tag):
    return {name: {"image": f"{module.image}:{tag}"} for name in module.services}


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "STATE", tmp_path)
    monkeypatch.setattr(cd, "backup", Mock())
    monkeypatch.setattr(cd, "current_candidate", Mock())
    monkeypatch.setattr(cd, "run", Mock(return_value=""))
    monkeypatch.setattr(cd, "check", Mock())
    monkeypatch.setattr(cd, "local_image", Mock(return_value={"Id": IMAGE_ID}))
    monkeypatch.setattr(cd, "container", Mock(return_value={"Image": IMAGE_ID}))
    for module in (cd.M1, cd.M2, cd.M3):
        module.state.mkdir()
    return tmp_path


@pytest.mark.parametrize("module", [cd.M2, cd.M4])
def test_healthcheck_failure_rolls_back_images_and_quarantines_sha(isolated, module):
    cd.check.side_effect = [RuntimeError("health failed"), None]
    old, new = specs(module, "old"), specs(module, "new")
    ids = dict.fromkeys(module.services, IMAGE_ID)
    with pytest.raises(RuntimeError, match="health failed"):
        cd.deploy(module, SHA, old, new, ids, ids)
    assert cd.active() == old
    assert not (module.state / "pending.json").exists()
    assert cd.read(module.state / "failed.json") == SHA
    assert not (module.state / "deployed.json").exists()
    cd.check.assert_called_with(module, old)


def test_m2_is_one_logical_update_and_preserves_other_services_and_volumes(isolated):
    module = cd.M2
    previous = specs(module, "old")
    target = specs(module, "new")
    ids = dict.fromkeys(module.services, IMAGE_ID)
    untouched = {**specs(cd.M4, "old"), **specs(cd.M3, "local")}
    cd.atomic(isolated / "images.json", {"services": {**untouched, **previous}})
    cd.deploy(module, SHA, previous, target, ids, ids)
    updates = [c.args for c in cd.run.call_args_list if "up" in c.args]
    assert len(updates) == 1
    assert updates[0][-2:] == module.services
    assert all(flag in updates[0] for flag in ("--no-deps", "--no-build", "--wait"))
    assert not {"--volumes", "-v", "-V", "--renew-anon-volumes", "--remove-orphans"}.intersection(updates[0][1:])
    assert cd.active() == {**untouched, **target}


def test_m4_retains_update_order_and_legacy_pending_format(isolated):
    previous = specs(cd.M4, "old")
    cd.atomic(cd.M4.state / "pending.json", {"services": previous})
    cd.recover(cd.M4)
    updates = [c.args for c in cd.run.call_args_list if "up" in c.args]
    assert [args[-1] for args in updates] == list(cd.M4.services)
    assert cd.active() == previous


@pytest.mark.parametrize("committed", [False, True])
def test_recovery_after_interruption(isolated, committed):
    module = cd.M3
    previous, target = specs(module, "local"), specs(module, "new")
    ids = dict.fromkeys(module.services, IMAGE_ID)
    cd.atomic(isolated / "images.json", {"services": target})
    pending = module.state / "pending.json"
    cd.atomic(pending, {"services": previous, "ids": ids, "target_ids": ids, "sha": SHA, "transaction": 10})
    if committed:
        cd.atomic(module.state / "deployed.json", {"sha": SHA, "transaction": 10})
    cd.recover(module)
    assert cd.active() == (target if committed else previous)
    assert not pending.exists()
    assert (module.state / "failed.json").exists() is not committed


def test_failed_recovery_retains_journal(isolated):
    previous = specs(cd.M3, "old")
    pending = cd.M3.state / "pending.json"
    cd.atomic(pending, {"services": previous, "ids": {"module3-api": IMAGE_ID}})
    cd.local_image.return_value = {"Id": "wrong"}
    with pytest.raises(RuntimeError, match="Local image unavailable"):
        cd.recover(cd.M3)
    assert pending.exists()
    cd.run.assert_not_called()


def test_backup_failure_leaves_running_version_untouched(isolated):
    cd.backup.side_effect = RuntimeError("backup")
    with pytest.raises(RuntimeError, match="backup"):
        cd.deploy(cd.M4, SHA, {}, {}, {}, {})
    cd.run.assert_not_called()
    assert not (cd.M4.state / "pending.json").exists()


def test_incomplete_publication_prevents_any_pull_or_compose_update(isolated, monkeypatch):
    running = {name: {"Image": IMAGE_ID, "Config": {"Image": spec["image"], "Labels": {cd.REVISION: OLD}}}
               for name, spec in specs(cd.M4, "old").items()}
    cd.container.side_effect = running.__getitem__
    monkeypatch.setattr(cd, "ancestor", Mock(return_value=True))
    monkeypatch.setattr(cd, "candidate", Mock(return_value=SHA))
    monkeypatch.setattr(cd, "registry", Mock(side_effect=[("verified", {}), RuntimeError("missing tag")]))
    with pytest.raises(RuntimeError, match="missing tag"):
        cd.rollout(cd.M4, None, False)
    cd.run.assert_not_called()
    cd.backup.assert_not_called()


def test_prevents_rollback_over_newer_revision_even_after_manual_restore(isolated, monkeypatch):
    cd.atomic(cd.M3.state / "deployed.json", {"sha": NEWER, "transaction": 1})
    monkeypatch.setattr(cd, "ancestor", lambda module, old, new: old != NEWER)
    with pytest.raises(RuntimeError, match="newer or divergent"):
        cd.ensure_forward(cd.M3, SHA, {"module3-api": {"Config": {"Labels": {cd.REVISION: OLD}}}})


def test_module_failures_do_not_block_independent_rollouts(isolated, monkeypatch):
    cd.atomic(isolated / "modules.json", {"m1": {}, "m3": {}})
    rollout = Mock(side_effect=[None, RuntimeError("M1 blocked"), None])
    monkeypatch.setattr(cd, "rollout", rollout)
    assert cd.main() == 1
    assert [call.args[0] for call in rollout.call_args_list] == [cd.M4, cd.M1, cd.M3]


def test_schema_changes_block_before_compose(isolated, monkeypatch):
    monkeypatch.setattr(cd, "ancestor", Mock(return_value=True))
    monkeypatch.setattr(cd, "schema", Mock(side_effect=[{"alembic/x": SHA}, {"alembic/x": OLD}]))
    with pytest.raises(RuntimeError, match="Schema/startup files changed"):
        cd.verify_schema(cd.M3, SHA, {"baseline": OLD})
    cd.run.assert_not_called()


def test_alembic_mismatch_blocks_without_migrating(isolated, monkeypatch):
    monkeypatch.setattr(cd, "schema", Mock(return_value={}))
    cd.run.return_value = "previous_head"
    with pytest.raises(RuntimeError, match="Database migration history"):
        cd.verify_schema(cd.M3, SHA, {"baseline": SHA, "alembic_heads": ["expected_head"]})
    args = cd.run.call_args.args
    assert "default_transaction_read_only=on" in args[-3]
    assert args[-1].startswith("SELECT ")


def test_real_healthcheck_gate_rejects_unhealthy_container(monkeypatch):
    monkeypatch.setattr(cd, "container", lambda name: {"State": {"Running": True, "Health": {"Status": "unhealthy"}}})
    with pytest.raises(RuntimeError, match="module2-api is unhealthy"):
        cd.check(cd.M2, specs(cd.M2, "new"))


def test_authenticated_gateway_probe_keeps_secrets_out_of_arguments(isolated, monkeypatch):
    path = isolated / "probe.json"
    monkeypatch.setattr(cd, "PROBE_CREDENTIALS", path)
    cd.atomic(path, {"client_id": "probe", "client_secret": "test credential"})
    cd.run.side_effect = ['{"access_token":"test.jwt.token"}', "200"]
    cd.gateway_probe(cd.M1.route)
    issue, probe = cd.run.call_args_list
    assert issue.args[-1].endswith("/api/auth/token")
    assert issue.kwargs["stdin"] == "grant_type=client_credentials&client_id=probe&client_secret=test+credential"
    assert probe.args[-1].endswith(cd.M1.route)
    assert probe.kwargs["stdin"] == "Authorization: Bearer test.jwt.token\n"
    assert "test.jwt.token" not in " ".join(probe.args)


def test_wud_must_be_stopped_for_first_recreation(isolated):
    running = {name: {"Config": {"Labels": {"wud.watch": "true"}}} for name in cd.M2.services}
    effective = json.dumps({"services": {name: {"labels": {"wud.watch": "false"}} for name in cd.M2.services}})
    cd.run.side_effect = [effective, "running-wud", effective, ""]
    with pytest.raises(RuntimeError, match="Stop WUD"):
        cd.require_wud_cutover(cd.M2, running, False)
    cd.require_wud_cutover(cd.M2, running, False)


def test_drizzle_matches_applied_sql_hash_and_timestamp(isolated, monkeypatch):
    journal = b'{"entries":[{"when":123,"tag":"0000_test"}]}'
    sql = b"CREATE TABLE t (id int);"
    monkeypatch.setattr(cd, "schema", Mock(return_value={
        "src/db/migrations/meta/_journal.json": "journal",
        "src/db/migrations/0000_test.sql": "sql",
    }))
    monkeypatch.setattr(cd, "github", Mock(side_effect=[
        {"content": base64.b64encode(data)} for data in (journal, sql, journal, sql)
    ]))
    cd.run.return_value = f"123|{hashlib.sha256(sql).hexdigest()}"
    cd.verify_schema(cd.M1, SHA, {"baseline": SHA})
    cd.run.return_value = "123|wrong-hash"
    with pytest.raises(RuntimeError, match="Database migration history"):
        cd.verify_schema(cd.M1, SHA, {"baseline": SHA})


def test_readonly_never_pulls_or_writes_activation_state(isolated, monkeypatch):
    cd.atomic(isolated / "modules.json", {"m3": {"baseline": SHA}})
    cd.container.return_value = {"Image": IMAGE_ID, "Config": {
        "Image": "pubtube-module3:local", "Labels": {"wud.watch": "false"},
    }}
    monkeypatch.setattr(cd, "candidate", Mock(return_value=SHA))
    monkeypatch.setattr(cd, "registry", Mock(return_value=("verified-digest", {})))
    monkeypatch.setattr(cd, "verify_schema", Mock())
    cd.run.return_value = json.dumps({"services": {"module3-api": {"labels": {"wud.watch": "false"}}}})
    assert cd.main(readonly=True, selected="m3") == 0
    cd.backup.assert_not_called()
    assert all(call.args[-3:] == ("config", "--format", "json") for call in cd.run.call_args_list)
    assert not (isolated / "images.json").exists()


@pytest.mark.parametrize("index_id", [False, True])
def test_m2_pulls_one_verified_index_for_both_services(isolated, monkeypatch, index_id):
    module = cd.M2
    ref = f"{module.image}@sha256:" + "e" * 64
    old_ref = f"{module.image}@sha256:" + "d" * 64
    cd.container.return_value = {"Image": IMAGE_ID, "Config": {
        "Image": old_ref, "Labels": {cd.REVISION: OLD, "wud.watch": "false"},
    }}
    platform = {"config": IMAGE_ID, "manifest": "sha256:" + "7" * 64, "arch": "arm64",
                "layers": ["sha256:" + "b" * 64], "labels": {cd.REVISION: SHA}}
    image_id = ref.split("@")[1] if index_id else IMAGE_ID
    cd.local_image.side_effect = lambda requested: (
        {"Id": image_id, "RepoDigests": [ref], "Os": "linux", "Architecture": "arm64",
         "RootFS": {"Layers": platform["layers"]}, "Config": {"Labels": platform["labels"]}}
        if requested == ref else {"Id": IMAGE_ID}
    )
    cd.run.side_effect = ["", "aarch64", ""]
    monkeypatch.setattr(cd, "registry", Mock(return_value=(ref, {"arm64": platform})))
    monkeypatch.setattr(cd, "candidate", Mock(return_value=SHA))
    monkeypatch.setattr(cd, "ancestor", Mock(return_value=True))
    monkeypatch.setattr(cd, "verify_schema", Mock())
    monkeypatch.setattr(cd, "require_wud_cutover", Mock())
    deploy = Mock()
    monkeypatch.setattr(cd, "deploy", deploy)
    cd.rollout(module, {"baseline": OLD}, False)
    pulls = [c.args for c in cd.run.call_args_list if c.args[:2] == ("docker", "pull")]
    assert pulls == [("docker", "pull", "--platform", "linux/arm64", "-q", ref)]
    assert deploy.call_args.args[3] == {name: {"image": ref} for name in module.services}


def test_m2_waits_for_rabbitmq_consumer(monkeypatch):
    images = specs(cd.M2, "new")
    containers = Mock(side_effect=lambda name: {
        "State": {"Running": True, "Health": {"Status": "healthy"}},
        "Config": {"Image": images[name]["image"]},
    })
    monkeypatch.setattr(cd, "container", containers)
    monkeypatch.setattr(cd, "gateway_probe", Mock())
    mock_run = Mock(side_effect=["q.m2.event_store\t0", "q.m2.event_store\t1"])
    monkeypatch.setattr(cd, "run", mock_run)
    monkeypatch.setattr(cd.time, "sleep", Mock())
    cd.check(cd.M2, images)
    assert containers.call_count == 2
    assert mock_run.call_count == 2


def test_pending_recovery_cannot_overwrite_a_newer_container(isolated):
    module = cd.M3
    name = module.services[0]
    pending = module.state / "pending.json"
    cd.atomic(pending, {"services": specs(module, "old"), "ids": {name: IMAGE_ID},
                        "target_ids": {name: "staged-id"}, "sha": SHA, "transaction": 10})
    cd.container.return_value = {"Image": "newer-id"}
    cd.run.return_value = "container-id"
    with pytest.raises(RuntimeError, match="Refusing to overwrite"):
        cd.recover(module)
    assert pending.exists()
    assert not (isolated / "images.json").exists()


@pytest.mark.parametrize("field,value", [
    ("RepoDigests", []), ("Architecture", "amd64"), ("Os", "windows"),
    ("RootFS", {"Layers": ["wrong-layer"]}), ("Config", {"Labels": {cd.REVISION: OLD}}),
])
def test_index_identity_also_requires_verified_native_metadata(field, value):
    ref = "ghcr.io/example/image@sha256:" + "c" * 64
    expected = {"id": ref.split("@")[1], "config": IMAGE_ID, "arch": "arm64",
                "layers": ["fixture-layer"], "labels": {cd.REVISION: SHA}}
    image = {"Id": expected["id"], "RepoDigests": [ref], "Architecture": "arm64", "Os": "linux",
             "RootFS": {"Layers": expected["layers"]}, "Config": {"Labels": expected["labels"]}}
    assert cd.matches_local(ref, image, expected)
    image[field] = value
    assert not cd.matches_local(ref, image, expected)


def test_container_index_requires_the_verified_platform_descriptor():
    expected = {"id": "index", "manifest": "native-manifest", "config": "native-config", "arch": "arm64"}
    assert cd.matches_running({"Image": "native-config"}, expected)
    assert cd.matches_running({"Image": "index", "ImageManifestDescriptor": {"digest": "native-manifest"}}, expected)
    assert not cd.matches_running({"Image": "index"}, expected)
    assert not cd.matches_running({"Image": "index", "ImageManifestDescriptor": {
        "digest": "native-manifest", "platform": {"architecture": "amd64", "os": "linux"},
    }}, expected)
    assert not cd.matches_running({"Image": "index", "ImageManifestDescriptor": {"digest": "other-manifest"}}, expected)
    assert not cd.matches_running({"Image": "other", "ImageManifestDescriptor": {"digest": "native-manifest"}}, expected)


def test_wrong_selected_manifest_triggers_index_store_rollback(isolated):
    module = cd.M3
    name = module.services[0]
    previous_ref = "ghcr.io/example/image@sha256:" + "a" * 64
    target_ref = "ghcr.io/example/image@sha256:" + "b" * 64
    previous_id, target_id = previous_ref.split("@")[1], target_ref.split("@")[1]
    previous_identity = {"id": previous_id, "manifest": "previous-manifest"}
    platform = {"id": target_id, "manifest": "expected-native", "config": IMAGE_ID, "arch": "arm64",
                "layers": ["fixture-layer"], "labels": {cd.REVISION: SHA}}
    before = {"Image": previous_id, "Config": {"Image": previous_ref},
              "ImageManifestDescriptor": {"digest": "previous-manifest"}}
    wrong = {"Image": target_id, "Config": {"Image": target_ref},
             "ImageManifestDescriptor": {"digest": "wrong-manifest"}}
    cd.container.side_effect = [before, wrong, wrong, before]
    cd.run.side_effect = lambda *args, **kwargs: "container-id" if args[:2] == ("docker", "ps") else ""
    cd.local_image.side_effect = lambda ref: (
        {"Id": previous_id} if ref == previous_ref else
        {"Id": target_id, "RepoDigests": [ref], "Architecture": "arm64", "Os": "linux",
         "RootFS": {"Layers": platform["layers"]}, "Config": {"Labels": platform["labels"]}}
    )
    with pytest.raises(RuntimeError, match="Unexpected running image ID"):
        cd.deploy(module, SHA, {name: {"image": previous_ref}}, {name: {"image": target_ref}},
                  {name: platform}, {name: previous_identity})
    assert cd.active() == {name: {"image": previous_ref}}
    assert not (module.state / "pending.json").exists()
    assert cd.read(module.state / "failed.json") == SHA
