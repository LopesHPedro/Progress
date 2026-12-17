#!/usr/bin/env bash
# Launch a fictional demo from source; never open or modify the real profile.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEMO_PROFILE="$(mktemp -d -t progress-demo-XXXXXXXX)"
trap 'rm -rf -- "$DEMO_PROFILE"' EXIT
export PYTHONPATH="$REPO_ROOT/src"
export PROGRESS_PROFILE_DIR="$DEMO_PROFILE"
/usr/bin/python3 - <<'PY'
from progress.services.container import AppContainer
from progress.services.demo_service import populate_demo_profile
c = AppContainer()
try:
    populate_demo_profile(c)
finally:
    c.close()
PY
/usr/bin/python3 -m progress --profile-dir "$DEMO_PROFILE"
