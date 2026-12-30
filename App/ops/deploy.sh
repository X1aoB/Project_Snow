#!/bin/sh
set -eu
umask 077

# Stage a release in the inactive colour. This command deliberately never
# recreates Caddy, either edge ingress, or changes the active-colour marker. Traffic
# is promoted only by ops/promote.sh after private acceptance.
colour="${1:?blue or green required}"
sha="${2:?main SHA required}"
freeze=/srv/project-snow/releases/forward-freeze-2.0.0
if [ -e "$freeze" ] || [ -L "$freeze" ]; then
  echo '2.0.0 is frozen. Forward staging is on hold.' >&2
  exit 78
fi
case "$colour" in blue|green) ;; *) exit 64 ;; esac
: "${PUBLIC_API_IMAGE:?immutable image digest required}"
: "${EMBEDDING_IMAGE:?embedding image required}"

is_immutable_image() {
  printf '%s\n' "$1" | grep -Eq '^[^[:space:]@]+@sha256:[0-9a-f]{64}$'
}
if ! is_immutable_image "$PUBLIC_API_IMAGE" || ! is_immutable_image "$EMBEDDING_IMAGE"; then
  echo 'Immutable image digests are required.' >&2
  exit 65
fi

static_env="${PROJECT_SNOW_IMAGE_ENV:-/etc/project-snow/images.env}"
public_env_source="${PROJECT_SNOW_PUBLIC_ENV:-/etc/project-snow/public.env}"
public_env_root="/srv/project-snow/runtime"
current_env="${PROJECT_SNOW_COMPOSE_ENV:-/srv/project-snow/runtime/compose.env}"
release_manifest="${PROJECT_SNOW_RELEASE_MANIFEST:-}"
release_attempt_nonce="${PROJECT_SNOW_RELEASE_ATTEMPT_NONCE:-}"
current_marker="/srv/project-snow/releases/current"
current_manifest="/srv/project-snow/releases/current-manifest.json"
active_file="/srv/project-snow/releases/active-colour"
colour_env_root="/srv/project-snow/runtime/colours"
colour_release_root="/srv/project-snow/releases/colours"
configuration_release_root="/srv/project-snow/releases/configurations"
colour_env="$colour_env_root/$colour.compose.env"
colour_manifest="$colour_release_root/$colour-manifest.json"
colour_marker="$colour_release_root/$colour"
colour_receipt="$colour_release_root/$colour-stage-receipt"
colour_config_binding="$colour_release_root/$colour-config.json"
release_runner_path=/usr/local/sbin/project-snow-release
release_sudoers_path=/etc/sudoers.d/project-snow-release
legacy_release_controller_sha=c4796bbdda5557666afaaeb708ed34864456acc2
runner_upgrade_new=""
runner_upgrade_backup=""
runner_upgrade_previous_sha256=""
runner_upgrade_target_sha256=""
runner_upgrade_marker_identity=""
runner_upgrade_marker_synced=0
runner_upgrade_receipt_identity=""
runner_upgrade_receipt_synced=0
runner_upgrade_installed=0
runner_upgrade_committed=0
stage_publication_recovery_failed=0

base_configuration_paths="compose.prod.yml
infra/Caddyfile
infra/egress-squid.conf
infra/neo4j-entrypoint.sh
infra/postgres/postgresql.conf
infra/public-api.Dockerfile
requirements-public.txt"
legacy_direct_origin_configuration_paths="infra/OriginEdge.Caddyfile
scripts/cloudflare_origin_firewall.py
ops/project-snow-origin-firewall.service
ops/project-snow-origin-firewall.timer"
direct_origin_configuration_paths="infra/OriginEdge.Caddyfile
config/origin-edge/origin-cert.pem
config/origin-edge/aop-ca.pem
scripts/install_origin_tls.py
scripts/cloudflare_origin_firewall.py
ops/project-snow-origin-firewall.service
ops/project-snow-origin-firewall.timer"
configuration_paths="$base_configuration_paths
$direct_origin_configuration_paths"

deploy_processes_lack_docker_socket_group() {
  [ -S /var/run/docker.sock ] || return 1
  deploy_uid="$(id -u deploy 2>/dev/null)" || return 1
  docker_socket_gid="$(stat -Lc %g /var/run/docker.sock 2>/dev/null)" || return 1
  for process_status in /proc/[0-9]*/status; do
    [ -r "$process_status" ] || continue
    process_uid="$(sed -n 's/^Uid:[[:space:]]*\([0-9][0-9]*\).*/\1/p' "$process_status" 2>/dev/null || true)"
    [ "$process_uid" = "$deploy_uid" ] || continue
    if sed -n 's/^Groups:[[:space:]]*//p' "$process_status" 2>/dev/null |
       tr ' ' '\n' | grep -Fxq "$docker_socket_gid"; then
      return 1
    fi
  done
}

fsync_release_path() {
  python3 - "$1" <<'PY'
import os
import sys

path = sys.argv[1]
flags = os.O_RDONLY
if os.path.isdir(path):
    flags |= getattr(os, "O_DIRECTORY", 0)
descriptor = os.open(path, flags)
try:
    os.fsync(descriptor)
finally:
    os.close(descriptor)
PY
}

validate_release_control_contract() {
  release_repository="$(git rev-parse --show-toplevel 2>/dev/null)" || {
    echo 'The exact release repository could not be resolved.' >&2
    return 1
  }
  [ "$release_repository" = /srv/project-snow/repo ] &&
    [ "$(git -C "$release_repository" rev-parse HEAD 2>/dev/null)" = "$sha" ] &&
    [ "$(pwd -P)" = "$(CDPATH= cd -- "$release_repository/App" && pwd -P)" ] || {
      echo 'Runner self-upgrade is not executing from the exact root-controlled target checkout.' >&2
      return 1
    }
  release_control_count="$(jq -r '.release_control_sha256 | if type == "object" then length else 0 end' "$release_manifest")" || return 1
  [ "$release_control_count" -eq 2 ] || {
    echo 'Release manifest has an unexpected release-control binding.' >&2
    return 1
  }
  for release_control_spec in \
    "ops/project-snow-release|100755" \
    "ops/project-snow-release.sudoers|100644"; do
    release_control_path="${release_control_spec%%|*}"
    release_control_mode="${release_control_spec#*|}"
    expected_release_control_sha="$(jq -r --arg path "$release_control_path" '.release_control_sha256[$path] // empty' "$release_manifest")" || return 1
    printf '%s\n' "$expected_release_control_sha" | grep -Eq '^[0-9a-f]{64}$' || {
      echo "Release manifest has no valid release-control hash for $release_control_path." >&2
      return 1
    }
    release_control_tree_entry="$(git -C "$release_repository" ls-tree "$sha" -- "App/$release_control_path")" || return 1
    set -- $release_control_tree_entry
    [ "$#" -eq 4 ] && [ "$1" = "$release_control_mode" ] && [ "$2" = blob ] &&
      [ "$4" = "App/$release_control_path" ] || {
        echo "Release-control Git object has an unsafe mode, type or path: $release_control_path" >&2
        return 1
      }
    git -C "$release_repository" cat-file -e "$sha:App/$release_control_path" 2>/dev/null || return 1
    exact_blob_sha="$(git -C "$release_repository" cat-file blob "$sha:App/$release_control_path" | sha256sum | awk '{print $1}')" || return 1
    worktree_sha="$(sha256sum "$release_repository/App/$release_control_path" | awk '{print $1}')" || return 1
    [ "$exact_blob_sha" = "$expected_release_control_sha" ] &&
      [ "$worktree_sha" = "$expected_release_control_sha" ] || {
        echo "Release-control file does not match the exact target Git blob: $release_control_path" >&2
        return 1
      }
  done
  [ -f "$release_runner_path" ] && [ ! -L "$release_runner_path" ] &&
    [ "$(stat -c %u:%g:%a:%h "$release_runner_path")" = 0:0:755:1 ] || {
      echo 'Installed release runner must be a root-owned mode-0755 single regular file.' >&2
      return 1
    }
  installed_runner_sha="$(sha256sum "$release_runner_path" | awk '{print $1}')" || return 1
  target_runner_sha="$(jq -r '.release_control_sha256["ops/project-snow-release"]' "$release_manifest")" || return 1
  predecessor_controller_sha="${PROJECT_SNOW_RELEASE_PREVIOUS_CONTROLLER_SHA:-}"
  predecessor_runner_sha="${PROJECT_SNOW_RELEASE_PREVIOUS_RUNNER_SHA256:-}"
  if [ "$installed_runner_sha" = "$target_runner_sha" ]; then
    : # Exact-target retry after an abrupt interruption needs no predecessor.
  elif [ -z "$predecessor_controller_sha$predecessor_runner_sha" ]; then
    # The production c479 runner predates the predecessor handoff below.  It is
    # the sole compatibility source allowed to bootstrap this bounded upgrade.
    git -C "$release_repository" cat-file -e "$legacy_release_controller_sha^{commit}" 2>/dev/null &&
      git -C "$release_repository" merge-base --is-ancestor \
        "$legacy_release_controller_sha" refs/remotes/origin/main || {
          echo 'Legacy release-runner compatibility commit is not on pinned origin/main.' >&2
          return 1
        }
    legacy_runner_sha="$(git -C "$release_repository" cat-file blob \
      "$legacy_release_controller_sha:App/ops/project-snow-release" | sha256sum | awk '{print $1}')" || return 1
    [ "$installed_runner_sha" = "$legacy_runner_sha" ] || {
      echo 'Installed release runner is neither the declared predecessor nor the exact c479 compatibility runner.' >&2
      return 1
    }
  else
    printf '%s\n' "$predecessor_controller_sha" | grep -Eq '^[0-9a-f]{40}$' &&
      printf '%s\n' "$predecessor_runner_sha" | grep -Eq '^[0-9a-f]{64}$' || {
        echo 'Release-runner predecessor handoff is incomplete or malformed.' >&2
        return 1
      }
    git -C "$release_repository" cat-file -e "$predecessor_controller_sha^{commit}" 2>/dev/null &&
      git -C "$release_repository" merge-base --is-ancestor \
        "$predecessor_controller_sha" refs/remotes/origin/main || {
          echo 'Release-runner predecessor is not on pinned origin/main.' >&2
          return 1
        }
    exact_predecessor_runner_sha="$(git -C "$release_repository" cat-file blob \
      "$predecessor_controller_sha:App/ops/project-snow-release" | sha256sum | awk '{print $1}')" || return 1
    [ "$predecessor_runner_sha" = "$exact_predecessor_runner_sha" ] &&
      [ "$installed_runner_sha" = "$predecessor_runner_sha" ] || {
        echo 'Installed release runner does not match the exact declared predecessor Git blob.' >&2
        return 1
      }
  fi
  expected_sudoers_sha="$(jq -r '.release_control_sha256["ops/project-snow-release.sudoers"]' "$release_manifest")" || return 1
  [ -f "$release_sudoers_path" ] && [ ! -L "$release_sudoers_path" ] &&
    [ "$(stat -c %u:%g:%a:%h "$release_sudoers_path")" = 0:0:440:1 ] &&
    [ "$(sha256sum "$release_sudoers_path" | awk '{print $1}')" = "$expected_sudoers_sha" ] &&
    visudo -cf "$release_sudoers_path" >/dev/null || {
      echo 'Installed runner sudoers contract differs from the exact target and will not be modified by stage.' >&2
      return 1
    }
  deploy_processes_lack_docker_socket_group || {
    echo 'A deploy-owned process still carries the Docker socket group; close every pre-migration session.' >&2
    return 1
  }
}

verify_installed_release_runner() {
  expected_runner_sha="$1"
  [ -f "$release_runner_path" ] && [ ! -L "$release_runner_path" ] &&
    [ "$(stat -c %u:%g:%a:%h "$release_runner_path")" = 0:0:755:1 ] &&
    [ "$(sha256sum "$release_runner_path" | awk '{print $1}')" = "$expected_runner_sha" ]
}

verify_new_release_runner_status() {
  expected_runner_sha="$1"
  runner_status="$($release_runner_path status)" || {
    echo 'The atomically installed release runner could not execute status.' >&2
    return 1
  }
  printf '%s\n' "$runner_status" | jq -e \
    --arg sha "$sha" --arg runner_sha "$expected_runner_sha" '
      .controller_sha == $sha and
      .release_runner_sha256 == $runner_sha and
      .runner_controller_binding == true and
      .deploy_has_docker_group == false and
      .deploy_can_access_docker == false and
      .deploy_process_has_docker_socket_group == false and
      .ufw_active == true and
      .fail2ban_active == true and
      .sshd_hardened == true and
      .host_safety_preflight == true
    ' >/dev/null || {
      echo 'The new release runner did not activate its complete mutating preflight.' >&2
      return 1
    }
}

install_verified_release_runner() {
  validate_release_control_contract || return 1
  expected_runner_sha="$(jq -r '.release_control_sha256["ops/project-snow-release"]' "$release_manifest")" || return 1
  printf '%s\n' "$expected_runner_sha" | grep -Eq '^[0-9a-f]{64}$' || return 1
  runner_upgrade_target_sha256="$expected_runner_sha"
  expected_runner_blob="$(git -C "$release_repository" rev-parse "$sha:App/ops/project-snow-release")" || return 1
  runner_upgrade_new="$(mktemp /usr/local/sbin/.project-snow-release.new.XXXXXX)" || return 1
  git -C "$release_repository" cat-file blob "$sha:App/ops/project-snow-release" > "$runner_upgrade_new" || return 1
  chown root:root "$runner_upgrade_new" || return 1
  chmod 0755 "$runner_upgrade_new" || return 1
  /bin/sh -n "$runner_upgrade_new" || {
    echo 'The exact target release runner failed shell syntax validation.' >&2
    return 1
  }
  prepared_runner_sha="$(sha256sum "$runner_upgrade_new" | awk '{print $1}')" || return 1
  prepared_runner_blob="$(git -C "$release_repository" hash-object "$runner_upgrade_new")" || return 1
  [ "$prepared_runner_sha" = "$expected_runner_sha" ] &&
    [ "$prepared_runner_blob" = "$expected_runner_blob" ] || {
      echo 'Prepared release runner does not match the exact target Git blob and manifest.' >&2
      return 1
    }
  prepared_runner_metadata="$(stat -c %u:%g:%a:%h "$runner_upgrade_new")" || return 1
  [ "$prepared_runner_metadata" = 0:0:755:1 ] || return 1
  fsync_release_path "$runner_upgrade_new" || return 1
  if verify_installed_release_runner "$expected_runner_sha"; then
    rm -f -- "$runner_upgrade_new" || return 1
    runner_upgrade_new=""
    verify_new_release_runner_status "$expected_runner_sha" || return 1
    return 0
  fi
  runner_upgrade_previous_sha256="$(sha256sum "$release_runner_path" | awk '{print $1}')" || return 1
  printf '%s\n' "$runner_upgrade_previous_sha256" | grep -Eq '^[0-9a-f]{64}$' || return 1
  runner_upgrade_backup="$(mktemp /usr/local/sbin/.project-snow-release.rollback.XXXXXX)" || return 1
  install -o root -g root -m 0755 "$release_runner_path" "$runner_upgrade_backup" || return 1
  backup_runner_sha="$(sha256sum "$runner_upgrade_backup" | awk '{print $1}')" || return 1
  [ "$backup_runner_sha" = "$runner_upgrade_previous_sha256" ] || {
      echo 'Could not create an exact rollback copy of the installed release runner.' >&2
      return 1
    }
  backup_runner_metadata="$(stat -c %u:%g:%a:%h "$runner_upgrade_backup")" || return 1
  [ "$backup_runner_metadata" = 0:0:755:1 ] || return 1
  fsync_release_path "$runner_upgrade_backup" || return 1
  runner_upgrade_installed=1
  mv -f -- "$runner_upgrade_new" "$release_runner_path" || return 1
  runner_upgrade_new=""
  fsync_release_path /usr/local/sbin || return 1
  verify_installed_release_runner "$expected_runner_sha" || {
    echo 'Atomic release runner installation failed its ownership or digest check.' >&2
    return 1
  }
  verify_new_release_runner_status "$expected_runner_sha" || return 1
  return 0
}

