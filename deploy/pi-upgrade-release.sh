#!/usr/bin/env bash
# Run on the primary as its normal SSH user. No changes to Tailscale or private data files.
set -euo pipefail
umask 077
cd "$HOME/Projects/folio"
release_pattern='^v[0-9]+\.[0-9]+\.[0-9]+(-(alpha|beta|rc)\.[0-9]+)?$'
[[ $# == 2 && $1 =~ $release_pattern && $2 =~ $release_pattern ]] || { echo 'Usage: bash pi-upgrade-release.sh OLD_TAG NEW_TAG'; exit 1; }
branch=main
if [[ $2 == *-* ]]; then branch="redesign/$2"; fi
[[ $EUID != 0 && -f .env.live && -f data/plaid-live.sqlite3 && ! -e data/.production-retired ]] || { echo 'Active primary required.'; exit 1; }
[[ -z $(git status --porcelain) ]] || { echo 'Production working tree is not clean.'; exit 1; }
for unit in folio.service folio-backup.timer; do systemctl is-active --quiet "$unit" || { echo "$unit is not active; investigate first."; exit 1; }; done
git fetch origin "refs/heads/$branch:refs/remotes/origin/$branch" --tags
old=$(git rev-parse HEAD)
base=$(git rev-parse --verify "refs/tags/$1^{commit}")
next=$(git rev-parse --verify "refs/tags/$2^{commit}")
git merge-base --is-ancestor "$base" "$next"
git merge-base --is-ancestor "$next" "refs/remotes/origin/$branch"
[[ $old != "$next" ]] || { echo 'Already on requested release.'; exit 0; }
# The original cutover may have an equivalent but differently hashed commit.
git diff --quiet "$old" "$base" || { echo 'Production tree differs from old release; no upgrade performed.'; git diff --stat "$old" "$base"; exit 1; }
stage_deps=0
if ! git diff --quiet "$old" "$next" -- requirements.txt; then
    # Only authorize the reviewed beta 12 addition. Keep all other upgrades gated.
    [[ "$2" == v0.7.0-beta.12 ]] &&
    cmp -s <(git show "$old:requirements.txt"; printf '%s\n' 'webauthn==3.1.0') <(git show "$next:requirements.txt") ||
      { echo 'Unexpected dependencies; manual review required.'; exit 1; }
    stage_deps=1
fi
if git ls-tree -r --name-only "$next" | grep -Ei '(^|/)(data|backups|secrets|\.venv)/|(^|/)\.env($|\.)|\.(key|pem|sqlite3?|db|ods|xlsx|csv|folio-backup)$'; then echo 'Target tracks possible private files; refusing upgrade.'; exit 1; fi
root=$PWD; scratch=$(mktemp -d); paused=0; switched=0
env_moved=0
new_env=''
test_python="$root/.venv/bin/python"
cleanup(){
    rc=$?; trap - EXIT; set +e
    if (( paused )); then
        echo 'Upgrade interrupted; restoring previous application code and services. No database rollback attempted.' >&2
        sudo systemctl stop folio.service
        if (( switched )); then git switch --detach "$old" || { echo "Manual recovery required: git switch --detach $old" >&2; exit 1; }; fi
        if (( env_moved )); then
            if [[ -L .venv && $(readlink .venv) == "$new_env" ]]; then unlink .venv; fi
            mv -T "$previous_env" .venv || { echo "Restore $previous_env as .venv before restart" >&2; exit 1; }
        fi
        sudo systemctl start folio.service folio-backup.timer
    fi
    rm -rf -- "$scratch"
    exit "$rc"
}
trap cleanup EXIT
git archive "$next" | tar -xf - -C "$scratch"
if (( stage_deps )); then
    env_root="$HOME/.local/share/folio/environments"
    mkdir -p "$env_root"
    stage=$(mktemp -d "$env_root/beta12.XXXXXXXX")
    new_env="$stage/runtime"
    previous_env="$stage/previous"
    .venv/bin/python -m venv "$new_env"
    test_python="$new_env/bin/python"
    "$test_python" -m pip install -r "$scratch/requirements.txt" httpx
    "$test_python" -m pip check
fi
(cd "$scratch" && env -u FOLIO_LIVE -u FOLIO_SANDBOX -u FOLIO_DEMO -u FOLIO_DB -u FOLIO_AUTO_SYNC_MINUTES -u FOLIO_HTTPS_ORIGIN -u FOLIO_CONFIRM_FREE_TRIAL -u PLAID_CLIENT_ID -u PLAID_SECRET -u PLAID_PRODUCTION_SECRET -u FOLIO_LOCAL_PASSWORD "$test_python" -m unittest discover -s tests -q)
read -rp "Install $2 after a fresh verified and replicated backup? Type UPGRADE: " answer
[[ $answer == UPGRADE ]] || exit 1
sudo -v
paused=1
sudo systemctl stop folio-backup.timer folio.service
# Let an already-running oneshot finish, or start a fresh backup after stopping the app.
while systemctl is-active --quiet folio-backup.service || [[ $(systemctl show -p ActiveState --value folio-backup.service) == activating ]]; do sleep 2; done
sudo systemctl start folio-backup.service
[[ $(systemctl show -p Result --value folio-backup.service) == success ]]
[[ $(systemctl show -p ExecMainStatus --value folio-backup.service) == 0 ]]
# Preserve both the old commit and all ignored data. No resets, merges or reinstalls.
git switch --detach "$next"
switched=1
if (( stage_deps )); then
    mv -T .venv "$previous_env"
    env_moved=1
    ln -s "$new_env" .venv
fi
sudo systemctl start folio.service
set -a; source ./.env.live; set +a
for i in {1..20}; do
    if .venv/bin/python - <<'PY'
import base64,json,os,urllib.error,urllib.request
url='http://127.0.0.1:8768/api/finance'
try:
    urllib.request.urlopen(url,timeout=3)
    raise SystemExit(1)
except urllib.error.HTTPError as e:
    if e.code!=401: raise SystemExit(1)
except OSError: raise SystemExit(1)
req=urllib.request.Request(url,headers={'Authorization':'Basic '+base64.b64encode(('folio:'+os.environ['FOLIO_LOCAL_PASSWORD']).encode()).decode()})
with urllib.request.urlopen(req,timeout=8) as r: d=json.load(r)
assert 'budgets' in d and 'forecast' in d
if os.path.isfile('planning.py'):
    req=urllib.request.Request('http://127.0.0.1:8768/api/planning',headers={'Authorization':'Basic '+base64.b64encode(('folio:'+os.environ['FOLIO_LOCAL_PASSWORD']).encode()).decode()})
    with urllib.request.urlopen(req,timeout=8) as r: planning=json.load(r)
    assert all(k in planning for k in ('periods','goals','debts','history'))
if os.path.isfile('bill_intelligence.py'):
    req=urllib.request.Request('http://127.0.0.1:8768/api/bill-intelligence',headers={'Authorization':'Basic '+base64.b64encode(('folio:'+os.environ['FOLIO_LOCAL_PASSWORD']).encode()).decode()})
    with urllib.request.urlopen(req,timeout=8) as r: bills=json.load(r)
    assert all(k in bills for k in ('configured','evidence','payments','enabled'))
# Verify the RC's read-only reporting endpoints before accepting the release.
from datetime import date
day=date.today().isoformat()
for module,path,keys in (
    ('insights.py','/api/insights?day='+day,('current','previous','trend','trackers')),
    ('alerts.py','/api/alerts?as_of='+day,('settings','items')),
):
    if os.path.isfile(module):
        req=urllib.request.Request('http://127.0.0.1:8768'+path,headers={'Authorization':'Basic '+base64.b64encode(('folio:'+os.environ['FOLIO_LOCAL_PASSWORD']).encode()).decode()})
        with urllib.request.urlopen(req,timeout=8) as r: result=json.load(r)
        assert all(k in result for k in keys)
print('Authenticated financial management health check passed.')
PY
    then break; fi
    [[ $i != 20 ]] || { echo 'Health check failed.'; exit 1; }
    sleep 2
done
sudo systemctl start folio-backup.timer
systemctl is-active --quiet folio.service
systemctl is-active --quiet folio-backup.timer
paused=0
printf 'Production upgraded to %s. Existing HTTPS URL and replication unchanged.\n' "$2"
