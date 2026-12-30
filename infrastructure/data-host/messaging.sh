# Part of data-host.sh, only with MESSAGING=1 (HM-68). RabbitMQ with the topology of HM-53, MongoDB for Enrichment and
# temporary S3 credentials. No task has an AWS role, so this host gives each service a session limited to its prefix.
QUEUE_SERVICES=(scraper enrichment deduplication reports organization)

# The passwords are created here and stay in the data volume, like the CA. The services get them through SSM.
stored() {
  local file="$DATA_DIR/passwords/$1"
  mkdir -p "$DATA_DIR/passwords"
  [[ -s "$file" ]] || openssl rand -hex 24 > "$file"
  cat "$file"
}

messaging_files() {
  local server="extendedKeyUsage=serverAuth
subjectAltName=IP:$PRIVATE_IP,DNS:localhost" name
  for name in rabbitmq mongodb; do issue "$name" "$name" "$server"; done
  cat "$TLS/mongodb/server.key" "$TLS/mongodb/server.pem" > "$TLS/mongodb/mongo.pem"
  # Users of the two images.
  chown -R 100:101 "$TLS/rabbitmq"; chown -R 999:999 "$TLS/mongodb"
  install -d -o 100 -g 101 -m 750 "$DATA_DIR/rabbitmq"
  install -d -o 999 -g 999 -m 750 "$DATA_DIR/mongodb"
  install -d -g 101 -m 750 "$RUNTIME/storage"
  chmod 644 "$ROOT/rabbitmq.conf" "$ROOT/storage.conf"
}

rabbit() { docker exec -i huellamap-rabbitmq rabbitmqctl -q "$@"; }

messaging() {
  local name password users read write space="$ENVIRONMENT"
  python3 "$ROOT/topology.py" --namespace "$space" | rabbit import_definitions --format json >/dev/null
  users="$(rabbit list_users --no-table-headers | cut -f1)"
  for name in "${QUEUE_SERVICES[@]}"; do
    password="$(stored "rabbitmq-$name")"
    if grep -qx "$name" <<<"$users"; then rabbit change_password "$name" <<<"$password" >/dev/null
    else rabbit add_user "$name" <<<"$password" >/dev/null; fi
    # Each service reads only its work queue. Nobody can create or delete anything.
    read="^$space\\.$name\\.work\$"; write="^$space\\.(work|delay|dead)\$"
    case "$name" in
      scraper) read='^$'; write="^$space\\.work\$" ;;
      organization) write="^$space\\.work\$" ;;
      reports) write="^$space\\.(delay|dead)\$" ;;
    esac
    rabbit set_permissions "$name" '^$' "$write" "$read" >/dev/null
    printf 'amqps://%s:%s@%s:5671' "$name" "$password" "$PRIVATE_IP" > "$RUNTIME/url"
    publish "rabbitmq/$name/url" SecureString "$RUNTIME/url"
  done
  if grep -qx guest <<<"$users"; then rabbit delete_user guest >/dev/null; fi

  password="$(stored mongodb-enrichment)"
  mongo <<JS >/dev/null || fail "MongoDB users"
const admin = db.getSiblingDB("admin"), data = db.getSiblingDB("enrichment"), root = "$(stored mongodb-root)", password = "$password";
// Without users MongoDB accepts the first one from its own container. After that, only with the password.
if (!admin.runCommand({usersInfo: 1}).ok || !admin.auth("root", root)) { admin.createUser({user: "root", pwd: root, roles: ["root"]}); admin.auth("root", root); }
const roles = [{role: "readWrite", db: "enrichment"}];
if (data.getUser("enrichment")) data.updateUser("enrichment", {pwd: password, roles}); else data.createUser({user: "enrichment", pwd: password, roles});
JS
  # The task writes the CA in this path.
  printf 'mongodb://enrichment:%s@%s:27017/enrichment?authSource=enrichment&tls=true&tlsCAFile=/tmp/data-ca.pem' "$password" "$PRIVATE_IP" > "$RUNTIME/url"
  publish mongodb/enrichment/url SecureString "$RUNTIME/url"
  rm -f "$RUNTIME/url"
  storage_credentials
}
mongo() { docker exec -i huellamap-mongodb mongosh --quiet --norc --host localhost --tls --tlsCAFile /tls/ca.pem --file /dev/stdin; }

