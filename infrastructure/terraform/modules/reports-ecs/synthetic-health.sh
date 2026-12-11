cat > /tmp/hm36-health <<'EOF'
#!/bin/sh
set -e
IFS= read -r request
while IFS= read -r header; do
    [ "$header" = "$(printf '\r')" ] && break
done
case "$request" in
    "GET /health HTTP/"*) status="200 OK" ;;
    *) status="404 Not Found" ;;
esac
printf 'HTTP/1.1 %s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n' "$status"
EOF
chmod 700 /tmp/hm36-health
printf '%s\n' HM36_SYNTHETIC_HEALTH_START
exec busybox nc -lk -p 8080 -e /tmp/hm36-health
