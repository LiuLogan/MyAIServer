#!/usr/bin/env bash
set -u
ROOT=<repo-path>
export PYTHONPATH="$ROOT/remote/gateway"
PY=/opt/owu-remote/venv/bin/python
rc=0
for t in test_device_store test_device_admin test_device_manage test_device_gateway test_device_signin test_device_register test_provision_server; do
  echo "=== $t ==="
  "$PY" "$ROOT/remote/tests/$t.py" 2>&1 | tail -4 || rc=1
done
exit $rc