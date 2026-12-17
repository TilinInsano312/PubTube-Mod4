"""Deploy verified PubTube images on the DEV host under the systemd flock."""
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SHA = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
REVISION = "org.opencontainers.image.revision"
SOURCE = "org.opencontainers.image.source"
ARCHES = ("amd64", "arm64")
INDEX_TYPES = ("application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json")
MANIFEST_TYPES = ("application/vnd.oci.image.manifest.v1+json",
                  "application/vnd.docker.distribution.manifest.v2+json")
ACCEPT = ", ".join((*INDEX_TYPES, *MANIFEST_TYPES))
STATE = Path("/var/lib/pubtube-m4")
PROBE_CREDENTIALS = Path("/etc/pubtube-m4/probe.json")


@dataclass(frozen=True)
class Module:
    name: str
    repository: str
    branch: str
    workflow: str
    tags: dict
    database: str
    route: str = ""
    schema_paths: tuple = ()

    @property
    def image(self):
        return f"ghcr.io/{self.repository.lower()}"

    @property
    def services(self):
        return tuple(self.tags)

    @property
    def state(self):
        return STATE if self.name == "m4" else STATE / self.name


M4 = Module("m4", "TilinInsano312/PubTube-Mod4", "develop", "ci.yml", {
    "dashboard-api": "dashboard-develop", "notifications-service": "notifications-develop",
    "gateway": "develop",
}, "module4-db")
M1 = Module("m1", "sebasinmas/pubtube-modulo1", "develop", "ci.yml",
            {"module1-api": "develop"}, "db", "/api/content/health",
            ("src/db", "drizzle.config.ts", "Dockerfile"))
M2 = Module("m2", "CarlosCienfuegos1/PubTube-Modulo2", "develop", "module-gateway-ci.yml",
            dict.fromkeys(("module2-api", "module2-event-store"), "develop"), "module2-db",
            "/api/events/health", ("src/event_store.py", "src/setup_rabbitmq.py", "Dockerfile"))
M3 = Module("m3", "NahuelCatrileo/DPMod3-2026", "dev", "ci.yml",
            {"module3-api": "sha-{sha}"}, "module3-db", "/api/publish/health",
            ("alembic", "alembic.ini", "app/infra/db.py", "app/infra/models.py", "Dockerfile"))

COMPOSE = ["docker", "compose", "-p", "pubtube-mod4", "-f", "docker-compose.prod.yml",
           "-f", "docker-compose.m4-d6c21ef.override.yml", "-f", "docker-compose.m4-tls.override.yml"]
GATEWAY = "https://gateway.pubtube.internal:8000"
CURL = ["curl", "-sS", "--max-time", "8", "--retry", "4", "--retry-all-errors",
        "--cacert", "/opt/pubtube-tls/identity/gateway.crt",
        "--resolve", "gateway.pubtube.internal:8000:127.0.0.1"]


def run(*args, timeout=90, stdin=None):
    return subprocess.check_output(args, text=True, timeout=timeout, input=stdin).strip()


