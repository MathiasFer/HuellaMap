umask 077
if [ -n "${AWS_ACCESS_KEY_ID:-}${AWS_SECRET_ACCESS_KEY:-}${AWS_SESSION_TOKEN:-}${AWS_CONTAINER_CREDENTIALS_RELATIVE_URI:-}${AWS_CONTAINER_CREDENTIALS_FULL_URI:-}${AWS_WEB_IDENTITY_TOKEN_FILE:-}" ]; then
  echo 'Unexpected task AWS credential source' >&2
  exit 1
fi
wget -q -O /tmp/reports-rds.pem https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem
printf '%s  %s\n' "$REPORTS_RDS_CA_SHA256" /tmp/reports-rds.pem | sha256sum -c - >/dev/null
printf '%s\n' "$BROKER_SERVER_CA" > /tmp/reports-broker-ca.pem
export REPORTS_STORAGE_BROKER_STORE_PASSWORD="$BROKER_STORE_PASSWORD"
keytool -importcert -noprompt -alias storage-broker -file /tmp/reports-broker-ca.pem -keystore "$REPORTS_STORAGE_BROKER_TRUST" -storepass:env BROKER_STORE_PASSWORD >/dev/null
printf '%s' "$BROKER_CLIENT_P12" | base64 -d > "$REPORTS_STORAGE_BROKER_IDENTITY.pending"
test -s "$REPORTS_STORAGE_BROKER_IDENTITY.pending"
mv -f "$REPORTS_STORAGE_BROKER_IDENTITY.pending" "$REPORTS_STORAGE_BROKER_IDENTITY"
unset BROKER_CLIENT_P12 BROKER_SERVER_CA BROKER_STORE_PASSWORD
exec java -jar /app/reports-service.jar