restore_release_runner_if_pending() {
  [ "$runner_upgrade_installed" -eq 1 ] && [ "$runner_upgrade_committed" -ne 1 ] || return 0
  [ -n "$runner_upgrade_backup" ] && [ -f "$runner_upgrade_backup" ] &&
    [ ! -L "$runner_upgrade_backup" ] &&
    [ "$(stat -c %u:%g:%a:%h "$runner_upgrade_backup")" = 0:0:755:1 ] &&
    [ "$(sha256sum "$runner_upgrade_backup" | awk '{print $1}')" = "$runner_upgrade_previous_sha256" ] || {
      echo 'CRITICAL: staged runner rollback copy is missing or invalid.' >&2
      return 1
    }
  mv -f -- "$runner_upgrade_backup" "$release_runner_path" || return 1
  runner_upgrade_backup=""
  fsync_release_path /usr/local/sbin || return 1
  [ "$(stat -c %u:%g:%a:%h "$release_runner_path")" = 0:0:755:1 ] &&
    [ "$(sha256sum "$release_runner_path" | awk '{print $1}')" = "$runner_upgrade_previous_sha256" ] || {
      echo 'CRITICAL: previous release runner could not be restored exactly.' >&2
      return 1
    }
  runner_upgrade_installed=0
}

release_receipt_matches_attempt() {
  [ -n "$release_attempt_nonce" ] || return 0
  [ "$runner_upgrade_receipt_synced" -eq 1 ] &&
    [ -n "$runner_upgrade_receipt_identity" ] &&
    [ -f "$colour_receipt" ] && [ ! -L "$colour_receipt" ] &&
    [ "$(stat -c %u:%g:%a:%h "$colour_receipt" 2>/dev/null || true)" = 0:0:600:1 ] &&
    [ "$(stat -c %d:%i "$colour_receipt" 2>/dev/null || true)" = "$runner_upgrade_receipt_identity" ] &&
    [ "$(wc -l < "$colour_receipt")" -eq 1 ] || return 1
  receipt_extra=""
  read -r receipt_schema receipt_nonce receipt_colour receipt_sha \
    receipt_public receipt_embedding receipt_extra < "$colour_receipt" || return 1
  [ "$receipt_schema" = project-snow-stage-receipt-1 ] &&
    [ "$receipt_nonce" = "$release_attempt_nonce" ] &&
    [ "$receipt_colour" = "$colour" ] && [ "$receipt_sha" = "$sha" ] &&
    [ "$receipt_public" = "$PUBLIC_API_IMAGE" ] &&
    [ "$receipt_embedding" = "$EMBEDDING_IMAGE" ] && [ -z "$receipt_extra" ]
}

release_runner_commit_is_durable() {
  [ -n "$runner_upgrade_target_sha256" ] &&
    [ -n "$runner_upgrade_marker_identity" ] &&
    [ "$runner_upgrade_marker_synced" -eq 1 ] &&
    verify_installed_release_runner "$runner_upgrade_target_sha256" &&
    [ -f "$colour_marker" ] && [ ! -L "$colour_marker" ] &&
    [ "$(stat -c %u:%g:%a:%h "$colour_marker" 2>/dev/null || true)" = 0:0:600:1 ] &&
    [ "$(stat -c %d:%i "$colour_marker" 2>/dev/null || true)" = "$runner_upgrade_marker_identity" ] &&
    [ "$(wc -l < "$colour_marker")" -eq 1 ] || return 1
  durable_extra=""
  read -r durable_colour durable_sha durable_public durable_embedding durable_extra < "$colour_marker" || return 1
  [ "$durable_colour" = "$colour" ] && [ "$durable_sha" = "$sha" ] &&
    [ "$durable_public" = "$PUBLIC_API_IMAGE" ] &&
    [ "$durable_embedding" = "$EMBEDDING_IMAGE" ] && [ -z "$durable_extra" ] &&
    release_receipt_matches_attempt
}

restore_stage_signal_traps() {
  trap 'exit 129' HUP || return 1
  trap 'exit 130' INT || return 1
  trap 'exit 131' QUIT || return 1
  trap 'exit 143' TERM || return 1
  trap 'exit 141' PIPE || return 1
}

rollback_visible_stage_publication() {
  stage_rollback_ok=1
  if [ "$receipt_published" -eq 1 ]; then
    if [ -n "$previous_colour_receipt_backup" ]; then
      mv -f -- "$previous_colour_receipt_backup" "$colour_receipt" || stage_rollback_ok=0
      [ "$stage_rollback_ok" -ne 1 ] || previous_colour_receipt_backup=""
    else
      rm -f -- "$colour_receipt" || stage_rollback_ok=0
    fi
  fi
  if [ -n "$previous_colour_marker_backup" ]; then
    mv -f -- "$previous_colour_marker_backup" "$colour_marker" || stage_rollback_ok=0
    [ "$stage_rollback_ok" -ne 1 ] || previous_colour_marker_backup=""
  else
    rm -f -- "$colour_marker" || stage_rollback_ok=0
  fi
  if [ "$stage_rollback_ok" -eq 1 ]; then
    fsync_release_path "$colour_release_root" || stage_rollback_ok=0
  fi
  if [ "$stage_rollback_ok" -ne 1 ]; then
    stage_publication_recovery_failed=1
    return 1
  fi
  return 0
}

commit_colour_marker() {
  # No catchable signal may land between the marker-directory fsync and the two
  # in-memory commit flags.  If the fsync fails, put back the prior visible
  # marker (or remove a first-stage marker), fsync that rollback, and fail
  # without ever declaring the runner transaction committed.
  trap '' HUP INT QUIT TERM PIPE || return 1
  if ! mv -f -- "$candidate_marker" "$colour_marker"; then
    restore_stage_signal_traps || return 1
    return 1
  fi
  if ! fsync_release_path "$colour_release_root"; then
    receipt_published=0
    rollback_visible_stage_publication || true
    restore_stage_signal_traps || return 1
    if [ "$stage_publication_recovery_failed" -eq 1 ]; then
      echo "CRITICAL: failed to durably roll back an unsynced colour marker; root-only recovery files were preserved under $colour_release_root." >&2
    else
      echo 'Colour marker directory fsync failed; the prior marker was restored.' >&2
    fi
    return 1
  fi
  if [ -n "$release_attempt_nonce" ]; then
    receipt_published=0
    if ! mv -f -- "$candidate_receipt" "$colour_receipt"; then
      rollback_visible_stage_publication || true
      restore_stage_signal_traps || return 1
      return 1
    fi
    receipt_published=1
    if ! fsync_release_path "$colour_release_root"; then
      rollback_visible_stage_publication || true
      restore_stage_signal_traps || return 1
      if [ "$stage_publication_recovery_failed" -eq 1 ]; then
        echo "CRITICAL: failed to durably roll back an unsynced stage receipt; root-only recovery files were preserved under $colour_release_root." >&2
      else
        echo 'Stage receipt directory fsync failed; the prior marker and receipt were restored.' >&2
      fi
      return 1
    fi
    runner_upgrade_receipt_synced=1
    candidate_receipt=""
  fi
  runner_upgrade_marker_synced=1
  runner_upgrade_committed=1
  candidate_marker=""
  restore_stage_signal_traps || return 1
  return 0
}

configuration_paths_for_root() {
  paths_root="$1"
  printf '%s\n' "$base_configuration_paths"
  direct_origin_path_count=0
  for direct_origin_path in $direct_origin_configuration_paths; do
    if [ -e "$paths_root/$direct_origin_path" ] || [ -L "$paths_root/$direct_origin_path" ]; then
      [ -f "$paths_root/$direct_origin_path" ] && [ ! -L "$paths_root/$direct_origin_path" ] || {
        echo "Optional direct-origin configuration is not a regular file: $paths_root/$direct_origin_path" >&2
        return 1
      }
      direct_origin_path_count=$((direct_origin_path_count + 1))
    fi
  done
  case "$direct_origin_path_count" in
    0) ;;
    4)
      for legacy_direct_origin_path in $legacy_direct_origin_configuration_paths; do
        [ -f "$paths_root/$legacy_direct_origin_path" ] &&
          [ ! -L "$paths_root/$legacy_direct_origin_path" ] || {
            echo "Legacy direct-origin configuration snapshot is incomplete under $paths_root." >&2
            return 1
          }
      done
      printf '%s\n' "$legacy_direct_origin_configuration_paths"
      ;;
    7) printf '%s\n' "$direct_origin_configuration_paths" ;;
    *) echo "Direct-origin configuration snapshot is incomplete under $paths_root." >&2; return 1 ;;
  esac
}

create_config_binding() {
  binding_colour="$1"
  binding_sha="$2"
  binding_root="$3"
  binding_output="$4"
  binding_paths="$(configuration_paths_for_root "$binding_root")" || return 1
  binding_hashes='{}'
  for binding_path in $binding_paths; do
    [ -f "$binding_root/$binding_path" ] && [ ! -L "$binding_root/$binding_path" ] || {
      echo "Configuration snapshot is missing a regular $binding_path file." >&2
      return 1
    }
    binding_digest="$(sha256sum "$binding_root/$binding_path" | awk '{print $1}')"
    binding_hashes="$(printf '%s' "$binding_hashes" | jq -c \
      --arg path "$binding_path" --arg digest "$binding_digest" \
      '. + {($path): $digest}')"
  done
  jq -n \
    --arg schema_version project-snow-config-snapshot-1 \
    --arg colour "$binding_colour" \
    --arg commit_sha "$binding_sha" \
    --arg root "$binding_root" \
    --argjson configuration_sha256 "$binding_hashes" \
    '{schema_version: $schema_version, colour: $colour, commit_sha: $commit_sha,
      root: $root, configuration_sha256: $configuration_sha256}' > "$binding_output"
  chmod 0600 "$binding_output"
}

validate_config_binding() {
  binding_file="$1"
  binding_colour="$2"
  binding_sha="$3"
  expected_root="$configuration_release_root/$binding_sha"
  [ -r "$binding_file" ] && [ ! -L "$binding_file" ] || {
    echo "Missing readable configuration snapshot binding for $binding_colour." >&2
    return 1
  }
  [ "$(jq -r '.schema_version // empty' "$binding_file")" = project-snow-config-snapshot-1 ] &&
    [ "$(jq -r '.colour // empty' "$binding_file")" = "$binding_colour" ] &&
    [ "$(jq -r '.commit_sha // empty' "$binding_file")" = "$binding_sha" ] &&
    [ "$(jq -r '.root // empty' "$binding_file")" = "$expected_root" ] || {
      echo "Configuration snapshot binding identity mismatch for $binding_colour." >&2
      return 1
    }
  [ -d "$expected_root" ] && [ ! -L "$expected_root" ] || {
    echo "Configuration snapshot root is missing or mutable for $binding_colour." >&2
    return 1
  }
  binding_paths="$(configuration_paths_for_root "$expected_root")" || return 1
  binding_expected_count="$(printf '%s\n' "$binding_paths" | awk 'NF { count += 1 } END { print count + 0 }')"
  binding_count="$(jq -r '.configuration_sha256 | if type == "object" then length else 0 end' "$binding_file")"
  [ "$binding_count" -eq "$binding_expected_count" ] || {
    echo "Configuration snapshot binding has an unexpected file count for $binding_colour." >&2
    return 1
  }
  for binding_path in $binding_paths; do
    expected_digest="$(jq -r --arg path "$binding_path" '.configuration_sha256[$path] // empty' "$binding_file")"
    printf '%s\n' "$expected_digest" | grep -Eq '^[0-9a-f]{64}$' || {
      echo "Configuration snapshot has no valid hash for $binding_path." >&2
      return 1
    }
    [ -f "$expected_root/$binding_path" ] && [ ! -L "$expected_root/$binding_path" ] || {
      echo "Configuration snapshot file is missing or mutable: $binding_path." >&2
      return 1
    }
    actual_digest="$(sha256sum "$expected_root/$binding_path" | awk '{print $1}')"
    [ "$actual_digest" = "$expected_digest" ] || {
      echo "Configuration snapshot hash mismatch for $binding_path." >&2
      return 1
    }
  done
}

verify_snapshot_against_manifest() {
  snapshot_root="$1"
  snapshot_manifest="$2"
  snapshot_paths="$(configuration_paths_for_root "$snapshot_root")" || return 1
  snapshot_expected_count="$(printf '%s\n' "$snapshot_paths" | awk 'NF { count += 1 } END { print count + 0 }')"
  snapshot_manifest_count="$(jq -r '.configuration_sha256 | if type == "object" then length else 0 end' "$snapshot_manifest")"
  [ "$snapshot_manifest_count" -eq "$snapshot_expected_count" ] || return 1
  for snapshot_path in $snapshot_paths; do
    expected_digest="$(jq -r --arg path "$snapshot_path" '.configuration_sha256[$path] // empty' "$snapshot_manifest")"
    printf '%s\n' "$expected_digest" | grep -Eq '^[0-9a-f]{64}$' || return 1
    [ -f "$snapshot_root/$snapshot_path" ] && [ ! -L "$snapshot_root/$snapshot_path" ] || return 1
    actual_digest="$(sha256sum "$snapshot_root/$snapshot_path" | awk '{print $1}')"
    [ "$actual_digest" = "$expected_digest" ] || return 1
  done
}

seal_configuration_snapshot() {
  seal_root="$1"
  case "$seal_root" in
    "$configuration_release_root"/[0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) ;;
    *) echo 'Configuration snapshot root is outside the immutable release namespace.' >&2; return 1 ;;
  esac
  seal_sha="${seal_root##*/}"
  printf '%s\n' "$seal_sha" | grep -Eq '^[0-9a-f]{40}$' || return 1
  [ -d "$seal_root" ] && [ ! -L "$seal_root" ] || return 1
  seal_paths="$(configuration_paths_for_root "$seal_root")" || return 1
  seal_expected_files="$(printf '%s\n' "$seal_paths" | LC_ALL=C sort)" || return 1
  seal_found_files="$(CDPATH= cd -- "$seal_root" &&
    find . -mindepth 1 -type f -printf '%P\n')" || return 1
  seal_found_files="$(printf '%s\n' "$seal_found_files" | LC_ALL=C sort)" || return 1
  [ "$seal_found_files" = "$seal_expected_files" ] || {
    echo 'Configuration snapshot contains an unexpected file set.' >&2
    return 1
  }
  seal_unexpected_type="$(find "$seal_root" -mindepth 1 ! -type f ! -type d -print -quit)" || return 1
  [ -z "$seal_unexpected_type" ] || {
    echo 'Configuration snapshot contains a link or unsupported filesystem object.' >&2
    return 1
  }
  seal_expected_dirs='.'
  for seal_path in $seal_paths; do
    seal_parent="$(dirname "$seal_path")" || return 1
    while [ "$seal_parent" != . ]; do
      seal_expected_dirs="$seal_expected_dirs
