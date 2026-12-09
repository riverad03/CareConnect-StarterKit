#!/usr/bin/env bash
# Export Genesys Cloud credentials for CX as Code (the genesyscloud Terraform
# provider) from AWS Secrets Manager, into the current shell only.
#
# Usage (source it, don't run it, so the variables reach your shell):
#   source scripts/genesys_env.sh <secret-name> <genesys-region>
#   source scripts/genesys_env.sh careconnect/demo/genesys-oauth us-east-1
#
# The secret must be JSON: {"client_id": "...", "client_secret": "..."}
# Nothing is written to disk and the values are never printed.
#
# To create the secret (once per deployment):
#   aws secretsmanager create-secret --name careconnect/demo/genesys-oauth \
#     --secret-string file://genesys-oauth.json   # then delete the local file

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  echo "error: source this script so the variables reach your shell: source $0 <secret-name> <region>" >&2
  exit 2
fi

_cc_secret_name="${1:-}"
_cc_region="${2:-}"
if [[ -z "${_cc_secret_name}" || -z "${_cc_region}" ]]; then
  echo "usage: source scripts/genesys_env.sh <secret-name> <genesys-region>" >&2
  return 2
fi

if ! _cc_secret_json="$(aws secretsmanager get-secret-value --secret-id "${_cc_secret_name}" --query SecretString --output text 2>/dev/null)"; then
  echo "error: couldn't read secret '${_cc_secret_name}'. Check your AWS credentials and the secret name." >&2
  unset _cc_secret_name _cc_region
  return 1
fi

_cc_id="$(printf '%s' "${_cc_secret_json}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["client_id"])' 2>/dev/null)"
_cc_secret="$(printf '%s' "${_cc_secret_json}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["client_secret"])' 2>/dev/null)"
unset _cc_secret_json

if [[ -z "${_cc_id}" || -z "${_cc_secret}" ]]; then
  echo "error: secret '${_cc_secret_name}' must be JSON with client_id and client_secret" >&2
  unset _cc_secret_name _cc_region _cc_id _cc_secret
  return 1
fi

export GENESYSCLOUD_OAUTHCLIENT_ID="${_cc_id}"
export GENESYSCLOUD_OAUTHCLIENT_SECRET="${_cc_secret}"
export GENESYSCLOUD_REGION="${_cc_region}"
echo "Genesys Cloud credentials exported for region ${_cc_region} (from secret ${_cc_secret_name})"
unset _cc_secret_name _cc_region _cc_id _cc_secret
