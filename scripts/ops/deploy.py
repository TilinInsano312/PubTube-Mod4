"""Pull only successful develop builds of the three M4 services. Run on the DEV host."""
import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

API = "https://api.github.com/repos/TilinInsano312/PubTube-Mod4"
REPO = "ghcr.io/tilininsano312/pubtube-mod4"
TAGS = {"dashboard-api": "dashboard-develop", "notifications-service": "notifications-develop", "gateway": "develop"}
STATE = Path("/var/lib/pubtube-m4")
ACTIVE = STATE / "images.json"
PENDING = STATE / "pending.json"
COMPOSE = ["docker", "compose", "-p", "pubtube-mod4", "-f", "docker-compose.prod.yml",
           "-f", "docker-compose.m4-d6c21ef.override.yml", "-f", "docker-compose.m4-tls.override.yml",
           "-f", str(ACTIVE)]


def run(*args, timeout=90):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()


def github(path):
    with urlopen(API + path, timeout=20) as response:
        return json.load(response)


def candidate():
    runs = github("/actions/workflows/ci.yml/runs?branch=develop&event=push&per_page=1")["workflow_runs"]
    if not runs:
        return None
    latest = runs[0]
    sha = latest["head_sha"]
    if (latest["conclusion"] == "success" and latest["head_branch"] == "develop"
            and latest["event"] == "push" and re.fullmatch("[a-f0-9]{40}", sha)):
        return sha
    return None


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def image_ref(image, sha):
    if image["Config"]["Labels"].get("org.opencontainers.image.revision") != sha:
        raise RuntimeError("Image revision differs from CI")
    refs = [ref for ref in image["RepoDigests"] if re.fullmatch(re.escape(REPO) + "@sha256:[a-f0-9]{64}", ref)]
    if len(refs) != 1:
        raise RuntimeError("Ambiguous registry digest")
    return refs[0]


def container(name):
    return json.loads(run("docker", "inspect", f"pubtube-mod4-{name}-1"))[0]


def snapshot():
    return {"services": {s: {"image": container(s)["Config"]["Image"]} for s in TAGS}}


def check(expected):
    for name in [*TAGS, "gateway-tls"]:
        info = container(name)
        if info["State"]["Health"]["Status"] != "healthy":
            raise RuntimeError(f"{name} is unhealthy")
        if name in TAGS and info["Config"]["Image"] != expected["services"][name]["image"]:
            raise RuntimeError(f"Wrong image for {name}")
    curl = ["curl", "-sS", "--max-time", "8", "--retry", "4", "--retry-all-errors",
            "--cacert", "/opt/pubtube-tls/identity/gateway.crt",
            "--resolve", "gateway.pubtube.internal:8000:127.0.0.1"]
    base = "https://gateway.pubtube.internal:8000"
    if json.loads(run(*curl, "-f", base + "/api/health")).get("status") != "ok":
        raise RuntimeError("Gateway health failed")
    paths = json.loads(run(*curl, "-f", base + "/openapi.json"))["paths"]
    for route in ("/api/dashboard", "/api/events/stream", "/api/notifications/stream", "/api/auth/me"):
        if "get" not in paths.get(route, {}):
            raise RuntimeError(f"Missing {route}")
    if run(*curl, "-o", "/dev/null", "-w", "%{http_code}", base + "/api/auth/me") != "401":
        raise RuntimeError("Unexpected anonymous profile response")


def apply(model):
    atomic(ACTIVE, model)
    run(*COMPOSE, "config", "--quiet")
    for service in TAGS:
        run(*COMPOSE, "up", "-d", "--no-deps", "--pull", "never", "--wait",
            "--wait-timeout", "75", service, timeout=120)
    check(model)


def backup():
    folder = STATE / "backups"
    folder.mkdir(exist_ok=True)
    dest = folder / f"{time.time_ns()}.dump"
    with dest.open("xb") as out:
        subprocess.run(["docker", "exec", "pubtube-mod4-module4-db-1", "sh", "-ec",
                        'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc'], stdout=out, timeout=150, check=True)
    with dest.open("rb") as src:
        subprocess.run(["docker", "exec", "-i", "pubtube-mod4-module4-db-1", "pg_restore", "-l"],
                       stdin=src, stdout=subprocess.DEVNULL, timeout=60, check=True)
    for old in sorted(folder.glob("*.dump"))[:-7]:
        old.unlink()


def recover():
    previous = json.loads(PENDING.read_text())
    print("Restoring previous M4 images", flush=True)
    apply(previous)
    PENDING.unlink()


def deploy(sha, previous, target):
    backup()
    atomic(STATE / "previous.json", previous)
    atomic(PENDING, previous)
    try:
        apply(target)
    except Exception:
        atomic(STATE / "failed.json", sha)
        recover()
        raise
    PENDING.unlink()
    print("Verified M4 deployment", sha, flush=True)


def main():
    os.umask(0o077)
    if PENDING.exists():
        recover()
        return
    sha = candidate()
    if not sha:
        print("Waiting for successful push CI")
        return
    failed = STATE / "failed.json"
    if failed.exists() and json.loads(failed.read_text()) == sha:
        raise RuntimeError("Revision quarantined after failed deployment")
    previous = snapshot()
    if ACTIVE.exists() and previous != json.loads(ACTIVE.read_text()):
        raise RuntimeError("Unexpected deployment drift")
    if all(container(s)["Config"]["Labels"].get("org.opencontainers.image.revision") == sha for s in TAGS):
        check(previous)
        print("Already healthy", sha)
        return
    check(previous)
    target = {"services": {}}
    for service, tag in TAGS.items():
        ref = f"{REPO}:{tag}"
        run("docker", "pull", "-q", ref, timeout=240)
        image = json.loads(run("docker", "image", "inspect", ref))[0]
        target["services"][service] = {"image": image_ref(image, sha)}
    if github("/git/ref/heads/develop")["object"]["sha"] != sha:
        raise RuntimeError("Branch changed during staging")
    deploy(sha, previous, target)


if __name__ == "__main__":
    main()