$seal_parent"
      seal_parent="$(dirname "$seal_parent")" || return 1
    done
  done
  seal_expected_dirs="$(printf '%s\n' "$seal_expected_dirs" | awk 'NF' | LC_ALL=C sort -u)" || return 1
  seal_found_dirs="$(CDPATH= cd -- "$seal_root" &&
    { printf '%s\n' .; find . -mindepth 1 -type d -printf '%P\n'; })" || return 1
  seal_found_dirs="$(printf '%s\n' "$seal_found_dirs" | awk 'NF' | LC_ALL=C sort -u)" || return 1
  [ "$seal_found_dirs" = "$seal_expected_dirs" ] || {
    echo 'Configuration snapshot contains an unexpected directory set.' >&2
    return 1
  }

  seal_file_state=''
  for seal_path in $seal_paths; do
    seal_file="$seal_root/$seal_path"
    seal_metadata="$(stat -c %d:%i:%u:%g:%a:%h "$seal_file" 2>/dev/null)" || return 1
    case "$seal_metadata" in *:0:0:444:1) ;; *) return 1 ;; esac
    seal_digest="$(sha256sum "$seal_file" | awk '{print $1}')" || return 1
    printf '%s\n' "$seal_digest" | grep -Eq '^[0-9a-f]{64}$' || return 1
    seal_file_state="$seal_file_state$seal_path|$seal_metadata|$seal_digest;"
  done
  seal_dir_state=''
  for seal_dir in $seal_expected_dirs; do
    if [ "$seal_dir" = . ]; then
      seal_directory="$seal_root"
    else
      seal_directory="$seal_root/$seal_dir"
    fi
    seal_metadata="$(stat -c %d:%i:%u:%g:%a "$seal_directory" 2>/dev/null)" || return 1
    case "$seal_metadata" in *:0:0:555) ;; *) return 1 ;; esac
    seal_dir_state="$seal_dir_state$seal_dir|$seal_metadata;"
  done

  for seal_path in $seal_paths; do
    fsync_release_path "$seal_root/$seal_path" || return 1
  done
  seal_depth_dirs="$(find "$seal_root" -depth -type d -print)" || return 1
  for seal_directory in $seal_depth_dirs; do
    fsync_release_path "$seal_directory" || return 1
  done
  fsync_release_path "$configuration_release_root" || return 1

  seal_after_file_state=''
  for seal_path in $seal_paths; do
    seal_file="$seal_root/$seal_path"
    seal_metadata="$(stat -c %d:%i:%u:%g:%a:%h "$seal_file" 2>/dev/null)" || return 1
    seal_digest="$(sha256sum "$seal_file" | awk '{print $1}')" || return 1
    seal_after_file_state="$seal_after_file_state$seal_path|$seal_metadata|$seal_digest;"
  done
  seal_after_dir_state=''
  for seal_dir in $seal_expected_dirs; do
    if [ "$seal_dir" = . ]; then
      seal_directory="$seal_root"
    else
      seal_directory="$seal_root/$seal_dir"
    fi
    seal_metadata="$(stat -c %d:%i:%u:%g:%a "$seal_directory" 2>/dev/null)" || return 1
    seal_after_dir_state="$seal_after_dir_state$seal_dir|$seal_metadata;"
  done
  [ "$seal_after_file_state" = "$seal_file_state" ] &&
    [ "$seal_after_dir_state" = "$seal_dir_state" ] || {
      echo 'Configuration snapshot changed while its durable identity was sealed.' >&2
      return 1
    }
}

install_direct_origin_firewall() {
  firewall_config_root="$1"
  [ -f "$firewall_config_root/infra/OriginEdge.Caddyfile" ] || return 0
  # Staging requires an already validated active-colour marker. Reuse the
  # installed shared firewall; changing it belongs to independent maintenance.
  # Keep the initial bootstrap installer below for hosts without an active release.
  if [ -n "${active_colour:-}" ]; then
    python3 -B ops/verify_origin_firewall.py --configuration-root "$firewall_config_root" || {
      echo 'Origin-firewall drift or unhealthy installation; use independent maintenance before staging.' >&2
      return 1
    }
    return 0
  fi
  firewall_source="$firewall_config_root/scripts/cloudflare_origin_firewall.py"
  firewall_binary=/usr/local/sbin/project-snow-origin-firewall
  systemd_root=/etc/systemd/system
  for protected_firewall_path in \
    "$firewall_binary" \
    "$systemd_root/project-snow-origin-firewall.service" \
    "$systemd_root/project-snow-origin-firewall.timer"; do
    [ ! -L "$protected_firewall_path" ] &&
      { [ ! -e "$protected_firewall_path" ] || [ -f "$protected_firewall_path" ]; } || {
        echo "Managed origin-firewall path is not a regular file: $protected_firewall_path" >&2
        return 1
      }
    if [ -e "$protected_firewall_path" ]; then
      protected_firewall_links="$(stat -c %h "$protected_firewall_path")" || return 1
      if [ "$protected_firewall_links" -ne 1 ]; then
        echo "Managed origin-firewall file has multiple hard links: $protected_firewall_path" >&2
        return 1
      fi
    fi
  done
  install -o root -g root -m 0755 "$firewall_source" "$firewall_binary" || return 1
  install -o root -g root -m 0644 \
    "$firewall_config_root/ops/project-snow-origin-firewall.service" \
    "$systemd_root/project-snow-origin-firewall.service" || return 1
  install -o root -g root -m 0644 \
    "$firewall_config_root/ops/project-snow-origin-firewall.timer" \
    "$systemd_root/project-snow-origin-firewall.timer" || return 1
  for installed_firewall_spec in \
    "$firewall_binary|0:0:755:1" \
    "$systemd_root/project-snow-origin-firewall.service|0:0:644:1" \
    "$systemd_root/project-snow-origin-firewall.timer|0:0:644:1"; do
    installed_firewall_path="${installed_firewall_spec%%|*}"
    installed_firewall_metadata="${installed_firewall_spec#*|}"
    [ -f "$installed_firewall_path" ] && [ ! -L "$installed_firewall_path" ] &&
      [ "$(stat -c %u:%g:%a:%h "$installed_firewall_path")" = "$installed_firewall_metadata" ] || {
        echo "Installed origin-firewall asset has unsafe ownership, mode, type or link count: $installed_firewall_path" >&2
        return 1
      }
  done
  systemctl daemon-reload || return 1
  "$firewall_binary" update || return 1
  systemctl enable project-snow-origin-firewall.service project-snow-origin-firewall.timer || return 1
  firewall_unit_text="$(systemctl cat --no-pager project-snow-origin-firewall.service)" || {
    echo 'Installed origin-firewall unit could not be read through systemd.' >&2
    return 1
  }
  firewall_unit_exec_start="$(printf '%s\n' "$firewall_unit_text" |
    sed -n 's/^[[:space:]]*ExecStart=//p')" || return 1
  [ "$firewall_unit_exec_start" = '/usr/local/sbin/project-snow-origin-firewall update' ] || {
    echo 'Installed origin-firewall unit has an unexpected or overridden ExecStart.' >&2
    return 1
  }
  systemctl start project-snow-origin-firewall.timer || return 1
  systemctl is-enabled --quiet project-snow-origin-firewall.service || return 1
  systemctl is-enabled --quiet project-snow-origin-firewall.timer || return 1
  systemctl is-active --quiet project-snow-origin-firewall.timer || return 1
}

install_direct_origin_tls() {
  tls_config_root="$1"
  tls_schema="$(jq -r '.direct_origin_tls.schema_version // empty' "$release_manifest")" || return 1
  tls_hostname="$(jq -r '.direct_origin_tls.hostname // empty' "$release_manifest")" || return 1
  tls_bundle_sha="$(jq -r '.direct_origin_tls.bundle_sha256 // empty' "$release_manifest")" || return 1
  tls_origin_cert_sha="$(jq -r '.direct_origin_tls.origin_certificate_sha256 // empty' "$release_manifest")" || return 1
  tls_aop_ca_sha="$(jq -r '.direct_origin_tls.aop_ca_sha256 // empty' "$release_manifest")" || return 1
  [ "$tls_schema" = project-snow-origin-tls-1 ] &&
    [ "$tls_hostname" = snow.xiaob.dev ] || {
      echo 'Release manifest has an invalid direct-origin TLS identity.' >&2
      return 1
    }
  for tls_sha in "$tls_bundle_sha" "$tls_origin_cert_sha" "$tls_aop_ca_sha"; do
    printf '%s\n' "$tls_sha" | grep -Eq '^[0-9a-f]{64}$' || {
      echo 'Release manifest has an invalid direct-origin TLS hash.' >&2
      return 1
    }
  done
  tls_installer="$tls_config_root/scripts/install_origin_tls.py"
  [ -f "$tls_installer" ] && [ ! -L "$tls_installer" ] || {
    echo 'The Git-bound origin TLS installer is missing.' >&2
    return 1
  }
  installed_tls_root="$(python3 "$tls_installer" \
    --release-sha "$sha" \
    --bundle-sha256 "$tls_bundle_sha" \
    --origin-cert-sha256 "$tls_origin_cert_sha" \
    --aop-ca-sha256 "$tls_aop_ca_sha")" || return 1
  expected_tls_root="/etc/project-snow/origin-edge/releases/$tls_bundle_sha"
  [ "$installed_tls_root" = "$expected_tls_root" ] || {
    echo 'Origin TLS installer returned an unexpected destination.' >&2
    return 1
  }
  printf '%s\n' "$installed_tls_root"
}

validate_mailer_env() {
  mailer_file="$1"
  [ -f "$mailer_file" ] && [ ! -L "$mailer_file" ] && [ -r "$mailer_file" ] || {
    echo "Missing readable dedicated feedback mailer environment: $mailer_file" >&2
    return 1
  }
  [ "$(stat -c %u "$mailer_file")" = 0 ] && [ "$(stat -c %a "$mailer_file")" = 600 ] || {
    echo 'Feedback mailer environment must be owned by root with mode 0600.' >&2
    return 1
  }
  mailer_seen='|'
  mailer_count=0
  mailer_to=''
  mailer_from=''
  mailer_host=''
  mailer_port=''
  mailer_username=''
  while IFS= read -r mailer_line || [ -n "$mailer_line" ]; do
    case "$mailer_line" in ''|'#'*) continue ;; esac
    case "$mailer_line" in
      *=*) mailer_key="${mailer_line%%=*}"; mailer_value="${mailer_line#*=}" ;;
      *) echo 'Feedback mailer environment contains a malformed line.' >&2; return 1 ;;
    esac
    case "$mailer_key" in
      PUBLIC_FEEDBACK_EMAIL_TO|PUBLIC_FEEDBACK_EMAIL_FROM|PUBLIC_FEEDBACK_SMTP_HOST|PUBLIC_FEEDBACK_SMTP_PORT|PUBLIC_FEEDBACK_SMTP_USERNAME) ;;
      *) echo 'Feedback mailer environment contains a disallowed key.' >&2; return 1 ;;
    esac
    case "$mailer_seen" in
      *"|$mailer_key|"*) echo 'Feedback mailer environment contains a duplicate key.' >&2; return 1 ;;
    esac
    case "$mailer_key" in
      PUBLIC_FEEDBACK_EMAIL_TO) mailer_to="$mailer_value" ;;
      PUBLIC_FEEDBACK_EMAIL_FROM) mailer_from="$mailer_value" ;;
      PUBLIC_FEEDBACK_SMTP_HOST) mailer_host="$mailer_value" ;;
      PUBLIC_FEEDBACK_SMTP_PORT) mailer_port="$mailer_value" ;;
      PUBLIC_FEEDBACK_SMTP_USERNAME) mailer_username="$mailer_value" ;;
    esac
    if [ "$mailer_key" = PUBLIC_FEEDBACK_SMTP_PORT ]; then
      case "$mailer_value" in *[!0-9]*|'') echo 'Feedback SMTP port must be numeric.' >&2; return 1 ;; esac
    fi
    mailer_seen="$mailer_seen$mailer_key|"
    mailer_count=$((mailer_count + 1))
  done < "$mailer_file"
  [ "$mailer_count" -eq 5 ] || {
    echo 'Feedback mailer environment must define exactly the five approved settings.' >&2
    return 1
  }
  [ -n "$mailer_to" ] && [ -n "$mailer_port" ] || {
    echo 'Feedback mailer recipient and port are required.' >&2
    return 1
  }
  if [ -n "$mailer_from$mailer_host$mailer_username" ] &&
     { [ -z "$mailer_from" ] || [ -z "$mailer_host" ] || [ -z "$mailer_username" ]; }; then
    echo 'Feedback SMTP sender, host and username must be all configured or all empty.' >&2
    return 1
  fi
}