# storage_policy <prefixes separated by commas> <actions separated by commas>
storage_policy() {
  local bucket="arn:aws:s3:::$STORAGE_BUCKET" prefix objects="" folders="" actions
  for prefix in ${1//,/ }; do objects+=",\"$bucket/$prefix/*\""; folders+=",\"$prefix/*\""; done
  actions="\"s3:${2//,/\",\"s3:}\""
  # Listing is what makes S3 answer "not found" instead of "denied" for a file that does not exist.
  printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":[%s],"Resource":[%s]},{"Effect":"Allow","Action":"s3:ListBucket","Resource":"%s","Condition":{"StringLike":{"s3:prefix":[%s]}}}]}' \
    "$actions" "${objects#,}" "$bucket" "${folders#,}"
}

# A timer repeats it. The sessions last one hour, the maximum for a role that assumes a role.
storage_credentials() {
  local row name failed=0 file
  for row in "scraper raw-posts PutObject" "enrichment raw-posts GetObject" "deduplication raw-posts GetObject" \
             "organization batches,exports GetObject,PutObject,DeleteObject"; do
    read -r name prefixes actions <<<"$row"
    file="$RUNTIME/storage/$name.json"
    if aws sts assume-role --region "$AWS_REGION" --role-arn "$STORAGE_ROLE_ARN" --role-session-name "$PROJECT-$ENVIRONMENT-$name" \
        --duration-seconds 3600 --policy "$(storage_policy "$prefixes" "$actions")" --output json \
        --query 'Credentials.{AccessKeyId:AccessKeyId,SecretAccessKey:SecretAccessKey,Token:SessionToken,Expiration:Expiration}' \
        | sed 's/+00:00"/Z"/' > "$file.next" && [[ -s "$file.next" ]]; then
      chgrp 101 "$file.next"; chmod 640 "$file.next"; mv -f "$file.next" "$file"
    else rm -f "$file.next"; echo "ERROR: no storage credentials for $name" >&2; failed=1; fi
  done
  return "$failed"
}

verify_messaging() {
  local name out space="$ENVIRONMENT"
  expect_text() { grep -qE "$2" <<<"$out" || fail "$1"; echo "PASS $1"; }
  out="$(rabbit list_queues --no-table-headers name type)"; expect_text "the work queues exist" "^$space\\.enrichment\\.work[[:space:]]+quorum"
  out="$(rabbit list_users --no-table-headers)"; if grep -q '^guest' <<<"$out"; then fail "guest exists"; fi
  out="$(rabbit list_permissions --no-table-headers)"; expect_text "the scraper only publishes" "^scraper[[:space:]]+\\^\\\$[[:space:]]+\\^$space\\\\\\.work\\\$[[:space:]]+\\^\\\$"
  out="$(docker exec huellamap-mongodb mongosh --quiet --norc --host localhost --tls --tlsCAFile /tls/ca.pem --eval 'try { db.getSiblingDB("enrichment").posts.countDocuments() } catch (e) { print(e.codeName) }' 2>&1)"
  expect_text "MongoDB refuses a client without a password" 'Unauthorized'
  request() { curl -sS -o /dev/null -w '%{http_code}' --cacert "$TLS/ca.pem" "$@" "https://$PRIVATE_IP:8443/storage-credentials"; }
  out="$(request)"; expect_text "storage credentials need a certificate" '^403$'
  out="$(request --cert "$TLS/clients/map/server.pem" --key "$TLS/clients/map/server.key")"; expect_text "a service without files gets no storage credentials" '^403$'
  for name in scraper enrichment deduplication organization; do
    out="$(request --cert "$TLS/clients/$name/server.pem" --key "$TLS/clients/$name/server.key")"; expect_text "$name gets its own storage credentials" '^200$'
  done
}