def github(module, path):
    headers = {"Accept": "application/vnd.github+json"}
    if token := os.environ.get("PUBTUBE_GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = Request(f"https://api.github.com/repos/{module.repository}{path}", headers=headers)
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def candidate(module):
    # Keep the M4 rule: a successful older run cannot replace the branch tip.
    query = {"branch": module.branch, "event": "push", "per_page": 1}
    if module != M4:
        query["status"] = "success"
    runs = github(module, f"/actions/workflows/{module.workflow}/runs?{urlencode(query)}")["workflow_runs"]
    if runs:
        latest = runs[0]
        sha = latest["head_sha"]
        if (latest["status"] == "completed" and latest["conclusion"] == "success"
                and latest["head_branch"] == module.branch and latest["event"] == "push"
                and latest["head_repository"]["full_name"].lower() == module.repository.lower()
                and SHA.fullmatch(sha)):
            return sha
    return None


def ancestor(module, old, new):
    return old == new or github(module, f"/compare/{old}...{new}")["status"] == "ahead"


def current_candidate(module, sha):
    tip = github(module, f"/git/ref/heads/{module.branch}")["object"]["sha"]
    if not SHA.fullmatch(tip) or candidate(module) != sha:
        raise RuntimeError("CI or branch changed during staging")
    if not (sha == tip if module == M4 else ancestor(module, sha, tip)):
        raise RuntimeError("Approved revision is outside the allowed branch history")


def read(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as out:
        json.dump(data, out, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)
    sync_directory(path.parent)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def registry(module, tag, sha):
    """Verify raw OCI descriptors/configs without pulling any layers."""
    repo = module.repository.lower()
    query = urlencode({"service": "ghcr.io", "scope": f"repository:{repo}:pull"})
    with urlopen(f"https://ghcr.io/token?{query}", timeout=20) as response:
        token = json.load(response)["token"]
    headers = {"Authorization": f"Bearer {token}", "Accept": ACCEPT}

    def request(path, expected=None):
        address = Request(f"https://ghcr.io/v2/{repo}/{path}", headers=headers)
        with urlopen(address, timeout=20) as response:
            data = response.read(8 * 1024 * 1024 + 1)
            advertised = response.headers.get("Docker-Content-Digest")
        actual = digest(data)
        if (len(data) > 8 * 1024 * 1024 or (advertised and advertised != actual)
                or (expected is None and advertised != actual)
                or (expected is not None and
                    (actual != expected["digest"] or len(data) != expected["size"]))):
            raise RuntimeError(f"Invalid registry digest or descriptor for {path}")
        return json.loads(data), actual

    index, index_digest = request(f"manifests/{tag}")
    if index.get("schemaVersion") != 2 or index.get("mediaType") not in INDEX_TYPES:
        raise RuntimeError("Expected a multiarch index")
    platforms = {}
    for arch in ARCHES:
        matches = [item for item in index["manifests"]
                   if item.get("platform", {}).get("os") == "linux"
                   and item["platform"].get("architecture") == arch]
        if len(matches) != 1 or not DIGEST.fullmatch(matches[0]["digest"]):
            raise RuntimeError(f"Expected exactly one linux/{arch} manifest")
        child = matches[0]
        manifest, _ = request(f"manifests/{child['digest']}", child)
        if (manifest.get("schemaVersion") != 2 or not manifest.get("layers")
                or manifest.get("mediaType") not in MANIFEST_TYPES
                or manifest["mediaType"] != child.get("mediaType")):
            raise RuntimeError(f"Invalid linux/{arch} image manifest")
        config = manifest["config"]
        if not DIGEST.fullmatch(config["digest"]):
            raise RuntimeError("Invalid config descriptor")
        image, _ = request(f"blobs/{config['digest']}", config)
        labels = (image.get("config") or {}).get("Labels") or {}
        if (image.get("architecture") != arch or image.get("os") != "linux"
                or labels.get(REVISION) != sha
                or labels.get(SOURCE, "").lower() != f"https://github.com/{repo}"):
            raise RuntimeError(f"OCI source/revision or architecture differs from CI for linux/{arch}")
        layers = image.get("rootfs", {}).get("diff_ids", [])
        if len(layers) != len(manifest["layers"]) or not all(DIGEST.fullmatch(layer) for layer in layers):
            raise RuntimeError(f"Invalid rootfs metadata for linux/{arch}")
        platforms[arch] = {"config": config["digest"], "manifest": child["digest"],
                           "arch": arch, "layers": layers, "labels": labels,
                           "manifest_size": child["size"], "manifest_type": child["mediaType"]}
    return f"{module.image}@{index_digest}", platforms


def schema(module, sha):
    tree = github(module, f"/git/trees/{sha}?recursive=1")
    if tree["truncated"]:
        raise RuntimeError("Incomplete Git tree")
    blobs = {item["path"]: item["sha"] for item in tree["tree"] if item["type"] == "blob"}
    selected = {path: value for path, value in blobs.items()
                if any(path == root or path.startswith(root + "/") for root in module.schema_paths)}
    if any(not any(path == root or path.startswith(root + "/") for path in selected)
           for root in module.schema_paths):
        raise RuntimeError("Missing schema or startup paths at candidate")
    return selected


def verify_schema(module, sha, approval):
    baseline = approval["baseline"]
    if not SHA.fullmatch(baseline) or not ancestor(module, baseline, sha):
        raise RuntimeError("Candidate is older than or diverges from the reviewed baseline")
    files = schema(module, sha)
    if baseline != sha and files != schema(module, baseline):
        raise RuntimeError("Schema/startup files changed. Review migrations and approve a new baseline")
    if module == M1:
        def blob(path):
            data = github(module, f"/git/blobs/{files[path]}")
            return base64.b64decode(data["content"])

        folder = "src/db/migrations"
        journal = json.loads(blob(f"{folder}/meta/_journal.json"))["entries"]
        expected = []
        for entry in journal:
            migration = blob(f"{folder}/{entry['tag']}.sql")
            expected.append(f"{entry['when']}|{hashlib.sha256(migration).hexdigest()}")
        actual = query_db(module, "SELECT created_at, hash FROM drizzle.__drizzle_migrations ORDER BY created_at")
    elif module == M3:
        expected = sorted(approval["alembic_heads"])
        actual = query_db(module, "SELECT version_num FROM public.alembic_version ORDER BY version_num")
    else:
        return
    if not expected or actual != expected:
        raise RuntimeError("Database migration history differs from the reviewed candidate")


def query_db(module, query):
    return run("docker", "exec", f"pubtube-mod4-{module.database}-1", "sh", "-ec",
               'PGOPTIONS="-c default_transaction_read_only=on" psql -XAt -v ON_ERROR_STOP=1 '
               '-U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"', "sh", query).splitlines()


def container(name):
    return json.loads(run("docker", "inspect", f"pubtube-mod4-{name}-1"))[0]


def local_image(ref):
    return json.loads(run("docker", "image", "inspect", ref))[0]


def manifest_digest(info):
    return (info.get("ImageManifestDescriptor") or {}).get("digest")


def matches_running(info, expected):
    if isinstance(expected, str):  # Journal written before platform identities were recorded.
        return info["Image"] == expected
    descriptor = info.get("ImageManifestDescriptor") or {}
    if descriptor.get("digest"):
        if descriptor["digest"] != expected.get("manifest") or info["Image"] not in (
                expected["id"], expected.get("config")):
            return False
        platform = descriptor.get("platform") or {}
        if platform and "arch" in expected and (
                platform.get("os"), platform.get("architecture")) != ("linux", expected["arch"]):
            return False
        for key, field in (("size", "manifest_size"), ("mediaType", "manifest_type")):
            if key in descriptor and field in expected and descriptor[key] != expected[field]:
                return False
        return True
    # A config ID proves the platform on the classic store without a container descriptor.
    if "config" in expected:
        return info["Image"] == expected["config"]
    return not expected.get("manifest") and info["Image"] == expected["id"]


def matches_local(ref, image, expected):
    if isinstance(expected, str):
        return image["Id"] == expected
    if image["Id"] != expected["id"]:
        return False
    if "config" not in expected:
        return True
    return (ref in image.get("RepoDigests", [])
            and image["Os"] == "linux" and image["Architecture"] == expected["arch"]
            and image.get("RootFS", {}).get("Layers") == expected["layers"]
            and (image["Config"].get("Labels") or {}) == expected["labels"])


def gateway_probe(route):
    credentials = read(PROBE_CREDENTIALS)
    if not credentials:
        raise RuntimeError("Missing credentials for the authenticated Gateway probe")
    body = urlencode({"grant_type": "client_credentials", "client_id": credentials["client_id"],
                      "client_secret": credentials["client_secret"]})
    issued = json.loads(run(*CURL, "-f", "-H", "Content-Type: application/x-www-form-urlencoded",
                            "--data-binary", "@-", GATEWAY + "/api/auth/token", stdin=body))
    token = issued["access_token"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", token):
        raise RuntimeError("Invalid Gateway probe token")
    status = run(*CURL, "-f", "-o", "/dev/null", "-w", "%{http_code}", "-H", "@-", GATEWAY + route,
                 stdin=f"Authorization: Bearer {token}\n")
    if status != "200":
        raise RuntimeError(f"Gateway probe failed for {route}")


def check(module, expected, baseline=False):
    for name in (*module.services, *(("gateway-tls",) if module == M4 else ())):
        info = container(name)
        health = info["State"].get("Health", {}).get("Status")
        # Legacy M2 has no worker healthcheck. Its RabbitMQ consumer is still required below.
        legacy_worker = baseline and name == "module2-event-store" and health is None
        if not info["State"]["Running"] or (health != "healthy" and not legacy_worker):
            raise RuntimeError(f"{name} is unhealthy")
        if name in module.services and info["Config"]["Image"] != expected[name]["image"]:
            raise RuntimeError(f"Wrong image for {name}")
    if module != M4:
        gateway_probe(module.route)
        if module == M2:
            for attempt in range(10):
                queues = run("docker", "exec", "pubtube-mod4-rabbitmq-1", "rabbitmqctl", "-q",
                             "list_queues", "name", "consumers", timeout=15)
                if any(re.fullmatch(r"q\.m2\.event_store\s+[1-9][0-9]*", line)
                       for line in queues.splitlines()):
                    return
                if attempt < 9:
                    time.sleep(2)
            raise RuntimeError("No M2 Event Store consumer registered")
        return
    if json.loads(run(*CURL, "-f", GATEWAY + "/api/health")).get("status") != "ok":
        raise RuntimeError("Gateway health failed")
    paths = json.loads(run(*CURL, "-f", GATEWAY + "/openapi.json"))["paths"]
    for route in ("/api/dashboard", "/api/events/stream", "/api/notifications/stream", "/api/auth/me"):
        if "get" not in paths.get(route, {}):
            raise RuntimeError(f"Missing {route}")
    if run(*CURL, "-o", "/dev/null", "-w", "%{http_code}", GATEWAY + "/api/auth/me") != "401":
        raise RuntimeError("Unexpected anonymous profile response")


def active():
    return read(STATE / "images.json", {"services": {}})["services"]


def compose_args():
    path = STATE / "images.json"
    return [*COMPOSE, "-f", str(path)] if path.exists() else COMPOSE


def apply(module, services, ids):
    for name, spec in services.items():
        if not matches_local(spec["image"], local_image(spec["image"]), ids[name]):
            raise RuntimeError(f"Local image unavailable or changed for {name}")
    atomic(STATE / "images.json", {"services": {**active(), **services}})
    compose = compose_args()
    run(*compose, "config", "--quiet")
    groups = [(name,) for name in module.services] if module == M4 else [module.services]
    for group in groups:
        run(*compose, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--wait",
            "--wait-timeout", "120", *group, timeout=165)
    for name in module.services:
        if not matches_running(container(name), ids[name]):
            raise RuntimeError(f"Unexpected running image ID for {name}")
    check(module, services)


def backup(module):
    folder = module.state / "backups"
    folder.mkdir(exist_ok=True)
    dest = folder / f"{time.time_ns()}.dump"
    try:
        with dest.open("xb") as out:
            subprocess.run(["docker", "exec", f"pubtube-mod4-{module.database}-1", "sh", "-ec",
                            'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'],
                           stdout=out, timeout=150, check=True)
            out.flush()
            os.fsync(out.fileno())
        with dest.open("rb") as src:
            subprocess.run(["docker", "exec", "-i", f"pubtube-mod4-{module.database}-1", "pg_restore", "-l"],
                           stdin=src, stdout=subprocess.DEVNULL, timeout=60, check=True)
        sync_directory(folder)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    for old in sorted(folder.glob("*.dump"))[:-7]:
        old.unlink()


def recover(module):
    pending = module.state / "pending.json"
    record = read(pending)
    sha = record.get("sha")
    committed = read(module.state / "deployed.json", {})
    if not sha or committed.get("transaction") != record["transaction"]:
        previous = record["services"]
        if set(previous) != set(module.services):
            raise RuntimeError("Invalid rollback service set")
        ids = record.get("ids") or {name: local_image(spec["image"])["Id"] for name, spec in previous.items()}
        if sha:
            for name in module.services:
                existing = run("docker", "ps", "-aq", "--filter", f"name=^/pubtube-mod4-{name}-1$")
                if existing:
                    info = container(name)
                    target = record["target_ids"][name]
                    # A wrong platform from the staged index is still ours to revert.
                    staged_ref = record.get("target", {}).get(name, {}).get("image")
                    staged_index = (staged_ref and info["Config"]["Image"] == staged_ref
                                    and info["Image"] == staged_ref.partition("@")[2])
                    if not (staged_index or matches_running(info, ids[name]) or matches_running(info, target)):
                        raise RuntimeError(f"Refusing to overwrite an unexpected image during recovery for {name}")
            atomic(module.state / "failed.json", sha)
        print(f"{module.name}: restoring previous images", flush=True)
        apply(module, previous, ids)
    pending.unlink()
    sync_directory(pending.parent)


def deploy(module, sha, previous, target, target_ids, previous_ids):
    backup(module)
    current_candidate(module, sha)
    if any(not matches_running(container(name), previous_ids[name]) for name in module.services):
        raise RuntimeError("Running images changed during staging")
    transaction = time.time_ns()
    # Persist the recovery intent before changing the shared Compose override.
    atomic(module.state / "previous.json", {"services": previous, "ids": previous_ids})
    pending = module.state / "pending.json"
    atomic(pending, {"sha": sha, "transaction": transaction, "services": previous, "ids": previous_ids,
                     "target_ids": target_ids, "target": target})
    try:
        apply(module, target, target_ids)
    except Exception:
        recover(module)
        raise
    # A crash after this commit point must finish the journal, even when CI is unavailable.
    atomic(module.state / "deployed.json", {"sha": sha, "transaction": transaction})
    pending.unlink()
    sync_directory(pending.parent)
    print(f"{module.name}: verified deployment {sha} {target}", flush=True)


def ensure_forward(module, sha, running):
    revisions = {read(module.state / "deployed.json", {}).get("sha")}
    revisions.update((info["Config"].get("Labels") or {}).get(REVISION) for info in running.values())
    for revision in revisions - {None, ""}:
        if not SHA.fullmatch(revision) or not ancestor(module, revision, sha):
            raise RuntimeError("Candidate would replace a newer or divergent revision")


def require_wud_cutover(module, running, readonly):
    effective = json.loads(run(*compose_args(), "config", "--format", "json"))["services"]
    for name in module.services:
        if effective[name].get("labels", {}).get("wud.watch") != "false":
            raise RuntimeError(f"Compose still enables WUD for {name}")
    watched = [name for name, info in running.items()
               if (info["Config"].get("Labels") or {}).get("wud.watch") != "false"]
    if watched:
        print(f"{module.name}: WUD cutover required for {', '.join(watched)}", flush=True)
        if not readonly and run("docker", "ps", "-q", "--filter",
                                "label=com.docker.compose.project=pubtube-mod4", "--filter",
                                "label=com.docker.compose.service=wud"):
            raise RuntimeError("Stop WUD for the first rollout of its watched services")


def rollout(module, approval, readonly):
    sha = candidate(module)
    if not sha:
        print(f"{module.name}: waiting for successful push CI", flush=True)
        return
    if read(module.state / "failed.json") == sha:
        raise RuntimeError("Revision quarantined after failed deployment")
    running = {name: container(name) for name in module.services}
    previous = {name: {"image": info["Config"]["Image"]} for name, info in running.items()}
    previous_ids = {name: {"id": info["Image"], "manifest": manifest_digest(info)}
                    for name, info in running.items()}
    saved = active()
    if any(name in saved and saved[name] != spec for name, spec in previous.items()):
        raise RuntimeError("Unexpected deployment drift")
    ensure_forward(module, sha, running)
    check(module, previous, baseline=True)
    if not readonly and (all((info["Config"].get("Labels") or {}).get(REVISION) == sha
                             and DIGEST.fullmatch(info["Config"]["Image"].partition("@")[2])
                             for info in running.values())):
        print(f"{module.name}: already healthy {sha}", flush=True)
        return
    print(f"{module.name}: checking GHCR publication for {sha}", flush=True)
    publications = {tag: registry(module, tag.format(sha=sha), sha) for tag in dict.fromkeys(module.tags.values())}
    if module != M4:
        verify_schema(module, sha, approval)
        if module == M2 and run("docker", "ps", "-q", "--filter",
                                "label=com.docker.compose.project=pubtube-mod4", "--filter",
                                "label=com.docker.compose.service=module2-saga-worker"):
            raise RuntimeError("M2 saga worker is outside the managed service pair")
        require_wud_cutover(module, running, readonly)
    if readonly:
        current_candidate(module, sha)
        print(f"{module.name}: verified {sha} {[ref for ref, _ in publications.values()]}", flush=True)
        return

    host_arch = run("docker", "info", "--format", "{{.Architecture}}")
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(host_arch, host_arch)
    if arch not in ARCHES:
        raise RuntimeError("Unsupported Docker host architecture")
    verified = {}
    for ref, platforms in publications.values():
        run("docker", "pull", "--platform", f"linux/{arch}", "-q", ref, timeout=240)
        image = local_image(ref)
        platform = platforms[arch]
        identity = {**platform, "id": image["Id"]}
        if (image["Id"] not in (ref.partition("@")[2], platform["config"])
                or not matches_local(ref, image, identity)):
            raise RuntimeError("Pulled image does not match the verified registry image")
        verified[ref] = identity
    for name, spec in previous.items():
        ref = spec["image"]
        image_id = previous_ids[name]["id"]
        if not DIGEST.fullmatch(ref.partition("@")[2]):
            if not DIGEST.fullmatch(image_id):
                raise RuntimeError(f"Invalid rollback image ID for {name}")
            ref = f"pubtube-rollback/{name}:{image_id.split(':')[1]}"
            run("docker", "image", "tag", image_id, ref)
            spec["image"] = ref
        if local_image(ref)["Id"] != image_id:
            raise RuntimeError(f"Rollback image must match the running container for {name}")
    target = {name: {"image": publications[tag][0]} for name, tag in module.tags.items()}
    target_ids = {name: verified[spec["image"]] for name, spec in target.items()}
    deploy(module, sha, previous, target, target_ids, previous_ids)


def main(readonly=False, selected=None):
    os.umask(0o077)
    failures = False
    try:
        enabled = read(STATE / "modules.json", {})
        if not isinstance(enabled, dict) or enabled.keys() - {"m1", "m2", "m3"}:
            raise ValueError("Expected module approvals for m1, m2 or m3")
    except (OSError, ValueError) as exc:
        print(f"modules.json: {exc}", file=sys.stderr, flush=True)
        enabled = {}
        failures = True
    for module in (M4, M1, M2, M3):
        if selected and module.name != selected:
            continue
        pending = module.state / "pending.json"
        try:
            if pending.exists():
                if readonly:
                    raise RuntimeError("Pending recovery requires a normal invocation")
                recover(module)
            elif module == M4 or module.name in enabled:
                if not readonly:
                    module.state.mkdir(exist_ok=True)
                rollout(module, enabled.get(module.name), readonly)
            elif selected:
                raise RuntimeError("Module has no activation entry in modules.json")
        except Exception as exc:  # noqa: BLE001 - a failed module must not stop the others.
            print(f"{module.name}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            failures = True
    return int(failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify candidates without pulls or Compose changes")
    parser.add_argument("--module", choices=("m1", "m2", "m3", "m4"), help="Limit the invocation to one module")
    args = parser.parse_args()
    sys.exit(main(args.check, args.module))