build_candidate_public_env() {
  source_file="$1"
  output_file="$2"
  public_candidate_sha="${3:-}"
  [ -f "$source_file" ] && [ ! -L "$source_file" ] && [ -r "$source_file" ] || {
    echo 'Public environment must be a readable regular file.' >&2
    return 1
  }
  [ "$(stat -c %u "$source_file")" = 0 ] &&
    [ "$(stat -c %a "$source_file")" = 600 ] &&
    [ "$(stat -c %h "$source_file")" = 1 ] || {
      echo 'Public environment must be root-owned, mode 0600 and have one link.' >&2
      return 1
    }

  public_seen='|'
  public_enabled_providers=''
  public_turnstile_site_key=''
  public_source_state_key_id=''
  public_source_previous_key_id=''
  public_have_enabled_providers=0
  public_have_turnstile_site_key=0
  # Older recovery/settings files predate personal subscriptions. Only an
  # explicit opt-in enables the new candidate, and the relay is single-worker.
  public_subscription_enabled=false
  public_statistics_enabled=false
  public_web_concurrency=1
  public_chat_latency_v2=true
  public_verified_block_stream=false
  public_motion_v2=true
  public_dialogue_domains_v2=false
  public_scene_actions_v2=false
  public_session_memory_v2=false
  # 雪境 ADV interface skin: presentation only, off unless explicitly enabled.
  public_ui_snow_adv=false
  # Proactive generation and BYOK retention are opt-in release switches.
  public_proactive_messages_enabled=false
  public_byok_retention_enabled=false
  # Released on the owner's instruction of 2026-11-08; set false in public.env to withdraw it.
  public_voice_survey_v1=true
  # Freeze experimental dialogue settings into each colour snapshot.
  public_openai_parameter_adapter=on
  public_story_recall_rank_v1=false
  public_story_annotations_v1=false
  # New flags are read only from the controlled source/commit override and
  # frozen explicitly into the inactive colour, including disabled values.
  # 2.0.0 adds accounts and cloud records to the same frozen list. Their fixed companions (the sender address
  # and the records folder) are written by this function only, never taken from an operator file.
  communicator_keys='PUBLIC_GROUP_CHAT_V1 PUBLIC_GATHERING_V1 PUBLIC_SPINE_STAGE_V1 PUBLIC_SCENE_ART_V1
PUBLIC_ACCOUNTS_V1 PUBLIC_CLOUD_RECORDS_V1
PUBLIC_BACKGROUND_LETTERS_ENABLED PUBLIC_HEIM_CIRCLE_V1 PUBLIC_HEIM_AUTO_V1 PUBLIC_HEIM_AUTO_WORKER_V1 PUBLIC_WEATHER_V1 PUBLIC_WORLD_CIRCLE_V1 PUBLIC_WORLD_DIRECT_V1 PUBLIC_WORLD_REVIEW_V1 PUBLIC_IMAGE_INPUT_V1 PUBLIC_IMAGE_CHECK_V1
PUBLIC_GROUP_GLOBAL_SEARCH_V1 PUBLIC_GROUP_QUOTE_V1 PUBLIC_GROUP_MENTIONS_V1 PUBLIC_GROUP_CONTINUE_CHAT_V1
PUBLIC_GROUP_TOPIC_V1 PUBLIC_GROUP_GROUP_PROFILE_V1 PUBLIC_GROUP_MEMBER_CARD_V1 PUBLIC_GROUP_GATHERING_TOOLS_V1
PUBLIC_GROUP_UNREAD_TIME_V1 PUBLIC_GROUP_SUMMARY_VIEW_V1 PUBLIC_GROUP_TEXT_EXPORT_V1 PUBLIC_GROUP_LOCK_SCREEN_V1
PUBLIC_GROUP_PROACTIVE_V1 PUBLIC_GROUP_STICKERS_V1 PUBLIC_GROUP_SHARED_MEMORY_V1 PUBLIC_GROUP_INVITE_V1'
  communicator_values=''
  frozen_spine_root=''
  frozen_scene_art_root=''
  set_communicator_flag() {
    case "$2" in true|false) ;; *) return 1 ;; esac
    for allowed_flag in $communicator_keys; do
      if [ "$allowed_flag" = "$1" ]; then
        communicator_values="$1=$2 $communicator_values"
        return 0
      fi
    done
    return 1
  }
  # The value that wins: the newest assignment comes first, exactly as the writer below reads it.
  communicator_value() {
    for communicator_assignment in $communicator_values; do
      case "$communicator_assignment" in "$1="*) printf '%s\n' "${communicator_assignment#*=}"; return 0 ;; esac
    done
    printf 'false\n'
  }
  style_examples=static
  style_signature_guard=bubu_legacy
  style_signature_prompt=bubu_legacy
  style_register_guard=fenny_legacy
  style_register_prompt=fenny_legacy
  style_shared_facts=futiya_legacy
  style_situational_cues=futiya_legacy
  style_fallback=legacy
  style_copy=measure
  style_window=6
  style_coefficient=1.0
  style_example_count=4
  style_keep_repeated_lines=true
  set_dialogue_experiment() {
    case "$1" in
      PUBLIC_STORY_RECALL_RANK_V1|PUBLIC_STORY_ANNOTATIONS_V1)
        case "$2" in true|false) ;; *) return 1 ;; esac
        case "$1" in
          PUBLIC_STORY_RECALL_RANK_V1) public_story_recall_rank_v1="$2" ;;
          PUBLIC_STORY_ANNOTATIONS_V1) public_story_annotations_v1="$2" ;;
        esac ;;
      PUBLIC_OPENAI_PARAMETER_ADAPTER)
        case "$2" in on|off) ;; *) return 1 ;; esac
        public_openai_parameter_adapter="$2" ;;
      PROJECT_SNOW_STYLE_EXAMPLES)
        case "$2" in static|retrieved) ;; *) return 1 ;; esac
        style_examples="$2" ;;
      PROJECT_SNOW_STYLE_SIGNATURE_GUARD)
        case "$2" in bubu_legacy|data_driven|off) ;; *) return 1 ;; esac
        style_signature_guard="$2" ;;
      PROJECT_SNOW_STYLE_SIGNATURE_PROMPT)
        case "$2" in bubu_legacy|data_driven|off) ;; *) return 1 ;; esac
        style_signature_prompt="$2" ;;
      PROJECT_SNOW_STYLE_REGISTER_GUARD)
        case "$2" in fenny_legacy|data_driven|off) ;; *) return 1 ;; esac
        style_register_guard="$2" ;;
      PROJECT_SNOW_STYLE_REGISTER_PROMPT)
        case "$2" in fenny_legacy|data_driven|off) ;; *) return 1 ;; esac
        style_register_prompt="$2" ;;
      PROJECT_SNOW_STYLE_SHARED_FACTS)
        case "$2" in futiya_legacy|data_driven|off) ;; *) return 1 ;; esac
        style_shared_facts="$2" ;;
      PROJECT_SNOW_STYLE_SITUATIONAL_CUES)
        case "$2" in futiya_legacy|reviewed_table|off) ;; *) return 1 ;; esac
        style_situational_cues="$2" ;;
      PROJECT_SNOW_STYLE_FALLBACK)
        case "$2" in legacy|minimal_repair) ;; *) return 1 ;; esac
        style_fallback="$2" ;;
      PROJECT_SNOW_STYLE_COPY)
        case "$2" in measure|rewrite) ;; *) return 1 ;; esac
        style_copy="$2" ;;
      PROJECT_SNOW_STYLE_WINDOW)
        case "$2" in [1-7]) ;; *) return 1 ;; esac
        style_window="$2" ;;
      PROJECT_SNOW_STYLE_COEFFICIENT)
        LC_ALL=C awk -v n="$2" 'BEGIN {exit !(n ~ /^[0-9]+([.][0-9]+)?$/ && n+0 > 0 && n+0 <= 100)}' || return 1
        style_coefficient="$2" ;;
      PROJECT_SNOW_STYLE_EXAMPLE_COUNT)
        case "$2" in [1-8]) ;; *) return 1 ;; esac
        style_example_count="$2" ;;
      PROJECT_SNOW_STYLE_KEEP_REPEATED_LINES)
        case "$2" in true|false) ;; *) return 1 ;; esac
        style_keep_repeated_lines="$2" ;;
      *) return 1 ;;
    esac
  }
  carriage_return="$(printf '\r')"
  while IFS= read -r public_line || [ -n "$public_line" ]; do
    case "$public_line" in
      *"$carriage_return"*)
        echo 'Public environment contains a carriage return.' >&2
        return 1
        ;;
      ''|'#'*) continue ;;
      *=*)
        public_key="${public_line%%=*}"
        public_value="${public_line#*=}"
        ;;
      *)
        echo 'Public environment contains a malformed line.' >&2
        return 1
        ;;
    esac
    case "$public_key" in
      PUBLIC_ORIGIN|PUBLIC_DEVELOPMENT_ORIGINS|PUBLIC_ALLOW_INSECURE_DEV|\
      PUBLIC_AUTO_CREATE_SCHEMA|PUBLIC_TRUST_PROXY_HEADERS|PUBLIC_ENABLED_PROVIDERS|\
      PUBLIC_SUBSCRIPTION_ENABLED|PUBLIC_STATISTICS_ENABLED|WEB_CONCURRENCY|\
      PUBLIC_CHAT_LATENCY_V2|PUBLIC_VERIFIED_BLOCK_STREAM|PUBLIC_MOTION_V2|\
      PUBLIC_DIALOGUE_DOMAINS_V2|PUBLIC_SCENE_ACTIONS_V2|PUBLIC_SESSION_MEMORY_V2|\
      PUBLIC_UI_SNOW_ADV|PUBLIC_PROACTIVE_MESSAGES_ENABLED|PUBLIC_BYOK_RETENTION_ENABLED|\
      PUBLIC_STORY_RECALL_RANK_V1|PUBLIC_STORY_ANNOTATIONS_V1|\
      PUBLIC_GROUP_*|PUBLIC_GATHERING_V1|PUBLIC_SPINE_STAGE_V1|PUBLIC_SPINE_STAGE_ROOT|\
      PUBLIC_SCENE_ART_V1|PUBLIC_SCENE_ART_ROOT|\
      PUBLIC_ACCOUNTS_V1|PUBLIC_CLOUD_RECORDS_V1|PUBLIC_ACCOUNT_EMAIL_FROM|PUBLIC_CLOUD_OBJECT_ROOT|\
      PUBLIC_BACKGROUND_LETTERS_ENABLED|PUBLIC_HEIM_CIRCLE_V1|PUBLIC_HEIM_AUTO_V1|PUBLIC_HEIM_AUTO_WORKER_V1|PUBLIC_WEATHER_V1|PUBLIC_WORLD_CIRCLE_V1|PUBLIC_WORLD_DIRECT_V1|PUBLIC_WORLD_REVIEW_V1|PUBLIC_IMAGE_INPUT_V1|PUBLIC_IMAGE_CHECK_V1|\
      PUBLIC_VOICE_SURVEY_V1|PUBLIC_OPENAI_PARAMETER_ADAPTER|PROJECT_SNOW_STYLE_*|\
      PUBLIC_APP_VERSION|PUBLIC_DATA_VERSION|PUBLIC_MEDIA_VERSION|PUBLIC_MEDIA_ROOT|\
      PUBLIC_EXPERIENCE_NOTICE_VERSION|PUBLIC_ARRIVAL_PROBABILITY|\
      PUBLIC_STICKER_VERSION|PUBLIC_STICKER_ROOT|TURNSTILE_SITE_KEY|\
      PUBLIC_TURNSTILE_HOSTNAME|PUBLIC_TURNSTILE_MAX_AGE_SECONDS|\
      PUBLIC_PRIVACY_POLICY_VERSION|PUBLIC_PRIVACY_EFFECTIVE_AT|\
      PUBLIC_ATTRIBUTION_URL|PUBLIC_MAX_PROVIDER_CALLS_PER_ACTION|PUBLIC_BYOK_LIFETIME_HOURS|\
      PUBLIC_STATE_KEY_ID|PUBLIC_STATE_PREVIOUS_KEY_ID|QDRANT_URL|\
      QDRANT_COLLECTION|EMBEDDING_URL|NEO4J_URI|NEO4J_USER|\
      PUBLIC_FEEDBACK_EMAIL_TO|PUBLIC_FEEDBACK_EMAIL_FROM|\
      PUBLIC_FEEDBACK_SMTP_HOST|PUBLIC_FEEDBACK_SMTP_PORT|\
      PUBLIC_FEEDBACK_SMTP_USERNAME|PUBLIC_FEEDBACK_SMTP_PASSWORD_FILE) ;;
      *)
        echo 'Public environment contains a disallowed key.' >&2
        return 1
        ;;
    esac
    case "$public_seen" in
      *"|$public_key|"*)
        echo 'Public environment contains a duplicate key.' >&2
        return 1
        ;;
    esac
    public_seen="$public_seen$public_key|"
    case "$public_key" in
      PUBLIC_BACKGROUND_LETTERS_ENABLED|PUBLIC_HEIM_CIRCLE_V1|PUBLIC_HEIM_AUTO_V1|PUBLIC_HEIM_AUTO_WORKER_V1|PUBLIC_WEATHER_V1|PUBLIC_WORLD_CIRCLE_V1|PUBLIC_WORLD_DIRECT_V1|PUBLIC_WORLD_REVIEW_V1|PUBLIC_IMAGE_INPUT_V1|PUBLIC_IMAGE_CHECK_V1|\
      PUBLIC_GROUP_*|PUBLIC_GATHERING_V1|PUBLIC_SPINE_STAGE_V1|PUBLIC_SCENE_ART_V1|PUBLIC_ACCOUNTS_V1|PUBLIC_CLOUD_RECORDS_V1)
        set_communicator_flag "$public_key" "$public_value" || { echo 'Invalid communicator flag.' >&2; return 1; } ;;
      PUBLIC_ACCOUNT_EMAIL_FROM)
        # Verification codes use the site admin mailbox.
        [ "$public_value" = admin@xiaob.dev ] || return 1 ;;
      PUBLIC_CLOUD_OBJECT_ROOT)
        [ "$public_value" = /srv/project-snow/cloud-records ] || return 1 ;;
      PUBLIC_SPINE_STAGE_ROOT)
        # Accept only a previous immutable snapshot. A new release always
        # derives its own path from the exact approved code revision.
        printf '%s\n' "$public_value" | grep -Eq '^/srv/project-snow/media/spine/releases/[0-9a-f]{40}/public$' || return 1
        frozen_spine_root="$public_value" ;;
      PUBLIC_SCENE_ART_ROOT)
        # The painted backgrounds follow the same rule as the Spine package.
        printf '%s\n' "$public_value" | grep -Eq '^/srv/project-snow/media/scene-art/releases/[0-9a-f]{40}$' || return 1
        frozen_scene_art_root="$public_value" ;;
      PUBLIC_STORY_RECALL_RANK_V1|PUBLIC_STORY_ANNOTATIONS_V1|PUBLIC_OPENAI_PARAMETER_ADAPTER|PROJECT_SNOW_STYLE_*)
        set_dialogue_experiment "$public_key" "$public_value" || { echo "Invalid dialogue experiment setting." >&2; return 1; } ;;
      PUBLIC_ENABLED_PROVIDERS)
        public_enabled_providers="$public_value"
        public_have_enabled_providers=1
        ;;
      TURNSTILE_SITE_KEY)
        public_turnstile_site_key="$public_value"
        public_have_turnstile_site_key=1
        ;;
      PUBLIC_STATE_KEY_ID) public_source_state_key_id="$public_value" ;;
      PUBLIC_STATE_PREVIOUS_KEY_ID) public_source_previous_key_id="$public_value" ;;
      PUBLIC_SUBSCRIPTION_ENABLED) public_subscription_enabled="$public_value" ;;
      PUBLIC_STATISTICS_ENABLED)
        # Optional collection is enabled only by the exact reviewed opt-in.
        [ "$public_value" != true ] || public_statistics_enabled=true
        ;;
      WEB_CONCURRENCY) public_web_concurrency="$public_value" ;;
      PUBLIC_CHAT_LATENCY_V2) public_chat_latency_v2="$public_value" ;;
      PUBLIC_VERIFIED_BLOCK_STREAM) public_verified_block_stream="$public_value" ;;
      PUBLIC_MOTION_V2) public_motion_v2="$public_value" ;;
      PUBLIC_DIALOGUE_DOMAINS_V2|PUBLIC_SCENE_ACTIONS_V2|PUBLIC_SESSION_MEMORY_V2)
        case "$public_value" in
          true|false) ;;
          *) echo 'Public dialogue flags must be true or false.' >&2; return 1 ;;
        esac
        case "$public_key" in
          PUBLIC_DIALOGUE_DOMAINS_V2) public_dialogue_domains_v2="$public_value" ;;
          PUBLIC_SCENE_ACTIONS_V2) public_scene_actions_v2="$public_value" ;;
          PUBLIC_SESSION_MEMORY_V2) public_session_memory_v2="$public_value" ;;
        esac
        ;;
      PUBLIC_UI_SNOW_ADV)
        case "$public_value" in
          true|false) public_ui_snow_adv="$public_value" ;;
          *) echo 'Public interface flags must be true or false.' >&2; return 1 ;;
        esac
        ;;
      PUBLIC_PROACTIVE_MESSAGES_ENABLED|PUBLIC_BYOK_RETENTION_ENABLED|PUBLIC_VOICE_SURVEY_V1)
        case "$public_value" in
          true|false) ;;
          *) echo 'Public interface flags must be true or false.' >&2; return 1 ;;
        esac
        case "$public_key" in
          PUBLIC_PROACTIVE_MESSAGES_ENABLED) public_proactive_messages_enabled="$public_value" ;;
          PUBLIC_BYOK_RETENTION_ENABLED) public_byok_retention_enabled="$public_value" ;;
          PUBLIC_VOICE_SURVEY_V1) public_voice_survey_v1="$public_value" ;;
        esac
        ;;
    esac
  done < "$source_file"

  # The root release runner intentionally discards caller environment. A
  # fixed, exact-SHA operator file selects reviewed settings
  # in the inactive colour; shared public.env and old snapshots are untouched.
  # The resulting per-release env is self-contained, so later changes to this
  # input cannot change a running candidate or its rollback anchor.
  if [ -n "$public_candidate_sha" ]; then
    printf '%s\n' "$public_candidate_sha" | grep -Eq '^[0-9a-f]{40}$' || {
      echo 'Candidate dialogue flags require an exact lowercase release SHA.' >&2
      return 1
    }
    public_override_root=/etc/project-snow/candidate-flags
    public_override_path="$public_override_root/$public_candidate_sha.env"
    if [ -e "$public_override_root" ] || [ -L "$public_override_root" ]; then
      for public_override_parent in /etc /etc/project-snow "$public_override_root"; do
        [ -d "$public_override_parent" ] && [ ! -L "$public_override_parent" ] || {
          echo 'Candidate dialogue flag directories must be real root-controlled directories.' >&2
          return 1
        }
        case "$(stat -c %u:%g:%a "$public_override_parent")" in
          0:0:500|0:0:550|0:0:555|0:0:700|0:0:750|0:0:755) ;;
          *) echo 'Candidate dialogue flag directories must be root-controlled without group/world writes.' >&2; return 1 ;;
        esac
      done
      if [ -e "$public_override_path" ] || [ -L "$public_override_path" ]; then
        [ -f "$public_override_path" ] && [ ! -L "$public_override_path" ] &&
          [ "$(stat -c %u:%g:%a:%h "$public_override_path")" = 0:0:600:1 ] || {
          echo 'Candidate dialogue flags must be a root-owned mode-0600 single regular file.' >&2
          return 1
        }
        public_override_size="$(wc -c < "$public_override_path" | tr -d '[:space:]')"
        case "$public_override_size" in ''|*[!0-9]*) return 1 ;; esac
        [ "$public_override_size" -le 4096 ] || {
          echo 'Candidate dialogue flags exceed the bounded settings size.' >&2
          return 1
        }
        public_override_seen='|'
        public_override_count=0
        while IFS= read -r public_override_line || [ -n "$public_override_line" ]; do
          case "$public_override_line" in
            *"$carriage_return"*) echo 'Candidate dialogue flags contain a carriage return.' >&2; return 1 ;;
            ''|'#'*) continue ;;
            *=*) public_override_key="${public_override_line%%=*}"; public_override_value="${public_override_line#*=}" ;;
            *) echo 'Candidate dialogue flags contain a malformed line.' >&2; return 1 ;;
          esac
          case "$public_override_key" in
            PUBLIC_DIALOGUE_DOMAINS_V2|PUBLIC_SCENE_ACTIONS_V2|PUBLIC_SESSION_MEMORY_V2|PUBLIC_UI_SNOW_ADV|\
            PUBLIC_PROACTIVE_MESSAGES_ENABLED|PUBLIC_BYOK_RETENTION_ENABLED|PUBLIC_VOICE_SURVEY_V1|\
            PUBLIC_BACKGROUND_LETTERS_ENABLED|PUBLIC_HEIM_CIRCLE_V1|PUBLIC_HEIM_AUTO_V1|PUBLIC_HEIM_AUTO_WORKER_V1|PUBLIC_WEATHER_V1|PUBLIC_WORLD_CIRCLE_V1|PUBLIC_WORLD_DIRECT_V1|PUBLIC_WORLD_REVIEW_V1|PUBLIC_IMAGE_INPUT_V1|PUBLIC_IMAGE_CHECK_V1|\
            PUBLIC_GROUP_*|PUBLIC_GATHERING_V1|PUBLIC_SPINE_STAGE_V1|PUBLIC_SCENE_ART_V1|PUBLIC_ACCOUNTS_V1|PUBLIC_CLOUD_RECORDS_V1|\
            PUBLIC_STORY_RECALL_RANK_V1|PUBLIC_STORY_ANNOTATIONS_V1|PUBLIC_OPENAI_PARAMETER_ADAPTER|PROJECT_SNOW_STYLE_*) ;;
            *) echo 'Candidate dialogue flags contain a disallowed key.' >&2; return 1 ;;
          esac
          case "$public_override_seen" in
            *"|$public_override_key|"*) echo 'Candidate dialogue flags contain a duplicate key.' >&2; return 1 ;;
          esac
          case "$public_override_key" in
            PUBLIC_STORY_RECALL_RANK_V1|PUBLIC_STORY_ANNOTATIONS_V1|PUBLIC_OPENAI_PARAMETER_ADAPTER|PROJECT_SNOW_STYLE_*)
              set_dialogue_experiment "$public_override_key" "$public_override_value" || {
                echo 'Invalid candidate dialogue experiment setting.' >&2; return 1
              } ;;
            *)
              case "$public_override_value" in
                true|false) ;;
                *) echo 'Candidate dialogue flags must be true or false.' >&2; return 1 ;;
              esac ;;
          esac
          public_override_seen="$public_override_seen$public_override_key|"
          public_override_count=$((public_override_count + 1))
          case "$public_override_key" in
            PUBLIC_BACKGROUND_LETTERS_ENABLED|PUBLIC_HEIM_CIRCLE_V1|PUBLIC_HEIM_AUTO_V1|PUBLIC_HEIM_AUTO_WORKER_V1|PUBLIC_WEATHER_V1|PUBLIC_WORLD_CIRCLE_V1|PUBLIC_WORLD_DIRECT_V1|PUBLIC_WORLD_REVIEW_V1|PUBLIC_IMAGE_INPUT_V1|PUBLIC_IMAGE_CHECK_V1|\
            PUBLIC_GROUP_*|PUBLIC_GATHERING_V1|PUBLIC_SPINE_STAGE_V1|PUBLIC_SCENE_ART_V1|PUBLIC_ACCOUNTS_V1|PUBLIC_CLOUD_RECORDS_V1)
              set_communicator_flag "$public_override_key" "$public_override_value" || { echo 'Unknown communicator flag.' >&2; return 1; } ;;
            PUBLIC_DIALOGUE_DOMAINS_V2) public_dialogue_domains_v2="$public_override_value" ;;
            PUBLIC_SCENE_ACTIONS_V2) public_scene_actions_v2="$public_override_value" ;;
            PUBLIC_SESSION_MEMORY_V2) public_session_memory_v2="$public_override_value" ;;
            PUBLIC_UI_SNOW_ADV) public_ui_snow_adv="$public_override_value" ;;
            PUBLIC_PROACTIVE_MESSAGES_ENABLED) public_proactive_messages_enabled="$public_override_value" ;;
            PUBLIC_BYOK_RETENTION_ENABLED) public_byok_retention_enabled="$public_override_value" ;;
            PUBLIC_VOICE_SURVEY_V1) public_voice_survey_v1="$public_override_value" ;;
          esac
        done < "$public_override_path"
        [ "$public_override_count" -gt 0 ] || {
          echo 'Candidate dialogue flags must define at least one approved switch.' >&2
          return 1
        }
      fi
    fi
  fi

  case "$public_subscription_enabled" in
    true|false) ;;
    *)
      echo 'Public subscription flag must be true or false.' >&2
      return 1
      ;;
  esac
  [ "$public_web_concurrency" = 1 ] || {
    echo 'Public API requires WEB_CONCURRENCY=1.' >&2
    return 1
  }
  for public_presentation_flag in "$public_chat_latency_v2" "$public_verified_block_stream" "$public_motion_v2"; do
    case "$public_presentation_flag" in
      true|false) ;;
      *)
        echo 'Public presentation flags must be true or false.' >&2
        return 1
        ;;
    esac
  done
  for public_interface_flag in \
    "$public_ui_snow_adv" "$public_proactive_messages_enabled" "$public_byok_retention_enabled" "$public_voice_survey_v1"; do
    case "$public_interface_flag" in
      true|false) ;;
      *)
        echo 'Public interface flags must be true or false.' >&2
        return 1
        ;;
    esac
  done

  [ "$public_have_enabled_providers" -eq 1 ] &&
    printf '%s\n' "$public_enabled_providers" |
      grep -Eq '^(openai|deepseek|dashscope|zhipu|moonshot|anthropic|xai|gemini|relay)(,(openai|deepseek|dashscope|zhipu|moonshot|anthropic|xai|gemini|relay))*$' || {
        echo 'Public environment has no valid enabled-provider allowlist.' >&2
        return 1
      }
  [ "$public_have_turnstile_site_key" -eq 1 ] &&
    [ "$public_turnstile_site_key" != replace-with-turnstile-site-key ] &&
    printf '%s\n' "$public_turnstile_site_key" | grep -Eq '^[0-9A-Za-z._-]+$' || {
      echo 'Public environment has no valid Turnstile site key.' >&2
      return 1
    }
  for public_state_id in "$public_source_state_key_id" "$public_source_previous_key_id"; do
    [ -z "$public_state_id" ] ||
      printf '%s\n' "$public_state_id" | grep -Eq '^[0-9A-Za-z._-]+$' || {
        echo 'Public environment contains an invalid state key identifier.' >&2
        return 1
      }
  done

  public_target_state_key_id='2026-08-19'
  if [ -n "$public_source_state_key_id" ] &&
     [ "$public_source_state_key_id" != "$public_target_state_key_id" ]; then
    public_target_previous_key_id="$public_source_state_key_id"
  else
    public_target_previous_key_id="$public_source_previous_key_id"
  fi

  # Cloud records belong to accounts; without them the API would refuse to start anyway.
  if [ "$(communicator_value PUBLIC_CLOUD_RECORDS_V1)" = true ] && [ "$(communicator_value PUBLIC_ACCOUNTS_V1)" != true ]; then
    echo 'Cloud records need accounts in the same colour.' >&2
    return 1
  fi

  {
    printf '%s\n' \
      'PUBLIC_ORIGIN=https://snow.xiaob.dev' \
      'PUBLIC_DEVELOPMENT_ORIGINS=' \
      'PUBLIC_ALLOW_INSECURE_DEV=false' \
      'PUBLIC_AUTO_CREATE_SCHEMA=false' \
      'PUBLIC_TRUST_PROXY_HEADERS=true' || return 1
    printf 'PUBLIC_ENABLED_PROVIDERS=%s\n' "$public_enabled_providers" || return 1
    printf 'PUBLIC_STATISTICS_ENABLED=%s\n' "$public_statistics_enabled" || return 1
    printf 'PUBLIC_SUBSCRIPTION_ENABLED=%s\nWEB_CONCURRENCY=1\n' \
      "$public_subscription_enabled" || return 1
    printf 'PUBLIC_CHAT_LATENCY_V2=%s\nPUBLIC_VERIFIED_BLOCK_STREAM=%s\nPUBLIC_MOTION_V2=%s\n' \
      "$public_chat_latency_v2" "$public_verified_block_stream" "$public_motion_v2" || return 1
    printf 'PUBLIC_DIALOGUE_DOMAINS_V2=%s\nPUBLIC_SCENE_ACTIONS_V2=%s\nPUBLIC_SESSION_MEMORY_V2=%s\n' \
      "$public_dialogue_domains_v2" "$public_scene_actions_v2" "$public_session_memory_v2" || return 1
    printf 'PUBLIC_UI_SNOW_ADV=%s\nPUBLIC_PROACTIVE_MESSAGES_ENABLED=%s\nPUBLIC_BYOK_RETENTION_ENABLED=%s\n' \
      "$public_ui_snow_adv" "$public_proactive_messages_enabled" "$public_byok_retention_enabled" || return 1
    printf 'PUBLIC_VOICE_SURVEY_V1=%s\n' "$public_voice_survey_v1" || return 1
    printf 'PUBLIC_OPENAI_PARAMETER_ADAPTER=%s\n' "$public_openai_parameter_adapter" || return 1
    printf 'PUBLIC_STORY_RECALL_RANK_V1=%s\nPUBLIC_STORY_ANNOTATIONS_V1=%s\n' \
      "$public_story_recall_rank_v1" "$public_story_annotations_v1" || return 1
    for key in $communicator_keys; do
      value=false
      for assignment in $communicator_values; do
        case "$assignment" in "$key="*) value="${assignment#*=}"; break ;; esac
      done
      printf '%s=%s\n' "$key" "$value" || return 1
      if [ "$key" = PUBLIC_SPINE_STAGE_V1 ] && [ "$value" = true ]; then
        if [ -n "$public_candidate_sha" ]; then
          frozen_spine_root="/srv/project-snow/media/spine/releases/$public_candidate_sha/public"
        fi
        [ -n "$frozen_spine_root" ] || return 1
        printf 'PUBLIC_SPINE_STAGE_ROOT=%s\n' "$frozen_spine_root" || return 1
      fi
      if [ "$key" = PUBLIC_SCENE_ART_V1 ] && [ "$value" = true ]; then
        if [ -n "$public_candidate_sha" ]; then
          frozen_scene_art_root="/srv/project-snow/media/scene-art/releases/$public_candidate_sha"
        fi
        [ -n "$frozen_scene_art_root" ] || return 1
        printf 'PUBLIC_SCENE_ART_ROOT=%s\n' "$frozen_scene_art_root" || return 1
      fi
      if [ "$key" = PUBLIC_ACCOUNTS_V1 ] && [ "$value" = true ]; then
        printf 'PUBLIC_ACCOUNT_EMAIL_FROM=admin@xiaob.dev\n' || return 1
      fi
      if [ "$key" = PUBLIC_CLOUD_RECORDS_V1 ] && [ "$value" = true ]; then
        printf 'PUBLIC_CLOUD_OBJECT_ROOT=/srv/project-snow/cloud-records\n' || return 1
      fi
    done
    printf 'PROJECT_SNOW_STYLE_EXAMPLES=%s\n' "$style_examples" || return 1
    printf 'PROJECT_SNOW_STYLE_SIGNATURE_GUARD=%s\n' "$style_signature_guard" || return 1
    printf 'PROJECT_SNOW_STYLE_SIGNATURE_PROMPT=%s\n' "$style_signature_prompt" || return 1
    printf 'PROJECT_SNOW_STYLE_REGISTER_GUARD=%s\n' "$style_register_guard" || return 1
    printf 'PROJECT_SNOW_STYLE_REGISTER_PROMPT=%s\n' "$style_register_prompt" || return 1
    printf 'PROJECT_SNOW_STYLE_SHARED_FACTS=%s\n' "$style_shared_facts" || return 1
    printf 'PROJECT_SNOW_STYLE_SITUATIONAL_CUES=%s\n' "$style_situational_cues" || return 1
    printf 'PROJECT_SNOW_STYLE_FALLBACK=%s\n' "$style_fallback" || return 1
    printf 'PROJECT_SNOW_STYLE_COPY=%s\n' "$style_copy" || return 1
    printf 'PROJECT_SNOW_STYLE_WINDOW=%s\n' "$style_window" || return 1
    printf 'PROJECT_SNOW_STYLE_COEFFICIENT=%s\n' "$style_coefficient" || return 1
    printf 'PROJECT_SNOW_STYLE_EXAMPLE_COUNT=%s\n' "$style_example_count" || return 1
    printf 'PROJECT_SNOW_STYLE_KEEP_REPEATED_LINES=%s\n' "$style_keep_repeated_lines" || return 1
    printf 'PUBLIC_APP_VERSION=%s\nPUBLIC_DATA_VERSION=%s\n' \
      "$candidate_app_version" "$candidate_data_version" || return 1
    printf 'PUBLIC_MEDIA_VERSION=%s\nPUBLIC_MEDIA_ROOT=%s\n' \
      "$candidate_media_version" "$candidate_media_root" || return 1
    printf '%s\n' \
      'PUBLIC_EXPERIENCE_NOTICE_VERSION=0.9.2' \
      'PUBLIC_ARRIVAL_PROBABILITY=1.0' || return 1
    printf 'PUBLIC_STICKER_VERSION=%s\nPUBLIC_STICKER_ROOT=%s\n' \
      "$candidate_sticker_version" "$candidate_sticker_root" || return 1
    printf 'TURNSTILE_SITE_KEY=%s\n' "$public_turnstile_site_key" || return 1
    # Bind policy to the manifest version, not to a previous environment.
    case "$candidate_app_version" in
      2.1.0) printf '%s\n' 'PUBLIC_PRIVACY_POLICY_VERSION=2.1.0' 'PUBLIC_PRIVACY_EFFECTIVE_AT=2026-12-30' || return 1 ;;
      *) printf '%s\n' 'PUBLIC_PRIVACY_POLICY_VERSION=2.0.0' 'PUBLIC_PRIVACY_EFFECTIVE_AT=2026-12-20' || return 1 ;;
    esac
    printf '%s\n' \
      'PUBLIC_TURNSTILE_HOSTNAME=snow.xiaob.dev' \
      'PUBLIC_TURNSTILE_MAX_AGE_SECONDS=300' \
      'PUBLIC_ATTRIBUTION_URL=/public/v1/attributions' \
      'PUBLIC_MAX_PROVIDER_CALLS_PER_ACTION=2' \
      'PUBLIC_BYOK_LIFETIME_HOURS=12' || return 1
    printf 'PUBLIC_STATE_KEY_ID=%s\nPUBLIC_STATE_PREVIOUS_KEY_ID=%s\n' \
      "$public_target_state_key_id" "$public_target_previous_key_id" || return 1
    printf '%s\n' \
      'QDRANT_URL=http://qdrant:6333' \
      'QDRANT_COLLECTION=project_snow_documents' \
      'EMBEDDING_URL=http://embedding:8000' \
      'NEO4J_URI=bolt://neo4j:7687' \
      'NEO4J_USER=neo4j' || return 1
  } > "$output_file" || return 1
  chmod 0600 "$output_file" || return 1
}

