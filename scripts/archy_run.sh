#!/usr/bin/env bash
# Run Archy with Genesys Cloud credentials from AWS Secrets Manager.
#
# - The client secret never goes on the command line (other processes could
#   see it). It goes into a temporary options file readable only by you,
#   deleted when the command finishes.
# - Archy prints its runtime settings, including clientId and clientSecret.
#   All Archy output goes through a redaction filter before it reaches the
#   terminal or any log.
#
# Usage:
#   scripts/archy_run.sh <secret-name> <genesys-region> <archy command> [archy options...]
#   scripts/archy_run.sh careconnect/demo/genesys-oauth us-west-2 validateYaml --file flow.yaml
#
# ARCHY_BIN overrides the Archy path (default ~/.local/archy/archy).

set -euo pipefail

if [[ $# -lt 3 ]]; then
  echo "usage: scripts/archy_run.sh <secret-name> <genesys-region> <archy command> [options...]" >&2
  exit 2
fi
secret_name="$1"; genesys_region="$2"; shift 2
archy="${ARCHY_BIN:-$HOME/.local/archy/archy}"
[[ -x "$archy" ]] || { echo "error: Archy not found at $archy" >&2; exit 2; }

# (case, not an associative array: macOS ships bash 3.2)
case "$genesys_region" in
  us-east-1) location=mypurecloud.com ;;        us-east-2) location=use2.us-gov-pure.cloud ;;
  us-west-2) location=usw2.pure.cloud ;;        ca-central-1) location=cac1.pure.cloud ;;
  sa-east-1) location=sae1.pure.cloud ;;        eu-west-1) location=mypurecloud.ie ;;
  eu-west-2) location=euw2.pure.cloud ;;        eu-central-1) location=mypurecloud.de ;;
  eu-central-2) location=euc2.pure.cloud ;;     ap-south-1) location=aps1.pure.cloud ;;
  ap-northeast-1) location=mypurecloud.jp ;;    ap-northeast-2) location=apne2.pure.cloud ;;
  ap-northeast-3) location=apne3.pure.cloud ;;  ap-southeast-2) location=mypurecloud.com.au ;;
  me-central-1) location=mec1.pure.cloud ;;     *) location="" ;;
esac
[[ -n "$location" ]] || { echo "error: unknown Genesys Cloud region '$genesys_region'" >&2; exit 2; }

# Archy writes debug logs (which include the client secret) and results files
# under its home directory. Point it at a private temp folder that is deleted
# when this script exits, so nothing sensitive is left on disk.
work="$(mktemp -d -t careconnect-archy)"
chmod 700 "$work"
options="$work/options.yaml"
trap 'rm -rf "$work"' EXIT

secret_json="$(aws secretsmanager get-secret-value --secret-id "$secret_name" --query SecretString --output text)"

# Write the options file. JSON-quoted strings are valid YAML for any characters.
SECRET_JSON="$secret_json" python3 -c '
import json, os, sys
s = json.loads(os.environ["SECRET_JSON"])
print("clientId: " + json.dumps(s["client_id"]))
print("clientSecret: " + json.dumps(s["client_secret"]))
print("location: " + json.dumps(sys.argv[1]))
print("homeDir: " + json.dumps(sys.argv[2]))
' "$location" "$work/home" > "$options"
chmod 600 "$options"
mkdir -p "$work/home"

# Run Archy and redact its output: the settings lines and any occurrence of
# the client ID or secret anywhere else.
"$archy" "$@" --optionsFile "$options" 2>&1 | SECRET_JSON="$secret_json" python3 -c '
import json, os, sys
s = json.loads(os.environ["SECRET_JSON"])
values = [v for v in (s.get("client_secret"), s.get("client_id")) if v]
for line in sys.stdin:
    stripped = line.lstrip()
    if stripped.startswith(("clientSecret:", "clientId:", "authToken:")) and not stripped.startswith("authTokenIsClientCredentials"):
        line = line[: len(line) - len(stripped)] + stripped.split(":", 1)[0] + ": <redacted>\n"
    for v in values:
        line = line.replace(v, "<redacted>")
    sys.stdout.write(line)
    sys.stdout.flush()
'
status=${PIPESTATUS[0]}
unset secret_json
exit "$status"
