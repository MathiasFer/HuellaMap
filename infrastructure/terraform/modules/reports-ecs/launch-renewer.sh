umask 077
if [ -n "${AWS_ACCESS_KEY_ID:-}${AWS_SECRET_ACCESS_KEY:-}${AWS_SESSION_TOKEN:-}${AWS_CONTAINER_CREDENTIALS_RELATIVE_URI:-}${AWS_CONTAINER_CREDENTIALS_FULL_URI:-}${AWS_WEB_IDENTITY_TOKEN_FILE:-}" ]; then
  echo 'Unexpected task AWS credential source' >&2
  exit 1
fi
printf '%s\n' "$BROKER_SERVER_CA" > "$REPORTS_RENEWAL_SERVER_CA"
printf '%s\n' "$BROKER_RENEWAL_CA" > "$REPORTS_RENEWAL_ISSUER_CA"
export REPORTS_STORAGE_BROKER_STORE_PASSWORD="$BROKER_STORE_PASSWORD"
unset BROKER_STORE_PASSWORD BROKER_SERVER_CA BROKER_RENEWAL_CA
for retry in $(seq 1 90); do
  if [ -s "$REPORTS_STORAGE_BROKER_IDENTITY" ]; then
    exec python /opt/renewal/renew_task_identity.py --watch
  fi
  sleep 2
done
exit 1