if [ ! -r "$static_env" ]; then
  echo "Missing readable static image environment: $static_env" >&2
  exit 66
fi
if [ ! -r "$public_env_source" ]; then
  echo "Missing readable public environment: $public_env_source" >&2
  exit 66
fi
mailer_env_file="/etc/project-snow/feedback-mailer.env"
validate_mailer_env "$mailer_env_file" || exit 66
mailer_database_password_file="/etc/project-snow/secrets/feedback_mailer_database_password"
if [ ! -f "$mailer_database_password_file" ] || [ -L "$mailer_database_password_file" ] ||
   [ ! -r "$mailer_database_password_file" ] || [ ! -s "$mailer_database_password_file" ] ||
   [ "$(stat -c %u "$mailer_database_password_file")" != 0 ] ||
   [ "$(stat -c %a "$mailer_database_password_file")" != 600 ]; then
  echo 'Feedback mailer database password must exist as a root-owned mode-0600 regular file.' >&2
  exit 66
fi
if ! printf '%s' "$sha" | grep -Eq '^[0-9a-f]{40}$'; then
  echo 'Release commit SHA must be 40 lowercase hexadecimal characters.' >&2
  exit 65
fi
if [ -n "$release_attempt_nonce" ] &&
   ! printf '%s\n' "$release_attempt_nonce" | grep -Eq '^[0-9a-f]{64}$'; then
  echo 'Release stage attempt nonce is malformed.' >&2
  exit 65
