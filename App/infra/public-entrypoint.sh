#!/bin/sh
set -eu
umask 077

source_dir="${PROJECT_SNOW_HOST_SECRETS:-/run/host-secrets}"
runtime_dir="${PROJECT_SNOW_RUNTIME_SECRETS:-/run/project-snow-secrets}"

install -o snow -g snow -m 0700 -d "$runtime_dir"

for name in \
  public_database_url \
  api_database_password \
  turnstile_secret \
  public_credential_key \
  public_state_hmac_key \
  public_state_hmac_previous_key \
  public_ip_hmac_key \
  public_qq_key \
  public_admin_token \
  feedback_mailer_database_password \
  feedback_smtp_password \
  neo4j_password \
  qdrant_api_key
do
  source_file="$source_dir/$name"
  if [ -e "$source_file" ]; then
    if [ ! -f "$source_file" ]; then
      echo "Configured secret source is not a regular file: $name" >&2
      exit 78
    fi
    install -o snow -g snow -m 0400 "$source_file" "$runtime_dir/$name"
  fi
done

# Account keys come from a folder of their own, mounted only by the API and the mail worker.
account_keys="$source_dir/accounts/public_account_keys"
if [ -e "$account_keys" ]; then
  if [ ! -f "$account_keys" ]; then
    echo 'Configured secret source is not a regular file: public_account_keys' >&2
    exit 78
  fi
  install -o snow -g snow -m 0400 "$account_keys" "$runtime_dir/public_account_keys"
fi

exec gosu snow "$@"
