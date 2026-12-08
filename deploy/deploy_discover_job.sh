#!/bin/bash
# Deploy the Cloud Run job that builds depth 2 hierarchies, one university per task, one task
# at a time (week 8). Run from the repository root with gcloud authenticated to wikidata-academia.
#
#   bash deploy/deploy_discover_job.sh          # create or update the job; it does NOT start it
#
# Start (spends LLM credit; a person decides):
#   gcloud run jobs execute academiabot-discover --region=us-east1 --tasks=1    # MIT only (task 0)
#   gcloud run jobs execute academiabot-discover --region=us-east1              # all tasks
# Stop an execution:
#   gcloud run jobs executions list --job=academiabot-discover --region=us-east1
#   gcloud run jobs executions cancel <EXECUTION> --region=us-east1
# Progress:
#   gcloud storage cat gs://academiabot/jobs/$JOB_NAME/progress.jsonl
#
# No image is built: the service account cannot create an Artifact Registry repository. The
# job runs the public python image; at start a small bootstrap (BOOT, base64) downloads the
# code tarball from the private bucket, checks its SHA-256, installs the requirements, and runs
# wikidata_discover/cloud/discover_job.py. The tarball is "git archive" of the committed
# package only, so no .env, *.enc, or key file can be in it; keys come from Secret Manager at
# run time (config.load_api_keys, the job's service account).
set -euo pipefail

PROJECT=wikidata-academia
REGION=${REGION:-us-east1}
JOB=${JOB:-academiabot-discover}
SA=claude-agent@wikidata-academia.iam.gserviceaccount.com
IMAGE=docker.io/library/python:3.12-slim
JOB_NAME=${JOB_NAME:-week8-12}
# Smallest first (schools in the ground truth): MIT 6, Stanford 7, Chicago 12, Howard 14,
# Berkeley 15, Missouri 15, Columbia 17, UT Austin 19, Michigan 21, NYU 22, CUNY 26.
QIDS=${QIDS:-Q49108,Q41506,Q131252,Q1068752,Q168756,Q579968,Q49088,Q49213,Q230492,Q49210,Q762266}
# The Caltech pilot and its rerun count toward the cost cap.
BASE_RUNS=${BASE_RUNS:-discover-20261208T064358Z-9fd4e1,discover-20261208T120653Z-e39249}
# A safety limit against runaway cost only (raised from 250 on 2026-12-08); keep in step with
# DEFAULT_CAP_USD in wikidata_discover/cloud/discover_job.py.
CAP_USD=${CAP_USD:-400}
DISCOVER_ARGS=${DISCOVER_ARGS:---depth 2 --apply-rules}
NTASKS=$(echo "$QIDS" | tr ',' '\n' | grep -c .)

if [ -n "$(git status --porcelain -- wikidata_discover deploy)" ]; then
  echo "Refusing to deploy: uncommitted changes in wikidata_discover/ or deploy/. Commit first." >&2
  exit 1
fi
GIT_COMMIT=$(git rev-parse --short HEAD)

TAR=$(mktemp --suffix=.tar.gz)
git archive --format=tar.gz -o "$TAR" HEAD -- wikidata_discover \
  ':(exclude)wikidata_discover/results/cache' ':(exclude)wikidata_discover/results/runs' \
  ':(exclude)wikidata_discover/results/reports'
if tar -tzf "$TAR" | grep -Ei '(^|/)\.env($|\.)|\.enc$|credential|service.?account|\.json\.key$'; then
  echo "Refusing to deploy: a secrets-like file is in the tarball (listed above)." >&2; exit 1
fi
SHA=$(sha256sum "$TAR" | cut -c1-64)
OBJECT="deploys/discover-job/${GIT_COMMIT}.tar.gz"
gcloud storage cp "$TAR" "gs://academiabot/${OBJECT}" --project="$PROJECT" >/dev/null
rm -f "$TAR"
echo "Code: gs://academiabot/${OBJECT} (sha256 ${SHA})"

BOOT=$(base64 -w0 <<'PY'
import hashlib, io, json, os, subprocess, sys, tarfile, urllib.parse, urllib.request
md = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
tok = json.load(urllib.request.urlopen(urllib.request.Request(md, headers={"Metadata-Flavor": "Google"})))["access_token"]
obj = os.environ["CODE_OBJECT"]
url = "https://storage.googleapis.com/storage/v1/b/academiabot/o/" + urllib.parse.quote(obj, safe="") + "?alt=media"
data = urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": "Bearer " + tok})).read()
if hashlib.sha256(data).hexdigest() != os.environ["CODE_SHA256"]:
    sys.exit("the code tarball does not match CODE_SHA256")
tarfile.open(fileobj=io.BytesIO(data)).extractall("/app")
os.chdir("/app")
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "--root-user-action=ignore",
                       "-r", "wikidata_discover/requirements.txt"])
os.execv(sys.executable, [sys.executable, "-u", "-m", "wikidata_discover.cloud.discover_job"])
PY
)
# The python -c text has no comma, so it is one --args item.
RUNNER="exec(__import__('base64').b64decode(__import__('os').environ['BOOT']))"

gcloud run jobs deploy "$JOB" --project="$PROJECT" --region="$REGION" --image="$IMAGE" \
  --service-account="$SA" --tasks="$NTASKS" --parallelism=1 --max-retries=2 --task-timeout=12h \
  --cpu=2 --memory=4Gi --command=python --args="-c,$RUNNER" \
  --set-env-vars="^@^JOB_NAME=${JOB_NAME}@QIDS=${QIDS}@BASE_RUNS=${BASE_RUNS}@CAP_USD=${CAP_USD}@DISCOVER_ARGS=${DISCOVER_ARGS}@GIT_COMMIT=${GIT_COMMIT}@CODE_OBJECT=${OBJECT}@CODE_SHA256=${SHA}@BOOT=${BOOT}@GOOGLE_CLOUD_PROJECT=${PROJECT}@ACADEMIABOT_OPERATOR=Anya Tyagi (Cloud Run job ${JOB})" \
  --quiet
echo "Job $JOB deployed for $NTASKS universities ($QIDS), commit $GIT_COMMIT. Not started."
echo "Progress: gcloud storage cat gs://academiabot/jobs/${JOB_NAME}/progress.jsonl"