fi
if [ -z "$release_manifest" ] || [ ! -r "$release_manifest" ]; then
  echo 'A readable verified release manifest is required.' >&2
  exit 71
fi

manifest_schema="$(jq -r '.schema_version // empty' "$release_manifest")"
[ "$manifest_schema" = "project-snow-release-1" ] || {
  echo 'Unsupported release manifest schema.' >&2
  exit 71
}
manifest_commit_sha="$(jq -r '.commit_sha // empty' "$release_manifest")"
[ "$manifest_commit_sha" = "$sha" ] || {
  echo 'Release manifest commit SHA does not match the requested SHA.' >&2
  exit 71
}
manifest_application_image="$(jq -r '.application.image // empty' "$release_manifest")"
manifest_application_digest="$(jq -r '.application.digest // empty' "$release_manifest")"
manifest_embedding_image="$(jq -r '.embedding.image // empty' "$release_manifest")"
manifest_embedding_digest="$(jq -r '.embedding.digest // empty' "$release_manifest")"
if ! printf '%s\n' "$manifest_application_image" | grep -Eq '^[^[:space:]@]+$' ||
   ! printf '%s\n' "$manifest_embedding_image" | grep -Eq '^[^[:space:]@]+$' ||
   ! printf '%s\n' "$manifest_application_digest" | grep -Eq '^sha256:[0-9a-f]{64}$' ||
   ! printf '%s\n' "$manifest_embedding_digest" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  echo 'Release manifest contains invalid image coordinates.' >&2
  exit 71
fi
[ "$PUBLIC_API_IMAGE" = "$manifest_application_image@$manifest_application_digest" ] || {
  echo 'Release manifest application image does not match PUBLIC_API_IMAGE.' >&2
  exit 71
}
[ "$EMBEDDING_IMAGE" = "$manifest_embedding_image@$manifest_embedding_digest" ] || {
  echo 'Release manifest embedding image does not match EMBEDDING_IMAGE.' >&2
  exit 71
}
direct_origin_tls_count="$(jq -r '.direct_origin_tls | if type == "object" then length else 0 end' "$release_manifest")"
[ "$direct_origin_tls_count" -eq 5 ] &&
  [ "$(jq -r '.direct_origin_tls.schema_version // empty' "$release_manifest")" = project-snow-origin-tls-1 ] &&
  [ "$(jq -r '.direct_origin_tls.hostname // empty' "$release_manifest")" = snow.xiaob.dev ] || {
    echo 'Release manifest has an incomplete direct-origin TLS binding.' >&2
    exit 71
  }
for direct_origin_tls_hash in \
  "$(jq -r '.direct_origin_tls.bundle_sha256 // empty' "$release_manifest")" \
  "$(jq -r '.direct_origin_tls.origin_certificate_sha256 // empty' "$release_manifest")" \
  "$(jq -r '.direct_origin_tls.aop_ca_sha256 // empty' "$release_manifest")"; do
  printf '%s\n' "$direct_origin_tls_hash" | grep -Eq '^[0-9a-f]{64}$' || {
    echo 'Release manifest has an invalid direct-origin TLS binding.' >&2
    exit 71
  }
done
for configuration_path in $configuration_paths; do
  expected_configuration_sha="$(jq -r --arg path "$configuration_path" '.configuration_sha256[$path] // empty' "$release_manifest")"
  printf '%s\n' "$expected_configuration_sha" | grep -Eq '^[0-9a-f]{64}$' || {
    echo "Release manifest has no valid hash for $configuration_path." >&2
    exit 71
  }
  actual_configuration_sha="$(sha256sum "$configuration_path" | awk '{print $1}')"
  [ "$actual_configuration_sha" = "$expected_configuration_sha" ] || {
    echo "Release configuration hash mismatch for $configuration_path." >&2
    exit 71
  }
done

# This is the first root-side gate that understands release-runner upgrades.
# It must run before any durable staging write because the legacy c479 runner
# cannot itself detect supplementary Docker groups retained by old sessions.
validate_release_control_contract || exit 78

active_colour=""
if [ ! -e "$active_file" ]; then
  echo 'Active-colour marker is required before staging.' >&2
  exit 67
fi
if [ ! -r "$active_file" ]; then
  echo 'Active-colour marker exists but is not readable.' >&2
  exit 67
fi
active_colour="$(cat "$active_file")"
case "$active_colour" in blue|green) ;; *) echo 'Invalid active-colour marker.' >&2; exit 67 ;; esac
if [ "$active_colour" = "$colour" ]; then
  echo "Refusing to stage active colour '$colour'; choose the inactive colour." >&2
  exit 70
fi

install -d -m 0700 "$colour_env_root" "$colour_release_root"
install -d -m 0755 "$configuration_release_root"
install -d -m 0750 "$public_env_root"
# Bootstrap every durable artifact for the active colour before the first
# staged release. Older installations only have the promoted compose env,
# marker, and manifest at their legacy current paths. A partial bootstrap
# would make the old colour impossible to select through rollback.sh.
if [ -n "$active_colour" ]; then
  bootstrap_colour_env="$colour_env_root/$active_colour.compose.env"
  bootstrap_colour_marker="$colour_release_root/$active_colour"
  bootstrap_colour_manifest="$colour_release_root/$active_colour-manifest.json"

  if [ ! -r "$bootstrap_colour_env" ]; then
    [ -r "$current_env" ] || { echo "Cannot preserve rollback environment for active colour $active_colour." >&2; exit 68; }
    cp "$current_env" "$bootstrap_colour_env"
    chmod 0600 "$bootstrap_colour_env"
  fi
  if [ ! -r "$bootstrap_colour_marker" ]; then
    [ -r "$current_marker" ] || { echo "Cannot preserve rollback marker for active colour $active_colour." >&2; exit 68; }
    cp "$current_marker" "$bootstrap_colour_marker"
    chmod 0600 "$bootstrap_colour_marker"
  fi
  if [ ! -r "$bootstrap_colour_manifest" ]; then
    [ -r "$current_manifest" ] || { echo "Cannot preserve rollback manifest for active colour $active_colour." >&2; exit 68; }
    cp "$current_manifest" "$bootstrap_colour_manifest"
    chmod 0600 "$bootstrap_colour_manifest"
  fi

  read -r bootstrap_marker_colour bootstrap_marker_sha bootstrap_app_image bootstrap_embedding_image < "$bootstrap_colour_marker"
  [ "$bootstrap_marker_colour" = "$active_colour" ] || { echo 'Bootstrap rollback marker colour mismatch.' >&2; exit 69; }
  printf '%s\n' "$bootstrap_marker_sha" | grep -Eq '^[0-9a-f]{40}$' || {
    echo 'Bootstrap rollback marker has an invalid commit SHA.' >&2
    exit 69
  }
  if ! is_immutable_image "$bootstrap_app_image" || ! is_immutable_image "$bootstrap_embedding_image"; then
    echo 'Bootstrap rollback marker images are not immutable digests.' >&2
    exit 69
  fi
  bootstrap_manifest_sha="$(jq -r '.commit_sha // empty' "$bootstrap_colour_manifest")"
  if [ "$bootstrap_manifest_sha" != "$bootstrap_marker_sha" ]; then
    echo 'Bootstrap rollback manifest is invalid.' >&2
    exit 69
  fi
  bootstrap_data_version="$(jq -r '.data_version // empty' "$bootstrap_colour_manifest")"
  case "$bootstrap_data_version" in
    *[!0-9A-Za-z._-]*|'') echo 'Bootstrap rollback manifest has an invalid data version.' >&2; exit 69 ;;
  esac
  bootstrap_data_root="/srv/project-snow/data/releases/$bootstrap_data_version"
  bootstrap_data_manifest="$bootstrap_data_root/manifest.json"
  if [ -L "$bootstrap_data_root" ] || [ ! -r "$bootstrap_data_manifest" ] ||
     [ "$(jq -r '.data_version // empty' "$bootstrap_data_manifest")" != "$bootstrap_data_version" ]; then
    echo "Cannot pin rollback data release $bootstrap_data_version." >&2
    exit 69
  fi
  python3 "$(dirname "$0")/maintenance.py" pin-recovery-env --lock-held \
    --colour "$active_colour" --data-root "$bootstrap_data_root" || exit 69

  bootstrap_config_binding="$colour_release_root/$active_colour-config.json"
  bootstrap_config_root="$configuration_release_root/$bootstrap_marker_sha"
  if [ ! -r "$bootstrap_config_binding" ]; then
    # Old installations did not persist their Compose/edge inputs. Rebuild the
    # first rollback snapshot from the exact commit recorded by the active
    # marker, never from the candidate checkout.
    (
      bootstrap_tmp="$(mktemp -d "$configuration_release_root/$bootstrap_marker_sha.candidate.XXXXXX")"
      bootstrap_binding_tmp="$(mktemp "$bootstrap_config_binding.candidate.XXXXXX")"
      cleanup_bootstrap_snapshot() {
        [ -z "${bootstrap_tmp:-}" ] || rm -rf -- "$bootstrap_tmp"
        [ -z "${bootstrap_binding_tmp:-}" ] || rm -f -- "$bootstrap_binding_tmp"
      }
      trap cleanup_bootstrap_snapshot EXIT HUP INT TERM
      repository_root="$(git rev-parse --show-toplevel)"
      git -C "$repository_root" cat-file -e "$bootstrap_marker_sha^{commit}" || {
        echo "Cannot reconstruct rollback configuration for $bootstrap_marker_sha." >&2
        exit 69
      }
      bootstrap_archive_paths=""
      for bootstrap_base_path in $base_configuration_paths; do
        bootstrap_archive_paths="$bootstrap_archive_paths App/$bootstrap_base_path"
      done
      bootstrap_direct_count=0
      for bootstrap_direct_path in $direct_origin_configuration_paths; do
        if git -C "$repository_root" cat-file -e \
          "$bootstrap_marker_sha:App/$bootstrap_direct_path" 2>/dev/null; then
          bootstrap_archive_paths="$bootstrap_archive_paths App/$bootstrap_direct_path"
          bootstrap_direct_count=$((bootstrap_direct_count + 1))
        fi
      done
      case "$bootstrap_direct_count" in
        0|7) ;;
        4)
          for bootstrap_legacy_path in $legacy_direct_origin_configuration_paths; do
            git -C "$repository_root" cat-file -e \
              "$bootstrap_marker_sha:App/$bootstrap_legacy_path" 2>/dev/null || {
                echo 'Recorded rollback commit has a mixed legacy direct-origin configuration bundle.' >&2
                exit 69
              }
          done
          ;;
        *) echo 'Recorded rollback commit has an incomplete direct-origin configuration bundle.' >&2; exit 69 ;;
      esac
      git -C "$repository_root" archive "$bootstrap_marker_sha" -- $bootstrap_archive_paths |
        tar -x -C "$bootstrap_tmp" --strip-components=1
      if [ -e "$bootstrap_config_root" ]; then
        [ -d "$bootstrap_config_root" ] && [ ! -L "$bootstrap_config_root" ] || {
          echo 'Existing rollback configuration snapshot is not a regular directory.' >&2
          exit 69
        }
        bootstrap_paths="$(configuration_paths_for_root "$bootstrap_tmp")" || exit 69
        existing_bootstrap_paths="$(configuration_paths_for_root "$bootstrap_config_root")" || exit 69
        [ "$bootstrap_paths" = "$existing_bootstrap_paths" ] || {
          echo 'Existing rollback configuration has a different file set than its commit.' >&2
          exit 69
        }
        for bootstrap_path in $bootstrap_paths; do
          [ -f "$bootstrap_config_root/$bootstrap_path" ] &&
            [ ! -L "$bootstrap_config_root/$bootstrap_path" ] &&
            cmp -s "$bootstrap_tmp/$bootstrap_path" "$bootstrap_config_root/$bootstrap_path" || {
              echo "Existing rollback configuration differs from commit: $bootstrap_path." >&2
              exit 69
            }
        done
      else
        find "$bootstrap_tmp" -type f -exec chmod 0444 {} +
        find "$bootstrap_tmp" -type d -exec chmod 0555 {} +
        mv -- "$bootstrap_tmp" "$bootstrap_config_root"
        bootstrap_tmp=""
      fi
      seal_configuration_snapshot "$bootstrap_config_root" || {
        echo 'Rollback configuration snapshot could not be durably sealed.' >&2
        exit 69
      }
      create_config_binding "$active_colour" "$bootstrap_marker_sha" \
        "$bootstrap_config_root" "$bootstrap_binding_tmp"
      mv -f -- "$bootstrap_binding_tmp" "$bootstrap_config_binding"
      bootstrap_binding_tmp=""
    )
  fi
  validate_config_binding "$bootstrap_config_binding" "$active_colour" "$bootstrap_marker_sha" || exit 69
