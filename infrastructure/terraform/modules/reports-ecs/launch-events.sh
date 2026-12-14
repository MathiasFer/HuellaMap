# Added before launch-intermediary.sh only when n8n is enabled: Java must trust the private CA of the webhook proxy.
cp "$JAVA_HOME/lib/security/cacerts" /tmp/reports-trust
chmod 600 /tmp/reports-trust
printf '%s\n' "$N8N_WEBHOOK_CA" > /tmp/n8n-ca.pem
keytool -importcert -noprompt -alias n8n-webhook -file /tmp/n8n-ca.pem -keystore /tmp/reports-trust -storepass changeit >/dev/null 2>&1
export JAVA_TOOL_OPTIONS="${JAVA_TOOL_OPTIONS:-} -Djavax.net.ssl.trustStore=/tmp/reports-trust"
unset N8N_WEBHOOK_CA
