#!/usr/bin/env bash
# Restart only a uniquely named broker created by this script; never connect to DEV.
set -euo pipefail
root_dir="$(cd "$(dirname "$0")/../.." && pwd)"
test_id="m4-recovery-$(date +%s)-$$"
network="${test_id}-network"
broker="${test_id}-broker"
runner="${test_id}-runner"
volume="${test_id}-data"
marker_dir="$(mktemp -d /tmp/pubtube-m4-recovery.XXXXXXXX)"
cleanup() {
  docker rm -f "$runner" "$broker" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
  docker volume rm "$volume" >/dev/null 2>&1 || true
  rm -rf "$marker_dir"
}
trap cleanup EXIT
chmod 777 "$marker_dir"
docker network create "$network" >/dev/null
docker volume create "$volume" >/dev/null
docker run --rm --user root --entrypoint sh --mount "type=volume,src=$volume,dst=/var/lib/rabbitmq,volume-nocopy" \
  rabbitmq:4-management -c 'chown 999:999 /var/lib/rabbitmq'
docker run -d --name "$broker" --network "$network" --network-alias broker \
  --memory 512m --cpus .5 -e RABBITMQ_DEFAULT_USER=fixture -e RABBITMQ_DEFAULT_PASS=fixture-only \
  --mount "type=volume,src=$volume,dst=/var/lib/rabbitmq,volume-nocopy" rabbitmq:4-management >/dev/null
for _ in $(seq 1 90); do
  docker exec "$broker" rabbitmq-diagnostics -q check_port_connectivity >/dev/null 2>&1 && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$broker")" != true ]; then
    docker logs "$broker"
    exit 1
  fi
  sleep 1
done
docker exec "$broker" rabbitmq-diagnostics -q check_port_connectivity >/dev/null
docker run -d --name "$runner" --network "$network" --memory 768m --cpus .5 \
  -e M4_RECOVERY_MARKERS=/markers -e M4_TEST_RABBIT_URL=amqp://fixture:fixture-only@broker:5672/ \
  -v "$root_dir:/workspace:ro" -v "$marker_dir:/markers" -w /workspace python:3.12-slim \
  sh -c 'pip install -q -r gateway/requirements-dev.txt && PYTHONDONTWRITEBYTECODE=1 pytest -q -p no:cacheprovider integration/tests/test_rabbitmq_recovery.py' >/dev/null
for stage in 1 2; do
  for _ in $(seq 1 150); do
    test -e "$marker_dir/restart_$stage" && break
    if [ "$(docker inspect -f '{{.State.Running}}' "$runner")" != true ]; then
      docker logs "$runner"
      exit 1
    fi
    sleep 1
  done
  test -e "$marker_dir/restart_$stage"
  docker restart "$broker" >/dev/null
  for _ in $(seq 1 90); do
    docker exec "$broker" rabbitmq-diagnostics -q check_port_connectivity >/dev/null 2>&1 && break
    sleep 1
  done
  docker exec "$broker" rabbitmq-diagnostics -q check_port_connectivity >/dev/null
  touch "$marker_dir/resumed_$stage"
done
result="$(docker wait "$runner")"
docker logs "$runner"
test "$result" = 0