fi

# Preserve both colours before the inactive slot can overwrite the sole
# previous-release records. Anchors remain valid after any later candidate.
python3 "$(dirname "$0")/maintenance.py" anchor --lock-held || exit 78

candidate_env="$(mktemp "$colour_env.candidate.XXXXXX")" || exit 78
candidate_manifest="$(mktemp "$colour_manifest.candidate.XXXXXX")" || exit 78
candidate_marker="$(mktemp "$colour_marker.candidate.XXXXXX")" || exit 78
runner_upgrade_marker_identity="$(stat -c %d:%i "$candidate_marker")" || exit 78
printf '%s\n' "$runner_upgrade_marker_identity" | grep -Eq '^[0-9]+:[0-9]+$' || exit 78
candidate_receipt=""
if [ -n "$release_attempt_nonce" ]; then
  candidate_receipt="$(mktemp "$colour_receipt.candidate.XXXXXX")" || exit 78
  runner_upgrade_receipt_identity="$(stat -c %d:%i "$candidate_receipt")" || exit 78
  printf '%s\n' "$runner_upgrade_receipt_identity" | grep -Eq '^[0-9]+:[0-9]+$' || exit 78
fi
candidate_config_binding_tmp="$(mktemp "$colour_config_binding.candidate.XXXXXX")" || exit 78
candidate_config_root="$configuration_release_root/$sha"
candidate_config_tmp=""
candidate_public_env=""
previous_colour_marker_backup=""
previous_colour_receipt_backup=""
receipt_published=0
public_env_path="$public_env_root/public-$sha.env"
cleanup() {
  cleanup_status=$?
  trap - EXIT HUP INT QUIT TERM PIPE
  if release_runner_commit_is_durable; then
    runner_upgrade_committed=1
    # The marker rename is the application-stage commit point.  The old c479
    # parent runner cannot inspect it, so a signal or closed output pipe after
    # this exact attempt committed must be acknowledged as success; otherwise
    # the parent would restore the old controller while leaving the new runner.
    cleanup_status=0
  fi
  if ! restore_release_runner_if_pending; then
    echo 'CRITICAL: release runner rollback failed; root recovery is required before another release action.' >&2
    exit 78
  fi
  [ -z "${runner_upgrade_new:-}" ] || rm -f -- "$runner_upgrade_new" || true
  if [ "$runner_upgrade_committed" -eq 1 ]; then
    [ -z "${runner_upgrade_backup:-}" ] || rm -f -- "$runner_upgrade_backup" || true
  fi
  [ -z "${candidate_env:-}" ] || rm -f "$candidate_env" || true
  [ -z "${candidate_manifest:-}" ] || rm -f "$candidate_manifest" || true
  [ -z "${candidate_marker:-}" ] || rm -f "$candidate_marker" || true
  [ -z "${candidate_receipt:-}" ] || rm -f "$candidate_receipt" || true
  [ -z "${candidate_config_binding_tmp:-}" ] || rm -f "$candidate_config_binding_tmp" || true
  [ -z "${candidate_config_tmp:-}" ] || rm -rf -- "$candidate_config_tmp" || true
  [ -z "${candidate_public_env:-}" ] || rm -f "$candidate_public_env" || true
  if [ "$stage_publication_recovery_failed" -ne 1 ]; then
    [ -z "${previous_colour_marker_backup:-}" ] || rm -f "$previous_colour_marker_backup" || true
    [ -z "${previous_colour_receipt_backup:-}" ] || rm -f "$previous_colour_receipt_backup" || true
  fi
  exit "$cleanup_status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 131' QUIT
trap 'exit 143' TERM
trap 'exit 141' PIPE

cat "$static_env" > "$candidate_env"
printf '\nPUBLIC_API_IMAGE=%s\nEMBEDDING_IMAGE=%s\n' "$PUBLIC_API_IMAGE" "$EMBEDDING_IMAGE" >> "$candidate_env"
sed -i '/^PUBLIC_MAILER_ENV_FILE=/d' "$candidate_env"
printf 'PUBLIC_MAILER_ENV_FILE=%s\n' "$mailer_env_file" >> "$candidate_env"
chmod 0600 "$candidate_env"

python3 "$(dirname "$0")/maintenance.py" capacity --manifest "$release_manifest" || exit 73
python3 "$(dirname "$0")/maintenance.py" shared-dependency-gate \
  --candidate-environment "$candidate_env" --manifest "$release_manifest" || exit 73

compose() {
  docker compose --env-file "$candidate_env" -f "$candidate_config_root/compose.prod.yml" --profile "$colour" "$@"
}

embedding_changed=1
if [ -r "$current_marker" ]; then
  current_embedding="$(awk '{print $4}' "$current_marker")"
  if [ "$current_embedding" = "$EMBEDDING_IMAGE" ]; then
    embedding_changed=0
  fi
fi

candidate_data_version=""
candidate_data_root=""
candidate_app_version=""
candidate_media_version=""
candidate_media_root=""
candidate_sticker_version=""
candidate_sticker_root=""
if [ -n "$release_manifest" ]; then
  candidate_app_version="$(jq -r '.app_version // empty' "$release_manifest")"
  case "$candidate_app_version" in
    *[!0-9A-Za-z._-]*|'') echo 'Release manifest has an unsafe or missing application version.' >&2; exit 71 ;;
  esac
  candidate_data_version="$(jq -r '.data_version // empty' "$release_manifest")"
  case "$candidate_data_version" in
    *[!0-9A-Za-z._-]*|'') echo 'Release manifest has an unsafe or missing data version.' >&2; exit 71 ;;
  esac
  candidate_data_root="/srv/project-snow/data/releases/$candidate_data_version"
  candidate_data_manifest="$candidate_data_root/manifest.json"
  if [ -L "$candidate_data_root" ] || [ ! -r "$candidate_data_manifest" ] ||
     [ "$(jq -r '.data_version // empty' "$candidate_data_manifest")" != "$candidate_data_version" ]; then
    echo "Data $candidate_data_version must be verified and staged before application staging." >&2
    exit 72
  fi
  candidate_media_version="$(jq -r '.media_version // empty' "$release_manifest")"
  case "$candidate_media_version" in
    *[!0-9A-Za-z._-]*|'') echo 'Release manifest has an unsafe or missing media version.' >&2; exit 71 ;;
  esac
  candidate_media_root="/srv/project-snow/media/releases/$candidate_media_version"
  candidate_media_manifest="$candidate_media_root/manifest.json"
  if [ ! -r "$candidate_media_manifest" ] ||
     [ "$(jq -r '.media_version // empty' "$candidate_media_manifest")" != "$candidate_media_version" ]; then
    echo "Media $candidate_media_version must be downloaded, verified and staged before application staging." >&2
    exit 72
  fi
  candidate_sticker_version="$(jq -r '.sticker_version // empty' "$release_manifest")"
  case "$candidate_sticker_version" in
    *[!0-9A-Za-z._-]*|'') echo 'Release manifest has an unsafe or missing sticker version.' >&2; exit 71 ;;
  esac
  candidate_sticker_root="/srv/project-snow/media/stickers/releases/$candidate_sticker_version"
  candidate_sticker_manifest="$candidate_sticker_root/manifest.json"
  if [ ! -r "$candidate_sticker_manifest" ] ||
     [ "$(jq -r '.media_version // empty' "$candidate_sticker_manifest")" != "$candidate_sticker_version" ]; then
    echo "Sticker media $candidate_sticker_version must be downloaded, verified and staged before application staging." >&2
    exit 73
  fi
fi

if [ -e "$candidate_config_root" ]; then
  [ -d "$candidate_config_root" ] && [ ! -L "$candidate_config_root" ] || {
    echo "Configuration snapshot path for $sha is not a regular directory." >&2
    exit 71
  }
  verify_snapshot_against_manifest "$candidate_config_root" "$release_manifest" || {
    echo "Existing configuration snapshot does not match release $sha." >&2
    exit 71
  }
else
  candidate_config_tmp="$(mktemp -d "$configuration_release_root/$sha.candidate.XXXXXX")"
  for candidate_config_path in $configuration_paths; do
    candidate_config_parent="$(dirname "$candidate_config_path")"
    install -d -m 0755 "$candidate_config_tmp/$candidate_config_parent"
    install -m 0444 "$candidate_config_path" "$candidate_config_tmp/$candidate_config_path"
  done
  verify_snapshot_against_manifest "$candidate_config_tmp" "$release_manifest" || {
    echo "Candidate configuration snapshot does not match its release manifest." >&2
    exit 71
  }
  find "$candidate_config_tmp" -type d -exec chmod 0555 {} +
  mv -- "$candidate_config_tmp" "$candidate_config_root"
  candidate_config_tmp=""
fi
seal_configuration_snapshot "$candidate_config_root" || {
  echo "Configuration snapshot for $sha could not be durably sealed." >&2
  exit 71
}
create_config_binding "$colour" "$sha" "$candidate_config_root" "$candidate_config_binding_tmp"
validate_config_binding "$candidate_config_binding_tmp" "$colour" "$sha" || exit 71

candidate_origin_tls_root="$(install_direct_origin_tls "$candidate_config_root")" || {
  echo 'Direct-origin TLS material could not be installed from the exact release inputs.' >&2
  exit 72
}
sed -i '/^ORIGIN_TLS_ROOT=/d' "$candidate_env"
printf 'ORIGIN_TLS_ROOT=%s\n' "$candidate_origin_tls_root" >> "$candidate_env"
chmod 0600 "$candidate_env"

# Accounts seal addresses, names, hosted keys and cloud records with these keys. They sit in a folder of their
# own, which only the API and the mail worker mount, and staging stops while they are missing or readable by others.
verify_account_keys() {
  account_folder=/etc/project-snow/secrets/accounts
  account_keys="$account_folder/public_account_keys"
  [ -d "$account_folder" ] && [ ! -L "$account_folder" ] &&
    [ "$(stat -c %u:%g:%a "$account_folder")" = 0:0:700 ] || {
      echo 'Account keys need the root-only folder /etc/project-snow/secrets/accounts.' >&2
      return 1
    }
  [ -f "$account_keys" ] && [ ! -L "$account_keys" ] && [ -s "$account_keys" ] || {
    echo 'Account keys are missing.' >&2
    return 1
  }
  case "$(stat -c %u:%g:%a:%h "$account_keys")" in
    0:0:400:1|0:0:600:1) ;;
    *) echo 'Account keys must be one root-only file.' >&2; return 1 ;;
  esac
  [ "$(wc -c < "$account_keys" | tr -d '[:space:]')" -le 4096 ] && [ "$(wc -l < "$account_keys" | tr -d '[:space:]')" -le 1 ] &&
    LC_ALL=C grep -Eqx '[0-9A-Za-z._-]+:[A-Za-z0-9_-]{43}=?(,[0-9A-Za-z._-]+:[A-Za-z0-9_-]{43}=?)*' "$account_keys" || {
      # The shape only: ids and 32-byte keys, newest first. The values never leave the file.
      echo 'Account keys are malformed.' >&2
      return 1
    }
}

# From 2.0.0 the API signs in as project_snow_api, which may only read and write rows. Its password is one
# root-only token; the owner's DSN stays out of the long-running API.
verify_api_database_password() {
  api_password=/etc/project-snow/secrets/api_database_password
  [ -f "$api_password" ] && [ ! -L "$api_password" ] || {
    echo 'The API database password is missing.' >&2
    return 1
  }
  case "$(stat -c %u:%g:%a:%h "$api_password")" in
    0:0:400:1|0:0:600:1) ;;
    *) echo 'The API database password must be one root-only file.' >&2; return 1 ;;
  esac
  api_password_length="$(wc -c < "$api_password" | tr -d '[:space:]')"
  [ "$api_password_length" -ge 32 ] && [ "$api_password_length" -le 512 ] &&
    ! LC_ALL=C grep -q '[[:space:]]' "$api_password" || {
      echo 'The API database password must be one token of 32 to 512 bytes.' >&2
      return 1
    }
}

# The API writes cloud records here as its own user (10001 in the image); nobody else may read them.
verify_cloud_record_root() {
  records=/srv/project-snow/cloud-records
  [ -d "$records" ] && [ ! -L "$records" ] && [ "$(stat -c %u:%g:%a "$records")" = 10001:10001:700 ] || {
    echo 'Cloud records need /srv/project-snow/cloud-records owned by 10001:10001 with mode 0700.' >&2
    return 1
  }
}

if [ -n "$candidate_media_root" ]; then
  candidate_public_env="$(mktemp "$public_env_root/public-$sha.candidate.XXXXXX")"
  build_candidate_public_env "$public_env_source" "$candidate_public_env" "$sha" || exit 66
  if grep -Fqx 'PUBLIC_SPINE_STAGE_V1=true' "$candidate_public_env"; then
    python3 "$(dirname "$0")/verify_spine_release.py" \
      "/srv/project-snow/media/spine/releases/$sha" \
      "$(dirname "$0")/candidate-flags/2.0.0-spine.sha256" --with-wardrobe || exit 72
  fi
  if grep -Fqx 'PUBLIC_SCENE_ART_V1=true' "$candidate_public_env"; then
    python3 "$(dirname "$0")/verify_scene_art_release.py" \
      "/srv/project-snow/media/scene-art/releases/$sha" \
      "$(dirname "$0")/candidate-flags/2.0.0-scene-art.sha256" || exit 72
  fi
  if grep -Fqx 'PUBLIC_ACCOUNTS_V1=true' "$candidate_public_env"; then
    verify_account_keys || exit 72
  fi
  if grep -Fqx 'PUBLIC_CLOUD_RECORDS_V1=true' "$candidate_public_env"; then
    verify_cloud_record_root || exit 72
  fi
  sed -i '/^PUBLIC_ENV_FILE=/d' "$candidate_env"
  printf 'PUBLIC_ENV_FILE=%s\n' "$candidate_public_env" >> "$candidate_env"
  sed -i '/^PUBLIC_DATA_ROOT=/d' "$candidate_env"
  printf 'PUBLIC_DATA_ROOT=%s\nPUBLIC_MEDIA_VERSION=%s\nPUBLIC_MEDIA_ROOT=%s\n' \
    "$candidate_data_root" "$candidate_media_version" "$candidate_media_root" >> "$candidate_env"
  chmod 0600 "$candidate_env"
fi

verify_api_database_password || exit 72

service="public-api-$colour"
python3 "$(dirname "$0")/maintenance.py" candidate-record --lock-held \
  --colour "$colour" --manifest "$release_manifest" || exit 73
compose pull "$service"
if [ "$embedding_changed" -eq 1 ]; then
  compose pull embedding
else
  echo 'Embedding digest unchanged; skipping image pull.'
fi
compose run --rm --no-deps "$service" \
  python -m backend.snow_app.data_loader --release-root "$candidate_data_root" --verify-only
# Shared dependencies belong to their own maintenance lifecycle. Compose run
# and up must never reconcile them from a candidate configuration snapshot.
# Only the owner migrates. Its DSN is mounted into this one-off run, never into the long-running API.
compose run --rm --no-deps \
  -v /etc/project-snow/secrets/public_database_url:/run/host-secrets/public_database_url:ro \
  -e PUBLIC_DATABASE_URL_FILE=/run/project-snow-secrets/public_database_url \
  "$service" alembic upgrade head
postgres_ready=0
attempt=0
while [ "$attempt" -lt 30 ]; do
  if compose exec -T --user postgres postgres pg_isready -U project_snow -d project_snow >/dev/null 2>&1; then
    postgres_ready=1
    break
  fi
  attempt=$((attempt + 1))
  sleep 2
