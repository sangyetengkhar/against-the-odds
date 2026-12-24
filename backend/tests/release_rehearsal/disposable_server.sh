#!/bin/bash
# A disposable PostgreSQL server for the release rehearsal: TLS only, synthetic credentials.
#
#   disposable_server.sh start <empty-or-existing-dir> [port]   (default port 5434)
#   disposable_server.sh stop  <dir>
#
# `start` creates, in <dir>: a throwaway certificate authority and a server certificate for the
# name "localhost" only (so connecting by 127.0.0.1 must fail hostname verification), a new
# PostgreSQL cluster that accepts TCP connections on loopback with TLS and SCRAM passwords only,
# a non-superuser owner role like Neon's (LOGIN CREATEDB CREATEROLE) and a database owned by it.
# Random passwords go into <dir>/rehearsal.env (mode 600) and are never printed.
#
# It never touches the project's PostgreSQL servers (ports 5432 and 5433), their roles or
# configuration: everything lives in <dir> and is removed by deleting it after `stop`.
set -euo pipefail

PG_BIN="${PG_BIN:-/opt/homebrew/opt/postgresql@18/bin}"
# On macOS the postmaster refuses to start without a valid locale in its environment.
export LC_ALL="${LC_ALL:-C}"
command="${1:?usage: disposable_server.sh start|stop <dir> [port]}"
dir="${2:?usage: disposable_server.sh start|stop <dir> [port]}"
port="${3:-5434}"

case "$port" in
  5432|5433) echo "Refusing port $port: it belongs to an existing PostgreSQL server." >&2; exit 1 ;;
esac

if [ "$command" = "stop" ]; then
  "$PG_BIN/pg_ctl" -D "$dir/data" -m fast stop
  exit 0
fi
[ "$command" = "start" ] || { echo "unknown command $command" >&2; exit 1; }

mkdir -p "$dir"
dir="$(cd "$dir" && pwd)"
umask 077

if [ ! -d "$dir/data" ]; then
  # Certificates: a CA, and a server certificate valid only for the DNS name localhost.
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-384 -nodes -days 7 \
    -subj "/CN=Against the Odds rehearsal CA" -keyout "$dir/ca.key" -out "$dir/ca.crt" 2>/dev/null
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-384 -nodes -subj "/CN=localhost" \
    -keyout "$dir/server.key" -out "$dir/server.csr" 2>/dev/null
  printf 'subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n' > "$dir/server.ext"
  openssl x509 -req -in "$dir/server.csr" -CA "$dir/ca.crt" -CAkey "$dir/ca.key" -CAcreateserial \
    -days 7 -extfile "$dir/server.ext" -out "$dir/server.crt" 2>/dev/null

  admin_password="$(openssl rand -hex 24)"
  owner_password="$(openssl rand -hex 24)"
  printf '%s\n' "$admin_password" > "$dir/admin.pw"
  "$PG_BIN/initdb" -D "$dir/data" -U rehearsal_admin --auth=scram-sha-256 --pwfile="$dir/admin.pw" \
    --encoding=UTF8 --locale=C >/dev/null

  cat >> "$dir/data/postgresql.conf" <<EOF
port = $port
listen_addresses = 'localhost'
unix_socket_directories = '$dir'
ssl = on
ssl_cert_file = '$dir/server.crt'
ssl_key_file = '$dir/server.key'
ssl_min_protocol_version = 'TLSv1.2'
EOF
  # TCP on loopback only, TLS only, passwords only. The Unix socket (inside $dir) is for setup.
  cat > "$dir/data/pg_hba.conf" <<EOF
local     all  rehearsal_admin                scram-sha-256
hostssl   all  all              127.0.0.1/32  scram-sha-256
hostssl   all  all              ::1/128       scram-sha-256
EOF
  "$PG_BIN/pg_ctl" -D "$dir/data" -l "$dir/server.log" -w start >/dev/null
  PGPASSWORD="$admin_password" "$PG_BIN/psql" -X -q -v ON_ERROR_STOP=1 -h "$dir" -p "$port" \
    -U rehearsal_admin -d postgres <<EOF
CREATE ROLE rehearsal_owner LOGIN CREATEDB CREATEROLE NOSUPERUSER PASSWORD '$owner_password';
CREATE DATABASE rehearsal OWNER rehearsal_owner;
EOF
  {
    echo "REHEARSAL_PORT=$port"
    echo "REHEARSAL_CA=$dir/ca.crt"
    echo "REHEARSAL_ADMIN_URL=postgresql://rehearsal_admin:$admin_password@localhost:$port/postgres?sslmode=verify-full&sslrootcert=$dir/ca.crt"
    echo "REHEARSAL_DATABASE_URL=postgresql://rehearsal_owner:$owner_password@localhost:$port/rehearsal?sslmode=verify-full&sslrootcert=$dir/ca.crt"
  } > "$dir/rehearsal.env"
  rm -f "$dir/admin.pw" "$dir/server.csr"
else
  "$PG_BIN/pg_ctl" -D "$dir/data" -l "$dir/server.log" -w start >/dev/null
fi
echo "Disposable server running on localhost:$port (TLS only). Settings: $dir/rehearsal.env"