done
if [ "$postgres_ready" -ne 1 ]; then
  echo 'PostgreSQL did not become ready for logging-policy reload.' >&2
  exit 73
fi
compose exec -T --user postgres postgres pg_ctl reload -D /var/lib/postgresql/data
postgres_logging="$(compose exec -T --user postgres postgres \
  psql -U project_snow -d project_snow -At -F '|' -v ON_ERROR_STOP=1 \
  -c "SELECT current_setting('log_statement'), current_setting('log_min_duration_statement'), current_setting('log_min_error_statement'), current_setting('log_parameter_max_length'), current_setting('log_parameter_max_length_on_error')")"
[ "$postgres_logging" = 'none|-1|panic|0|0' ] || {
  echo "PostgreSQL logging policy is unsafe: $postgres_logging" >&2
  exit 73
}
# The migration creates a NOLOGIN least-privilege role. Rotate it to the
# root-only deployment secret only after statement/parameter logging is known
# to be disabled. The secret stays inside the Postgres container, is supplied
# to psql over stdin, and never appears in argv, Compose interpolation or logs.
if ! compose exec -T --user root postgres sh -s <<'PROJECT_SNOW_MAILER_ROLE'
set -eu
umask 077
# Even if the static ALTER statement fails, never let PostgreSQL attach the
# statement (which contains a reversible hex encoding) to an error log.
PGOPTIONS='-c log_min_error_statement=panic'
export PGOPTIONS
secret_path=/run/secrets/feedback_mailer_database_password
if [ ! -f "$secret_path" ] || [ ! -s "$secret_path" ]; then
  echo 'Missing required feedback mailer database password secret.' >&2
  exit 1
fi
secret_owner="$(stat -c %u "$secret_path")"
secret_mode="$(stat -c %a "$secret_path")"
[ "$secret_owner" = 0 ] && { [ "$secret_mode" = 400 ] || [ "$secret_mode" = 600 ]; } || {
  echo 'Feedback mailer database password must be a root-only file.' >&2
  exit 1
}
mailer_password="$(cat "$secret_path")"
password_length="$(printf '%s' "$mailer_password" | wc -c | tr -d '[:space:]')"
[ "$password_length" -ge 32 ] || {
  echo 'Feedback mailer database password must contain at least 32 bytes.' >&2
  exit 1
}
if printf '%s' "$mailer_password" | LC_ALL=C grep -q '[[:space:]]'; then
  echo 'Feedback mailer database password must be a single token without whitespace.' >&2
  exit 1
fi
password_hex="$(printf '%s' "$mailer_password" | od -An -tx1 -v | tr -d '[:space:]')"
unset mailer_password
role_count="$(psql -X -U project_snow -d project_snow -At -v ON_ERROR_STOP=1 \
  -c "SELECT count(*) FROM pg_roles WHERE rolname = 'project_snow_feedback_mailer'")"
[ "$role_count" = 1 ] || {
  echo 'Feedback mailer database role is missing after migration.' >&2
  exit 1
}
{
  printf '%s\n' '\set ON_ERROR_STOP on'
  printf "SELECT format('ALTER ROLE %%I LOGIN PASSWORD %%L', 'project_snow_feedback_mailer', convert_from(decode('%s', 'hex'), 'UTF8')) \\gexec\n" "$password_hex"
} | psql -X -q -U project_snow -d project_snow >/dev/null 2>&1 || {
  unset password_hex
  echo 'Failed to rotate the feedback mailer database role.' >&2
  exit 1
}
unset password_hex
role_can_login="$(psql -X -U project_snow -d project_snow -At -v ON_ERROR_STOP=1 \
  -c "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'project_snow_feedback_mailer'")"
[ "$role_can_login" = t ] || {
  echo 'Feedback mailer database role did not become login-capable.' >&2
  exit 1
}
PROJECT_SNOW_MAILER_ROLE
then
  echo 'Feedback mailer database credential preparation failed.' >&2
  exit 73
fi
# The API's own role (rows only, migration 0017) gets its password from the owner in a one-off run, after the
# logging policy above is known to be safe. Only a SCRAM verifier reaches PostgreSQL; the shared database
# service itself is not recreated or given new mounts.
if ! compose run --rm --no-deps -T \
  -v /etc/project-snow/secrets/public_database_url:/run/host-secrets/public_database_url:ro \
  -e PUBLIC_DATABASE_URL_FILE=/run/project-snow-secrets/public_database_url \
  "$service" python -m backend.snow_app.api_role; then
  echo 'API database role preparation failed.' >&2
  exit 73
fi
# Default loading is stage-only: it creates/verifies the exact versioned
# Qdrant collection and Neo4j dataset without changing legacy serving pointers.
if ! compose run --rm --no-deps -T "$service" python - <<'PROJECT_SNOW_DATA_DEPENDENCIES'
import socket
import time

pending = {("qdrant", 6333), ("neo4j", 7687)}
deadline = time.monotonic() + 60
while pending and time.monotonic() < deadline:
    for target in tuple(pending):
        try:
            with socket.create_connection(target, timeout=2):
                pending.remove(target)
        except OSError:
            pass
    if pending:
        time.sleep(1)
if pending:
    names = ", ".join(f"{host}:{port}" for host, port in sorted(pending))
    raise SystemExit(f"Data dependencies did not become reachable: {names}")
PROJECT_SNOW_DATA_DEPENDENCIES
then
  echo 'Qdrant or Neo4j did not become reachable before staged data loading.' >&2
  exit 73
fi
compose run --rm --no-deps "$service" \
  python -m backend.snow_app.data_loader --release-root "$candidate_data_root"
# Only the inactive API is started. Caddy, origin-edge and cloudflared keep
# serving the current colour until promote.sh is explicitly invoked.
compose up -d --no-deps "$service"
ready=0
attempt=0
while [ "$attempt" -lt 30 ]; do
  if compose exec -T "$service" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/public/v1/health/ready', timeout=5).read()" >/dev/null 2>&1; then
    ready=1
    break
  fi
  attempt=$((attempt + 1))
  sleep 2
done
if [ "$ready" -ne 1 ]; then
  echo 'Staged public API did not become ready within 60 seconds.' >&2
  compose logs --tail=100 "$service" >&2 || true
  exit 73
fi
compose exec -T "$service" python /app/public_smoke.py http://127.0.0.1:8000 --mode internal

candidate_container_ids="$(compose ps -q "$service" 2>/dev/null || true)"
candidate_container_count="$(printf '%s\n' "$candidate_container_ids" | awk 'NF { count += 1 } END { print count + 0 }')"
[ "$candidate_container_count" -eq 1 ] || {
  echo 'Expected exactly one staged API container.' >&2
  exit 73
}
candidate_container_id="$(printf '%s\n' "$candidate_container_ids" | awk 'NF { print; exit }')"
printf '%s\n' "$candidate_container_id" | grep -Eq '^[0-9a-f]{12,64}$' || {
  echo 'Staged API container identifier is invalid.' >&2
  exit 73
}

# Candidate acceptance stays on Docker's internal app network.  This avoids a
# second host listener and, critically, does not give the API a non-internal
# default route that could bypass the allowlisted egress proxy.
candidate_app_network=project-snow-public_app
candidate_data_network=project-snow-public_data
candidate_egress_network=project-snow-public_egress-client
candidate_networks="$(docker inspect "$candidate_container_id")"
printf '%s\n' "$candidate_networks" | jq -e \
  --arg app "$candidate_app_network" \
  --arg data "$candidate_data_network" \
  --arg egress "$candidate_egress_network" '
    length == 1 and
    .[0].State.Running == true and
    ((.[0].HostConfig.PortBindings // {}) | length == 0) and
    ((.[0].NetworkSettings.Networks | keys | sort) == ([$app, $data, $egress] | sort))
  ' >/dev/null || {
    echo 'Staged API network attachment is not the exact internal-only policy.' >&2
    exit 73
  }

for candidate_network_pair in \
  "app:$candidate_app_network" \
  "data:$candidate_data_network" \
  "egress-client:$candidate_egress_network"; do
  candidate_network_role="${candidate_network_pair%%:*}"
  candidate_network_name="${candidate_network_pair#*:}"
  docker network inspect "$candidate_network_name" |
    jq -e --arg role "$candidate_network_role" '
      length == 1 and
      .[0].Driver == "bridge" and
      .[0].Internal == true and
      .[0].Labels["com.docker.compose.project"] == "project-snow-public" and
      .[0].Labels["com.docker.compose.network"] == $role
    ' >/dev/null || {
      echo "Staged API network policy is invalid for $candidate_network_role." >&2
      exit 73
    }
done

candidate_app_network_metadata="$(docker network inspect "$candidate_app_network")"
candidate_app_subnet="$(printf '%s\n' "$candidate_app_network_metadata" | jq -r '
  [.[0].IPAM.Config[]?.Subnet | select(contains(":") | not)] |
  if length == 1 then .[0] else empty end
')"
candidate_internal_ip="$(printf '%s\n' "$candidate_networks" | jq -r \
  --arg app "$candidate_app_network" '.[0].NetworkSettings.Networks[$app].IPAddress // empty')"
[ -n "$candidate_app_subnet" ] && [ -n "$candidate_internal_ip" ] &&
  python3 -c 'import ipaddress, sys; address = ipaddress.ip_address(sys.argv[1]); subnet = ipaddress.ip_network(sys.argv[2], strict=True); raise SystemExit(0 if address.version == 4 and address in subnet else 1)' \
    "$candidate_internal_ip" "$candidate_app_subnet" || {
      echo 'Staged API internal acceptance address is invalid.' >&2
      exit 73
    }

candidate_internal_endpoint="http://$candidate_internal_ip:8000/public/v1/health/live"
candidate_acceptance_ready=0
candidate_acceptance_attempt=0
while [ "$candidate_acceptance_attempt" -lt 10 ]; do
  if /usr/bin/curl -q --noproxy '*' --fail --silent --show-error --max-time 5 \
       -H 'Host: snow.xiaob.dev' "$candidate_internal_endpoint" 2>/dev/null |
     jq -e --arg version "$candidate_app_version" \
       '.status == "ok" and .version == $version' >/dev/null 2>&1; then
    candidate_acceptance_ready=1
    break
  fi
  candidate_acceptance_attempt=$((candidate_acceptance_attempt + 1))
  sleep 1
done
[ "$candidate_acceptance_ready" -eq 1 ] || {
  echo 'Staged API is not reachable on its internal SSH acceptance target.' >&2
  exit 73
}

# Verify the installed shared firewall after the staged application gates.
# Ordinary staging cannot reinstall units, refresh rules or restart timers.
install_direct_origin_firewall "$candidate_config_root" || {
  echo 'Direct-origin firewall verification or bootstrap failed.' >&2
  exit 73
}

# Finish and fsync every candidate before replacing the runner.  The remaining
# publication steps are same-filesystem renames followed by parent-directory
# fsyncs, with the colour marker deliberately last as the commit record.
if [ -n "$candidate_public_env" ]; then
  sed -i "s|^PUBLIC_ENV_FILE=.*|PUBLIC_ENV_FILE=$public_env_path|" "$candidate_env" || exit 78
  fsync_release_path "$candidate_public_env" || exit 78
fi
printf '%s\n' "$colour $sha $PUBLIC_API_IMAGE $EMBEDDING_IMAGE" > "$candidate_marker" || exit 78
chmod 0600 "$candidate_marker" || exit 78
fsync_release_path "$candidate_marker" || exit 78
if [ -n "$release_attempt_nonce" ]; then
  printf '%s\n' "project-snow-stage-receipt-1 $release_attempt_nonce $colour $sha $PUBLIC_API_IMAGE $EMBEDDING_IMAGE" > "$candidate_receipt" || exit 78
  chmod 0600 "$candidate_receipt" || exit 78
  fsync_release_path "$candidate_receipt" || exit 78
fi
if [ -n "$release_manifest" ]; then
  cp -- "$release_manifest" "$candidate_manifest" || exit 78
  chmod 0600 "$candidate_manifest" || exit 78
  fsync_release_path "$candidate_manifest" || exit 78
fi
fsync_release_path "$candidate_env" || exit 78
fsync_release_path "$candidate_config_binding_tmp" || exit 78

# Keep a same-directory copy only to undo a visible marker rename if the
# subsequent directory fsync fails.  It is never used as a successful binding.
if [ -e "$colour_marker" ] || [ -L "$colour_marker" ]; then
  [ -f "$colour_marker" ] && [ ! -L "$colour_marker" ] &&
    [ "$(stat -c %u:%g:%a:%h "$colour_marker" 2>/dev/null || true)" = 0:0:600:1 ] || {
      echo 'Existing colour marker is unsafe and cannot be transactionally replaced.' >&2
      exit 78
    }
  previous_colour_marker_backup="$(mktemp "$colour_marker.rollback.XXXXXX")" || exit 78
  cp -- "$colour_marker" "$previous_colour_marker_backup" || exit 78
  chmod 0600 "$previous_colour_marker_backup" || exit 78
  [ "$(stat -c %u:%g:%a:%h "$previous_colour_marker_backup" 2>/dev/null || true)" = 0:0:600:1 ] || exit 78
  fsync_release_path "$previous_colour_marker_backup" || exit 78
fi
if [ -n "$release_attempt_nonce" ] &&
   { [ -e "$colour_receipt" ] || [ -L "$colour_receipt" ]; }; then
  [ -f "$colour_receipt" ] && [ ! -L "$colour_receipt" ] &&
    [ "$(stat -c %u:%g:%a:%h "$colour_receipt" 2>/dev/null || true)" = 0:0:600:1 ] || {
      echo 'Existing stage receipt is unsafe and cannot be transactionally replaced.' >&2
      exit 78
    }
  previous_colour_receipt_backup="$(mktemp "$colour_receipt.rollback.XXXXXX")" || exit 78
  cp -- "$colour_receipt" "$previous_colour_receipt_backup" || exit 78
  chmod 0600 "$previous_colour_receipt_backup" || exit 78
  [ "$(stat -c %u:%g:%a:%h "$previous_colour_receipt_backup" 2>/dev/null || true)" = 0:0:600:1 ] || exit 78
  fsync_release_path "$previous_colour_receipt_backup" || exit 78
fi

# Upgrade only after the candidate and first firewall update have passed, but
# before the durable colour binding is committed.  A normal failure after the
# atomic runner rename restores the exact predecessor from the same filesystem.
install_verified_release_runner || {
  echo 'Exact release runner self-upgrade failed.' >&2
  exit 78
}

if [ -n "$candidate_public_env" ]; then
  mv -f -- "$candidate_public_env" "$public_env_path" || exit 78
  candidate_public_env=""
  fsync_release_path "$public_env_root" || exit 78
fi
mv -f -- "$candidate_env" "$colour_env" || exit 78
candidate_env=""
fsync_release_path "$colour_env_root" || exit 78
if [ -n "$release_manifest" ]; then
  mv -f -- "$candidate_manifest" "$colour_manifest" || exit 78
  candidate_manifest=""
fi
mv -f -- "$candidate_config_binding_tmp" "$colour_config_binding" || exit 78
candidate_config_binding_tmp=""
fsync_release_path "$colour_release_root" || exit 78

commit_colour_marker || exit 78

printf '%s\n' "Staged $colour $sha without changing active traffic."
printf '%s\n' "Private acceptance target: $candidate_internal_ip:8000 (SSH tunnel only)"
printf '%s\n' 'Promote only after acceptance with: ./ops/promote.sh <colour>'
