from __future__ import annotations

import hashlib
from copy import deepcopy
from contextlib import contextmanager
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch


class DeploymentContractTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app_root = Path(__file__).resolve().parents[1]

    def read(self, relative: str) -> str:
        return (self.app_root / relative).read_text(encoding="utf-8")

    def run_posix_shell(self, script: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        candidates = (
            "C:/Program Files/Git/bin/bash.exe",
            shutil.which("sh"),
            shutil.which("bash"),
        )
        shell = next((Path(candidate) for candidate in candidates if candidate and Path(candidate).is_file()), None)
        self.assertIsNotNone(shell, "A POSIX shell is required for deployment contract tests.")
        with tempfile.TemporaryDirectory() as temporary_root:
            script_path = Path(temporary_root) / "contract.sh"
            script_path.write_text(script, encoding="utf-8", newline="\n")
            return subprocess.run(
                [str(shell), str(script_path), *arguments],
                check=False,
                capture_output=True,
                text=True,
            )

    def test_neo4j_uses_file_backed_auth(self) -> None:
        compose = self.read("compose.prod.yml")
        entrypoint = self.read("infra/neo4j-entrypoint.sh")
        self.assertIn("/etc/project-snow/secrets/neo4j_auth:/run/host-secrets/neo4j_auth:ro", compose)
        self.assertIn('entrypoint: ["/bin/bash", "/opt/project-snow/neo4j-entrypoint.sh"]', compose)
        self.assertIn('export NEO4J_AUTH_FILE="$runtime_dir/neo4j_auth"', entrypoint)
        self.assertIn('install -o neo4j -g neo4j -m 0700 -d "$runtime_dir"', entrypoint)
        self.assertIn(
            'install -o neo4j -g neo4j -m 0400 "$source_file" "$runtime_dir/neo4j_auth"',
            entrypoint,
        )
        self.assertNotIn("NEO4J_AUTH:?", compose)

    def test_database_and_egress_services_can_bind_inside_the_compose_network(self) -> None:
        postgres = self.read("infra/postgres/postgresql.conf")
        compose = self.read("compose.prod.yml")
        squid = self.read("infra/egress-squid.conf")
        self.assertIn("listen_addresses = '*'", postgres)
        self.assertIn("command: [\"neo4j\"]", compose)
        self.assertIn("uid=13,gid=13,mode=0750", compose)
        self.assertIn("cache_log /var/log/squid/cache.log", squid)
        self.assertIn("access_log stdio:/var/log/squid/access.log", squid)
        self.assertIn("cache_store_log none", squid)
        self.assertIn("pinger_enable off", squid)
        self.assertIn("log_statement = 'none'", postgres)
        self.assertIn("log_min_duration_statement = -1", postgres)
        self.assertIn("log_min_error_statement = 'panic'", postgres)
        self.assertIn("log_parameter_max_length = 0", postgres)
        self.assertIn("log_parameter_max_length_on_error = 0", postgres)

    def test_admin_is_published_only_on_loopback_through_an_internal_network(self) -> None:
        compose = self.read("compose.prod.yml")
        admin_start = compose.index("  admin:\n")
        admin_end = compose.index("\n  caddy:\n", admin_start)
        admin = compose[admin_start:admin_end]
        networks_start = compose.index("\nnetworks:\n")
        networks = compose[networks_start:]
        self.assertIn('"127.0.0.1:19090:19090"', admin)
        self.assertIn("networks: [data, management]", admin)
        self.assertIn('"--no-access-log"', admin)
        self.assertIn("  management:\n", networks)
        self.assertIn("  management:\n    internal: true", networks)

    def test_public_api_bootstraps_root_only_secrets_then_drops_privileges(self) -> None:
        compose = self.read("compose.prod.yml")
        dockerfile = self.read("infra/public-api.Dockerfile")
        entrypoint = self.read("infra/public-entrypoint.sh")
        self.assertNotIn("/etc/project-snow/secrets:/run/host-secrets:ro", compose)
        self.assertIn(
            "/etc/project-snow/secrets/public_database_url:/run/host-secrets/public_database_url:ro",
            compose,
        )
        self.assertIn("/run/project-snow-secrets:rw,noexec,nosuid,size=1m,mode=0700", compose)
        self.assertIn("PUBLIC_DATABASE_URL_FILE: /run/project-snow-secrets/public_database_url", compose)
        self.assertIn("apt-get upgrade -y --no-install-recommends", dockerfile)
        self.assertIn("apt-get install -y --no-install-recommends gosu", dockerfile)
        self.assertIn('ENTRYPOINT ["/app/infra/public-entrypoint.sh"]', dockerfile)
        self.assertIn('"--no-access-log"', dockerfile)
        self.assertIn('install -o snow -g snow -m 0400', entrypoint)
        self.assertIn('exec gosu snow "$@"', entrypoint)
        self.assertNotIn("/etc/project-snow/secrets:/run/secrets:ro", compose)

    def test_reused_public_dependencies_are_explicit_and_application_is_replaced(self) -> None:
        dockerfile = self.read("infra/public-api.Dockerfile")
        spec = importlib.util.spec_from_file_location("public_runtime_base_contract", self.app_root / "scripts" / "verify_public_runtime_base.py")
        runtime_base = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime_base)
        self.assertTrue(dockerfile.startswith("ARG RUNTIME_DEPENDENCY_STAGE=refreshed-runtime\n"))
        pinned_start = dockerfile.index(f"FROM {runtime_base.APPROVED_IMAGE} AS pinned-runtime")
        final_start = dockerfile.index("FROM ${RUNTIME_DEPENDENCY_STAGE} AS runtime")
        fresh, pinned, final = dockerfile[:pinned_start], dockerfile[pinned_start:final_start], dockerfile[final_start:]
        self.assertIn("AS refreshed-runtime", fresh)
        self.assertIn("apt-get upgrade -y --no-install-recommends", fresh)
        self.assertIn("pip install --no-cache-dir --require-hashes", fresh)
        self.assertNotIn("APP_REVISION", fresh)
        self.assertNotIn("APP_REVISION", pinned)
        self.assertIn("python -I -B /tmp/project-snow-base/verify_public_runtime_base.py", pinned)
        self.assertIn("--candidate-lock /tmp/project-snow-base/requirements-public.txt", pinned)
        self.assertNotIn("pip install", pinned)
        self.assertNotIn("apt-get", pinned)
        self.assertLess(final.index("WORKDIR /\n"), final.index("RUN rm -rf /app && mkdir /app"))
        self.assertLess(final.index("RUN rm -rf /app && mkdir /app"), final.index("COPY requirements-public.txt ./"))
        self.assertLess(final.index("ARG APP_REVISION"), final.index("--verify --output /app"))
        self.assertIn('org.opencontainers.image.revision="${APP_REVISION}"', final)
        self.assertIn('org.opencontainers.image.source="https://github.com/X1aoB/Project_Snow"', final)
        self.assertIn('ENTRYPOINT ["/app/infra/public-entrypoint.sh"]', final)

    def test_image_workflows_select_verified_reuse_and_preserve_fresh_security_path(self) -> None:
        workflows = self.app_root.parent / ".github" / "workflows"
        ci = (workflows / "ci.yml").read_text(encoding="utf-8")
        publish = (workflows / "publish-images.yml").read_text(encoding="utf-8")
        nightly = (workflows / "nightly-image-security.yml").read_text(encoding="utf-8")
        spec = importlib.util.spec_from_file_location("public_runtime_base_workflows", self.app_root / "scripts" / "verify_public_runtime_base.py")
        runtime_base = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime_base)
        # The approved base is reused only while the committed lock is exactly the approved one; a
        # changed lock must take the fresh dependency build until a published image is re-approved.
        lock = (self.app_root / "requirements-public.txt").read_bytes().replace(b"\r\n", b"\n")
        reuse = hashlib.sha256(lock).hexdigest() == runtime_base.APPROVED_LOCK_SHA256
        expected, other = ("pinned-runtime", "refreshed-runtime") if reuse else ("refreshed-runtime", "pinned-runtime")
        for workflow in (ci, publish):
            self.assertIn(f"RUNTIME_DEPENDENCY_STAGE={expected}", workflow)
            self.assertNotIn(f"RUNTIME_DEPENDENCY_STAGE={other}", workflow)
        self.assertIn("RUNTIME_DEPENDENCY_STAGE=refreshed-runtime", nightly)
        self.assertNotIn("RUNTIME_DEPENDENCY_STAGE=pinned-runtime", nightly)
        self.assertIn("no-cache: true", nightly)
        self.assertIn("pull: true", nightly)
        for workflow in (ci, publish, nightly):
            self.assertIn("--output public-image-inventory.json --expected-source-commit", workflow)
            self.assertIn('--expected-source-commit "$GITHUB_SHA"', workflow)
            self.assertIn("docker run --rm --network none --read-only --entrypoint python", workflow)
            self.assertIn("/tmp/verify.py --manifest /tmp/expected.json --image-root /app", workflow)
            self.assertIn("platforms: linux/amd64", workflow)
            self.assertLess(workflow.index("file: App/infra/public-api.Dockerfile"),
                            workflow.index("python App/scripts/verify_public_image_inventory.py"))
            self.assertLess(workflow.index("python App/scripts/verify_public_image_inventory.py"),
                            workflow.index("uses: aquasecurity/trivy-action@"))
        self.assertIn("provenance: mode=max", publish)
        self.assertIn("sbom: true", publish)
        self.assertIn("project-snow-public:ci -I -B /tmp/verify.py", ci)
        self.assertIn("project-snow-public:nightly-security -I -B /tmp/verify.py", nightly)
        self.assertIn('"$PUBLIC_IMAGE" -I -B /tmp/verify.py', publish)
        self.assertIn("PUBLIC_IMAGE: ${{ steps.images.outputs.public }}@${{ steps.public.outputs.digest }}", publish)
        self.assertIn("image-ref: ${{ steps.images.outputs.public }}@${{ steps.public.outputs.digest }}", publish)

    def test_public_networks_and_secrets_are_least_privilege(self) -> None:
        compose = self.read("compose.prod.yml")
        api = compose[compose.index("x-api: &api"):compose.index("\nservices:")]
        admin = compose[compose.index("  admin:\n"):compose.index("\n  feedback-mailer:")]
        mailer = compose[compose.index("  feedback-mailer:\n"):compose.index("\n  caddy:")]
        egress = compose[compose.index("  egress-proxy:\n"):compose.index("\nvolumes:")]
        self.assertIn("networks: [app, data, egress-client]", api)
        self.assertIn('expose: ["8000"]', api)
        colour_services = compose[
            compose.index("  public-api-blue:\n"):compose.index("\n  admin:")
        ]
        self.assertNotIn("ports:", colour_services)
        self.assertNotIn("outbound", api)
        self.assertNotIn("public_admin_token", api)
        self.assertNotIn("feedback_smtp_password", api)
        self.assertIn(
            "networks: [egress-client, egress-uplink, outbound]", egress
        )
        self.assertIn("x-legacy-outbound-retirement", compose)
        self.assertIn("both-colour-manifests-at-least-0.9", compose)
        self.assertIn("networks: [edge-client, tunnel-uplink]", compose)
        self.assertIn("  egress-client:\n    internal: true", compose)
        self.assertIn("  edge-client:\n    internal: true", compose)
        self.assertIn("public_admin_token", admin)
        self.assertNotIn("turnstile_secret", admin)
        self.assertNotIn("public_credential_key", admin)
        self.assertIn("feedback_smtp_password", mailer)
        self.assertIn("public_qq_key", mailer)
        self.assertNotIn("public_database_url", mailer)
        self.assertNotIn("PUBLIC_ENV_FILE", mailer)
        self.assertIn("PUBLIC_MAILER_ENV_FILE", mailer)
        self.assertIn("feedback_mailer_database_password", mailer)
        self.assertIn("PUBLIC_DATABASE_USER: project_snow_feedback_mailer", mailer)
        self.assertIn(
            "/etc/project-snow/secrets/feedback_mailer_database_password:"
            "/run/secrets/feedback_mailer_database_password:ro",
            compose,
        )
        self.assertIn(
            "/etc/project-snow/secrets/public_qq_key:/run/host-secrets/public_qq_key:ro",
            mailer,
        )
        entrypoint = self.read("infra/public-entrypoint.sh")
        self.assertIn("feedback_mailer_database_password", entrypoint)
        prepare = self.read("ops/prepare_debian.sh")
        self.assertIn("/etc/project-snow/feedback-mailer.env", prepare)
        self.assertIn("chmod 0600 /etc/project-snow/feedback-mailer.env", prepare)
        self.assertIn("openssl rand -base64 48", prepare)
        self.assertIn("feedback_mailer_database_password", prepare)
        self.assertIn("chmod 0400 /etc/project-snow/secrets/feedback_smtp_password", prepare)

    def test_feedback_mailer_role_cannot_read_feedback_content(self) -> None:
        migration = self.read(
            "migrations/versions/20260819_0004_feedback_mailer_role.py"
        )
        self.assertIn("CREATE ROLE project_snow_feedback_mailer NOLOGIN", migration)
        self.assertIn(
            "feedback_id, public_code, created_at, expires_at", migration
        )
        self.assertIn(
            "outbox_id, feedback_id, status, attempt_count, next_attempt_at, locked_until",
            migration,
        )
        self.assertNotIn("body_text", migration)
        self.assertNotIn("context_json", migration)
        self.assertNotIn("qq_cipher", migration)

    def test_feedback_mailer_role_reads_only_requested_notification_details(self) -> None:
        migration = self.read(
            "migrations/versions/20260926_0007_feedback_mailer_details.py"
        )
        self.assertIn(
            "GRANT SELECT (body_text, qq_cipher)",
            migration,
        )
        self.assertNotIn("context_json", migration)
        self.assertNotIn("ip_fingerprint", migration)

    def test_public_edge_blocks_private_health_and_caps_request_bodies(self) -> None:
        caddyfile = self.read("infra/Caddyfile")
        from backend.snow_app.public_main import GROUP_PATHS, GROUP_V2_MAX_BYTES, MAX_BODY_BYTES, RECORD_LIMITS
        from backend.snow_app.chat_images import MAX_ORIGINAL, STREAM

        # The web server must let through what the application itself accepts. Stopping a round needs no room.
        large, = re.findall(r"@large_calls path (.+)", caddyfile)
        others, = re.findall(r"@other_calls not path (.+)", caddyfile)
        self.assertEqual(others, large + " " + STREAM)
        self.assertIn("@image_calls path " + STREAM + "\n", caddyfile)
        self.assertIn("not header Content-Type application/octet-stream", caddyfile)
        self.assertIn("respond @invalid_chat_image 415", caddyfile)
        self.assertEqual(set(large.split()), GROUP_PATHS - {"/public/v2/group/chat/stop"} | set(RECORD_LIMITS))
        sizes = dict(re.findall(r"request_body (@\w+) \{\s+max_size (\d+)", caddyfile))
        self.assertEqual(sizes, {"@large_calls": str(GROUP_V2_MAX_BYTES), "@other_calls": str(MAX_BODY_BYTES),
                                 "@image_calls": str(MAX_ORIGINAL + GROUP_V2_MAX_BYTES)})
        self.assertEqual(set(RECORD_LIMITS.values()), {GROUP_V2_MAX_BYTES})
        self.assertIn("read_body 10s", caddyfile)
        self.assertIn("not host snow.xiaob.dev", caddyfile)
        self.assertIn("not header Origin https://snow.xiaob.dev", caddyfile)
        self.assertIn(
            r"not header_regexp Content-Type `(?i)^application/json([\t ]*;.*)?$`",
            caddyfile,
        )
        self.assertIn("/public/v1/health/ready /public/v1/health/full", caddyfile)
        self.assertIn("respond @private_health 404", caddyfile)
        self.assertIn("Strict-Transport-Security", caddyfile)
        self.assertIn("Cross-Origin-Opener-Policy same-origin", caddyfile)
        self.assertIn("style-src-elem 'self'", caddyfile)
        self.assertIn("style-src-attr 'unsafe-inline'", caddyfile)
        self.assertIn("@privacy_document path /privacy/ /privacy/index.html", caddyfile)
        self.assertIn("path_regexp unversioned_scene", caddyfile)

    def test_direct_origin_is_a_hardened_tcp_only_sidecar(self) -> None:
        compose = self.read("compose.prod.yml")
        origin_caddyfile = self.read("infra/OriginEdge.Caddyfile")
        caddy = compose[compose.index("  caddy:\n"):compose.index("\n  origin-edge:")]
        origin_edge = compose[
            compose.index("  origin-edge:\n"):compose.index("\n  cloudflared:")
        ]
        networks = compose[compose.index("\nnetworks:\n"):]

        self.assertIn("image: ${CADDY_IMAGE:?Set immutable CADDY_IMAGE digest}", origin_edge)
        self.assertIn('      - "443:8443/tcp"', origin_edge)
        self.assertEqual(origin_edge.count("443:8443/tcp"), 1)
        self.assertNotIn("/udp", origin_edge)
        self.assertNotIn("h3", origin_caddyfile)
        self.assertNotIn("ports:", caddy)
        self.assertIn("networks: [edge-client, origin-backend, app]", caddy)
        self.assertIn("networks: [origin-backend, origin-uplink]", origin_edge)
        self.assertNotIn("edge-client", origin_edge)
        self.assertIn('dns: ["127.0.0.1"]', origin_edge)
        self.assertIn("cap_drop: [\"ALL\"]", origin_edge)
        self.assertIn("cap_add: [\"NET_BIND_SERVICE\"]", origin_edge)
        self.assertEqual(origin_edge.count("cap_add:"), 1)
        self.assertIn("security_opt: [\"no-new-privileges:true\"]", origin_edge)
        self.assertIn("read_only: true", origin_edge)
        for material in ("origin-cert.pem", "origin-key.pem", "aop-ca.pem"):
            self.assertIn(
                f"${{ORIGIN_TLS_ROOT:?Set verified immutable origin TLS root}}/{material}",
                origin_edge,
            )
            self.assertIn(f"/run/project-snow-origin/{material}:ro", origin_edge)

        self.assertIn("auto_https off", origin_caddyfile)
        self.assertIn("protocols h1 h2", origin_caddyfile)
        self.assertIn("https://:8443", origin_caddyfile)
        self.assertNotIn("https://snow.xiaob.dev:8443", origin_caddyfile)
        self.assertEqual(origin_caddyfile.count("client_auth"), 1)
        self.assertIn("mode require_and_verify", origin_caddyfile)
        self.assertIn("trust_pool file /run/project-snow-origin/aop-ca.pem", origin_caddyfile)
        self.assertIn("@snow host snow.xiaob.dev", origin_caddyfile)
        self.assertIn("handle @snow", origin_caddyfile)
        self.assertIn("max_size 65536", origin_caddyfile)
        self.assertIn("reverse_proxy http://caddy:8080", origin_caddyfile)
        self.assertIn("respond 421", origin_caddyfile)
        self.assertIn("  cloudflared:\n", compose)
        self.assertIn("networks: [edge-client, tunnel-uplink]", compose)
        self.assertIn("  origin-backend:\n    name: ps-origin1", networks)
        self.assertIn("internal: true", networks[networks.index("  origin-backend:"):networks.index("  origin-uplink:")])
        self.assertIn("com.docker.network.bridge.name: ps-origin1", networks)
        self.assertIn("  origin-uplink:\n    name: ps-origin0", networks)
        self.assertIn("driver: bridge", networks)
        self.assertIn("com.docker.network.bridge.name: ps-origin0", networks)

    def test_deploy_stages_only_the_inactive_colour(self) -> None:
        script = self.read("ops/deploy.sh")
        verify_data = script.index(
            'python -m backend.snow_app.data_loader --release-root "$candidate_data_root" --verify-only'
        )
        load_data = script.index(
            'python -m backend.snow_app.data_loader --release-root "$candidate_data_root"',
            verify_data + 1,
        )
        dependency_probe = script.index("PROJECT_SNOW_DATA_DEPENDENCIES")
        start_api = script.index('compose up -d --no-deps "$service"')
        smoke = script.index("/app/public_smoke.py")
        acceptance_target = script.index("candidate_app_network=project-snow-public_app")
        acceptance_smoke = script.index('candidate_internal_endpoint=')
        stage_env = script.index('mv -f -- "$candidate_env" "$colour_env"')
        self.assertLess(verify_data, load_data)
        self.assertLess(dependency_probe, load_data)
        self.assertLess(load_data, start_api)
        self.assertLess(smoke, stage_env)
        self.assertLess(smoke, acceptance_target)
        self.assertLess(acceptance_target, acceptance_smoke)
        self.assertLess(acceptance_smoke, stage_env)
        self.assertIn('--env-file "$candidate_env"', script)
        self.assertIn("/etc/project-snow/images.env", script)
        self.assertIn("/srv/project-snow/runtime/compose.env", script)
        self.assertIn("active-colour", script)
        self.assertIn("Active-colour marker is required before staging", script)
        self.assertIn("Active-colour marker exists but is not readable", script)
        self.assertIn('case "$active_colour" in blue|green)', script)
        self.assertNotIn("tr -d '[:space:]' < \"$active_file\"", script)
        self.assertIn("Caddy, origin-edge and cloudflared keep", script)
        self.assertNotIn("force-recreate caddy", script)
        self.assertIn(
            'candidate_media_root="/srv/project-snow/media/releases/$candidate_media_version"',
            script,
        )
        self.assertIn("PUBLIC_MEDIA_ROOT=%s", script)
        self.assertIn("must be downloaded, verified and staged", script)
        self.assertIn(
            "public_smoke.py http://127.0.0.1:8000 --mode internal", script
        )
        self.assertIn(
            'candidate_data_root="/srv/project-snow/data/releases/$candidate_data_version"',
            script,
        )
        self.assertIn("PUBLIC_DATA_ROOT=%s", script)
        self.assertIn('--release-root "$candidate_data_root" --verify-only', script)
        self.assertNotIn("data_loader --activate", script)
        self.assertIn('pending = {("qdrant", 6333), ("neo4j", 7687)}', script)
        self.assertIn("time.monotonic() + 60", script)
        self.assertIn("Qdrant or Neo4j did not become reachable", script)
        self.assertNotIn("systemctl restart docker", script)
        self.assertNotIn("force-recreate", script)
        self.assertIn("Staged API network attachment is not the exact internal-only policy", script)
        self.assertIn("Expected exactly one staged API container", script)
        self.assertIn("project-snow-public_app", script)
        self.assertIn("project-snow-public_data", script)
        self.assertIn("project-snow-public_egress-client", script)
        self.assertIn('.HostConfig.PortBindings // {}) | length == 0', script)
        self.assertIn('.Internal == true', script)
        self.assertIn('.Labels["com.docker.compose.project"] == "project-snow-public"', script)
        self.assertIn('.Labels["com.docker.compose.network"] == $role', script)
        self.assertIn("ipaddress.ip_address", script)
        self.assertIn("address in subnet", script)
        self.assertIn("SSH tunnel only", script)
        self.assertIn("-H 'Host: snow.xiaob.dev'", script)
        firewall_install = script.index(
            'install_direct_origin_firewall "$candidate_config_root"'
        )
        self.assertLess(acceptance_smoke, firewall_install)
        self.assertLess(firewall_install, stage_env)

    def test_direct_origin_firewall_is_installed_and_gates_edge_recreation(self) -> None:
        deploy = self.read("ops/deploy.sh")
        promote = self.read("ops/promote.sh")
        service = self.read("ops/project-snow-origin-firewall.service")

        helper_install = deploy.index(
            'install -o root -g root -m 0755 "$firewall_source" "$firewall_binary"'
        )
        unit_install = deploy.index(
            '"$firewall_config_root/ops/project-snow-origin-firewall.service"'
        )
        daemon_reload = deploy.index("systemctl daemon-reload", unit_install)
        first_update = deploy.index('"$firewall_binary" update', daemon_reload)
        enable_units = deploy.index(
            "systemctl enable project-snow-origin-firewall.service "
            "project-snow-origin-firewall.timer",
            first_update,
        )
        systemd_exec_check = deploy.index(
            "systemctl cat --no-pager project-snow-origin-firewall.service",
            enable_units,
        )
        self.assertLess(helper_install, unit_install)
        self.assertLess(unit_install, daemon_reload)
        self.assertLess(daemon_reload, first_update)
        self.assertLess(first_update, enable_units)
        self.assertLess(enable_units, systemd_exec_check)
        firewall_function_start = deploy.index("install_direct_origin_firewall() {")
        firewall_function_end = deploy.index(
            "\n}\n\ninstall_direct_origin_tls()", firewall_function_start
        ) + 2
        firewall_function = deploy[firewall_function_start:firewall_function_end]
        for fail_closed_command in (
            'install -o root -g root -m 0755 "$firewall_source" "$firewall_binary" || return 1',
            '"$systemd_root/project-snow-origin-firewall.service" || return 1',
            '"$systemd_root/project-snow-origin-firewall.timer" || return 1',
            "systemctl daemon-reload || return 1",
            '"$firewall_binary" update || return 1',
            "systemctl enable project-snow-origin-firewall.service "
            "project-snow-origin-firewall.timer || return 1",
            "systemctl start project-snow-origin-firewall.timer || return 1",
            "systemctl is-enabled --quiet project-snow-origin-firewall.service || return 1",
            "systemctl is-enabled --quiet project-snow-origin-firewall.timer || return 1",
            "systemctl is-active --quiet project-snow-origin-firewall.timer || return 1",
        ):
            self.assertIn(fail_closed_command, firewall_function)
        firewall_gate = deploy.index(
            'install_direct_origin_firewall "$candidate_config_root" || {'
        )
        marker_commit = deploy.index("commit_colour_marker || exit 78", firewall_gate)
        self.assertLess(firewall_gate, marker_commit)
        self.assertIn("exit 73", deploy[firewall_gate:marker_commit])
        self.assertIn("/usr/local/sbin/project-snow-origin-firewall", deploy)
        self.assertIn('"$firewall_binary|0:0:755:1"', deploy)
        self.assertIn("project-snow-origin-firewall.service|0:0:644:1", deploy)
        self.assertIn("project-snow-origin-firewall.timer|0:0:644:1", deploy)
        self.assertIn("stat -c %u:%g:%a:%h", deploy)
        self.assertIn(
            "[ \"$firewall_unit_exec_start\" = "
            "'/usr/local/sbin/project-snow-origin-firewall update' ]",
            deploy,
        )
        self.assertIn("systemctl is-enabled --quiet project-snow-origin-firewall.service", deploy)
        self.assertIn("systemctl is-active --quiet project-snow-origin-firewall.timer", deploy)

        update_gate = promote.index("run_origin_firewall update")
        target_switch = promote.index(
            'switch_edge "$colour_env" "$colour_config_root" "$colour"'
        )
        restore_gate = promote.index("run_origin_firewall restore")
        previous_switch = promote.index(
            'switch_edge "$previous_env" "$previous_config_root" "$previous_colour"'
        )
        self.assertLess(update_gate, target_switch)
        self.assertLess(restore_gate, previous_switch)
        self.assertIn("public 443 fail-closed", promote)
        self.assertNotIn("ufw allow 443", deploy)
        self.assertIn("Before=docker.service", service)
        self.assertIn("RequiredBy=docker.service", service)
        self.assertIn(
            "ExecStart=/usr/local/sbin/project-snow-origin-firewall update", service
        )
        self.assertNotIn("/srv/project-snow/app/scripts/cloudflare_origin_firewall.py", service)

    def test_promote_swaps_embedding_only_on_difference_and_only_under_authorization(self) -> None:
        promote = self.read("ops/promote.sh")
        # The swap block is reached only after the API readiness/smoke and the
        # edge switch, and immediately before the durable state commit.
        switch = promote.index('switch_edge "$colour_env" "$colour_config_root" "$colour"')
        swap_guard = promote.index('if ! embedding_running_before="$(running_embedding_image)"; then')
        commit = promote.index("if ! commit_promoted_state; then")
        self.assertLess(switch, swap_guard)
        self.assertLess(swap_guard, commit)
        # The swap runs only when the running embedding differs from the marker.
        self.assertIn('[ "$embedding_running_before" != "$marker_embedding_image" ]; then', promote)
        # A forward promotion (rollback_mode 0) requires the authorized gate.
        self.assertIn('if [ "$rollback_mode" = 0 ]; then', promote[swap_guard:commit])
        self.assertIn('"shared_dependencies": "embedding-swap-authorized"', promote)
        # The target image must be present locally before any recreate.
        self.assertIn('embedding_image_present "$marker_embedding_image"', promote)
        self.assertIn("up -d --no-deps --force-recreate embedding", promote)

    def test_promote_embedding_failure_reverts_previous_digest_and_restores_traffic(self) -> None:
        promote = self.read("ops/promote.sh")
        swap_guard = promote.index('if ! embedding_running_before="$(running_embedding_image)"; then')
        commit = promote.index("if ! commit_promoted_state; then")
        swap_block = promote[swap_guard:commit]
        # On a failed new-embedding health/sanity, recreate the previous digest
        # and restore the previous runtime, then exit non-zero without committing.
        self.assertIn('recreate_embedding_from_env "$previous_env" "$previous_config_root" "$previous_colour"', swap_block)
        self.assertIn("restore_previous_runtime || exit 74", swap_block)
        self.assertIn("exit 73", swap_block)
        # A failed state commit after a successful swap also reverts the embedding.
        commit_block = promote[commit:commit + 900]
        self.assertIn('recreate_embedding_from_env "$previous_env" "$previous_config_root" "$previous_colour"', commit_block)

    def test_promote_egress_probe_failure_also_reverts_a_swapped_embedding(self) -> None:
        promote = self.read("ops/promote.sh")
        # The egress probes run after the embedding swap. Their failure branch must
        # put the previous embedding back before restoring traffic, or the markers
        # name one digest while another keeps running (1.1.0's first promotion).
        failure = promote.index("The recreated egress proxy failed its CONNECT policy probes")
        branch = promote[failure:promote.index("egress_swapped=1", failure)]
        revert = branch.index('recreate_embedding_from_env "$previous_env" "$previous_config_root" "$previous_colour"')
        self.assertIn('if [ "${embedding_swapped:-0}" -eq 1 ]; then', branch[:revert])
        self.assertLess(revert, branch.index("restore_previous_runtime || exit 74"))
        self.assertIn("exit 73", branch)
        self.assertLess(promote.index("embedding_swapped=1"), failure)

    def test_promote_consumes_authorization_only_after_committed_forward_swap(self) -> None:
        promote = self.read("ops/promote.sh")
        self.assertIn("embedding-swap-clear --lock-held", promote)
        commit = promote.index("if ! commit_promoted_state; then")
        clear = promote.index("embedding-swap-clear")
        self.assertLess(commit, clear)
        clear_guard = promote.rindex('if [ "${embedding_swapped:-0}" -eq 1 ] && [ "$rollback_mode" = 0 ]; then', 0, clear)
        self.assertGreaterEqual(clear_guard, commit)

    def test_unchanged_embedding_release_keeps_the_existing_switch_path(self) -> None:
        promote = self.read("ops/promote.sh")
        # The whole swap mechanism is gated on a running-vs-marker digest
        # difference; a normal release with an unchanged embedding never enters
        # it, so the pre-existing colour switch/commit path is identical.
        guard = promote.index('if ! embedding_running_before="$(running_embedding_image)"; then')
        self.assertIn('[ "$embedding_running_before" != "$marker_embedding_image" ]; then',
                      promote[guard:guard + 1200])
        # An unreadable embedding container never lets a different digest be
        # committed: it refuses and restores traffic instead of skipping.
        fail_closed = promote[guard:guard + 1200]
        self.assertIn('[ "${previous_embedding_image:-}" != "${marker_embedding_image:-}" ]', fail_closed)
        self.assertLess(fail_closed.index("restore_previous_runtime || exit 74"),
                        fail_closed.index('[ "$embedding_running_before" != "$marker_embedding_image" ]; then'))
        # Rollback (rollback_mode 1) switches the embedding to the target
        # colour's recorded digest without a fresh authorization.
        self.assertIn('if [ "$rollback_mode" = 0 ]; then', promote)

    def test_rollback_wrapper_delegates_to_promote(self) -> None:
        rollback = self.read("ops/rollback.sh")
        self.assertIn('exec "$script_dir/promote.sh" "$colour" "$expected_sha"', rollback)

    def test_firewall_bootstrap_installs_and_update_failure_stops_before_enable(self) -> None:
        deploy = self.read("ops/deploy.sh")
        function_start = deploy.index("install_direct_origin_firewall() {")
        function_end = deploy.index(
            "\n}\n\ninstall_direct_origin_tls()", function_start
        ) + 2
        firewall_function = deploy[function_start:function_end]
        firewall_function = firewall_function.replace(
            "firewall_binary=/usr/local/sbin/project-snow-origin-firewall",
            'firewall_binary="$test_root/project-snow-origin-firewall"',
        ).replace(
            "systemd_root=/etc/systemd/system",
            'systemd_root="$test_root/systemd"',
        )
        gate_start = deploy.index(
            'install_direct_origin_firewall "$candidate_config_root" || {'
        )
        gate_end = deploy.index("\n}", gate_start) + 2
        firewall_gate = deploy[gate_start:gate_end]
        harness = """\
set -u
test_root=$1
active_colour=""
export FIREWALL_STATUS=$2
candidate_config_root="$test_root/config"
firewall_log="$test_root/firewall.log"
install_log="$test_root/install.log"
systemctl_log="$test_root/systemctl.log"
marker_log="$test_root/marker.log"
export FIREWALL_LOG="$firewall_log"
mkdir -p "$candidate_config_root/infra" "$candidate_config_root/scripts" \
  "$candidate_config_root/ops" "$test_root/systemd"
printf '%s\n' origin-edge > "$candidate_config_root/infra/OriginEdge.Caddyfile"
printf '%s\n' '#!/bin/sh' \
  'printf "%s\\n" update >> "$FIREWALL_LOG"' \
  'exit "$FIREWALL_STATUS"' > "$candidate_config_root/scripts/cloudflare_origin_firewall.py"
printf '%s\n' service > "$candidate_config_root/ops/project-snow-origin-firewall.service"
printf '%s\n' timer > "$candidate_config_root/ops/project-snow-origin-firewall.timer"
install() {
  printf '%s\n' install >> "$install_log"
  while [ "$#" -gt 2 ]; do shift; done
  command cp -- "$1" "$2" || return 1
  command chmod +x "$2" || return 1
}
stat() {
  case "$2" in
    %h) printf '%s\n' 1 ;;
    %u:%g:%a:%h)
      case "$3" in
        *.service|*.timer) printf '%s\n' 0:0:644:1 ;;
        *) printf '%s\n' 0:0:755:1 ;;
      esac
      ;;
    *) command stat "$@" ;;
  esac
}
systemctl() {
  printf '%s\n' "$*" >> "$systemctl_log"
  case "$1" in
    cat) printf '%s\n' 'ExecStart=/usr/local/sbin/project-snow-origin-firewall update' ;;
  esac
  return 0
}
commit_colour_marker() {
  printf '%s\n' committed >> "$marker_log"
}
""" + firewall_function + "\n" + firewall_gate + """
commit_colour_marker
"""
        for update_status in (0, 42):
            with self.subTest(update_status=update_status), tempfile.TemporaryDirectory() as temporary_root:
                root = Path(temporary_root)
                result = self.run_posix_shell(harness, root.as_posix(), str(update_status))
                firewall_calls = (root / "firewall.log").read_text(encoding="utf-8").splitlines()
                systemctl_calls = (root / "systemctl.log").read_text(encoding="utf-8").splitlines()
                install_calls = (root / "install.log").read_text(encoding="utf-8").splitlines()
                self.assertEqual(result.returncode, 73 if update_status else 0, result.stderr)
                self.assertEqual(firewall_calls, ["update"])
                self.assertEqual(install_calls, ["install"] * 3)
                self.assertEqual(systemctl_calls, ["daemon-reload"] if update_status else [
                    "daemon-reload",
                    "enable project-snow-origin-firewall.service project-snow-origin-firewall.timer",
                    "cat --no-pager project-snow-origin-firewall.service",
                    "start project-snow-origin-firewall.timer",
                    "is-enabled --quiet project-snow-origin-firewall.service",
                    "is-enabled --quiet project-snow-origin-firewall.timer",
                    "is-active --quiet project-snow-origin-firewall.timer",
                ])
                self.assertEqual((root / "marker.log").exists(), update_status == 0)

    def test_existing_release_firewall_stage_only_verifies_and_drift_stops_publication(self) -> None:
        deploy = self.read("ops/deploy.sh")
        function_start = deploy.index("install_direct_origin_firewall() {")
        function_end = deploy.index("\n}\n\ninstall_direct_origin_tls()", function_start) + 2
        gate_start = deploy.index('install_direct_origin_firewall "$candidate_config_root" || {')
        gate_end = deploy.index("\n}", gate_start) + 2
        # The top-level stage flow obtains this value itself and rejects absent
        # or invalid markers; an environment override cannot request bootstrap.
        reset = deploy.index('active_colour=""', function_end)
        loaded = deploy.index('active_colour="$(cat "$active_file")"', reset)
        valid = deploy.index('case "$active_colour" in blue|green)', loaded)
        self.assertLess(valid, gate_start)
        harness = """\
set -u
test_root=$1
active_colour=$2
verify_status=$3
candidate_config_root="$test_root/config"
mkdir -p "$candidate_config_root/infra"
printf '%s\n' origin-edge > "$candidate_config_root/infra/OriginEdge.Caddyfile"
install() { printf '%s\n' install >> "$test_root/mutations"; return 88; }
systemctl() { printf '%s\n' "$*" >> "$test_root/mutations"; return 88; }
python3() {
  printf '%s\n' "$1" "$2" "$3" "$4" >> "$test_root/verification"
  return "$verify_status"
}
""" + deploy[function_start:function_end] + "\n" + deploy[gate_start:gate_end] + """
printf '%s\n' committed > "$test_root/committed"
"""
        for active in ("blue", "green"):
            for status in (0, 1):
                with self.subTest(active=active, status=status), tempfile.TemporaryDirectory() as temporary_root:
                    root = Path(temporary_root)
                    result = self.run_posix_shell(harness, root.as_posix(), active, str(status))
                    self.assertEqual(result.returncode, 73 if status else 0, result.stderr)
                    self.assertFalse((root / "mutations").exists())
                    self.assertEqual((root / "verification").read_text(encoding="utf-8").splitlines(), [
                        "-B", "ops/verify_origin_firewall.py", "--configuration-root", (root / "config").as_posix(),
                    ])
                    self.assertEqual((root / "committed").exists(), status == 0)
                    if status:
                        self.assertIn("independent maintenance", result.stderr)

    def test_checkout_controller_propagates_each_critical_git_failure(self) -> None:
        runner = self.read("ops/project-snow-release")
        function_start = runner.index("checkout_controller() {")
        function_end = runner.index("\n}\n\ncurrent_controller_sha()", function_start) + 2
        checkout_function = runner[function_start:function_end]
        for guarded_command in (
            'require_main_commit "$commit_sha" || return 1',
            '-C "$repo" checkout --quiet --force --detach "$commit_sha" || return 1',
            '-C "$repo" reset --quiet --hard "$commit_sha" || return 1',
            '-C "$repo" clean -ffdx >/dev/null || return 1',
            'checked_out_controller="$(git -C "$repo" rev-parse HEAD)" || return 1',
            'checked_out_status="$(git -C "$repo" status --porcelain --untracked-files=no)" || return 1',
        ):
            self.assertIn(guarded_command, checkout_function)

        target_sha = "a" * 40
        harness = (
            """\
set -u
failure=$1
log=$2
repo=/trusted/repo
target_sha="""
            + target_sha
            + """
require_main_commit() {
  printf '%s\n' require >> "$log"
  [ "$failure" != require ]
}
git() {
  operation=unknown
  case " $* " in
    *" checkout "*) operation=checkout ;;
    *" reset "*) operation=reset ;;
    *" clean "*) operation=clean ;;
    *" rev-parse HEAD "*) operation=head ;;
    *" status --porcelain "*) operation=status ;;
  esac
  printf '%s\n' "$operation" >> "$log"
  [ "$failure" != "$operation" ] || return 1
  case "$operation" in
    head) printf '%s\n' "$target_sha" ;;
    status) [ "$failure" != dirty ] || printf '%s\n' dirty ;;
  esac
}
"""
            + checkout_function
            + """
checkout_status=0
checkout_controller "$target_sha" || checkout_status=$?
printf '%s\n' "$checkout_status"
"""
        )
        expected_last_operation = {
            "require": "require",
            "checkout": "checkout",
            "reset": "reset",
            "clean": "clean",
            "head": "head",
            "status": "status",
            "dirty": "status",
        }
        for failure, last_operation in expected_last_operation.items():
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary_root:
                log = Path(temporary_root) / "git.log"
                result = self.run_posix_shell(harness, failure, log.as_posix())
                operations = log.read_text(encoding="utf-8").splitlines()
            self.assertNotEqual(result.stdout.strip(), "0", result.stderr)
            self.assertEqual(operations[-1], last_operation)
        with tempfile.TemporaryDirectory() as temporary_root:
            result = self.run_posix_shell(
                harness, "success", (Path(temporary_root) / "git.log").as_posix()
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "0")

    def test_manifest_validator_retains_signed_digests_and_propagates_failures(self) -> None:
        runner = self.read("ops/project-snow-release")
        function_start = runner.index("validate_release_manifest() {")
        function_end = runner.index("\n}\n\ninstall_manifest_releases()", function_start) + 2
        validate_function = runner[function_start:function_end]
        bindings_start = runner.index('  public_image="$expected_public_image@$(jq -r')
        bindings_end = runner.index('\n  stage_attempt_nonce=', bindings_start)
        image_bindings = runner[bindings_start:bindings_end]
        for guarded_command in (
            'public_digest="$(jq -r \'.application.digest\' "$manifest_path")" || return 1',
            'embedding_digest="$(jq -r \'.embedding.digest\' "$manifest_path")" || return 1',
            'regenerated_manifest="$(mktemp /run/project-snow-release.expected.XXXXXX.json)" || return 1',
            'uploaded_normalized="$(mktemp /run/project-snow-release.uploaded.XXXXXX.json)" || return 1',
            'expected_normalized="$(mktemp /run/project-snow-release.normalized.XXXXXX.json)" || return 1',
            '--output "$regenerated_manifest" >/dev/null || return 1',
            'jq -S \'del(.generated_at)\' "$manifest_path" > "$uploaded_normalized" || return 1',
            'jq -S \'del(.generated_at)\' "$regenerated_manifest" > "$expected_normalized" || return 1',
        ):
            self.assertIn(guarded_command, validate_function)

        target_sha = "b" * 40
        digest = "sha256:" + "c" * 64
        harness = (
            """\
set -u
test_root=$1
failure=$2
expected_public_image=registry.invalid/public
expected_embedding_image=registry.invalid/embedding
app_root=/trusted/app
cleanup_paths=
counter_file="$test_root/mktemp-counter"
normalize_counter="$test_root/normalize-counter"
manifest="$test_root/manifest.json"
printf '%s\n' manifest > "$manifest"
mktemp() {
  count=0
  [ ! -f "$counter_file" ] || count="$(command cat "$counter_file")"
  count=$((count + 1))
  printf '%s\n' "$count" > "$counter_file"
  [ "$failure" != "mktemp$count" ] || return 1
  temporary="$test_root/temp-$count"
  : > "$temporary" || return 1
  printf '%s\n' "$temporary"
}
jq() {
  case " $* " in
    *" -e "*) [ "$failure" != identity ] ;;
    *" .application.digest "*)
      [ "$failure" != public-digest ] || return 1
      printf '%s\n' """
            + digest
            + """
      ;;
    *" .embedding.digest "*)
      [ "$failure" != embedding-digest ] || return 1
      printf '%s\n' """
            + digest
            + """
      ;;
    *" -S "*)
      count=0
      [ ! -f "$normalize_counter" ] || count="$(command cat "$normalize_counter")"
      count=$((count + 1))
      printf '%s\n' "$count" > "$normalize_counter"
      [ "$failure" != "normalize$count" ] || return 1
      printf '%s\n' normalized
      ;;
    *) return 1 ;;
  esac
}
python3() {
  [ "$failure" != generator ]
}
docker() {
  printf '%s\n' "$*" >> "$test_root/forbidden-tag-lookups"
  printf '%s\n' 'Digest: """
            + "sha256:" + "d" * 64
            + """'
}
"""
            + validate_function
            + """
validation_status=0
validate_release_manifest "$manifest" """
            + target_sha
            + """ || validation_status=$?
printf '%s\n' "$validation_status"
if [ "$validation_status" = 0 ]; then
  manifest_copy="$manifest"
"""
            + image_bindings
            + """
  printf '%s\n' "$public_image" "$embedding_image"
fi
"""
        )
        for failure in (
            "identity",
            "public-digest",
            "embedding-digest",
            "mktemp1",
            "mktemp2",
            "mktemp3",
            "generator",
            "normalize1",
            "normalize2",
        ):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary_root:
                result = self.run_posix_shell(
                    harness, Path(temporary_root).as_posix(), failure
                )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotEqual(result.stdout.strip(), "0")
        with tempfile.TemporaryDirectory() as temporary_root:
            result = self.run_posix_shell(
                harness, Path(temporary_root).as_posix(), "success"
            )
            self.assertFalse((Path(temporary_root) / "forbidden-tag-lookups").exists())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "0", f"registry.invalid/public@{digest}", f"registry.invalid/embedding@{digest}",
        ])

    def test_public_environment_builder_propagates_write_and_chmod_failures(self) -> None:
        deploy = self.read("ops/deploy.sh")
        function_start = deploy.index("build_candidate_public_env() {")
        function_end = deploy.index("\n}\n\nif [ ! -r \"$static_env\" ]", function_start) + 2
        build_function = deploy[function_start:function_end]
        self.assertIn('} > "$output_file" || return 1', build_function)
        self.assertIn('chmod 0600 "$output_file" || return 1', build_function)
        self.assertIn(
            '"$candidate_app_version" "$candidate_data_version" || return 1',
            build_function,
        )

        harness = (
            """\
set -u
test_root=$1
failure=$2
source_file="$test_root/public.env"
output_file="$test_root/candidate.env"
if [ "$failure" = redirect ]; then
  output_file="$test_root/missing/candidate.env"
fi
printf '%s\n' \
  'PUBLIC_ENABLED_PROVIDERS=openai' \
  'TURNSTILE_SITE_KEY=fixture-key' > "$source_file"
candidate_app_version=0.9.2
candidate_data_version=data
candidate_media_version=media
candidate_media_root=/media
candidate_sticker_version=stickers
candidate_sticker_root=/stickers
stat() {
  case "$2" in
    %u) printf '%s\n' 0 ;;
    %a) printf '%s\n' 600 ;;
    %h) printf '%s\n' 1 ;;
    *) command stat "$@" ;;
  esac
}
printf() {
  if [ "$failure" = write ] &&
     [ "$1" = 'PUBLIC_APP_VERSION=%s\\nPUBLIC_DATA_VERSION=%s\\n' ]; then
    return 1
  fi
  command printf "$@"
}
chmod() {
  [ "$failure" != chmod ] || return 1
  command chmod "$@"
}
"""
            + build_function
            + """
build_status=0
build_candidate_public_env "$source_file" "$output_file" || build_status=$?
printf '%s\n' "$build_status"
"""
        )
        for failure in ("write", "redirect", "chmod"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary_root:
                result = self.run_posix_shell(
                    harness, Path(temporary_root).as_posix(), failure
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotEqual(result.stdout.strip(), "0")
        with tempfile.TemporaryDirectory() as temporary_root:
            result = self.run_posix_shell(
                harness, Path(temporary_root).as_posix(), "success"
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "0")

    def test_statistics_public_environment_is_optional_and_exact_opt_in(self) -> None:
        deploy = self.read("ops/deploy.sh")
        start = deploy.index("build_candidate_public_env() {")
        end = deploy.index('\n}\n\nif [ ! -r "$static_env" ]', start) + 2
        harness = r'''
set -u
test_root=$1
flag=$2
source_file="$test_root/public.env"
output_file="$test_root/candidate.env"
printf '%s\n' 'PUBLIC_ENABLED_PROVIDERS=openai' 'TURNSTILE_SITE_KEY=fixture-key' > "$source_file"
if [ "$flag" != absent ]; then
  printf 'PUBLIC_STATISTICS_ENABLED=%s\n' "$flag" >> "$source_file"
fi
candidate_app_version=1.0.0
candidate_data_version=synthetic-data
candidate_media_version=synthetic-media
candidate_media_root=/synthetic-media
candidate_sticker_version=synthetic-stickers
candidate_sticker_root=/synthetic-stickers
stat() {
  case "$2" in
    %u) printf '%s\n' 0 ;;
    %a) printf '%s\n' 600 ;;
    %h) printf '%s\n' 1 ;;
    *) command stat "$@" ;;
  esac
}
''' + deploy[start:end] + r'''
build_candidate_public_env "$source_file" "$output_file" || exit 1
grep '^PUBLIC_STATISTICS_ENABLED=' "$output_file"
'''
        for flag in ("absent", "false", "true", "True", "1", " true", "true ", ""):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as temporary_root:
                result = self.run_posix_shell(harness, Path(temporary_root).as_posix(), flag)
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = "true" if flag == "true" else "false"
            self.assertEqual(result.stdout.strip(), f"PUBLIC_STATISTICS_ENABLED={expected}")

    def test_feature_public_environment_flags_default_false_and_require_strict_booleans(self) -> None:
        deploy = self.read("ops/deploy.sh")
        start = deploy.index("build_candidate_public_env() {")
        end = deploy.index('\n}\n\nif [ ! -r "$static_env" ]', start) + 2
        build_function = deploy[start:end]
        self.assertIn(
            "PUBLIC_UI_SNOW_ADV|PUBLIC_PROACTIVE_MESSAGES_ENABLED|PUBLIC_BYOK_RETENTION_ENABLED|",
            build_function,
        )
        self.assertIn(
            "PUBLIC_DIALOGUE_DOMAINS_V2|PUBLIC_SCENE_ACTIONS_V2|PUBLIC_SESSION_MEMORY_V2|PUBLIC_UI_SNOW_ADV|\\\n            PUBLIC_PROACTIVE_MESSAGES_ENABLED|PUBLIC_BYOK_RETENTION_ENABLED",
            build_function,
        )

        harness = r'''
set -u
test_root=$1
flag=$2
value=$3
source_file="$test_root/public.env"
output_file="$test_root/candidate.env"
printf '%s\n' 'PUBLIC_ENABLED_PROVIDERS=openai' 'TURNSTILE_SITE_KEY=fixture-key' > "$source_file"
if [ "$flag" != absent ]; then
  printf '%s=%s\n' "$flag" "$value" >> "$source_file"
fi
candidate_app_version=1.0.0
candidate_data_version=synthetic-data
candidate_media_version=synthetic-media
candidate_media_root=/synthetic-media
candidate_sticker_version=synthetic-stickers
candidate_sticker_root=/synthetic-stickers
stat() {
  case "$2" in
    %u) printf '%s\n' 0 ;;
    %a) printf '%s\n' 600 ;;
    %h) printf '%s\n' 1 ;;
    *) command stat "$@" ;;
  esac
}
''' + build_function + r'''
status=0
build_candidate_public_env "$source_file" "$output_file" || status=$?
printf 'status=%s\n' "$status"
if [ "$status" -eq 0 ]; then
  grep '^PUBLIC_\(PROACTIVE_MESSAGES_ENABLED\|BYOK_RETENTION_ENABLED\)=' "$output_file"
fi
'''
        flags = ("PUBLIC_PROACTIVE_MESSAGES_ENABLED", "PUBLIC_BYOK_RETENTION_ENABLED")
        for flag in flags:
            with self.subTest(flag=flag, value="absent"), tempfile.TemporaryDirectory() as temporary_root:
                result = self.run_posix_shell(harness, Path(temporary_root).as_posix(), "absent", "")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("status=0", result.stdout)
            self.assertIn("PUBLIC_PROACTIVE_MESSAGES_ENABLED=false", result.stdout)
            self.assertIn("PUBLIC_BYOK_RETENTION_ENABLED=false", result.stdout)
        for flag in flags:
            for value in ("true", "false"):
                with self.subTest(flag=flag, value=value), tempfile.TemporaryDirectory() as temporary_root:
                    result = self.run_posix_shell(harness, Path(temporary_root).as_posix(), flag, value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("status=0", result.stdout)
                self.assertIn(f"{flag}={value}", result.stdout)
        for flag in flags:
            for value in ("", "TRUE", "1", "yes", " true", '"true"'):
                with self.subTest(flag=flag, value=value), tempfile.TemporaryDirectory() as temporary_root:
                    result = self.run_posix_shell(harness, Path(temporary_root).as_posix(), flag, value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("status=0", result.stdout)
                self.assertIn("Public interface flags must be true or false.", result.stderr)
        # The voice survey ships on; a false in public.env withdraws it.
        survey = harness.replace(r"\(PROACTIVE_MESSAGES_ENABLED\|BYOK_RETENTION_ENABLED\)", "VOICE_SURVEY_V1")
        for flag, value, expected in (("absent", "", "true"), ("PUBLIC_VOICE_SURVEY_V1", "false", "false"),
                                      ("PUBLIC_VOICE_SURVEY_V1", "true", "true")):
            with self.subTest(survey=value), tempfile.TemporaryDirectory() as temporary_root:
                result = self.run_posix_shell(survey, Path(temporary_root).as_posix(), flag, value)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"PUBLIC_VOICE_SURVEY_V1={expected}", result.stdout)
        with tempfile.TemporaryDirectory() as temporary_root:
            result = self.run_posix_shell(survey, Path(temporary_root).as_posix(), "PUBLIC_VOICE_SURVEY_V1", "yes")
        self.assertNotIn("status=0", result.stdout)
        self.assertIn("Public interface flags must be true or false.", result.stderr)

    def test_compose_allows_a_colour_to_pin_verified_media(self) -> None:
        compose = self.read("compose.prod.yml")
        self.assertIn(
            "PUBLIC_MEDIA_ROOT: ${PUBLIC_MEDIA_ROOT:-/srv/project-snow/media/current}",
            compose,
        )

    def test_media_stage_only_does_not_switch_current(self) -> None:
        script = self.read("ops/fetch-promote-media.sh")
        stage = script.index('if [ "$mode" = "stage-only" ]; then')
        promote = script.index('ln -s "$target" "$media_root/current.next"')
        self.assertLess(stage, promote)
        self.assertIn('mode="${2:-promote}"', script)
        self.assertIn("promote|stage-only", script)

    def test_deploy_bootstraps_complete_active_release_for_rollback(self) -> None:
        script = self.read("ops/deploy.sh")
        bootstrap_env = script.index('cp "$current_env" "$bootstrap_colour_env"')
        bootstrap_marker = script.index('cp "$current_marker" "$bootstrap_colour_marker"')
        bootstrap_manifest = script.index(
            'cp "$current_manifest" "$bootstrap_colour_manifest"'
        )
        pull_candidate = script.index('compose pull "$service"')

        self.assertLess(bootstrap_env, pull_candidate)
        self.assertLess(bootstrap_marker, pull_candidate)
        self.assertLess(bootstrap_manifest, pull_candidate)
        self.assertIn('current_marker="/srv/project-snow/releases/current"', script)
        self.assertIn("Cannot preserve rollback environment", script)
        self.assertIn("Cannot preserve rollback marker", script)
        self.assertIn("Cannot preserve rollback manifest", script)
        self.assertIn("Bootstrap rollback marker colour mismatch.", script)
        self.assertIn('bootstrap_manifest_sha="$(jq -r', script)
        self.assertIn(
            '"$bootstrap_manifest_sha" != "$bootstrap_marker_sha"', script
        )
        self.assertIn("Bootstrap rollback manifest is invalid.", script)
        self.assertIn("Cannot pin rollback data release", script)
        self.assertIn("PUBLIC_DATA_ROOT=%s", script)
        self.assertIn('git -C "$repository_root" archive "$bootstrap_marker_sha"', script)
        self.assertIn("project-snow-config-snapshot-1", script)
        self.assertIn('validate_config_binding "$bootstrap_config_binding"', script)

    def test_promote_switches_only_after_candidate_smoke_and_can_restore(self) -> None:
        script = self.read("ops/promote.sh")
        candidate_smoke = script.index("python - http://127.0.0.1:8000 --mode internal")
        switch = script.index(
            'switch_edge "$colour_env" "$colour_config_root" "$colour"'
        )
        post_switch_smoke = script.index("python - http://caddy:8080 --mode public")
        marker = script.index('mv -f "$state_tmp" "$current_env"')
        self.assertLess(candidate_smoke, switch)
        self.assertLess(switch, post_switch_smoke)
        self.assertLess(post_switch_smoke, marker)
        self.assertIn("restoring the previous edge configuration snapshot", script)
        self.assertIn('up -d --no-deps --force-recreate "$@"', script)
        self.assertNotIn("--force-recreate caddy cloudflared", script)
        self.assertIn("service_list_has", script)
        self.assertIn('set -- caddy', script)
        self.assertNotIn('set -- "$@" origin-edge', script)
        self.assertIn('set -- "$@" cloudflared', script)
        self.assertIn('set -- "$@" egress-proxy', script)
        self.assertIn("start origin-edge", script)
        self.assertIn(
            'switch_edge "$previous_env" "$previous_config_root" "$previous_colour"',
            script,
        )
        self.assertIn('"$previous_services" "$previous_allow_origin"', script)
        self.assertIn('"$target_services" "$target_allow_origin"', script)
        self.assertNotIn(
            "switch_edge \"$previous_env\" \"$previous_colour\" || true", script
        )
        self.assertIn("active-colour", script)
        self.assertIn("Active-colour marker is required before promotion", script)
        self.assertIn("Refusing to promote already-active colour", script)
        self.assertNotIn("tr -d '[:space:]' < \"$active_file\"", script)
        self.assertIn(
            'python - http://127.0.0.1:8000 --mode internal < "$smoke_script"',
            script,
        )
        self.assertIn(
            "python - http://caddy:8080 --mode public", script
        )
        self.assertIn("--allow-private-health", script)
        self.assertIn("PROJECT_SNOW_ROLLBACK_MODE", script)
        self.assertIn("/etc/project-snow/access-denied-status", script)
        self.assertIn("root-owned mode-0600 regular file", script)
        self.assertIn("verify_cloudflare_access_restored", script)
        self.assertIn("--header 'Cookie:'", script)
        self.assertIn("https://snow.xiaob.dev/cdn-cgi/access/", script)
        self.assertIn("cloudflareaccess.com/cdn-cgi/access/", script)
        self.assertIn("public site is not behind Access", script)
        self.assertIn("config --services", script)
        self.assertIn("target_has_mailer", script)
        self.assertIn("previous_has_mailer", script)
        self.assertIn("previous_compose stop feedback-mailer", script)
        self.assertIn("previous_compose rm -f feedback-mailer", script)
        self.assertIn("restore_previous_runtime", script)
        target_start = script.index('compose up -d --no-deps "$service"')
        access_gate = script.index("verify_cloudflare_access_restored || exit 70")
        ready_check = script.index("while [ \"$attempt\" -lt 15 ]")
        stop_previous = script.index('previous_compose stop "$previous_service"')
        self.assertLess(access_gate, target_start)
        self.assertLess(target_start, ready_check)
        self.assertLess(post_switch_smoke, stop_previous)
        self.assertLess(stop_previous, marker)
        restore = script.index(
            'previous_compose up -d --no-deps "$previous_service"'
        )
        restore_edge = script.index(
            'switch_edge "$previous_env" "$previous_config_root" "$previous_colour"',
            restore,
        )
        self.assertLess(restore, restore_edge)
        firewall_update = script.index("run_origin_firewall update")
        restore_runtime_start = script.index("restore_previous_runtime() {")
        target_origin_prepare = script.index(
            'prepare_or_retain_origin_edge "$colour_env" "$colour_config_root" "$colour"'
        )
        previous_origin_prepare = script.index(
            'prepare_or_retain_origin_edge "$previous_env" "$previous_config_root" "$previous_colour"',
            restore_runtime_start,
        )
        firewall_restore = script.index("run_origin_firewall restore", previous_origin_prepare)
        target_origin_probe = script.index(
            'probe_prepared_origin_edge "$colour_env" "$colour_config_root" "$colour"'
        )
        previous_origin_probe = script.index(
            'probe_prepared_origin_edge "$previous_env" "$previous_config_root" "$previous_colour"',
            firewall_restore,
        )
        self.assertLess(target_origin_prepare, firewall_update)
        self.assertLess(previous_origin_prepare, firewall_restore)
        self.assertLess(firewall_update, target_origin_probe)
        self.assertLess(firewall_restore, previous_origin_probe)
        self.assertLess(target_origin_probe, switch)
        self.assertLess(previous_origin_probe, restore_edge)
        self.assertLess(firewall_update, switch)
        self.assertLess(firewall_restore, restore_edge)
        self.assertIn("validate_origin_edge_material", script)
        self.assertIn("validate_origin_edge_container", script)
        self.assertIn("validate_origin_edge_network", script)
        self.assertIn("up --no-start --no-deps --force-recreate origin-edge", script)
        self.assertIn('docker network inspect "$origin_edge_network"', script)
        self.assertIn("validate_docker_dns_security_floor", script)
        self.assertIn("docker version --format '{{.Server.Version}}'", script)
        self.assertIn("at or above 26.0.0", script)
        self.assertIn(".Driver == \"bridge\"", script)
        self.assertIn(".[0].Internal == false", script)
        self.assertIn(".[0].EnableIPv6 == false", script)
        self.assertIn('Options["com.docker.network.bridge.name"]', script)
        self.assertIn('Labels["com.docker.compose.project"] == "project-snow-public"', script)
        self.assertIn('Labels["com.docker.compose.network"] == "origin-uplink"', script)
        self.assertIn('.Labels["com.docker.compose.network"] == "origin-backend"', script)
        self.assertIn(".[0].Internal == true", script)
        self.assertIn('/usr/sbin/ip -json -details link show dev "$origin_edge_network"', script)
        self.assertIn('/usr/sbin/ip -json -details link show dev "$origin_edge_internal_network"', script)
        self.assertIn(
            'for unmanaged_origin_bridge in "$origin_edge_network" "$origin_edge_internal_network"',
            script,
        )
        self.assertIn('/usr/sbin/ip link show dev "$unmanaged_origin_bridge"', script)
        self.assertIn("origin_uplink_exists", script)
        self.assertIn("origin_backend_exists", script)
        self.assertIn("Refusing to adopt an unmanaged existing origin bridge", script)
        self.assertIn(".[0].State.Running == $expected_running", script)
        self.assertIn(
            'validate_origin_edge_container "$prepare_env" "$prepare_config_root" "$prepare_colour" false',
            script,
        )
        self.assertIn('keys) == ["8443/tcp"]', script)
        self.assertIn('HostPort == "443"', script)
        self.assertIn('.[0].HostConfig.Dns == ["127.0.0.1"]', script)
        self.assertIn('.[0].Config.Image == $caddy_image', script)
        self.assertIn('.[0].Config.Entrypoint == null', script)
        self.assertIn(
            '.[0].Config.Cmd == ["caddy", "run", "--config", "/etc/caddy/OriginEdge.Caddyfile", "--adapter", "caddyfile"]',
            script,
        )
        self.assertIn(
            '((.[0].HostConfig.CapAdd // []) | sort) == ["NET_BIND_SERVICE"]',
            script,
        )
        self.assertIn(
            '((.[0].HostConfig.CapAdd // []) | sort) == ["CAP_NET_BIND_SERVICE"]',
            script,
        )
        self.assertIn('.[0].State.Restarting == false', script)
        self.assertIn('(.[0].State.Error // "") == ""', script)
        self.assertIn('.[0].State.Status == "running"', script)
        self.assertIn(
            '{Type: "bind", Source: $caddy_config, Destination: "/etc/caddy/OriginEdge.Caddyfile", RW: false}',
            script,
        )
        self.assertIn('map(select(.Type == "bind" or .Type == "volume"))', script)
        self.assertIn("NetworkSettings.Ports", script)
        self.assertIn("($containers | length) == 1", script)
        self.assertIn("($containers | has($container_id))", script)
        self.assertIn(
            "caddy validate --config /etc/caddy/OriginEdge.Caddyfile --adapter caddyfile",
            script,
        )
        self.assertIn("validate_prepared_origin_edge_caddy() {", script)
        self.assertIn("run --rm --no-deps -T", script)
        self.assertIn("--entrypoint caddy origin-edge validate", script)
        self.assertIn(">/dev/null 2>&1 || {", script)
        self.assertIn("wait_for_origin_edge_running_policy() {", script)
        self.assertIn('while [ "$waiting_attempt" -lt 10 ]', script)
        self.assertIn('waiting_consecutive=$((waiting_consecutive + 1))', script)
        self.assertIn('if [ "$waiting_consecutive" -ge 2 ]', script)
        self.assertIn("print_origin_edge_runtime_diagnostics() {", script)
        for safe_diagnostic_field in (
            "status:",
            "running:",
            "restarting:",
            "exit_code:",
            "state_error_present:",
            "restart_count:",
            "image_exact:",
            "entrypoint_exact:",
            "command_exact:",
            "declared_port_exact:",
            "dns_exact:",
            "readonly_rootfs:",
            "capabilities_exact:",
            "no_new_privileges:",
            "mounts_exact:",
            "runtime_networks_exact:",
            "runtime_port_exact:",
        ):
            self.assertIn(safe_diagnostic_field, script)
        self.assertNotIn("docker logs", script)
        self.assertIn("Expected exactly one origin-edge container", script)
        probe_start = script.index("run_origin_network_probe() {")
        probe_end = script.index("\n}\n\nvalidate_running_origin_edge_caddy()", probe_start)
        probe = script[probe_start:probe_end]
        probe_program_start = script.index("origin_network_probe_program='")
        probe_program_end = script.index(
            "\n\nprobe_ipv4_belongs_to_app_network()", probe_program_start
        )
        probe += script[probe_program_start:probe_program_end]
        self.assertIn('docker create --name "$probe_candidate"', probe)
        self.assertIn('--network "$origin_edge_network"', probe)
        self.assertIn("--dns 127.0.0.1", probe)
        self.assertIn('docker network connect "$origin_edge_internal_network"', probe)
        self.assertIn('--entrypoint python "$probe_image_id"', probe)
        self.assertIn("socket.getaddrinfo(external_name, 443)", probe)
        self.assertIn('require_tcp_blocked("1.1.1.1", 80, 42)', probe)
        self.assertIn('require_tcp_blocked("1.1.1.1", 53, 43)', probe)
        self.assertIn("socket.SOCK_DGRAM", probe)
        self.assertIn('udp.sendto(query, ("1.1.1.1", 53))', probe)
        self.assertIn("require_tcp_blocked(origin_gateway, 53, 45)", probe)
        self.assertIn("require_tcp_blocked(backend_gateway, 53, 46)", probe)
        self.assertIn("require_tcp_blocked(other_bridge_target, 8000, 47)", probe)
        self.assertIn('socket.getaddrinfo("caddy", 8080)', probe)
        self.assertIn('http.client.HTTPConnection("caddy", 8080, timeout=5)', probe)
        self.assertIn('headers={"Host": "snow.xiaob.dev"}', probe)
        self.assertIn("read_origin_drop_counter", script)
        self.assertIn("run_origin_firewall counters", script)
        self.assertIn("read_origin_drop_counter input_uplink", probe)
        self.assertIn("read_origin_drop_counter input_backend", probe)
        self.assertIn("read_origin_drop_counter forward", probe)
        self.assertIn(
            '"$probe_uplink_input_after" -gt "$probe_uplink_input_before"', probe
        )
        self.assertIn(
            '"$probe_backend_input_after" -gt "$probe_backend_input_before"', probe
        )
        self.assertIn('"$probe_forward_after" -gt "$probe_forward_before"', probe)
        self.assertIn("--read-only --cap-drop ALL --security-opt no-new-privileges", probe)
        self.assertNotIn("origin-key.pem", probe)
        self.assertNotIn("/etc/project-snow/origin-edge", probe)
        self.assertIn("ensure_caddy_origin_backend", script)
        self.assertIn(
            'docker network connect --alias caddy "$origin_edge_internal_network"',
            script,
        )
        self.assertIn('index("caddy")', script)
        self.assertIn("The dedicated origin backend contains an unexpected endpoint", script)
        self.assertIn(
            'backend_origin_ids="$(docker ps --all --no-trunc \\', script
        )
        stale_cleanup = script.index("remove_verified_stale_origin_network_probes || return 1")
        backend_endpoint_gate = script.index(
            'docker network inspect "$origin_edge_internal_network"', stale_cleanup
        )
        self.assertLess(stale_cleanup, backend_endpoint_gate)
        for probe_label in (
            "com.project-snow.origin-network-probe=1",
            "com.project-snow.origin-network-probe-schema=1",
            "com.project-snow.origin-network-probe-sha=$marker_sha",
            "com.project-snow.origin-network-probe-colour=$probe_colour",
        ):
            self.assertIn(probe_label, probe)
        stale_start = script.index("validate_stale_origin_network_probe() {")
        stale_end = script.index("\n}\n\nremove_origin_network_probe()", stale_start)
        stale = script[stale_start:stale_end]
        for exact_stale_predicate in (
            '.[0].State.Running == false',
            '.[0].State.Status == "created"',
            '.[0].State.Status == "exited"',
            '.[0].Config.Cmd[1] == $program',
            '.[0].HostConfig.ReadonlyRootfs == true',
            '.[0].HostConfig.PidsLimit == 32',
            '.[0].HostConfig.Memory == 67108864',
            '.[0].HostConfig.NanoCpus == 250000000',
            '([$uplink, $backend] | sort)',
            'probe_ipv4_belongs_to_app_network',
            '"$marker_app_image" "$previous_app_image"',
        ):
            self.assertIn(exact_stale_predicate, stale)
        self.assertIn('docker rm "$stale_probe_id"', stale)
        self.assertNotIn('docker rm -f "$stale_probe_id"', stale)
        self.assertIn(
            '([$container_id, $caddy_id] | sort)',
            script,
        )
        retained_runtime = script.index('if [ "$existing_origin_running" = true ]; then')
        retained_caddy_validation = script.index(
            'running_origin_edge_matches_snapshot "$prepare_env" "$prepare_config_root"',
            retained_runtime,
        )
        retained_return = script.index("return 0", retained_runtime)
        stopped_create = script.index(
            "up --no-start --no-deps --force-recreate origin-edge",
            retained_runtime,
        )
        self.assertLess(retained_caddy_validation, retained_return)
        self.assertLess(retained_return, stopped_create)
        stopped_validation = script.index(
            'validate_origin_edge_container "$prepare_env" "$prepare_config_root" "$prepare_colour" false',
            stopped_create,
        )
        start_mode = script.index("origin_edge_prestart_mode=start", stopped_validation)
        probe_wrapper = script.index("probe_prepared_origin_edge() {", start_mode)
        probe_call = script.index(
            'run_origin_network_probe "$prepared_env"', probe_wrapper
        )
        caddy_prestart = script.index(
            'validate_prepared_origin_edge_caddy "$prepared_env"', probe_wrapper
        )
        self.assertLess(stopped_create, stopped_validation)
        self.assertLess(stopped_validation, start_mode)
        self.assertLess(start_mode, probe_call)
        self.assertLess(probe_call, caddy_prestart)
        self.assertLess(start_mode, probe_call)
        self.assertIn("origin_edge_prestart_mode=retain", script)
        self.assertIn("origin_edge_prestart_mode=start", script)
        self.assertIn('"$target_origin_mode"', script)
        self.assertIn('"$previous_origin_mode"', script)
        self.assertIn("root-owned mode-0400 single regular file", script)
        self.assertIn(
            "A direct-origin target must retain cloudflared until a separately authorized edge migration.",
            script,
        )
        self.assertNotIn("remove target-only origin-edge", script)
        self.assertNotIn("remove target-only cloudflared", script)
        self.assertNotIn(
            'elif [ "$target_has_origin_edge" -ne 1 ] && [ "$previous_has_origin_edge" -eq 1 ]',
            script,
        )
        self.assertNotIn(
            'if [ "$target_has_cloudflared" -ne 1 ] && [ "$previous_has_cloudflared" -eq 1 ]',
            script,
        )
        cloudflared_lines = "\n".join(
            line for line in script.splitlines() if "cloudflared" in line
        )
        self.assertNotIn("stop_snapshot_service", cloudflared_lines)
        for previous_fail_closed_message in (
            "the exact pre-upgrade origin-edge could not be restored",
            "previous origin-edge could not pass its retained-runtime or stopped pre-start gate",
            "failed to restore the last-known-good origin firewall",
            "previous origin-edge failed its post-firewall no-secret network isolation probe",
        ):
            failure_message = script.index(previous_fail_closed_message)
            fail_closed_assignment = script.index(
                "previous_allow_origin=0", failure_message
            )
            self.assertLess(fail_closed_assignment - failure_message, 600)
        for target_fail_closed_message in (
            "Target origin-edge could not pass its retained-runtime or stopped pre-start gate",
            "Rollback could not restore the last-known-good origin firewall",
            "Target origin-edge failed its post-firewall no-secret network isolation probe",
        ):
            failure_message = script.index(target_fail_closed_message)
            fail_closed_assignment = script.index("target_allow_origin=0", failure_message)
            self.assertLess(fail_closed_assignment - failure_message, 600)
        self.assertIn(
            "previous origin-edge could not pass its retained-runtime or stopped pre-start gate; keeping public 443 fail-closed",
            script,
        )
        self.assertIn(
            "Target origin-edge could not pass its retained-runtime or stopped pre-start gate; public 443 was not started",
            script,
        )
        self.assertIn(
            'if ! run_origin_firewall restore; then\n'
            "      echo 'CRITICAL: failed to restore the last-known-good origin firewall; keeping public 443 fail-closed.' >&2\n"
            "      previous_allow_origin=0",
            script,
        )
        self.assertIn(
            'if ! run_origin_firewall restore; then\n'
            "    echo 'Rollback could not restore the last-known-good origin firewall; public 443 will remain fail-closed.' >&2\n"
            "    target_allow_origin=0",
            script,
        )
        self.assertIn("previous public API did not become ready for restoration", script)
        self.assertIn(
            "Cloudflare Access and MyWebsite settings were not changed", script
        )
        self.assertNotIn("cloudflared tunnel route dns", script)

    def test_stale_origin_probe_cleanup_is_exact_and_fail_closed(self) -> None:
        script = self.read("ops/promote.sh")
        cleanup_start = script.index("origin_network_probe_program='")
        cleanup_end = script.index("\n\nremove_origin_network_probe() {", cleanup_start)
        cleanup_functions = script[cleanup_start:cleanup_end]
        jq_path = shutil.which("jq")
        if jq_path is None:
            local_jq = Path(tempfile.gettempdir()) / "jq-windows-amd64.exe"
            jq_path = str(local_jq) if local_jq.is_file() else None
        if not jq_path and os.getenv("SNOW_LOCAL_CHECKS") == "1":
            self.skipTest("跳过（环境）: jq unavailable for dynamic stale-probe contract")
        self.assertIsNotNone(jq_path, "jq is required for the stale-probe dynamic contract.")
        python_path = Path(sys.executable).as_posix()
        harness = f'''\
set -u
mode=$1
log_file=$2
jq_bin=$3
python_bin=$4
origin_edge_network=ps-origin0
origin_edge_internal_network=ps-origin1
origin_network_document='[{{"IPAM":{{"Config":[{{"Gateway":"172.18.0.1"}}]}}}}]'
origin_internal_network_document='[{{"IPAM":{{"Config":[{{"Gateway":"172.19.0.1"}}]}}}}]'
marker_app_image=registry.example/snow@sha256:{"1" * 64}
previous_app_image=registry.example/snow@sha256:{"2" * 64}
candidate_id={"a" * 64}
allowed_image=sha256:{"b" * 64}
release_sha={"c" * 40}

python3() {{ "$python_bin" "$@"; }}
jq() {{ "$jq_bin" "$@"; }}

{cleanup_functions}

docker() {{
  if [ "$1" = ps ]; then
    printf '%s\n' "$candidate_id"
    return 0
  fi
  if [ "$1" = inspect ]; then
    probe_running=false
    probe_status=exited
    probe_pid=0
    probe_program=$origin_network_probe_program
    probe_pids=32
    probe_image=$allowed_image
    probe_other_ipv4=172.20.0.25
    probe_backend=true
    case "$mode" in
      running) probe_running=true; probe_status=running; probe_pid=99 ;;
      created|legacy_created) probe_status=created; probe_backend=false ;;
      created_dual|legacy_created_dual) probe_status=created ;;
      command) probe_program="$origin_network_probe_program#" ;;
      network) probe_backend=false ;;
      resource) probe_pids=33 ;;
      image) probe_image=sha256:{"d" * 64} ;;
      subnet) probe_other_ipv4=192.0.2.25 ;;
    esac
    "$jq_bin" -n \
      --arg id "$candidate_id" \
      --arg image "$probe_image" \
      --argjson running "$probe_running" \
      --arg status "$probe_status" \
      --argjson pid "$probe_pid" \
      --arg program "$probe_program" \
      --argjson pids "$probe_pids" \
      --arg other "$probe_other_ipv4" \
      --argjson include_backend "$probe_backend" \
      --arg label_mode "$mode" \
      --arg sha "$release_sha" '
        (if ($label_mode == "legacy" or
             $label_mode == "legacy_created" or
             $label_mode == "legacy_created_dual") then {{}} else {{
          "com.project-snow.origin-network-probe": "1",
          "com.project-snow.origin-network-probe-schema": "1",
          "com.project-snow.origin-network-probe-sha": $sha,
          "com.project-snow.origin-network-probe-colour": "green"
        }} end) as $labels |
        ({{"ps-origin0": {{"Gateway":"172.18.0.1", "IPAddress":"172.18.0.25"}}}} +
          (if $include_backend then
             {{"ps-origin1": {{"Gateway":"172.19.0.1", "IPAddress":"172.19.0.25"}}}}
           else {{}} end)) as $networks |
        [{{
          Id: $id,
          Name: "/project-snow-origin-netprobe-4242",
          Image: $image,
          State: {{
            Running: $running, Paused: false, Restarting: false, Dead: false,
            OOMKilled: false, Pid: $pid, Status: $status, Error: ""
          }},
          Config: {{
            Entrypoint: ["python"],
            Cmd: ["-c", $program, "project-snow-origin-netprobe",
              ("project-snow-" + ($sha[0:12]) + "-4242.1-1-1-1.sslip.io"),
              "172.18.0.1", "172.19.0.1", $other],
            Labels: $labels
          }},
          HostConfig: {{
            NetworkMode: "ps-origin0", ReadonlyRootfs: true,
            CapDrop: ["CAP_ALL"], CapAdd: [],
            SecurityOpt: ["no-new-privileges:true"], Privileged: false,
            AutoRemove: false, PublishAllPorts: false, PortBindings: {{}},
            PidsLimit: $pids, Memory: 67108864, NanoCpus: 250000000,
            Dns: ["127.0.0.1"], Tmpfs: {{"/tmp":"rw,nosuid,nodev,size=4m"}}
          }},
          NetworkSettings: {{Networks: $networks}}
        }}]'
    return 0
  fi
  if [ "$1" = image ] && [ "$2" = inspect ]; then
    printf '%s\n' "$allowed_image"
    return 0
  fi
  if [ "$1" = network ] && [ "$2" = inspect ]; then
    "$jq_bin" -n '[{{
      Name: "project-snow-public_app", Driver: "bridge", Internal: true,
      EnableIPv6: false,
      Labels: {{
        "com.docker.compose.project": "project-snow-public",
        "com.docker.compose.network": "app"
      }},
      IPAM: {{Config: [{{Subnet: "172.20.0.0/16"}}]}}
    }}]'
    return 0
  fi
  if [ "$1" = rm ]; then
    printf '%s\n' "$*" >> "$log_file"
    return 0
  fi
  return 64
}}

remove_verified_stale_origin_network_probes
'''
        jq_argument = Path(jq_path).as_posix() if jq_path else ""
        for allowed_mode in (
            "new",
            "legacy",
            "created",
            "legacy_created",
            "created_dual",
            "legacy_created_dual",
        ):
            with self.subTest(mode=allowed_mode), tempfile.TemporaryDirectory() as root:
                log = Path(root) / "docker-rm.log"
                result = self.run_posix_shell(
                    harness, allowed_mode, log.as_posix(), jq_argument, python_path
                )
                removed = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(removed, [f"rm {'a' * 64}"])

        for rejected_mode in (
            "running",
            "command",
            "network",
            "resource",
            "image",
            "subnet",
        ):
            with self.subTest(mode=rejected_mode), tempfile.TemporaryDirectory() as root:
                log = Path(root) / "docker-rm.log"
                result = self.run_posix_shell(
                    harness, rejected_mode, log.as_posix(), jq_argument, python_path
                )
                removed = log.read_text(encoding="utf-8") if log.exists() else ""
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(removed, "")

    def test_origin_edge_bundle_replacement_requires_and_retains_tunnel_fallback(self) -> None:
        script = self.read("ops/promote.sh")
        begin_start = script.index("begin_origin_edge_replacement() {")
        begin_end = script.index("\n}\n\nprepare_or_retain_origin_edge()", begin_start) + 2
        begin = script[begin_start:begin_end]
        tunnel_gate = begin.index("require_running_cloudflared_fallback")
        persistent_recovery = begin.index("persist_live_origin_edge_binding")
        recovery_binding = begin.index("origin_edge_replacement_restore_env=")
        mutation_phase = begin.index("promote_signal_phase=switching")
        remove_old = begin.index("remove_snapshot_origin_edge_if_present")
        self.assertLess(tunnel_gate, recovery_binding)
        self.assertLess(tunnel_gate, persistent_recovery)
        self.assertLess(persistent_recovery, recovery_binding)
        self.assertLess(recovery_binding, mutation_phase)
        self.assertLess(mutation_phase, remove_old)
        self.assertIn("origin_edge_prestart_failure_preserve=1", begin)
        self.assertIn("origin_edge_tunnel_retain=1", begin)

        prepare_start = script.index("prepare_or_retain_origin_edge() {")
        prepare_end = script.index("\n}\n\nprobe_prepared_origin_edge()", prepare_start)
        prepare = script[prepare_start:prepare_end]
        overlay_mode = prepare.index("origin_edge_prestart_mode=overlay")
        replacement = prepare.index("begin_origin_edge_replacement")
        self.assertLess(overlay_mode, replacement)
        self.assertIn('[ "$rollback_mode" = 1 ]', prepare)
        self.assertIn('[ "$prepare_tls_root" = /etc/project-snow/origin-edge ]', prepare)

        restore_start = script.index("restore_replaced_origin_edge() {")
        restore_end = script.index("\n}\n\nswitch_edge()", restore_start) + 2
        restore = script[restore_start:restore_end]
        remove_target = restore.index("remove_snapshot_origin_edge_if_present")
        recreate_old = restore.index("up --no-start --no-deps --force-recreate origin-edge")
        firewall = restore.index("run_origin_firewall restore")
        probe = restore.index("probe_prepared_origin_edge")
        start_old = restore.index("start origin-edge")
        final_tunnel = restore.rindex("require_running_cloudflared_fallback")
        self.assertLess(remove_target, recreate_old)
        self.assertLess(recreate_old, firewall)
        self.assertLess(firewall, probe)
        self.assertLess(probe, start_old)
        self.assertLess(start_old, final_tunnel)
        self.assertIn("origin_edge_replacement_active=0", restore)

        switch_start = script.index("switch_edge() {")
        switch_end = script.index("\n}\n\nstop_snapshot_service()", switch_start)
        switch = script[switch_start:switch_end]
        self.assertIn('if [ "$origin_edge_tunnel_retain" -eq 1 ]; then', switch)
        self.assertIn("overlay)", switch)
        self.assertIn('edge_runtime_env="$origin_edge_overlay_env"', switch)
        self.assertIn("edge_retain_tunnel=1", switch)
        self.assertIn('set -- "$@" cloudflared', switch)
        self.assertIn("require_running_cloudflared_fallback", switch)
        self.assertIn("project-snow-public_edge-client", script)
        self.assertIn("project-snow-public_tunnel-uplink", script)
        for legacy_mount in (
            "/etc/project-snow/origin-edge/origin-cert.pem:/run/project-snow-origin/origin-cert.pem:ro",
            "/etc/project-snow/origin-edge/origin-key.pem:/run/project-snow-origin/origin-key.pem:ro",
            "/etc/project-snow/origin-edge/aop-ca.pem:/run/project-snow-origin/aop-ca.pem:ro",
        ):
            self.assertIn(legacy_mount, script)

        harness = f"""\
set -u
gate_mode=$1
log_file=$2
test_root=${{log_file%/*}}
previous_has_origin_edge=1
previous_env=previous.env
previous_config_root=previous-config
previous_colour=blue
origin_edge_prestart_failure_preserve=0
origin_edge_tunnel_retain=0
origin_edge_replacement_active=0
origin_edge_replacement_restore_env=
origin_edge_replacement_restore_config_root=
origin_edge_replacement_restore_colour=
origin_edge_replacement_restore_binding=
origin_edge_replacement_target_env=
origin_edge_replacement_target_config_root=
origin_edge_replacement_target_colour=
promote_signal_phase=pre-switch
live_origin_edge_binding="$test_root/live-origin-edge-config.json"
running_origin_edge_matches_snapshot() {{ printf '%s\n' match >> "$log_file"; }}
require_running_cloudflared_fallback() {{
  printf '%s\n' tunnel >> "$log_file"
  [ "$gate_mode" = pass ]
}}
persist_live_origin_edge_binding() {{
  printf '%s\n' persist >> "$log_file"
  printf '%s\n' live > "$live_origin_edge_binding"
  origin_edge_retained_env="$1"
  origin_edge_retained_config_root="$2"
  origin_edge_retained_colour="$3"
}}
chown() {{ :; }}
chmod() {{ :; }}
fsync_promote_path() {{ :; }}
validate_live_origin_edge_binding() {{ :; }}
remove_snapshot_origin_edge_if_present() {{ printf '%s\n' remove >> "$log_file"; }}
{begin}
begin_status=0
begin_origin_edge_replacement target.env target-config green \
  previous.env previous-config blue || begin_status=$?
printf '%s:%s:%s:%s\n' "$origin_edge_replacement_active" \
  "$origin_edge_prestart_failure_preserve" "$origin_edge_tunnel_retain" \
  "$promote_signal_phase"
exit "$begin_status"
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            log = Path(temporary_root) / "success.log"
            success = self.run_posix_shell(harness, "pass", log.as_posix())
            success_log = log.read_text().splitlines()
        self.assertEqual(success.returncode, 0, success.stderr)
        self.assertEqual(success.stdout.strip(), "1:0:1:switching")
        self.assertEqual(success_log, ["match", "tunnel", "persist", "remove", "tunnel"])

        with tempfile.TemporaryDirectory() as temporary_root:
            log = Path(temporary_root) / "failure.log"
            failure = self.run_posix_shell(harness, "fail", log.as_posix())
            failure_log = log.read_text().splitlines()
        self.assertNotEqual(failure.returncode, 0)
        self.assertEqual(failure_log, ["match", "tunnel"])

    def test_live_origin_edge_binding_survives_colour_restaging_and_rotation(self) -> None:
        script = self.read("ops/promote.sh")
        binding_start = script.index("origin_context_config_binding() {")
        binding_end = script.index("\n}\n\nvalidate_mailer_env()", binding_start) + 2
        binding_function = script[binding_start:binding_end]
        discover_call = script.index("if ! discover_running_origin_edge_binding; then")
        target_prepare = script.index(
            'prepare_or_retain_origin_edge "$colour_env" "$colour_config_root" "$colour"'
        )
        self.assertLess(discover_call, target_prepare)
        self.assertIn("/srv/project-snow/releases/live-origin-edge-config.json", script)
        self.assertIn("/srv/project-snow/runtime/origin-edge", script)
        self.assertIn("project-snow-live-origin-edge-1", script)
        self.assertIn('fsync_promote_path "$live_origin_edge_env_root"', script)
        self.assertIn('fsync_promote_path "$persist_immutable_env"', script)
        self.assertIn("origin_edge_replacement_restore_binding", script)
        self.assertIn(
            'persist_live_origin_edge_binding "$origin_edge_replacement_restore_env"',
            script,
        )
        persist_start = script.index("persist_live_origin_edge_binding() {")
        persist_end = script.index("\n}\n\ndiscover_running_origin_edge_binding()", persist_start)
        persist = script[persist_start:persist_end]
        loaded_assignment = persist.rindex("live_origin_edge_binding_loaded=1")
        signal_restore = persist.rindex("restore_promote_signal_traps")
        self.assertLess(loaded_assignment, signal_restore)

        harness = f"""\
set -u
colour_env=/runtime/colours/blue.compose.env
colour_config_root=/config/new
colour=blue
colour_config_binding=/releases/blue-config.json
previous_env=/runtime/colours/green.compose.env
previous_config_root=/config/legacy
previous_colour=green
previous_config_binding=/releases/green-config.json
live_origin_edge_binding_loaded=1
live_origin_edge_binding=/releases/live-origin-edge-config.json
origin_edge_retained_env=/runtime/origin-edge/old.compose.env
origin_edge_retained_config_root=/config/old
origin_edge_retained_colour=green
origin_edge_replacement_restore_binding=
origin_edge_replacement_restore_config_root=
origin_edge_replacement_restore_colour=
{binding_function}
origin_context_config_binding /runtime/origin-edge/old.compose.env /config/old green
origin_edge_retained_env=/runtime/origin-edge/new.compose.env
origin_edge_retained_config_root=/config/new
origin_edge_retained_colour=blue
origin_edge_replacement_restore_binding=/releases/old.restore.json
origin_edge_replacement_restore_config_root=/config/old
origin_edge_replacement_restore_colour=green
origin_context_config_binding /runtime/origin-edge/old.compose.env /config/old green
"""
        result = self.run_posix_shell(harness)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "/releases/live-origin-edge-config.json",
                "/releases/old.restore.json",
            ],
        )

    def test_promoted_metadata_commit_restores_exact_previous_set_on_fault(self) -> None:
        script = self.read("ops/promote.sh")
        restore_start = script.index("restore_promoted_file() {")
        commit_start = script.index("commit_promoted_state() {", restore_start)
        commit_end = script.index("\n}\n\nif ! commit_promoted_state", commit_start) + 2
        transaction = script[restore_start:commit_end]
        target_switch = script.index(
            'if ! switch_edge "$colour_env" "$colour_config_root" "$colour"'
        )
        switching = script.rindex("promote_signal_phase=switching", 0, target_switch)
        for backup_assignment in (
            "previous_state_backup=",
            "previous_active_backup=",
            "previous_manifest_backup=",
            "previous_config_backup=",
            "previous_current_backup=",
        ):
            self.assertLess(script.index(backup_assignment, script.index('origin_probe_container=""')), switching)
        self.assertIn("restore_previous_promoted_state || true", transaction)
        self.assertIn('fsync_promote_path "$runtime_root" || promoted_restore_failed=1', transaction)
        self.assertIn("promoted_state_recovery_failed=1", transaction)

        harness = f"""\
set -u
test_root=$1
failure_mode=$2
runtime_root="$test_root/runtime"
release_root="$test_root/releases"
mkdir -p "$runtime_root" "$release_root"
current_env="$runtime_root/compose.env"
active_file="$release_root/active-colour"
current_manifest="$release_root/current-manifest.json"
current_config_binding="$release_root/current-config.json"
release_current="$release_root/current"
state_tmp="$runtime_root/state.target"
active_tmp="$release_root/active.target"
manifest_tmp="$release_root/manifest.target"
config_tmp="$release_root/config.target"
current_tmp="$release_root/current.target"
previous_state_backup="$runtime_root/state.previous"
previous_active_backup="$release_root/active.previous"
previous_manifest_backup="$release_root/manifest.previous"
previous_config_backup="$release_root/config.previous"
previous_current_backup="$release_root/current.previous"
for coordinate in \
  "$current_env|$previous_state_backup|state" \
  "$active_file|$previous_active_backup|active" \
  "$current_manifest|$previous_manifest_backup|manifest" \
  "$current_config_binding|$previous_config_backup|config" \
  "$release_current|$previous_current_backup|current"; do
  destination=${{coordinate%%|*}}
  remainder=${{coordinate#*|}}
  backup=${{remainder%%|*}}
  value=${{remainder#*|}}
  printf 'old-%s\n' "$value" > "$destination"
  printf 'old-%s\n' "$value" > "$backup"
done
printf 'new-state\n' > "$state_tmp"
printf 'new-active\n' > "$active_tmp"
printf 'new-manifest\n' > "$manifest_tmp"
printf 'new-config\n' > "$config_tmp"
printf 'new-current\n' > "$current_tmp"
promoted_restore_tmp=
promoted_state_recovery_failed=0
promote_signal_phase=switching
origin_edge_replacement_active=1
origin_edge_tunnel_retain=1
restore_promote_signal_traps() {{ :; }}
chown() {{ :; }}
stat() {{ printf '%s\n' 0:0:600:1; }}
mv_call_count=0
mv() {{
  mv_call_count=$((mv_call_count + 1))
  if [ "$failure_mode" = move ] && [ "$mv_call_count" -eq 2 ]; then
    return 1
  fi
  if [ "$failure_mode" = restore ] &&
     {{ [ "$mv_call_count" -eq 2 ] || [ "$mv_call_count" -eq 3 ]; }}; then
    return 1
  fi
  command mv "$@"
}}
fsync_failed=0
fsync_promote_path() {{
  if [ "$failure_mode" = fsync ] && [ "$1" = "$runtime_root" ] &&
     [ "$fsync_failed" -eq 0 ]; then
    fsync_failed=1
    return 1
  fi
  return 0
}}
{transaction}
commit_status=0
commit_promoted_state || commit_status=$?
printf '%s:%s\n' "$commit_status" "$promoted_state_recovery_failed"
for destination in "$current_env" "$active_file" "$current_manifest" \
  "$current_config_binding" "$release_current"; do
  cat "$destination"
done
"""
        for failure_mode in ("move", "fsync"):
            with self.subTest(failure_mode=failure_mode), tempfile.TemporaryDirectory() as temporary_root:
                result = self.run_posix_shell(harness, Path(temporary_root).as_posix(), failure_mode)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines()[0], "1:0")
            self.assertEqual(
                result.stdout.splitlines()[1:],
                ["old-state", "old-active", "old-manifest", "old-config", "old-current"],
            )

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            failed_restore = self.run_posix_shell(harness, root.as_posix(), "restore")
            backups_remain = all(
                (root / relative).is_file()
                for relative in (
                    "runtime/state.previous",
                    "releases/active.previous",
                    "releases/manifest.previous",
                    "releases/config.previous",
                    "releases/current.previous",
                )
            )
        self.assertEqual(failed_restore.returncode, 0, failed_restore.stderr)
        self.assertEqual(failed_restore.stdout.splitlines()[0], "1:1")
        self.assertTrue(backups_remain)

    def test_promote_signal_restores_after_switch_and_acknowledges_only_commit(self) -> None:
        script = self.read("ops/promote.sh")
        cleanup_start = script.index("cleanup() {", script.index('origin_probe_container=""'))
        control_end_marker = "restore_promote_signal_traps || exit 78"
        cleanup_end = script.index(control_end_marker, cleanup_start) + len(control_end_marker)
        signal_control = script[cleanup_start:cleanup_end]
        self.assertIn("trap cleanup EXIT", signal_control)
        self.assertIn("terminate_promote_signal 143", signal_control)
        self.assertIn("restore_previous_runtime", signal_control)
        self.assertIn("committed)", signal_control)
        self.assertNotIn("trap cleanup EXIT HUP", script)

        switch_call = script.index(
            'switch_edge "$colour_env" "$colour_config_root" "$colour"'
        )
        switching_phase = script.rindex("promote_signal_phase=switching", 0, switch_call)
        commit_start = script.index("commit_promoted_state() {")
        commit_phase = script.index("promote_signal_phase=committed", commit_start)
        self.assertLess(switching_phase, switch_call)
        self.assertLess(switch_call, commit_phase)
        self.assertIn("trap '' HUP INT QUIT TERM PIPE || return 1", script[commit_start:commit_phase])
        access_start = script.index("verify_cloudflare_access_restored() (")
        access_end = script.index("\n)", access_start)
        access_probe = script[access_start:access_end]
        self.assertIn("trap cleanup_access_probe EXIT", access_probe)
        self.assertIn("trap 'exit 143' TERM", access_probe)

        harness = f"""\
set -u
promote_signal_phase=$1
test_root=$2
restore_log="$test_root/restored"
origin_probe_container=
state_tmp="$test_root/state.tmp"
active_tmp="$test_root/active.tmp"
manifest_tmp="$test_root/manifest.tmp"
config_tmp="$test_root/config.tmp"
printf '%s\n' tmp > "$state_tmp"
restore_previous_runtime() {{ printf '%s\n' restored > "$restore_log"; }}
{signal_control}
kill -TERM "$$"
exit 99
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            before = self.run_posix_shell(harness, "pre-switch", root.as_posix())
            before_restored = (root / "restored").exists()
        self.assertEqual(before.returncode, 143, before.stderr)
        self.assertFalse(before_restored)

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            switching = self.run_posix_shell(harness, "switching", root.as_posix())
            switching_restored = (root / "restored").is_file()
        self.assertEqual(switching.returncode, 143, switching.stderr)
        self.assertTrue(switching_restored)

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            committed = self.run_posix_shell(harness, "committed", root.as_posix())
            committed_restored = (root / "restored").exists()
        self.assertEqual(committed.returncode, 0, committed.stderr)
        self.assertFalse(committed_restored)

    def test_smoke_separates_internal_full_from_public_minimal(self) -> None:
        smoke = self.read("infra/public_smoke.py")
        self.assertIn('PUBLIC_HOST = "snow.xiaob.dev"', smoke)
        self.assertIn('headers = {"Host": host} if host else {}', smoke)
        self.assertIn('host = public_host if mode == "public" else None', smoke)
        self.assertIn("INTERNAL_ONLY_JSON_CHECKS if mode == \"internal\" else ()", smoke)
        self.assertIn('("/public/v1/health/ready", "status", "ok")', smoke)
        self.assertIn('("/public/v1/health/full", "status", "ok")', smoke)
        self.assertIn('if mode == "public"', smoke)
        self.assertIn('mode == "public" and not allow_private_health', smoke)
        self.assertIn("--allow-private-health", smoke)
        self.assertIn("public smoke exposed private health endpoint", smoke)
        self.assertNotIn("assert get(", smoke)

    def test_maintenance_commands_use_last_promoted_environment(self) -> None:
        for relative in ("ops/backup.sh", "ops/restore-postgres.sh"):
            self.assertIn("/usr/local/libexec/project-snow/maintenance.py", self.read(relative), relative)
            self.assertNotIn("docker compose", self.read(relative), relative)
        self.assertIn("promote.sh", self.read("ops/rollback.sh"))
        cleanup = self.read("ops/project-snow-cleanup.service")
        self.assertIn("/usr/local/libexec/project-snow/maintenance.py cleanup", cleanup)
        self.assertNotIn("docker compose", cleanup)

    def test_prepare_script_installs_host_tuning_and_deploy_key(self) -> None:
        script = self.read("ops/prepare_debian.sh")
        daemon = self.read("ops/docker-daemon.json")
        self.assertIn('cp "$script_dir/sysctl-project-snow.conf"', script)
        self.assertIn("/srv/project-snow/repo/App", script)
        self.assertIn("must be a symlink", script)
        self.assertIn(
            'deploy_authorized_keys="$deploy_ssh_directory/authorized_keys"', script
        )
        self.assertIn("PasswordAuthentication no", script)
        self.assertIn("PermitRootLogin prohibit-password", script)
        self.assertIn("AllowUsers deploy root", script)
        self.assertIn("Root public-key SSH requires one safe non-empty", script)
        self.assertIn("systemctl enable --now fail2ban", script)
        self.assertIn("jq nftables openssl", script)
        self.assertIn("/etc/project-snow/origin-edge", script)
        self.assertIn("Refusing SSH hardening", script)
        self.assertIn("ufw allow 43556/tcp", script)
        self.assertLess(script.index("ufw --force enable"), script.index("systemctl restart docker", script.index("ufw --force enable")))
        self.assertIn("/run/project-snow-docker-after-firewall", script)
        self.assertIn("20-project-snow-after-ufw.conf", script)
        self.assertIn("Wants=ufw.service", script)
        self.assertIn("After=ufw.service", script)
        self.assertIn("stat -c %u:%g:%a:%h", script)
        self.assertIn('current_effective_ports="$(sshd -T', script)
        self.assertIn("grep -vx '43556'", script)
        self.assertIn('current_effective_ports" = 22', script)
        self.assertIn("install -o root -g root -m 0755 -d /srv/project-snow", script)
        self.assertIn("-m 0755 -d /srv/project-snow/data", script)
        self.assertIn("/srv/project-snow/media/stickers/releases", script)
        self.assertIn("/srv/project-snow/media/stickers/staging", script)
        self.assertIn("install -o root -g root -m 0750 -d /etc/project-snow", script)
        self.assertIn("install -o deploy -g deploy -m 0700 -d /srv/project-snow/inbox", script)
        self.assertIn(
            '/bin/sh "$script_dir/bootstrap-release-runner.sh" --controller-sha',
            script,
        )
        self.assertIn("--controller-sha", script)
        self.assertIn("ufw status | grep -Fx 'Status: active'", script)
        self.assertNotIn("usermod -aG docker deploy", script)
        self.assertIn('"userland-proxy": true', daemon)

    def test_local_deploy_routes_exact_release_through_root_runner(self) -> None:
        script = self.read("scripts/deploy.ps1")
        self.assertNotIn("/srv/project-snow/repo", script)
        self.assertNotIn("git fetch", script)
        self.assertNotIn("git checkout", script)
        self.assertIn("project-snow-release-1", script)
        self.assertIn('/srv/project-snow/inbox/release-$Sha.json', script)
        self.assertIn("project-snow-release status", script)
        self.assertIn("project-snow-release stage '$Colour' '$Sha'", script)
        self.assertIn("deploy_has_docker_group", script)
        self.assertIn("deploy_can_access_docker", script)
        self.assertIn("ufw_active", script)
        self.assertIn("fail2ban_active", script)
        self.assertIn("sshd_hardened", script)
        self.assertIn("media_version", script)
        self.assertIn("Release manifest has no media version.", script)
        self.assertIn("sticker_version", script)
        self.assertIn("data_version", script)
        self.assertIn("installed_data_versions", script)
        self.assertIn("installed_avatar_versions", script)
        self.assertIn("installed_sticker_versions", script)
        self.assertIn("& tar -cf $archivePath", script)
        self.assertIn('/srv/project-snow/inbox/$($releaseSpec.Kind)-$($releaseSpec.Version).tar', script)
        self.assertIn("configuration_sha256", script)
        self.assertIn("release_artifacts", script)
        self.assertIn("manifest_sha256", script)
        self.assertIn("checksums_sha256", script)
        self.assertIn("does not match the trusted CI release binding", script)
        self.assertIn("'-F', $configPath", script)
        self.assertIn("project-snow-ssh-config", script)
        self.assertIn("OriginPrivateKeyPath", script)
        self.assertIn("origin-key-$Sha-$originPrivateKeySha256.pem", script)
        self.assertIn("Get-FileHash -Algorithm SHA256", script)
        self.assertIn("chmod 0600", script)
        self.assertIn("rm -f -- '$originPrivateKeyRemotePath'", script)

    def test_origin_tls_delivery_is_exact_private_and_additive(self) -> None:
        installer = self.read("scripts/install_origin_tls.py")
        deploy = self.read("ops/deploy.sh")
        runner = self.read("ops/project-snow-release")
        promote = self.read("ops/promote.sh")
        manifest = self.read("scripts/release_manifest.py")
        compose = self.read("compose.prod.yml")
        local_deploy = self.read("scripts/deploy.ps1")

        for public_path in (
            "config/origin-edge/origin-cert.pem",
            "config/origin-edge/aop-ca.pem",
        ):
            self.assertIn(public_path, manifest)
            self.assertIn(public_path, deploy)
            self.assertIn(public_path, local_deploy)
            self.assertNotIn(public_path.replace(".pem", "-key.pem"), manifest)
        self.assertIn('b"PRIVATE KEY" in payload', manifest)
        self.assertIn("direct_origin_tls", manifest)
        self.assertIn("project-snow-origin-tls-1", runner)
        self.assertIn("install_origin_tls.py", deploy)
        self.assertIn("/srv/project-snow/inbox", installer)
        self.assertIn("/etc/project-snow/origin-edge", installer)
        self.assertNotIn('parser.add_argument("--inbox"', installer)
        self.assertNotIn('parser.add_argument("--destination-root"', installer)

        for security_gate in (
            "os.O_NOFOLLOW",
            "os.O_NONBLOCK",
            "os.fstat(descriptor)",
            "stat.S_ISREG",
            "metadata.st_uid",
            "metadata.st_gid",
            "stat.S_IMODE(metadata.st_mode)",
            "metadata.st_nlink != 1",
            "metadata.st_size",
            "hashlib.sha256(payload).hexdigest()",
            "path.unlink()",
            "os.rename(candidate, final_bundle)",
            "os.fsync(descriptor)",
        ):
            self.assertIn(security_gate, installer)
        self.assertIn("origin private key does not match the Git-bound certificate", installer)
        self.assertIn('"-passin", "pass:"', installer)
        self.assertIn("one exact origin private key is required", installer)
        self.assertIn("uploaded origin key differs from the immutable installed key", installer)
        self.assertIn('mode=0o600', installer)
        self.assertIn('mode=0o400', installer)
        self.assertIn("ORIGIN_TLS_ROOT", compose)
        self.assertIn(
            "^/etc/project-snow/origin-edge/releases/[0-9a-f]{64}$", promote
        )
        self.assertIn("map({Type, Source, Destination, RW})", promote)

    def test_deploy_account_has_only_a_root_owned_release_runner(self) -> None:
        runner = self.read("ops/project-snow-release")
        bootstrap = self.read("ops/bootstrap-release-runner.sh")
        sudoers = self.read("ops/project-snow-release.sudoers")

        self.assertIn("Allowed operations: stage, promote, rollback, status.", runner)
        self.assertIn('exec 9>"$release_lock"', runner)
        self.assertIn("flock -n 9", runner)
        self.assertIn("/usr/bin/env -i", runner)
        self.assertIn("https://github.com/X1aoB/Project_Snow.git", runner)
        self.assertIn("+refs/heads/main:refs/remotes/origin/main", runner)
        self.assertIn("merge-base --is-ancestor", runner)
        self.assertIn("core.hooksPath=/dev/null", runner)
        self.assertIn("release_manifest.py", runner)
        self.assertNotIn("docker buildx imagetools inspect", runner)
        self.assertIn("verify_inbox_release_proof", runner)
        self.assertIn("runuser -u deploy -- docker info", runner)
        self.assertIn("ufw status", runner)
        self.assertIn("systemctl is-active --quiet fail2ban", runner)
        self.assertIn("fail2ban-client status sshd", runner)
        self.assertIn("sshd -T -C user=deploy", runner)
        self.assertIn("root_authorized_keys_safe", runner)
        self.assertIn("permitrootlogin without-password", runner)
        self.assertIn("sshd_allowed_users_are_exact", runner)
        self.assertIn("'deploy root '", runner)
        self.assertIn("sshd_hardened", runner)
        self.assertIn("PROJECT_SNOW_ROLLBACK_MODE=1", runner)
        self.assertEqual(runner.count("PROJECT_SNOW_ROLLBACK_MODE=1"), 1)
        self.assertNotIn("tr -d '[:space:]' < \"$active_file\"", runner)
        self.assertNotIn("eval ", runner)

        self.assertIn("clone --quiet --no-checkout", bootstrap)
        self.assertIn("--controller-sha", bootstrap)
        self.assertIn("chown -R root:root \"$repo\"", bootstrap)
        self.assertIn("gpasswd -d deploy docker", bootstrap)
        self.assertIn("runuser -u deploy -- docker info", bootstrap)
        self.assertIn("feedback_mailer_database_password", bootstrap)
        self.assertIn("feedback_smtp_password", bootstrap)
        self.assertIn("project-snow-release status", bootstrap)
        self.assertIn("ca-certificates curl git jq openssl python3 sudo util-linux", bootstrap)

        self.assertIn("deploy ALL=(root) NOPASSWD: /usr/local/sbin/project-snow-release", sudoers)
        sudoers_rules = "\n".join(
            line for line in sudoers.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("/bin/sh", sudoers_rules)
        self.assertNotIn("docker", sudoers_rules.casefold())

    def test_release_runner_preflights_host_before_any_mutation(self) -> None:
        runner = self.read("ops/project-snow-release")
        bootstrap = self.read("ops/bootstrap-release-runner.sh")
        deployment_guide = self.read("docs/public_deployment.md")
        preflight_start = runner.index("host_safety_preflight_active() {")
        preflight_end = runner.index("\n}\n\nrequire_host_safety_preflight()", preflight_start)
        preflight = runner[preflight_start:preflight_end]
        for probe in (
            "sshd_policy_active",
            "ufw_policy_active",
            "fail2ban_sshd_active",
            "deploy_lacks_docker_group",
            "deploy_cannot_access_docker",
            "deploy_processes_lack_docker_socket_group",
        ):
            self.assertIn(probe, preflight)
        require_start = runner.index("require_host_safety_preflight() {")
        require_end = runner.index("\n}\n\nacquire_release_lock()", require_start)
        require = runner[require_start:require_end]
        self.assertIn("host_safety_preflight_active && return 0", require)
        self.assertIn("Host safety preflight failed.", require)
        self.assertIn("deploy_process_has_docker_socket_group", runner)
        self.assertIn("host_safety_preflight", runner)

        mutating_start = runner.index("run_mutating_operation() {")
        dispatch_start = runner.index('\ncase "$operation" in', mutating_start)
        mutating = runner[mutating_start:dispatch_start]
        safety_gate = mutating.index("require_host_safety_preflight")
        acquire_lock = mutating.index("acquire_release_lock")
        stage = mutating.index("run_stage", acquire_lock)
        promote = mutating.index("run_switch promote", acquire_lock)
        rollback = mutating.index("run_switch rollback", acquire_lock)
        self.assertLess(safety_gate, acquire_lock)
        self.assertLess(acquire_lock, stage)
        self.assertLess(acquire_lock, promote)
        self.assertLess(acquire_lock, rollback)

        dispatch = runner[dispatch_start:]
        self.assertIn("status) run_status ;;", dispatch)
        self.assertIn("stage|promote|rollback) run_mutating_operation ;;", dispatch)
        self.assertEqual(runner.count('exec 9>"$release_lock"'), 1)
        self.assertNotIn("acquire_release_lock", dispatch.split("status) run_status ;;", 1)[0])
        self.assertIn(
            'install -o root -g root -m 0755 "$fresh_repo/App/ops/project-snow-release"',
            bootstrap,
        )
        self.assertIn("one bounded self-upgrade", deployment_guide)
        self.assertIn("no root console, SSH configuration change or broader sudo rule", deployment_guide)

    def test_stage_self_upgrade_is_exact_atomic_and_keeps_the_sudo_contract(self) -> None:
        deploy = self.read("ops/deploy.sh")
        runner = self.read("ops/project-snow-release")
        local_deploy = self.read("scripts/deploy.ps1")
        manifest_generator = self.read("scripts/release_manifest.py")
        sudoers = self.read("ops/project-snow-release.sudoers")

        for control_path in (
            "ops/project-snow-release",
            "ops/project-snow-release.sudoers",
        ):
            self.assertIn(control_path, deploy)
            self.assertIn(control_path, runner)
            self.assertIn(control_path, local_deploy)
            self.assertIn(control_path, manifest_generator)
        self.assertIn("release_control_sha256", deploy)
        self.assertIn("release_control_sha256", runner)
        self.assertIn("release_control_sha256", local_deploy)
        self.assertIn("RELEASE_CONTROL_PATHS", manifest_generator)

        control_gate = deploy.index("validate_release_control_contract || exit 78")
        first_staging_write = deploy.index('install -d -m 0700 "$colour_env_root"')
        self.assertLess(control_gate, first_staging_write)
        self.assertIn("git -C \"$release_repository\" ls-tree", deploy)
        self.assertIn("git -C \"$release_repository\" cat-file blob", deploy)
        self.assertIn("git -C \"$release_repository\" hash-object", deploy)
        self.assertIn("mktemp /usr/local/sbin/.project-snow-release.new.", deploy)
        self.assertIn('/bin/sh -n "$runner_upgrade_new"', deploy)
        self.assertIn('stat -c %u:%g:%a:%h "$release_runner_path"', deploy)
        self.assertIn('mv -f -- "$runner_upgrade_new" "$release_runner_path"', deploy)
        install_start = deploy.index("install_verified_release_runner() {")
        install_end = deploy.index(
            "\n}\n\nrestore_release_runner_if_pending()", install_start
        )
        install_body = deploy[install_start:install_end]
        for explicit_failure in (
            'expected_runner_sha="$(jq -r',
            'runner_upgrade_new="$(mktemp /usr/local/sbin/.project-snow-release.new.',
            '> "$runner_upgrade_new" || return 1',
            'chown root:root "$runner_upgrade_new" || return 1',
            'chmod 0755 "$runner_upgrade_new" || return 1',
            'prepared_runner_sha="$(sha256sum',
            'prepared_runner_blob="$(git -C "$release_repository" hash-object',
            'fsync_release_path "$runner_upgrade_new" || return 1',
            'runner_upgrade_backup="$(mktemp /usr/local/sbin/.project-snow-release.rollback.',
            'install -o root -g root -m 0755 "$release_runner_path" "$runner_upgrade_backup" || return 1',
            'fsync_release_path "$runner_upgrade_backup" || return 1',
            'mv -f -- "$runner_upgrade_new" "$release_runner_path" || return 1',
            'fsync_release_path /usr/local/sbin || return 1',
            'verify_new_release_runner_status "$expected_runner_sha" || return 1',
        ):
            self.assertIn(explicit_failure, install_body)
        state_set = deploy.index("runner_upgrade_installed=1", deploy.index("install_verified_release_runner()"))
        atomic_replace = deploy.index('mv -f -- "$runner_upgrade_new" "$release_runner_path"')
        self.assertLess(state_set, atomic_replace)
        self.assertIn("fsync_release_path /usr/local/sbin", deploy)
        self.assertIn("restore_release_runner_if_pending", deploy)
        self.assertIn('mv -f -- "$runner_upgrade_backup" "$release_runner_path"', deploy)
        self.assertIn("release_runner_commit_is_durable", deploy)
        self.assertIn('stat -c %u:%g:%a:%h "$colour_marker"', deploy)
        self.assertIn('installed_runner_sha" = "$target_runner_sha', deploy)
        durable_start = deploy.index("release_runner_commit_is_durable() {")
        durable_end = deploy.index("\n}\n\nrestore_stage_signal_traps()", durable_start)
        durable_body = deploy[durable_start:durable_end]
        self.assertIn('[ "$runner_upgrade_marker_synced" -eq 1 ]', durable_body)
        self.assertIn('= "$runner_upgrade_marker_identity"', durable_body)

        firewall_gate = deploy.rindex('install_direct_origin_firewall "$candidate_config_root"')
        upgrade = deploy.rindex("install_verified_release_runner || {")
        marker = deploy.rindex("commit_colour_marker || exit 78")
        self.assertLess(firewall_gate, upgrade)
        self.assertLess(upgrade, marker)
        marker_start = deploy.index("commit_colour_marker() {")
        marker_end = deploy.index("\n}\n\nconfiguration_paths_for_root()", marker_start)
        marker_body = deploy[marker_start:marker_end]
        marker_rename = marker_body.index('mv -f -- "$candidate_marker" "$colour_marker"')
        marker_fsync = marker_body.index('fsync_release_path "$colour_release_root"')
        receipt_rename = marker_body.index('mv -f -- "$candidate_receipt" "$colour_receipt"')
        receipt_fsync = marker_body.index(
            'fsync_release_path "$colour_release_root"', receipt_rename
        )
        marker_synced = marker_body.index("runner_upgrade_marker_synced=1")
        marker_committed = marker_body.index("runner_upgrade_committed=1")
        self.assertLess(marker_rename, marker_fsync)
        self.assertLess(marker_fsync, receipt_rename)
        self.assertLess(receipt_rename, receipt_fsync)
        self.assertLess(receipt_fsync, marker_synced)
        self.assertLess(marker_synced, marker_committed)
        self.assertIn("trap '' HUP INT QUIT TERM PIPE || return 1", marker_body)
        self.assertIn("trap 'exit 131' QUIT || return 1", deploy)
        self.assertIn("trap 'exit 141' PIPE || return 1", deploy)
        self.assertIn('mv -f -- "$previous_colour_marker_backup" "$colour_marker"', deploy)
        self.assertIn('mv -f -- "$previous_colour_receipt_backup" "$colour_receipt"', deploy)
        self.assertIn("failed to durably roll back an unsynced colour marker", marker_body)
        for candidate_sync in (
            'fsync_release_path "$candidate_public_env" || exit 78',
            'fsync_release_path "$candidate_marker" || exit 78',
            'fsync_release_path "$candidate_receipt" || exit 78',
            'fsync_release_path "$candidate_manifest" || exit 78',
            'fsync_release_path "$candidate_env" || exit 78',
            'fsync_release_path "$candidate_config_binding_tmp" || exit 78',
            'fsync_release_path "$colour_env_root" || exit 78',
            'fsync_release_path "$colour_release_root" || exit 78',
        ):
            self.assertIn(candidate_sync, deploy)
        self.assertIn("verify_new_release_runner_status", deploy)
        self.assertIn(".release_runner_sha256 == $runner_sha", deploy)
        self.assertIn(".runner_controller_binding == true", deploy)
        self.assertIn(".host_safety_preflight == true", deploy)

        self.assertIn("PROJECT_SNOW_RELEASE_PREVIOUS_CONTROLLER_SHA", runner)
        self.assertIn("PROJECT_SNOW_RELEASE_PREVIOUS_RUNNER_SHA256", runner)
        self.assertIn("PROJECT_SNOW_RELEASE_PREVIOUS_CONTROLLER_SHA", deploy)
        self.assertIn("c4796bbdda5557666afaaeb708ed34864456acc2", deploy)
        self.assertIn("/proc/[0-9]*/status", deploy)
        self.assertIn("/var/run/docker.sock", deploy)
        self.assertIn('visudo -cf "$release_sudoers_path"', deploy)
        self.assertNotIn('mv -f -- "$release_sudoers_path"', deploy)
        self.assertNotIn('install "$release_sudoers_path"', deploy)

        rules = [
            line
            for line in sudoers.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertEqual(len(rules), 3)
        self.assertEqual(
            rules[-1],
            "deploy ALL=(root) NOPASSWD: /usr/local/sbin/project-snow-release",
        )
        self.assertNotIn("docker", "\n".join(rules).casefold())
        self.assertNotIn("/bin/sh", "\n".join(rules))

    def test_runner_upgrade_acknowledges_only_the_exact_durable_attempt(self) -> None:
        deploy = self.read("ops/deploy.sh")
        cleanup_start = deploy.index("cleanup() {", deploy.index('candidate_env="$(mktemp'))
        cleanup_end = deploy.index("\n}\ntrap cleanup EXIT", cleanup_start) + 2
        cleanup_function = deploy[cleanup_start:cleanup_end]
        harness = f"""\
set -u
durable_case=$1
failure_case=$2
release_runner_commit_is_durable() {{ [ "$durable_case" = yes ]; }}
restore_release_runner_if_pending() {{ return 0; }}
runner_upgrade_committed=0
runner_upgrade_new=
runner_upgrade_backup=
candidate_env=
candidate_manifest=
candidate_marker=
candidate_receipt=
candidate_config_binding_tmp=
candidate_config_tmp=
candidate_public_env=
previous_colour_marker_backup=
previous_colour_receipt_backup=
stage_publication_recovery_failed=0
{cleanup_function}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 131' QUIT
trap 'exit 143' TERM
trap 'exit 141' PIPE
case "$failure_case" in
  hup) kill -HUP "$$"; exit 99 ;;
  quit) kill -QUIT "$$"; exit 99 ;;
  term) kill -TERM "$$"; exit 99 ;;
  pipe) kill -PIPE "$$"; exit 99 ;;
  *) exit 98 ;;
esac
"""
        durable = self.run_posix_shell(harness, "yes", "term")
        self.assertEqual(durable.returncode, 0, durable.stderr)
        not_durable = self.run_posix_shell(harness, "no", "term")
        self.assertEqual(not_durable.returncode, 143, not_durable.stderr)
        durable_hup = self.run_posix_shell(harness, "yes", "hup")
        self.assertEqual(durable_hup.returncode, 0, durable_hup.stderr)
        not_durable_hup = self.run_posix_shell(harness, "no", "hup")
        self.assertEqual(not_durable_hup.returncode, 129, not_durable_hup.stderr)
        durable_quit = self.run_posix_shell(harness, "yes", "quit")
        self.assertEqual(durable_quit.returncode, 0, durable_quit.stderr)
        not_durable_quit = self.run_posix_shell(harness, "no", "quit")
        self.assertEqual(not_durable_quit.returncode, 131, not_durable_quit.stderr)
        durable_pipe = self.run_posix_shell(harness, "yes", "pipe")
        self.assertEqual(durable_pipe.returncode, 0, durable_pipe.stderr)
        not_durable_pipe = self.run_posix_shell(harness, "no", "pipe")
        self.assertEqual(not_durable_pipe.returncode, 141, not_durable_pipe.stderr)

    def test_unsynced_colour_marker_is_rolled_back_before_runner_failure(self) -> None:
        deploy = self.read("ops/deploy.sh")
        functions_start = deploy.index("restore_stage_signal_traps() {")
        functions_end = deploy.index("\n}\n\nconfiguration_paths_for_root()", functions_start) + 2
        marker_functions = deploy[functions_start:functions_end]
        harness = f"""\
set -u
test_root=$1
mkdir -p "$test_root"
colour_release_root="$test_root"
colour_marker="$test_root/blue"
candidate_marker="$test_root/blue.candidate"
previous_colour_marker_backup="$test_root/blue.rollback"
previous_colour_receipt_backup=
release_attempt_nonce=
candidate_receipt=
colour_receipt="$test_root/blue-stage-receipt"
receipt_published=0
stage_publication_recovery_failed=0
printf '%s\n' old > "$colour_marker"
printf '%s\n' old > "$previous_colour_marker_backup"
printf '%s\n' new > "$candidate_marker"
runner_upgrade_marker_synced=0
runner_upgrade_committed=0
sync_calls=0
fsync_release_path() {{
  sync_calls=$((sync_calls + 1))
  [ "$sync_calls" -gt 1 ]
}}
{marker_functions}
if commit_colour_marker; then
  exit 90
fi
[ "$(cat "$colour_marker")" = old ]
[ "$runner_upgrade_marker_synced" -eq 0 ]
[ "$runner_upgrade_committed" -eq 0 ]
[ -z "$previous_colour_marker_backup" ]
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            result = self.run_posix_shell(harness, Path(temporary_root).as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsynced_attempt_receipt_restores_both_prior_records(self) -> None:
        deploy = self.read("ops/deploy.sh")
        functions_start = deploy.index("restore_stage_signal_traps() {")
        functions_end = deploy.index("\n}\n\nconfiguration_paths_for_root()", functions_start) + 2
        marker_functions = deploy[functions_start:functions_end]
        nonce = "7" * 64
        harness = f"""\
set -u
test_root=$1
mkdir -p "$test_root"
colour_release_root="$test_root"
colour_marker="$test_root/blue"
colour_receipt="$test_root/blue-stage-receipt"
candidate_marker="$test_root/blue.candidate"
candidate_receipt="$test_root/blue-stage-receipt.candidate"
previous_colour_marker_backup="$test_root/blue.rollback"
previous_colour_receipt_backup="$test_root/blue-stage-receipt.rollback"
printf '%s\n' old-marker > "$colour_marker"
printf '%s\n' old-receipt > "$colour_receipt"
printf '%s\n' old-marker > "$previous_colour_marker_backup"
printf '%s\n' old-receipt > "$previous_colour_receipt_backup"
printf '%s\n' new-marker > "$candidate_marker"
printf '%s\n' new-receipt > "$candidate_receipt"
release_attempt_nonce={nonce}
runner_upgrade_marker_synced=0
runner_upgrade_receipt_synced=0
runner_upgrade_committed=0
stage_publication_recovery_failed=0
receipt_published=0
sync_calls=0
fsync_release_path() {{
  sync_calls=$((sync_calls + 1))
  [ "$sync_calls" -ne 2 ]
}}
{marker_functions}
if commit_colour_marker; then
  exit 90
fi
[ "$(cat "$colour_marker")" = old-marker ]
[ "$(cat "$colour_receipt")" = old-receipt ]
[ "$runner_upgrade_marker_synced" -eq 0 ]
[ "$runner_upgrade_receipt_synced" -eq 0 ]
[ "$runner_upgrade_committed" -eq 0 ]
[ -z "$previous_colour_marker_backup" ]
[ -z "$previous_colour_receipt_backup" ]
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            result = self.run_posix_shell(harness, Path(temporary_root).as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_failed_marker_recovery_preserves_the_only_root_backup(self) -> None:
        deploy = self.read("ops/deploy.sh")
        functions_start = deploy.index("restore_stage_signal_traps() {")
        functions_end = deploy.index("\n}\n\nconfiguration_paths_for_root()", functions_start) + 2
        marker_functions = deploy[functions_start:functions_end]
        cleanup_start = deploy.index("cleanup() {", deploy.index('candidate_env="$(mktemp'))
        cleanup_end = deploy.index("\n}\ntrap cleanup EXIT", cleanup_start) + 2
        cleanup_function = deploy[cleanup_start:cleanup_end]
        harness = f"""\
set -u
test_root=$1
mkdir -p "$test_root"
colour_release_root="$test_root"
colour_marker="$test_root/blue"
colour_receipt="$test_root/blue-stage-receipt"
candidate_marker="$test_root/blue.candidate"
candidate_receipt=
previous_colour_marker_backup="$test_root/blue.rollback"
previous_colour_receipt_backup=
printf '%s\n' old > "$previous_colour_marker_backup"
printf '%s\n' new > "$candidate_marker"
release_attempt_nonce=
runner_upgrade_marker_synced=0
runner_upgrade_receipt_synced=0
runner_upgrade_committed=0
stage_publication_recovery_failed=0
receipt_published=0
mv_calls=0
mv() {{
  mv_calls=$((mv_calls + 1))
  if [ "$mv_calls" -eq 1 ]; then
    command mv "$@"
  else
    return 1
  fi
}}
fsync_release_path() {{ return 1; }}
{marker_functions}
if commit_colour_marker; then
  exit 90
fi
[ "$stage_publication_recovery_failed" -eq 1 ]
[ -f "$previous_colour_marker_backup" ]
release_runner_commit_is_durable() {{ return 1; }}
restore_release_runner_if_pending() {{ return 0; }}
runner_upgrade_new=
runner_upgrade_backup=
candidate_env=
candidate_manifest=
candidate_config_binding_tmp=
candidate_config_tmp=
candidate_public_env=
{cleanup_function}
trap cleanup EXIT
exit 78
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            backup = Path(temporary_root) / "blue.rollback"
            result = self.run_posix_shell(harness, Path(temporary_root).as_posix())
            backup_preserved = backup.is_file()
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertTrue(backup_preserved)

    def test_parent_nonzero_fallback_requires_this_attempts_durable_receipt(self) -> None:
        runner = self.read("ops/project-snow-release")
        durable_start = runner.index("stage_commit_is_durable() {")
        durable_end = runner.index("\n}\n\ncopy_inbox_manifest()", durable_start) + 2
        durable_function = runner[durable_start:durable_end]
        old_nonce = "1" * 64
        attempt_nonce = "2" * 64
        target_runner_sha = "3" * 64
        target_sha = "4" * 40
        public_image = f"registry.invalid/public@sha256:{'5' * 64}"
        embedding_image = f"registry.invalid/embedding@sha256:{'6' * 64}"
        harness = f"""\
set -u
test_root=$1
mkdir -p "$test_root"
colour_root="$test_root"
repo="$test_root/repo"
runner_path="$test_root/runner"
manifest="$test_root/manifest.json"
printf '%s\n' runner > "$runner_path"
printf '%s\n' manifest > "$manifest"
printf '%s\n' "blue {target_sha} {public_image} {embedding_image}" > "$colour_root/blue"
printf '%s\n' "project-snow-stage-receipt-1 {old_nonce} blue {target_sha} {public_image} {embedding_image}" > "$colour_root/blue-stage-receipt"
fsync_release_path() {{ return 0; }}
jq() {{ printf '%s\n' {target_runner_sha}; }}
git() {{ printf '%s\n' {target_sha}; }}
stat() {{
  if [ "$3" = "$runner_path" ]; then
    printf '%s\n' 0:0:755:1
  else
    printf '%s\n' 0:0:600:1
  fi
}}
sha256sum() {{ printf '%s  %s\n' {target_runner_sha} "$1"; }}
stage_configuration_binding_is_durable() {{ return 0; }}
{durable_function}
if stage_commit_is_durable "$manifest" blue {target_sha} \
  {public_image} {embedding_image} {attempt_nonce}; then
  exit 90
fi
printf '%s\n' "project-snow-stage-receipt-1 {attempt_nonce} blue {target_sha} {public_image} {embedding_image}" > "$colour_root/blue-stage-receipt"
stage_commit_is_durable "$manifest" blue {target_sha} \
  {public_image} {embedding_image} {attempt_nonce}
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            result = self.run_posix_shell(harness, Path(temporary_root).as_posix())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_release_runner_term_waits_for_child_and_restores_only_non_durable_stage(self) -> None:
        runner = self.read("ops/project-snow-release")
        control_start = runner.index('cleanup_paths=""')
        control_end = runner.index("\nrequire_root_controlled_repo()", control_start)
        signal_control = runner[control_start:control_end]
        run_stage_start = runner.index("run_stage() {")
        run_stage_end = runner.index("\n}\n\nrun_switch()", run_stage_start)
        run_stage = runner[run_stage_start:run_stage_end]
        self.assertIn("stage_signal_child_expected=1", run_stage)
        self.assertIn("stage_signal_child_pid=$!", run_stage)
        self.assertIn('wait "$stage_signal_child_pid" || stage_child_status=$?', run_stage)
        self.assertIn('exec /usr/bin/env -i', run_stage)
        self.assertIn('stage_signal_restore_controller="$previous_runner_controller"', run_stage)
        self.assertIn("trap 'terminate_release_signal 143 TERM' TERM", signal_control)
        self.assertIn("trap 'terminate_release_signal 131 QUIT' QUIT", signal_control)
        self.assertIn("trap 'terminate_release_signal 141 PIPE' PIPE", signal_control)

        harness = f"""\
set -u
durable_case=$1
test_root=$2
mkdir -p "$test_root"
manifest="$test_root/verified-manifest.json"
checked="$test_root/checked-before-cleanup"
restored="$test_root/restored-controller"
printf '%s\n' verified > "$manifest"
stage_commit_is_durable() {{
  [ -f "$1" ] || {{ printf '%s\n' deleted > "$checked"; return 1; }}
  printf '%s\n' present > "$checked"
  [ "$durable_case" = yes ]
}}
checkout_controller() {{ printf '%s\n' "$1" > "$restored"; }}
{signal_control}
cleanup_paths="$manifest"
stage_signal_manifest="$manifest"
stage_signal_colour=blue
stage_signal_sha={'a' * 40}
stage_signal_public=public
stage_signal_embedding=embedding
stage_signal_nonce={'b' * 64}
stage_signal_can_ack=1
stage_signal_restore_controller={'c' * 40}
stage_signal_child_expected=1
parent_pid=$$
(
  trap 'exit 143' TERM
  while :; do sleep 1; done
) &
stage_signal_child_pid=$!
( sleep 0.2; kill -TERM "$parent_pid" ) &
wait "$stage_signal_child_pid" || true
exit 99
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            non_durable = self.run_posix_shell(harness, "no", root.as_posix())
            non_durable_checked = (root / "checked-before-cleanup").read_text().strip()
            restored_controller = (root / "restored-controller").read_text().strip()
            manifest_removed = not (root / "verified-manifest.json").exists()
        self.assertEqual(non_durable.returncode, 143, non_durable.stderr)
        self.assertEqual(non_durable_checked, "present")
        self.assertEqual(restored_controller, "c" * 40)
        self.assertTrue(manifest_removed)

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            durable = self.run_posix_shell(harness, "yes", root.as_posix())
            durable_checked = (root / "checked-before-cleanup").read_text().strip()
            restored_exists = (root / "restored-controller").exists()
            manifest_removed = not (root / "verified-manifest.json").exists()
        self.assertEqual(durable.returncode, 0, durable.stderr)
        self.assertEqual(durable_checked, "present")
        self.assertFalse(restored_exists)
        self.assertTrue(manifest_removed)

    def test_release_runner_term_forwards_to_switch_and_requires_durable_ack(self) -> None:
        runner = self.read("ops/project-snow-release")
        control_start = runner.index('cleanup_paths=""')
        control_end = runner.index("\nrequire_root_controlled_repo()", control_start)
        signal_control = runner[control_start:control_end]
        run_switch_start = runner.index("run_switch() {")
        run_switch_end = runner.index("\n}\n\nverified_version_array()", run_switch_start)
        run_switch = runner[run_switch_start:run_switch_end]
        durable_start = runner.index("switch_commit_matches_expected() {")
        durable_end = runner.index("\n}\n\nstage_commit_is_durable()", durable_start)
        durable = runner[durable_start:durable_end]
        self.assertIn("release_signal_child_operation=switch", run_switch)
        self.assertIn("stage_signal_child_expected=1", run_switch)
        self.assertIn("stage_signal_child_pid=$!", run_switch)
        self.assertIn('wait "$stage_signal_child_pid" || switch_child_status=$?', run_switch)
        self.assertIn("switch_commit_is_durable || return 74", run_switch)
        self.assertIn("fsync_release_path /srv/project-snow/releases || return 1", durable)
        self.assertIn("/srv/project-snow/runtime/compose.env", durable)
        self.assertIn("/srv/project-snow/releases/current-manifest.json", durable)
        self.assertIn("/srv/project-snow/releases/current-config.json", durable)
        self.assertIn('runner_matches_controller "$switch_signal_controller_sha"', durable)
        self.assertIn("live_origin_edge_binding_matches_expected", durable)
        self.assertIn('fsync_release_path "$durable_live_binding" || return 1', durable)
        self.assertIn('fsync_release_path "$durable_live_env" || return 1', durable)
        self.assertIn("fsync_release_path /srv/project-snow/runtime/origin-edge || return 1", durable)

        harness = f"""\
set -u
durable_case=$1
test_root=$2
ack_log="$test_root/ack-checked"
stage_commit_is_durable() {{ return 1; }}
checkout_controller() {{ return 1; }}
switch_commit_is_durable() {{
  printf '%s\n' checked > "$ack_log"
  [ "$durable_case" = yes ]
}}
{signal_control}
release_signal_child_operation=switch
switch_signal_can_ack=1
stage_signal_child_expected=1
parent_pid=$$
(
  if [ "$durable_case" = yes ]; then
    trap 'exit 0' TERM
  else
    trap 'exit 143' TERM
  fi
  while :; do sleep 1; done
) &
stage_signal_child_pid=$!
( sleep 0.2; kill -TERM "$parent_pid" ) &
wait "$stage_signal_child_pid" || true
exit 99
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            non_durable = self.run_posix_shell(harness, "no", root.as_posix())
            non_durable_checked = (root / "ack-checked").is_file()
        self.assertEqual(non_durable.returncode, 143, non_durable.stderr)
        self.assertTrue(non_durable_checked)

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            durable_result = self.run_posix_shell(harness, "yes", root.as_posix())
            durable_checked = (root / "ack-checked").is_file()
        self.assertEqual(durable_result.returncode, 0, durable_result.stderr)
        self.assertTrue(durable_checked)

    def test_future_runner_retry_preserves_current_or_resolves_exact_predecessor(self) -> None:
        runner = self.read("ops/project-snow-release")
        resolver_start = runner.index("resolve_installed_runner_controller() {")
        resolver_end = runner.index("\n}\n\nstage_commit_is_durable()", resolver_start) + 2
        resolver = runner[resolver_start:resolver_end]
        self.assertIn('rev-list --first-parent "$runner_target_sha"', resolver)
        self.assertNotIn("-- App/ops/project-snow-release", resolver)

        git_candidates = (
            shutil.which("git"),
            "C:/Program Files/Git/cmd/git.exe",
        )
        git = next((Path(candidate) for candidate in git_candidates if candidate and Path(candidate).is_file()), None)
        self.assertIsNotNone(git, "Git is required for runner ancestry contract tests.")

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            repository = root / "repo"
            installed_runner = root / "installed-project-snow-release"
            repository.mkdir()

            def git_run(*arguments: str) -> str:
                completed = subprocess.run(
                    [str(git), "-C", str(repository), *arguments],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return completed.stdout.strip()

            subprocess.run([str(git), "init", str(repository)], check=True, capture_output=True)
            git_run("config", "user.email", "contracts@example.invalid")
            git_run("config", "user.name", "Deployment Contracts")
            git_run("config", "core.autocrlf", "false")
            git_run("config", "commit.gpgsign", "false")
            runner_path = repository / "App" / "ops" / "project-snow-release"
            runner_path.parent.mkdir(parents=True)
            predecessor_payload = b"#!/bin/sh\necho runner-n\n"
            runner_path.write_bytes(predecessor_payload)
            git_run("add", "App/ops/project-snow-release")
            git_run("update-index", "--chmod=+x", "App/ops/project-snow-release")
            git_run("commit", "-m", "runner n")
            original_controller = git_run("rev-parse", "HEAD")
            (repository / "README.md").write_text("intermediate\n", encoding="utf-8")
            git_run("add", "README.md")
            git_run("commit", "-m", "intermediate controller")
            nearest_predecessor = git_run("rev-parse", "HEAD")
            target_payload = b"#!/bin/sh\necho runner-n-plus-one\n"
            runner_path.write_bytes(target_payload)
            git_run("add", "App/ops/project-snow-release")
            git_run("commit", "-m", "runner n plus one")
            target = git_run("rev-parse", "HEAD")
            installed_runner.write_bytes(predecessor_payload)
            installed_sha = hashlib.sha256(predecessor_payload).hexdigest()

            harness = f"""\
set -eu
repo=$1
runner_path=$2
stat() {{
  if [ "$#" -eq 3 ] && [ "$1" = -c ] && [ "$2" = %u:%g:%a:%h ] && [ "$3" = "$runner_path" ]; then
    printf '%s\n' 0:0:755:1
  else
    command stat "$@"
  fi
}}
{resolver}
resolve_installed_runner_controller "$3" "$4" "$5"
"""
            normal = self.run_posix_shell(
                harness,
                repository.as_posix(),
                installed_runner.as_posix(),
                target,
                installed_sha,
                original_controller,
            )
            interrupted_retry = self.run_posix_shell(
                harness,
                repository.as_posix(),
                installed_runner.as_posix(),
                target,
                installed_sha,
                target,
            )
            installed_runner.write_bytes(target_payload)
            installed_target_sha = hashlib.sha256(target_payload).hexdigest()
            runner_advanced_before_controller_restore = self.run_posix_shell(
                harness,
                repository.as_posix(),
                installed_runner.as_posix(),
                target,
                installed_target_sha,
                original_controller,
            )
        self.assertEqual(normal.returncode, 0, normal.stderr)
        self.assertEqual(normal.stdout.strip(), original_controller)
        self.assertEqual(interrupted_retry.returncode, 0, interrupted_retry.stderr)
        self.assertEqual(interrupted_retry.stdout.strip(), nearest_predecessor)
        self.assertEqual(
            runner_advanced_before_controller_restore.returncode,
            0,
            runner_advanced_before_controller_restore.stderr,
        )
        self.assertEqual(runner_advanced_before_controller_restore.stdout.strip(), target)

        run_stage_start = runner.index("run_stage() {")
        run_stage_end = runner.index("\n}\n\nrun_switch()", run_stage_start)
        run_stage = runner[run_stage_start:run_stage_end]
        resolver_call = run_stage.index("resolve_installed_runner_controller")
        target_checkout = run_stage.index('checkout_controller "$requested_sha"')
        self.assertLess(resolver_call, target_checkout)
        self.assertIn(
            'PROJECT_SNOW_RELEASE_PREVIOUS_CONTROLLER_SHA="$previous_runner_controller"',
            run_stage,
        )
        self.assertIn('PROJECT_SNOW_RELEASE_ATTEMPT_NONCE="$stage_attempt_nonce"', run_stage)
        self.assertNotIn('checkout_controller "$previous_controller"', run_stage)
        self.assertIn('checkout_controller "$previous_runner_controller"', run_stage)
        durable_gate = run_stage.index("if stage_commit_is_durable")
        failure_restore = run_stage.index(
            'checkout_controller "$previous_runner_controller"', durable_gate
        )
        self.assertLess(durable_gate, failure_restore)
        durable_start = runner.index("stage_commit_is_durable() {")
        durable_end = runner.index("\n}\n\ncopy_inbox_manifest()", durable_start)
        durable_body = runner[durable_start:durable_end]
        self.assertIn('fsync_release_path "$colour_root" || return 1', durable_body)

        binding_start = runner.index("runner_matches_controller() {")
        binding_end = runner.index("\n}\n\nstage_commit_is_durable()", binding_start)
        binding_body = runner[binding_start:binding_end]
        self.assertIn('hash-object --no-filters "$runner_path"', binding_body)
        self.assertIn('$bound_controller_sha:App/ops/project-snow-release', binding_body)
        run_switch_start = runner.index("run_switch() {")
        run_switch_end = runner.index("\n}\n\nverified_version_array()", run_switch_start)
        run_switch = runner[run_switch_start:run_switch_end]
        binding_gate = run_switch.index('runner_matches_controller "$controller_sha"')
        traffic_switch = run_switch.index("./ops/promote.sh")
        self.assertLess(binding_gate, traffic_switch)
        self.assertIn("repeat exact stage before switching traffic", run_switch)
        self.assertIn("runner_controller_binding", runner)

    def test_promote_fails_closed_when_runner_and_checkout_are_not_bound(self) -> None:
        promote = self.read("ops/promote.sh")
        gate_start = promote.index("require_runner_controller_binding() {")
        gate_end = promote.index("\n}\n\nrequire_runner_controller_binding ||", gate_start) + 2
        gate = promote[gate_start:gate_end]
        gate_call = promote.index("require_runner_controller_binding ||", gate_end)
        first_policy_read = promote.index("access_policy_file=", gate_call)
        first_docker_call = promote.index("docker compose", gate_call)

        self.assertLess(gate_call, first_policy_read)
        self.assertLess(gate_call, first_docker_call)
        self.assertIn('stat -c %u:%g:%a:%h "$release_runner_path"', gate)
        self.assertIn('[ "$release_runner_metadata" = 0:0:755:1 ] || return 1', gate)
        self.assertIn('git -C "$release_repository" rev-parse --verify HEAD', gate)
        self.assertIn('git -C "$release_repository" ls-tree', gate)
        self.assertIn('[ "$1" = 100755 ]', gate)
        self.assertIn('[ "$2" = blob ]', gate)
        self.assertIn('hash-object --no-filters', gate)
        self.assertIn(
            '[ "$release_installed_runner_blob" = "$release_controller_runner_blob" ] || return 1',
            gate,
        )
        self.assertIn("repeat exact stage before switching traffic", promote[gate_call:first_policy_read])

        git_candidates = (
            shutil.which("git"),
            "C:/Program Files/Git/cmd/git.exe",
        )
        git = next(
            (Path(candidate) for candidate in git_candidates if candidate and Path(candidate).is_file()),
            None,
        )
        self.assertIsNotNone(git, "Git is required for promote binding contract tests.")

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            repository = root / "repo"
            installed_runner = root / "installed-project-snow-release"
            repository.mkdir()

            def git_run(*arguments: str) -> str:
                completed = subprocess.run(
                    [str(git), "-C", str(repository), *arguments],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return completed.stdout.strip()

            subprocess.run([str(git), "init", str(repository)], check=True, capture_output=True)
            git_run("config", "user.email", "contracts@example.invalid")
            git_run("config", "user.name", "Deployment Contracts")
            git_run("config", "core.autocrlf", "false")
            git_run("config", "commit.gpgsign", "false")
            tracked_runner = repository / "App" / "ops" / "project-snow-release"
            tracked_runner.parent.mkdir(parents=True)
            runner_payload = b"#!/bin/sh\necho bound-runner\n"
            tracked_runner.write_bytes(runner_payload)
            git_run("add", "App/ops/project-snow-release")
            git_run("update-index", "--chmod=+x", "App/ops/project-snow-release")
            git_run("commit", "-m", "bound runner")
            installed_runner.write_bytes(runner_payload)

            harness = f"""\
set -u
release_repository=$1
release_runner_path=$2
stat() {{
  if [ "$#" -ge 3 ] && [ "$1" = -c ] && [ "$2" = %u:%g:%a:%h ] && [ "$3" = "$release_runner_path" ]; then
    printf '%s\n' 0:0:755:1
  else
    command stat "$@"
  fi
}}
{gate}
require_runner_controller_binding
"""
            matching = self.run_posix_shell(
                harness,
                repository.as_posix(),
                installed_runner.as_posix(),
            )
            installed_runner.write_bytes(b"#!/bin/sh\necho stale-runner\n")
            mismatched = self.run_posix_shell(
                harness,
                repository.as_posix(),
                installed_runner.as_posix(),
            )

        self.assertEqual(matching.returncode, 0, matching.stderr)
        self.assertNotEqual(mismatched.returncode, 0)

    def test_release_archives_are_safely_verified_before_atomic_install(self) -> None:
        runner = self.read("ops/project-snow-release")
        installer = self.read("scripts/install_release_archive.py")
        for kind in ("data", "avatar", "sticker"):
            self.assertIn(f'    {kind} "${kind}_version"', runner)
        self.assertIn("install_release_archive.py", runner)
        self.assertIn("/srv/project-snow/inbox", runner)
        self.assertIn("release_artifacts", runner)
        self.assertIn("--manifest-sha256", runner)
        self.assertIn("--checksums-sha256", runner)
        self.assertIn("os.O_NOFOLLOW", installer)
        self.assertIn("metadata.st_uid != expected_owner_uid", installer)
        self.assertIn("metadata.st_nlink != 1", installer)
        self.assertIn("MAX_ARCHIVE_BYTES", installer)
        self.assertIn("MAX_EXPANDED_BYTES", installer)
        self.assertIn("MAX_MEMBERS", installer)
        self.assertIn("member.isdir() or member.isreg()", installer)
        self.assertNotIn("extractall", installer)
        self.assertIn("PublicMediaCatalog", installer)
        self.assertIn("PublicStickerCatalog", installer)
        self.assertIn("verify_data_release", installer)
        self.assertIn("verify_trusted_binding", installer)
        self.assertIn("trusted Git/CI binding", installer)
        self.assertIn("--manifest-sha256", installer)
        self.assertIn("--checksums-sha256", installer)
        self.assertIn("staging.rename(target)", installer)

    def test_legacy_bootstrap_schedules_exact_main_host_prepare_outside_docker(self) -> None:
        script = self.read("scripts/bootstrap-release-runner.ps1")
        host_bootstrap = self.read("scripts/bootstrap_release_host.py")
        self.assertIn("https://github.com/X1aoB/Project_Snow.git", script)
        self.assertIn("refs/remotes/origin/main", script)
        self.assertIn("show \"$Sha`:App/scripts/bootstrap_release_host.py\"", script)
        self.assertIn("git @archiveArguments", script)
        self.assertIn("'core.autocrlf=false'", script)
        self.assertIn("'core.eol=lf'", script)
        self.assertIn("$hardenedSshBase", script)
        self.assertIn("'-p', '43556'", script)
        self.assertIn("& ssh @hardenedSshBase $verifyCommand", script)
        self.assertIn("$hostBootstrapSource | & ssh", script)
        self.assertIn("--pid host", script)
        self.assertIn("docker run --rm -i", script)
        self.assertIn("--entrypoint python", script)
        self.assertIn("prepare-$Sha.status", script)
        self.assertIn("deploy_can_access_docker", script)
        self.assertIn("ufw_active", script)
        self.assertIn("fail2ban_active", script)
        self.assertIn("sshd_hardened", script)
        self.assertNotIn("cd /srv/project-snow/repo", script)
        self.assertIn("os.O_NOFOLLOW", host_bootstrap)
        self.assertIn("EXPECTED_FILES", host_bootstrap)
        self.assertIn('"App/ops/project-snow-release"', host_bootstrap)
        self.assertIn("'App/ops/project-snow-release'", script)
        self.assertIn("host preparation bundle does not match the exact Git archive", host_bootstrap)
        self.assertIn("host preparation executable must use LF line endings", host_bootstrap)
        self.assertIn("project-snow-prepare-", host_bootstrap)
        self.assertIn('"--no-block", "start"', host_bootstrap)

    def test_deploy_verifies_release_configuration_hashes_before_staging(self) -> None:
        local_script = self.read("scripts/deploy.ps1")
        remote_script = self.read("ops/deploy.sh")
        for relative_path in (
            "compose.prod.yml",
            "infra/Caddyfile",
            "infra/OriginEdge.Caddyfile",
            "scripts/cloudflare_origin_firewall.py",
            "ops/project-snow-origin-firewall.service",
            "ops/project-snow-origin-firewall.timer",
            "infra/egress-squid.conf",
            "infra/neo4j-entrypoint.sh",
            "infra/postgres/postgresql.conf",
            "infra/public-api.Dockerfile",
            "requirements-public.txt",
        ):
            self.assertIn(relative_path, local_script)
            self.assertIn(relative_path, remote_script)
        self.assertIn("^[0-9a-f]{64}$", local_script)
        self.assertIn(".configuration_sha256[$path]", remote_script)
        self.assertIn('sha256sum "$configuration_path"', remote_script)
        self.assertIn("Release configuration hash mismatch", remote_script)

    def test_deploy_requires_manifest_identity_to_match_every_release_input(self) -> None:
        script = self.read("ops/deploy.sh")
        identity_check = script.index('manifest_commit_sha="$(jq -r')
        first_staging_write = script.index('install -d -m 0700 "$colour_env_root"')
        self.assertLess(identity_check, first_staging_write)
        for manifest_field in (
            ".commit_sha",
            ".application.image",
            ".application.digest",
            ".embedding.image",
            ".embedding.digest",
        ):
            self.assertIn(manifest_field, script)
        self.assertIn("A readable verified release manifest is required.", script)
        self.assertIn(
            '"$PUBLIC_API_IMAGE" = "$manifest_application_image@$manifest_application_digest"',
            script,
        )
        self.assertIn(
            '"$EMBEDDING_IMAGE" = "$manifest_embedding_image@$manifest_embedding_digest"',
            script,
        )
        self.assertIn(
            "Release manifest commit SHA does not match the requested SHA.", script
        )

    def test_staged_colour_pins_manifest_versions_in_a_private_env(self) -> None:
        script = self.read("ops/deploy.sh")
        self.assertIn(
            'public_env_source="${PROJECT_SNOW_PUBLIC_ENV:-/etc/project-snow/public.env}"',
            script,
        )
        self.assertIn('public_env_path="$public_env_root/public-$sha.env"', script)
        self.assertIn("PUBLIC_APP_VERSION=%s", script)
        self.assertIn("PUBLIC_DATA_VERSION=%s", script)
        self.assertIn("PUBLIC_DATA_ROOT=%s", script)
        self.assertIn("PUBLIC_MEDIA_VERSION=%s", script)
        self.assertIn("PUBLIC_STICKER_VERSION=%s", script)
        self.assertIn('candidate_sticker_root="/srv/project-snow/media/stickers/releases/', script)
        self.assertIn("PUBLIC_STICKER_ROOT=%s", script)
        self.assertNotIn("active_sticker_version", script)
        self.assertIn("PUBLIC_ENV_FILE=$public_env_path", script)
        self.assertIn('mv -f -- "$candidate_public_env" "$public_env_path"', script)

    def test_candidate_public_env_migrates_legacy_settings_fail_closed(self) -> None:
        script = self.read("ops/deploy.sh")
        self.assertIn("build_candidate_public_env", script)
        self.assertIn(
            "Public environment must be root-owned, mode 0600 and have one link.",
            script,
        )
        self.assertIn("Public environment contains a duplicate key.", script)
        self.assertIn("Public environment contains a disallowed key.", script)
        self.assertIn("PUBLIC_EXPERIENCE_NOTICE_VERSION=0.9.2", script)
        self.assertIn("PUBLIC_TURNSTILE_HOSTNAME=snow.xiaob.dev", script)
        self.assertIn("PUBLIC_TURNSTILE_MAX_AGE_SECONDS=300", script)
        self.assertIn("PUBLIC_MAX_PROVIDER_CALLS_PER_ACTION=2", script)
        self.assertIn("PUBLIC_BYOK_LIFETIME_HOURS=12", script)
        self.assertIn("PUBLIC_STATE_KEY_ID=%s", script)
        self.assertIn("PUBLIC_STATE_PREVIOUS_KEY_ID=%s", script)
        self.assertIn('public_enabled_providers="$public_value"', script)
        self.assertIn('public_turnstile_site_key="$public_value"', script)
        self.assertNotIn('cp "$public_env_source" "$candidate_public_env"', script)
        self.assertLess(
            script.index('build_candidate_public_env "$public_env_source"'),
            script.index('compose up -d --no-deps "$service"'),
        )

    def test_sticker_promotion_requires_public_license_review_and_metadata(self) -> None:
        script = self.read("ops/fetch-promote-sticker-media.sh")
        for required in (
            'private_candidate == false',
            'license_review_status == "verified_public_release"',
            'source_page_url',
            'source_image_url',
            'license_status == "verified"',
            'content_hash == .sha256',
        ):
            self.assertIn(required, script)
        self.assertIn('mode="${2:-promote}"', script)
        self.assertIn('if [ "$mode" = "stage-only" ]', script)
        self.assertIn("without changing the current symlink", script)

    def test_promotion_and_rollback_use_the_workspace_ssh_config(self) -> None:
        for relative in ("scripts/promote.ps1", "scripts/rollback.ps1"):
            script = self.read(relative)
            self.assertIn("'-F', $configPath", script, relative)
            self.assertIn("project-snow-ssh-config", script, relative)
            self.assertIn("sudo -n /usr/local/sbin/project-snow-release", script, relative)
            self.assertIn("40-character main SHA", script, relative)

    def test_deploy_reuses_embedding_but_always_verifies_versioned_data(self) -> None:
        script = self.read("ops/deploy.sh")
        self.assertIn("Embedding digest unchanged; skipping image pull.", script)
        self.assertNotIn("skipping Qdrant and Neo4j load.", script)
        self.assertIn("Default loading is stage-only", script)
        self.assertIn('--release-root "$candidate_data_root"', script)
        self.assertNotIn("--activate\n", script)

    def test_embedding_image_is_offline_and_compose_waits_for_real_readiness(self) -> None:
        compose = self.read("compose.prod.yml")
        dockerfile = self.read("infra/embedding.Dockerfile")
        service = self.read("infra/embedding_service.py")
        workflow = (self.app_root.parent / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn("EMBEDDING_MODEL_REVISION=7999e1d3359715c523056ef9478215996d62a620", dockerfile)
        self.assertIn("model.save_pretrained('/models/bge-small-zh-v1.5')", dockerfile)
        self.assertIn("COPY --from=builder --chown=10001:10001 /models /models", dockerfile)
        self.assertIn("HF_HUB_OFFLINE=1", dockerfile)
        self.assertIn("TRANSFORMERS_OFFLINE=1", dockerfile)
        self.assertNotIn('volumes: ["embedding_models:/models"]', compose)
        self.assertIn("embedding:\n      condition: service_healthy", compose)
        self.assertIn("payload.get('dimension') == 512", compose)
        self.assertIn("model()\n    yield", service)
        self.assertIn('status_code=503', service)
        self.assertIn("len(v) == 512", workflow)
        # A rebuilt embedding image must be proven equivalent to the previously
        # released one before merge: resolve the previous digest and run the
        # stdlib comparison against the freshly built image.
        self.assertIn("docker/login-action@", workflow)
        self.assertIn("Resolve approved shared embedding baseline", workflow)
        self.assertIn(
            'verify_embedding_model_files.py --compare-images "$PREVIOUS_REFERENCE" project-snow-embedding:ci',
            workflow,
        )
        self.assertIn(
            "python App/scripts/compare_embedding_vectors.py compare embed-old.json embed-new.json",
            workflow,
        )

    def test_ci_uses_risk_tiers_and_a_stable_summary_gate(self) -> None:
        workflow = (self.app_root.parent / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        release = (
            self.app_root.parent / ".github" / "workflows" / "publish-images.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("classify_changes.py", workflow)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", workflow)
        self.assertIn("gate:\n", workflow)
        self.assertIn("All selected risk-tier jobs passed", workflow)
        self.assertNotIn("codex/ci-risk-tiering", workflow)
        self.assertIn("needs.changes.outputs.embedding == 'true'", workflow)
        self.assertIn("needs.changes.outputs.app_image == 'true'", workflow)
        self.assertIn("python App/scripts/ci_release_gate.py --selected", workflow)
        import yaml

        jobs = yaml.safe_load(release)["jobs"]
        steps = [step for job in jobs.values() for step in job.get("steps", [])]
        scans = [step for step in steps if "trivy-action@" in step.get("uses", "")
                 and "steps.embedding.outputs.digest" in step.get("with", {}).get("image-ref", "")]
        self.assertEqual(len(scans), 1)
        self.assertNotIn("if", scans[0], "Reused embedding digests must be freshly scanned too")
        gates = [step for step in steps if "report_trivy_findings.py trivy-embedding.json" in step.get("run", "")]
        self.assertEqual(len(gates), 1)
        self.assertNotIn("if", gates[0], "The vulnerability gate must apply to built and reused images")
        self.assertIn("fetch-depth: 0", release)
        baseline = next(step for step in steps if step.get("id") == "embedding-previous")
        self.assertEqual(baseline["env"]["BASELINE_DIGEST"], "${{ inputs.embedding_baseline_digest }}")
        self.assertIn("approved_embedding_baseline.py", baseline["run"])
        self.assertNotIn("rev-list", baseline["run"], "An unpromoted ancestor must not replace the approved baseline")
        self.assertNotIn("PREVIOUS_SHA", release)
        self.assertIn("Tag reused embedding digest for the current main SHA", release)
        self.assertIn("release_manifest.py", release)
        # When the embedding image is rebuilt, publish must prove the pushed
        # digest matches the previously released vectors before the manifest.
        self.assertIn("Prove the new embedding image matches the previously released vectors", release)
        self.assertIn(
            'verify_embedding_model_files.py --compare-images "$IMAGE@$PREVIOUS_DIGEST" "$IMAGE@$NEW_DIGEST"',
            release,
        )
        self.assertIn(
            "python App/scripts/compare_embedding_vectors.py compare embed-old.json embed-new.json",
            release,
        )
        self.assertLess(
            release.index("compare_embedding_vectors.py compare"),
            release.index("Generate immutable release manifest"),
        )

    def test_egress_conf_changes_run_the_real_squid_check(self) -> None:
        import yaml

        jobs = yaml.safe_load((self.app_root.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
        self.assertEqual(jobs["changes"]["outputs"]["egress"], "${{ steps.classify.outputs.egress }}")
        job = jobs["egress-proxy"]
        self.assertIn("needs.changes.outputs.egress == 'true'", job["if"])
        # Text parsing alone passed the 1.1.0 conf that denied every public IPv4 target.
        self.assertRegex(job["env"]["SNOW_TEST_SQUID_IMAGE"], r"^ubuntu/squid(:[\w.-]+)?@sha256:[0-9a-f]{64}$")
        self.assertIn('docker pull "$SNOW_TEST_SQUID_IMAGE"', [step.get("run") for step in job["steps"]])
        check = next(step for step in job["steps"] if "ci_suites.py egress" in step.get("run", ""))
        self.assertEqual(check["env"]["SNOW_SQUID_INTEGRATION"], "1")
        from scripts.ci_suites import discover
        self.assertTrue({"test_egress_squid_conf.py", "test_egress_squid_acl.py"} <= {p.name for p in discover()["egress"]})
        self.assertIn("egress-proxy", jobs["gate"]["needs"])
        self.assertIn("egress-proxy", jobs["release"]["needs"])

    def test_embedding_reuse_is_bound_to_actual_image_inputs_after_failed_publication(self) -> None:
        import yaml

        workflows = self.app_root.parent / '.github/workflows'
        release = yaml.safe_load((workflows / 'publish-images.yml').read_text(encoding='utf-8'))
        steps = release['jobs']['publish']['steps']
        identified = {step['id']: step for step in steps if 'id' in step}
        previous = identified['embedding-previous']
        self.assertNotIn('if', previous)
        self.assertIn('docker image inspect', previous['run'])
        self.assertIn('io.project-snow.embedding-inputs-sha256', previous['run'])
        plan = identified['embedding-plan']
        self.assertNotIn('if', plan)
        self.assertEqual(plan['env']['PREVIOUS_FINGERPRINT'], '${{ steps.embedding-previous.outputs.inputs_sha256 }}')
        self.assertIn('--previous-fingerprint', plan['run'])
        self.assertIn('prepare_embedding_context.py', plan['run'])
        build = identified['embedding-build']
        compare = next(step for step in steps if step.get('name', '').startswith('Prove the new embedding'))
        tag = next(step for step in steps if step.get('name', '').startswith('Tag reused embedding'))
        self.assertEqual(build['if'], "steps.embedding-plan.outputs.rebuild == 'true'")
        self.assertEqual(compare['if'], build['if'])
        self.assertEqual(tag['if'], "steps.embedding-plan.outputs.rebuild == 'false'")
        self.assertEqual(compare['env']['PREVIOUS_DIGEST'], '${{ steps.embedding-previous.outputs.digest }}')
        ci = yaml.safe_load((workflows / 'ci.yml').read_text(encoding='utf-8'))
        pr_build = next(step for step in ci['jobs']['embedding-image']['steps'] if step.get('id') == 'embedding-build')
        nightly = yaml.safe_load((workflows / 'nightly-image-security.yml').read_text(encoding='utf-8'))
        nightly_steps = nightly['jobs']['embedding-image']['steps']
        audit_build = next(step for step in nightly_steps if step.get('id') == 'embedding-build')
        for image in (build['with'], pr_build['with'], audit_build['with']):
            self.assertEqual(image['context'], '${{ steps.embedding-plan.outputs.context }}')
            self.assertEqual(image['file'], '${{ steps.embedding-plan.outputs.context }}/infra/embedding.Dockerfile')
            self.assertEqual(image['platforms'], 'linux/amd64')
            self.assertEqual(image['labels'], 'io.project-snow.embedding-inputs-sha256=${{ steps.embedding-plan.outputs.inputs_sha256 }}')
            self.assertNotIn('build-args', image, 'All build arguments must be bound by the fingerprinted Dockerfile')

    def test_nightly_health_and_candidate_image_security_are_distinct(self) -> None:
        workflows = self.app_root.parent / ".github" / "workflows"
        workflow = (workflows / "ci.yml").read_text(encoding="utf-8")
        nightly = (workflows / "nightly-image-security.yml").read_text(encoding="utf-8")

        embedding_start = workflow.index("\n  embedding-image:")
        production_health_start = workflow.index("\n  production-health:", embedding_start)
        embedding_job = workflow[embedding_start:production_health_start]
        self.assertNotIn("github.event_name == 'schedule'", embedding_job)
        self.assertIn("github.event_name == 'workflow_dispatch'", embedding_job)
        self.assertLess(
            embedding_job.index("Embedding 512-dimension inference and old-vs-new vector equivalence"),
            embedding_job.index("Enforce embedding vulnerability gate"),
        )
        self.assertIn("steps.embedding-build.outcome == 'success'", embedding_job)
        self.assertIn("steps.embedding-scan.outcome == 'success'", embedding_job)

        self.assertIn("Nightly application health and regression checks", workflow)
        self.assertIn("production-health:\n", workflow)
        self.assertIn("python3 App/scripts/check_production_health.py", workflow)
        self.assertIn("      - production-health\n", workflow)

        self.assertIn("name: nightly-image-security", nightly)
        self.assertIn("Nightly candidate image security audit", nightly)
        self.assertIn('cron: "37 18 * * *"', nightly)
        self.assertIn("file: App/infra/public-api.Dockerfile", nightly)
        self.assertIn("file: ${{ steps.embedding-plan.outputs.context }}/infra/embedding.Dockerfile", nightly)
        self.assertEqual(nightly.count("pull: true"), 2)
        self.assertEqual(nightly.count("no-cache: true"), 2)
        self.assertIn("Public container liveness check", nightly)
        self.assertIn("Embedding container 512-dimension inference check", nightly)
        self.assertIn(
            "docker create --pull never --network none project-snow-embedding:nightly-security", nightly
        )
        self.assertIn('docker exec -i "$container" python -I -B - probe', nightly)
        self.assertIn("docker exec -i snow-embedding python -I -B - probe", embedding_job)
        self.assertEqual(nightly.count("severity: CRITICAL,HIGH"), 2)
        self.assertIn("report_trivy_findings.py trivy-embedding.json", nightly)
        self.assertIn("Enforce public image vulnerability gate", nightly)
        self.assertIn("Enforce embedding image vulnerability gate", nightly)
        self.assertIn("id: public-build", nightly)
        self.assertIn("id: public-scan", nightly)
        self.assertIn("id: embedding-build", nightly)
        self.assertIn("id: embedding-scan", nightly)
        self.assertEqual(nightly.count("always() && !cancelled()"), 4)
        self.assertNotIn("packages: write", nightly)
        self.assertNotIn("release_manifest.py", nightly)
        self.assertNotIn("project-snow-release promote", nightly)

    def test_ci_and_local_validation_include_direct_origin_assets(self) -> None:
        workflow = (self.app_root.parent / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        validate_all = self.read("scripts/validate_all.ps1")
        self.assertIn("ORIGIN_TLS_ROOT: /etc/project-snow/origin-edge/releases/", workflow)
        self.assertIn("PUBLIC_DATA_ROOT: /srv/project-snow/data/releases/ci-fixture", workflow)
        self.assertIn("PUBLIC_MAILER_ENV_FILE: /tmp/project-snow-mailer.env", workflow)
        self.assertIn("install -m 600 /dev/null /tmp/project-snow-mailer.env", workflow)
        self.assertIn("App/scripts/install_origin_tls.py", workflow)
        self.assertIn("App/scripts/cloudflare_origin_firewall.py", workflow)
        from scripts.ci_suites import discover
        contracts = {str(p.as_posix()) for p in discover()["contracts"]}
        self.assertTrue({"tests/test_install_origin_tls.py", "tests/test_origin_firewall.py"} <= contracts)
        self.assertIn("$originTlsRootWasSet = Test-Path Env:ORIGIN_TLS_ROOT", validate_all)
        self.assertIn("Remove-Item Env:ORIGIN_TLS_ROOT", validate_all)
        self.assertIn("$publicDataRootWasSet = Test-Path Env:PUBLIC_DATA_ROOT", validate_all)
        self.assertIn("Remove-Item Env:PUBLIC_DATA_ROOT", validate_all)
        self.assertIn("$publicEnvFixture = New-TemporaryFile", validate_all)
        self.assertIn("$mailerEnvFixture = New-TemporaryFile", validate_all)
        self.assertIn("$env:PUBLIC_MAILER_ENV_FILE = $mailerEnvFixture.FullName", validate_all)
        self.assertIn("Remove-Item -LiteralPath $publicEnvFixture.FullName -Force", validate_all)
        self.assertIn("Remove-Item -LiteralPath $mailerEnvFixture.FullName -Force", validate_all)

    def test_directly_invoked_operations_are_executable_in_git(self) -> None:
        repo_root = self.app_root.parent
        paths = (
            "App/ops/backup.sh",
            "App/ops/deploy.sh",
            "App/ops/promote.sh",
            "App/ops/prepare_debian.sh",
            "App/ops/restore-postgres.sh",
            "App/ops/rollback.sh",
            "App/ops/promote-data.sh",
            "App/ops/project-snow-release",
            "App/ops/bootstrap-release-runner.sh",
            "App/infra/public-entrypoint.sh",
            "App/infra/neo4j-entrypoint.sh",
            "App/ops/fetch-promote-media.sh",
            "App/ops/fetch-promote-sticker-media.sh",
        )
        result = subprocess.run(
            ["git", "ls-files", "-s", "--", *paths],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
        )
        indexed_modes = {
            fields[3].replace("\\", "/"): fields[0]
            for line in result.stdout.splitlines()
            if line.strip() and len(fields := line.split(maxsplit=3)) == 4
        }
        self.assertEqual(indexed_modes, {path: "100755" for path in paths}, result.stdout)

    def test_production_runtime_pins_each_colour_to_an_immutable_data_release(self) -> None:
        compose = self.read("compose.prod.yml")
        repository = self.read("backend/snow_app/public_repository.py")
        loader = self.read("backend/snow_app/data_loader.py")
        self.assertIn("PUBLIC_DATA_ROOT: ${PUBLIC_DATA_ROOT:?", compose)
        self.assertIn("DATA_ROOT: ${PUBLIC_DATA_ROOT:?", compose)
        self.assertIn("APP_RUNTIME: ${PUBLIC_DATA_ROOT:?", compose)
        self.assertNotIn("APP_RUNTIME: /srv/project-snow/data/current", compose)
        self.assertIn("verify_data_release", repository)
        self.assertIn("self.qdrant_collection = versioned_collection_name", repository)
        self.assertIn("MATCH (start:SnowEntity {dataset_version: $data_version})", repository)
        self.assertNotIn("MATCH (pointer:SnowDatasetPointer {name: 'active'})", repository)
        self.assertIn("activate: bool = False", loader)
        self.assertIn('parser.add_argument(\n        "--activate"', loader)
        promote = self.read("ops/promote-data.sh")
        self.assertIn("verify_data_release.py", promote)
        self.assertIn("''|--activate", promote)
        self.assertIn("--release-root \"$resolved_release\" --activate", promote)
        self.assertNotIn("tr -d '[:space:]' < \"$active_file\"", promote)
        self.assertIn('mv -Tf "$temporary_current" "$current_link"', promote)

    def test_deploy_reloads_and_verifies_no_body_postgres_logging(self) -> None:
        script = self.read("ops/deploy.sh")
        self.assertIn("pg_ctl reload", script)
        for setting in (
            "log_statement",
            "log_min_duration_statement",
            "log_min_error_statement",
            "log_parameter_max_length",
            "log_parameter_max_length_on_error",
        ):
            self.assertIn(setting, script)
        self.assertIn("none|-1|panic|0|0", script)
        self.assertIn("PostgreSQL logging policy is unsafe", script)

    def test_colour_runtime_configuration_is_hashed_snapshotted_and_fail_closed(self) -> None:
        deploy = self.read("ops/deploy.sh")
        runner = self.read("ops/project-snow-release")
        promote = self.read("ops/promote.sh")
        for script in (deploy, promote):
            self.assertIn("project-snow-config-snapshot-1", script)
            self.assertIn("/srv/project-snow/releases/configurations", script)
            self.assertIn("configuration_sha256", script)
            self.assertIn("configuration_paths_for_root()", script)
            self.assertIn('case "$direct_origin_path_count" in', script)
            self.assertIn("    0) ;;", script)
            self.assertIn("legacy_direct_origin_configuration_paths=", script)
            self.assertIn(
                'printf \'%s\\n\' "$legacy_direct_origin_configuration_paths"',
                script,
            )
            self.assertIn(
                "    7) printf '%s\\n' \"$direct_origin_configuration_paths\" ;;",
                script,
            )
            self.assertIn('"$binding_expected_count"', script)
            self.assertNotIn('"$binding_count" -eq 7', script)
            self.assertNotIn('"$binding_count" -eq 11', script)
            for relative_path in (
                "compose.prod.yml",
                "infra/Caddyfile",
                "infra/OriginEdge.Caddyfile",
                "config/origin-edge/origin-cert.pem",
                "config/origin-edge/aop-ca.pem",
                "scripts/install_origin_tls.py",
                "scripts/cloudflare_origin_firewall.py",
                "ops/project-snow-origin-firewall.service",
                "ops/project-snow-origin-firewall.timer",
                "infra/egress-squid.conf",
                "infra/neo4j-entrypoint.sh",
                "infra/postgres/postgresql.conf",
            ):
                self.assertIn(relative_path, script)
        self.assertIn('case "$bootstrap_direct_count" in', deploy)
        self.assertIn("        0|7) ;;", deploy)
        self.assertIn("        4)", deploy)
        self.assertIn("mixed legacy direct-origin configuration bundle", deploy)
        self.assertIn('existing_bootstrap_paths="$(configuration_paths_for_root', deploy)
        self.assertIn('[ "$bootstrap_paths" = "$existing_bootstrap_paths" ]', deploy)
        self.assertIn('-f "$candidate_config_root/compose.prod.yml"', deploy)
        self.assertIn(
            'verify_snapshot_against_manifest "$candidate_config_root" "$release_manifest"',
            deploy,
        )
        self.assertIn(
            'mv -f -- "$candidate_config_binding_tmp" "$colour_config_binding"', deploy
        )
        self.assertIn("seal_configuration_snapshot()", deploy)
        self.assertIn('fsync_release_path "$seal_root/$seal_path"', deploy)
        self.assertIn('find "$seal_root" -depth -type d -print', deploy)
        self.assertIn('fsync_release_path "$configuration_release_root"', deploy)
        self.assertIn(
            '[ "$seal_after_file_state" = "$seal_file_state" ]', deploy
        )
        self.assertIn(
            '[ "$seal_after_dir_state" = "$seal_dir_state" ]', deploy
        )
        candidate_seal = deploy.index(
            'seal_configuration_snapshot "$candidate_config_root"'
        )
        candidate_binding = deploy.index(
            'create_config_binding "$colour" "$sha" "$candidate_config_root"',
            candidate_seal,
        )
        self.assertLess(candidate_seal, candidate_binding)
        bootstrap_seal = deploy.index(
            'seal_configuration_snapshot "$bootstrap_config_root"'
        )
        bootstrap_binding = deploy.index(
            'create_config_binding "$active_colour" "$bootstrap_marker_sha"',
            bootstrap_seal,
        )
        self.assertLess(bootstrap_seal, bootstrap_binding)
        self.assertIn("stage_configuration_binding_is_durable()", runner)
        self.assertIn('fsync_release_path "$durable_config_binding"', runner)
        self.assertIn(
            'fsync_release_path "$stage_config_root/$durable_config_path"', runner
        )
        self.assertIn('find "$stage_config_root" -depth -type d -print', runner)
        self.assertIn(
            "fsync_release_path /srv/project-snow/releases/configurations", runner
        )
        self.assertIn(
            '[ "$stage_config_file_state" = "$durable_config_file_state" ]',
            runner,
        )
        self.assertIn(
            '[ "$stage_config_dir_state" = "$durable_config_dir_state" ]',
            runner,
        )
        self.assertIn('-f "$colour_config_root/compose.prod.yml"', promote)
        self.assertIn(
            "The active colour $previous_colour has no complete rollback snapshot",
            promote,
        )
        self.assertIn('mv -f "$config_tmp" "$current_config_binding"', promote)

    def test_configuration_snapshot_seal_fails_closed_on_fsync_or_mutation(self) -> None:
        deploy = self.read("ops/deploy.sh")
        seal_start = deploy.index("seal_configuration_snapshot() {")
        seal_end = deploy.index(
            "\n}\n\ninstall_direct_origin_firewall()", seal_start
        ) + 2
        seal_function = deploy[seal_start:seal_end]
        snapshot_sha = "a" * 40
        harness = f"""\
set -u
mode=$1
test_root=$2
configuration_release_root="$test_root/configurations"
seal_root="$configuration_release_root/{snapshot_sha}"
log="$test_root/fsync.log"
mkdir -p "$seal_root/infra"
printf '%s\n' compose > "$seal_root/compose.prod.yml"
printf '%s\n' caddy > "$seal_root/infra/Caddyfile"
configuration_paths_for_root() {{
  printf '%s\n' compose.prod.yml infra/Caddyfile
}}
stat() {{
  case "$2" in
    *%h*) printf '%s\n' 1:2:0:0:444:1 ;;
    *) printf '%s\n' 1:3:0:0:555 ;;
  esac
}}
tampered=0
fsync_release_path() {{
  printf '%s\n' "$1" >> "$log"
  if [ "$mode" = parent ] && [ "$1" = "$configuration_release_root" ]; then
    return 1
  fi
  if [ "$mode" = tamper ] && [ "$tampered" -eq 0 ] &&
     [ "$1" = "$seal_root/infra/Caddyfile" ]; then
    printf '%s\n' changed >> "$seal_root/infra/Caddyfile"
    tampered=1
  fi
  return 0
}}
{seal_function}
seal_configuration_snapshot "$seal_root"
"""
        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root)
            success = self.run_posix_shell(harness, "success", root.as_posix())
            sync_log = (root / "fsync.log").read_text(encoding="utf-8")
        self.assertEqual(success.returncode, 0, success.stderr)
        compose_sync = sync_log.index(f"/{snapshot_sha}/compose.prod.yml")
        caddy_sync = sync_log.index(f"/{snapshot_sha}/infra/Caddyfile")
        nested_dir_sync = sync_log.index(f"/{snapshot_sha}/infra\n")
        root_dir_sync = sync_log.index(f"/{snapshot_sha}\n", nested_dir_sync)
        parent_sync = sync_log.rindex("/configurations\n")
        self.assertLess(compose_sync, nested_dir_sync)
        self.assertLess(caddy_sync, nested_dir_sync)
        self.assertLess(nested_dir_sync, root_dir_sync)
        self.assertLess(root_dir_sync, parent_sync)

        with tempfile.TemporaryDirectory() as temporary_root:
            parent_failure = self.run_posix_shell(
                harness, "parent", Path(temporary_root).as_posix()
            )
        self.assertNotEqual(parent_failure.returncode, 0)

        with tempfile.TemporaryDirectory() as temporary_root:
            mutation = self.run_posix_shell(
                harness, "tamper", Path(temporary_root).as_posix()
            )
        self.assertNotEqual(mutation.returncode, 0)

    def test_feedback_mailer_secrets_are_preflighted_and_role_password_stays_off_argv(self) -> None:
        deploy = self.read("ops/deploy.sh")
        promote = self.read("ops/promote.sh")
        for script in (deploy, promote):
            self.assertIn("/etc/project-snow/feedback-mailer.env", script)
            self.assertIn(
                "Feedback mailer environment must be owned by root with mode 0600",
                script,
            )
            for key in (
                "PUBLIC_FEEDBACK_EMAIL_TO",
                "PUBLIC_FEEDBACK_EMAIL_FROM",
                "PUBLIC_FEEDBACK_SMTP_HOST",
                "PUBLIC_FEEDBACK_SMTP_PORT",
                "PUBLIC_FEEDBACK_SMTP_USERNAME",
            ):
                self.assertIn(key, script)
            self.assertIn(
                "Feedback SMTP sender, host and username must be all configured or all empty.",
                script,
            )
        logging_gate = deploy.index("PostgreSQL logging policy is unsafe")
        role_rotation = deploy.index("PROJECT_SNOW_MAILER_ROLE")
        data_load = deploy.index("# Default loading is stage-only")
        self.assertLess(logging_gate, role_rotation)
        self.assertLess(role_rotation, data_load)
        self.assertIn("/run/secrets/feedback_mailer_database_password", deploy)
        self.assertIn(
            "/etc/project-snow/secrets/feedback_mailer_database_password", deploy
        )
        self.assertIn("root-owned mode-0600 regular file", deploy)
        self.assertIn("project_snow_feedback_mailer", deploy)
        self.assertIn("convert_from(decode(", deploy)
        self.assertIn("\\gexec", deploy)
        self.assertIn("role_can_login", deploy)
        self.assertNotIn("--set=mailer_password", deploy)

    def test_promoted_media_is_readable_by_the_unprivileged_api(self) -> None:
        script = self.read("ops/fetch-promote-media.sh")
        verify = script.index("sha256sum -c SHA256SUMS")
        directories = script.index('find "$staging" -type d -exec chmod 0755')
        files = script.index('find "$staging" -type f -exec chmod 0644')
        promote = script.index('mv -- "$staging" "$target"')
        self.assertLess(verify, directories)
        self.assertLess(directories, files)
        self.assertLess(files, promote)

    def test_avatar_publication_fails_closed_on_provenance_or_hash_gaps(self) -> None:
        script = self.read("ops/publish-media.ps1")
        for required in (
            "project-snow-avatar-media-3",
            "verified_public_release",
            "exactly 22 character avatars",
            "source_revision_id",
            "source_uploader",
            "original_sha256",
            "transformations",
            "Get-FileHash",
            "SHA256SUMS does not cover every packaged avatar file exactly once",
        ):
            self.assertIn(required, script)

    def test_production_examples_separate_public_settings_from_secrets(self) -> None:
        public_env = self.read("ops/public.env.example")
        images_env = self.read("ops/images.env.example")
        mailer_env = self.read("ops/feedback-mailer.env.example")
        self.assertIn("PUBLIC_ALLOW_INSECURE_DEV=false", public_env)
        self.assertIn("PUBLIC_AUTO_CREATE_SCHEMA=false", public_env)
        self.assertNotIn("PUBLIC_DATABASE_URL=", public_env)
        self.assertNotIn("TURNSTILE_SECRET=", public_env)
        self.assertNotIn("PUBLIC_FEEDBACK_SMTP_", public_env)
        self.assertNotIn("PUBLIC_FEEDBACK_EMAIL_", public_env)
        self.assertIn("PUBLIC_ENABLED_PROVIDERS=openai,deepseek,dashscope,zhipu,moonshot", public_env)
        self.assertEqual(
            {
                line.split("=", 1)[0]
                for line in mailer_env.splitlines()
                if line and not line.startswith("#")
            },
            {
                "PUBLIC_FEEDBACK_EMAIL_TO",
                "PUBLIC_FEEDBACK_EMAIL_FROM",
                "PUBLIC_FEEDBACK_SMTP_HOST",
                "PUBLIC_FEEDBACK_SMTP_PORT",
                "PUBLIC_FEEDBACK_SMTP_USERNAME",
            },
        )
        for variable in (
            "CADDY_IMAGE",
            "CLOUDFLARED_IMAGE",
            "POSTGRES_IMAGE",
            "QDRANT_IMAGE",
            "NEO4J_IMAGE",
            "EGRESS_PROXY_IMAGE",
        ):
            self.assertIn(f"{variable}=", images_env)

    def test_public_frontend_never_reaches_the_internal_workspace(self) -> None:
        pages = "".join(path.read_text(encoding="utf-8") for path in sorted((self.app_root / "public_frontend").rglob("*"))
                        if path.suffix in {".html", ".js", ".mjs"})
        self.assertIn("const dbVersion = 4", pages)
        for internal in ("/api/v1", "/workspace/", "attachment-input", "record-audio", "agent-mode"):
            self.assertNotIn(internal, pages)

    def test_public_frontend_build_fingerprints_immutable_assets(self) -> None:
        caddyfile = self.read("infra/Caddyfile")
        dockerfile = self.read("infra/public-api.Dockerfile")
        public_env = self.read("ops/public.env.example")
        self.assertIn("@frontend_assets path / /index.html /app.js /app.css", caddyfile)
        self.assertIn('header @frontend_assets Cache-Control "no-store, max-age=0"', caddyfile)
        self.assertIn("@content_hashed path_regexp immutable", caddyfile)
        self.assertIn('header @content_hashed Cache-Control "public, max-age=31536000, immutable"', caddyfile)
        self.assertIn("COPY .build/public-ui/public_frontend ./public_frontend", dockerfile)
        self.assertIn("python ./scripts/prepare_public_frontend.py --verify --output /app", dockerfile)
        self.assertNotIn("RUN python ./scripts/fingerprint_public_frontend.py", dockerfile)
        self.assertIn("pip install --no-cache-dir --require-hashes", dockerfile)
        self.assertIn("PUBLIC_EXPERIENCE_NOTICE_VERSION=0.9.2", public_env)
        self.assertIn("PUBLIC_BYOK_LIFETIME_HOURS=12", public_env)
        self.assertIn("PUBLIC_MEDIA_VERSION=2026.10.18.character.webp92.2", public_env)
        self.assertIn("PUBLIC_STICKER_VERSION=2026.08.19.sticker.1", public_env)
        self.assertIn("@versioned_media path /media/*", caddyfile)

    def test_browser_ci_uses_preinstalled_allowlisted_chrome(self) -> None:
        import yaml

        workflow = (self.app_root.parent / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        launcher = self.read("tests/browser/site.py")
        self.assertNotIn("python -m playwright install", workflow)
        jobs = yaml.safe_load(workflow)["jobs"]
        self.assertEqual(jobs["ui"]["env"]["PROJECT_SNOW_PLAYWRIGHT_CHANNEL"], "chrome")
        self.assertTrue(any("ci_suites.py browser" in step.get("run", "") for step in jobs["ui"]["steps"]))
        self.assertIn("google-chrome --version", workflow)
        self.assertIn('playwright.chromium.launch(channel=os.getenv("PROJECT_SNOW_PLAYWRIGHT_CHANNEL")', launcher)

    def test_native_media_ci_declares_direct_image_dependencies(self) -> None:
        import yaml

        local = self.read("requirements.txt").splitlines()
        self.assertIn("-r requirements-ci.txt", local)
        self.assertTrue(any(line.startswith("sentence-transformers>=") for line in local))
        requirements = self.read("requirements-ci.txt").splitlines()
        self.assertFalse(any(line.startswith(("torch", "sentence-transformers")) for line in requirements))
        for dependency in ("numpy", "pillow", "playwright", "jsonschema"):
            self.assertTrue(any(line.lower().startswith(dependency + ">=") for line in requirements), dependency)
        workflow = yaml.safe_load((self.app_root.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
        installs = " ".join(step.get("run", "") for step in workflow["jobs"]["ui"]["steps"]
                            if "pip install" in step.get("run", ""))
        for dependency in ("numpy", "pillow", "playwright"):
            self.assertIn(dependency, installs.split())


class OriginRetentionTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app_root = Path(__file__).resolve().parents[1]
        with patch.object(sys, "path", [str(cls.app_root / "ops"), *sys.path]):
            spec = importlib.util.spec_from_file_location("tested_origin_retention", cls.app_root / "ops/origin_retention.py")
            cls.gate = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.gate)

    def test_fifo_is_rejected_without_waiting_for_a_writer(self):
        if not sys.platform.startswith("linux"):
            self.skipTest("FIFO nonblocking behavior requires Linux")
        with tempfile.TemporaryDirectory() as temporary:
            fifo = Path(temporary) / "unexpected-fifo"
            os.mkfifo(fifo, mode=0o600)
            code = """import sys
sys.path.insert(0, sys.argv[1])
import origin_retention
# Test file-type handling independently of root ownership and /tmp ancestry.
origin_retention.controlled_directory = lambda path: None
try:
    origin_retention.read_payload(origin_retention.Path(sys.argv[2]))
except origin_retention.MaintenanceError:
    print('rejected-special-file')
else:
    raise SystemExit('FIFO unexpectedly accepted')
"""
            result = subprocess.run([sys.executable, "-B", "-c", code, str(self.app_root / "ops"), str(fifo)],
                                    capture_output=True, text=True, check=False, timeout=3)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "rejected-special-file")

    @contextmanager
    def fixture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            configurations = [root / "releases/configurations" / (character * 40) for character in "ab"]
            image_ref = "caddy@sha256:" + "c" * 64
            tls_root = "/etc/project-snow/origin-edge/releases/" + "d" * 64
            for configuration in configurations:
                (configuration / "infra").mkdir(parents=True)
                (configuration / "compose.prod.yml").write_text("synthetic compose")
                (configuration / "infra/OriginEdge.Caddyfile").write_text("synthetic fixed TLS policy")
            network_definitions = {
                "origin-backend": {"name": "ps-origin1", "internal": True, "driver": "bridge",
                                   "driver_opts": {"com.docker.network.bridge.name": "ps-origin1"}},
                "origin-uplink": {"name": "ps-origin0", "driver": "bridge",
                                  "driver_opts": {"com.docker.network.bridge.name": "ps-origin0"}},
            }
            service = {
                "image": image_ref, "restart": "unless-stopped", "command": ["caddy", "run"], "entrypoint": None,
                "dns": ["127.0.0.1"], "cpus": 0.5, "mem_limit": 268435456, "pids_limit": 64,
                "cap_drop": ["ALL"], "cap_add": ["NET_BIND_SERVICE"],
                "security_opt": ["no-new-privileges:true"], "read_only": True,
                "ports": [{"target": 8443, "published": "443", "protocol": "tcp", "mode": "ingress"}],
                "tmpfs": ["/config:rw,nosuid,size=16m", "/data:rw,nosuid,size=16m"],
                "logging": {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}},
                "networks": {name: None for name in network_definitions}, "depends_on": {"caddy": {"condition": "service_started"}},
                "volumes": [{"type": "bind", "source": str(configurations[0] / "infra/OriginEdge.Caddyfile"),
                             "target": "/etc/caddy/OriginEdge.Caddyfile", "read_only": True, "bind": {"create_host_path": True}}]
                           + [{"type": "bind", "source": tls_root + "/" + name,
                               "target": "/run/project-snow-origin/" + name, "read_only": True}
                              for name in sorted(self.gate.TLS_NAMES)],
            }
            documents = [{"name": "project-snow-public", "services": {"origin-edge": deepcopy(service)},
                          "networks": deepcopy(network_definitions)} for _ in range(2)]
            documents[1]["services"]["origin-edge"]["volumes"][0]["source"] = str(configurations[1] / "infra/OriginEdge.Caddyfile")
            runtime_networks = {value["name"]: {"Id": character * 64, "Name": value["name"], "Driver": "bridge",
                                                "Internal": value.get("internal", False), "Options": value["driver_opts"]}
                                for character, value in zip("ef", network_definitions.values())}
            # Actual production shape: Compose explicitly renders null, image
            # Config omits Entrypoint, and container Config contains null.
            image = {"Id": "sha256:" + "c" * 64, "Config": {"Env": ["PATH=/synthetic"]}}
            container = {
                "Id": "1" * 64, "Image": image["Id"], "State": {"Running": True},
                "Config": {"Image": image_ref, "Cmd": service["command"], "Env": ["PATH=/synthetic"], "Entrypoint": None,
                           "Labels": {"com.docker.compose.project": "project-snow-public", "com.docker.compose.service": "origin-edge"}},
                "HostConfig": {"NanoCpus": 500000000, "Memory": 268435456, "MemorySwap": 536870912, "PidsLimit": 64,
                               "LogConfig": {"Type": "json-file", "Config": service["logging"]["options"]},
                               "Tmpfs": dict(item.split(":", 1) for item in service["tmpfs"]),
                               "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0},
                               "ReadonlyRootfs": True, "Dns": service["dns"], "CapAdd": ["CAP_NET_BIND_SERVICE"],
                               "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges:true"]},
                "NetworkSettings": {"Networks": {name: {"NetworkID": value["Id"]} for name, value in runtime_networks.items()}},
            }
            calls = []
            environments = [root / "old.env", root / "new.env"]
            settings = {str(environment): {"CADDY_IMAGE": image_ref, "ORIGIN_TLS_ROOT": tls_root} for environment in environments}
            def execute(command):
                calls.append(command)
                if command[:2] == ["docker", "compose"]:
                    index = [str(path / "compose.prod.yml") for path in configurations].index(command[command.index("-f") + 1])
                    return json.dumps(documents[index])
                if command[:2] == ["docker", "ps"]:
                    return container["Id"]
                if command[:2] == ["docker", "inspect"]:
                    return json.dumps([container])
                if command[:3] == ["docker", "image", "inspect"]:
                    return json.dumps([image])
                if command[:3] == ["docker", "network", "inspect"]:
                    return json.dumps([runtime_networks[command[3]]])
                raise AssertionError(command)
            def compare():
                return self.gate.equivalent(self.gate.Paths(root=root), environments[1], configurations[1], "green",
                                            environments[0], configurations[0], "blue", execute)
            with patch.object(self.gate, "controlled_directory"), \
                 patch.object(self.gate, "read_environment", side_effect=lambda path: settings[str(path)]), \
                 patch.object(self.gate, "read_payload", side_effect=lambda path, **kwargs: path.read_bytes()), \
                 patch.object(self.gate, "tls_identity", side_effect=lambda root, config: {"root": str(root), "files": "synthetic"}):
                yield compare, documents, container, configurations, settings, runtime_networks, image, calls

    def test_equal_origin_content_under_different_release_paths_is_retained(self):
        with self.fixture() as (compare, documents, _, _, _, _, _, calls):
            before = deepcopy(documents)
            self.assertNotEqual(documents[0], documents[1])  # Reproduces 502 -> new SHA source-only drift.
            self.assertTrue(compare())
            self.assertEqual(documents, before)
            self.assertEqual(len([command for command in calls if command[:2] == ["docker", "compose"]]), 2)
            self.assertFalse(any("up" in command or "pull" in command or "exec" in command for command in calls))

    def test_real_origin_model_changes_follow_replacement(self):
        mutations = {
            "resource": lambda service: service.update(mem_limit=536870912),
            "security": lambda service: service.update(security_opt=["seccomp:unconfined"]),
            "port": lambda service: service["ports"][0].update(published="444"),
            "tls_directory": lambda service: service["volumes"][1].update(source="/etc/project-snow/origin-edge/releases/" + "9" * 64 + "/aop-ca.pem"),
            "image": lambda service: service.update(image="caddy@sha256:" + "9" * 64),
            "future_option": lambda service: service.update(init=True),
        }
        for label, mutate in mutations.items():
            with self.subTest(change=label), self.fixture() as (compare, documents, _, _, settings, _, _, _):
                mutate(documents[1]["services"]["origin-edge"])
                if label == "image":
                    list(settings.values())[1]["CADDY_IMAGE"] = documents[1]["services"]["origin-edge"]["image"]
                self.assertFalse(compare())
        with self.fixture() as (compare, documents, _, configurations, _, _, _, _):
            (configurations[1] / "infra/OriginEdge.Caddyfile").write_text("different TLS policy")
            self.assertFalse(compare())

    def test_entrypoint_null_preserves_image_default_but_explicit_override_does_not(self):
        with self.fixture() as (compare, documents, container, _, _, _, image, _):
            self.assertIsNone(documents[0]["services"]["origin-edge"]["entrypoint"])
            self.assertIsNone(container["Config"]["Entrypoint"])
            self.assertNotIn("Entrypoint", image["Config"])
            self.assertTrue(compare())
            del documents[0]["services"]["origin-edge"]["entrypoint"]
            self.assertTrue(compare())  # Omitted and null both inherit image defaults.
            documents[1]["services"]["origin-edge"]["entrypoint"] = []
            self.assertFalse(compare())  # [] clears the default and is not normalized away.
            documents[0]["services"]["origin-edge"]["entrypoint"] = []
            with self.assertRaisesRegex(self.gate.MaintenanceError, "entrypoint override"):
                compare()
        with self.fixture() as (compare, _, _, _, _, _, image, _):
            image["Config"]["Entrypoint"] = ["/unexpected-default"]
            with self.assertRaisesRegex(self.gate.MaintenanceError, "process configuration"):
                compare()
        with self.fixture() as (compare, documents, _, _, _, _, _, _):
            documents[1]["networks"]["origin-backend"]["internal"] = False
            self.assertFalse(compare())

    def test_equal_models_cannot_hide_actual_runtime_drift(self):
        mutations = {
            "cpu": lambda container, networks, image: container["HostConfig"].update(NanoCpus=1000000000),
            "memory": lambda container, networks, image: container["HostConfig"].update(Memory=536870912),
            "pids": lambda container, networks, image: container["HostConfig"].update(PidsLimit=-1),
            "logging": lambda container, networks, image: container["HostConfig"]["LogConfig"].update(Config={}),
            "tmpfs": lambda container, networks, image: container["HostConfig"]["Tmpfs"].update({"/config": "rw,size=1g"}),
            "hardening": lambda container, networks, image: container["HostConfig"].update(SecurityOpt=["no-new-privileges:true", "seccomp:unconfined"]),
            "network_id": lambda container, networks, image: networks["ps-origin0"].update(Id="9" * 64),
            "image_id": lambda container, networks, image: image.update(Id="sha256:" + "9" * 64),
            "process_env": lambda container, networks, image: container["Config"].update(Env=["HTTP_PROXY=unexpected"]),
        }
        for label, mutate in mutations.items():
            with self.subTest(change=label), self.fixture() as (compare, _, container, _, _, networks, image, _):
                mutate(container, networks, image)
                with self.assertRaises(self.gate.MaintenanceError):
                    compare()

    def test_tls_metadata_and_public_configuration_bind_actual_bytes(self):
        gate = self.gate
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            configuration = root / "config-root"
            (configuration / "config/origin-edge").mkdir(parents=True)
            content = {"origin-cert.pem": b"synthetic certificate", "origin-key.pem": b"synthetic private key", "aop-ca.pem": b"synthetic CA"}
            hashes = {name: gate.sha256(value) for name, value in content.items()}
            identity = gate.sha256(f"{gate.TLS_SCHEMA}\nsnow.xiaob.dev\n{hashes['origin-cert.pem']}\n{hashes['aop-ca.pem']}\n".encode())
            class Bundle:
                name = identity
                def as_posix(self): return "/etc/project-snow/origin-edge/releases/" + self.name
                def __str__(self): return self.as_posix()
                def __truediv__(self, name): return root / name
                def stat(self): return type("Metadata", (), {"st_mode": 0o700})()
            for name, value in content.items():
                (root / name).write_bytes(value)
                if name != "origin-key.pem":
                    (configuration / "config/origin-edge" / name).write_bytes(value)
            metadata = {"schema_version": "project-snow-origin-tls-install-1", "hostname": "snow.xiaob.dev",
                        "bundle_sha256": identity, "origin_certificate_sha256": hashes["origin-cert.pem"],
                        "aop_ca_sha256": hashes["aop-ca.pem"], "origin_private_key_sha256": hashes["origin-key.pem"]}
            (root / "metadata.json").write_text(json.dumps(metadata))
            with patch.object(gate, "controlled_directory"), patch.object(gate, "read_payload", side_effect=lambda path, **kwargs: path.read_bytes()):
                self.assertEqual(gate.tls_identity(Bundle(), configuration)["files"], hashes)
                (root / "origin-key.pem").write_bytes(b"unexpected synthetic replacement key")
                with self.assertRaisesRegex(gate.MaintenanceError, "content identity"):
                    gate.tls_identity(Bundle(), configuration)
                (root / "origin-key.pem").write_bytes(content["origin-key.pem"])
                (configuration / "config/origin-edge/origin-cert.pem").write_bytes(b"changed candidate public certificate")
                with self.assertRaisesRegex(gate.MaintenanceError, "immutable configuration"):
                    gate.tls_identity(Bundle(), configuration)

    def test_forward_source_only_change_uses_overlay_and_inspection_failure_never_replaces(self):
        script = (self.app_root / "ops/promote.sh").read_text()
        start = script.index("prepare_or_retain_origin_edge() {")
        end = script.index("\n}\n\nprobe_prepared_origin_edge()", start) + 2
        function = script[start:end]
        harness = r'''set -u
comparison=$1
binding=$2
rollback_mode=0
origin_edge_network=ps-origin0
origin_edge_internal_network=ps-origin1
origin_edge_retained_env=old.env
origin_edge_retained_config_root=old-config
origin_edge_retained_colour=blue
previous_env=old.env
previous_config_root=old-config
previous_colour=blue
previous_has_origin_edge=1
[ "$binding" = saved ] || origin_edge_retained_env=
validate_docker_dns_security_floor() { :; }
validate_origin_edge_network() { :; }
running_origin_edge_matches_snapshot() { [ "$1" = old.env ]; }
origin_tls_root_for_env() { printf '%s\n' /etc/project-snow/origin-edge/releases/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; }
origin_edge_snapshots_equivalent() { printf '%s\n' compare; return "$comparison"; }
persist_live_origin_edge_binding() {
  printf '%s\n' persist-old
  origin_edge_retained_env=$1
  origin_edge_retained_config_root=$2
  origin_edge_retained_colour=$3
}
begin_origin_edge_replacement() { printf '%s\n' replacement; }
ensure_caddy_origin_backend() { :; }
validate_origin_edge_container() { :; }
docker() {
  case "$1" in
    network) return 0 ;;
    inspect) printf '%s\n' true ;;
    compose)
      case "$*" in
        *'ps --all --quiet origin-edge'*) printf '%s\n' container ;;
        *'up --no-start --no-deps --force-recreate origin-edge'*) printf '%s\n' recreate ;;
        *) return 99 ;;
      esac ;;
    *) return 99 ;;
  esac
}
''' + function + r'''
status=0
prepare_or_retain_origin_edge new.env new-config green || status=$?
printf 'result:%s:%s\n' "$status" "${origin_edge_prestart_mode:-unset}"
printf 'retained:%s:%s:%s\n' "${origin_edge_overlay_env:-unset}" "${origin_edge_overlay_config_root:-unset}" "${origin_edge_overlay_colour:-unset}"
exit "$status"
'''
        for binding in ("saved", "previous"):
            with self.subTest(binding=binding):
                accepted = DeploymentContractTests.run_posix_shell(self, harness, "0", binding)
                self.assertEqual(accepted.returncode, 0, accepted.stderr)
                self.assertIn("result:0:overlay", accepted.stdout)
                self.assertIn("retained:old.env:old-config:blue", accepted.stdout)
                self.assertNotIn("recreate", accepted.stdout)
                self.assertNotIn("replacement", accepted.stdout)
                changed = DeploymentContractTests.run_posix_shell(self, harness, "10", binding)
                self.assertEqual(changed.returncode, 0, changed.stderr)
                self.assertIn("replacement\nrecreate\nresult:0:start", changed.stdout)
                failed = DeploymentContractTests.run_posix_shell(self, harness, "1", binding)
                self.assertNotEqual(failed.returncode, 0)
                self.assertNotIn("replacement", failed.stdout)
                self.assertNotIn("recreate", failed.stdout)

    def test_outer_preflight_failure_preserves_older_live_listener_without_entering_restore(self):
        script = (self.app_root / "ops/promote.sh").read_text()
        prepare_start = script.index("prepare_or_retain_origin_edge() {")
        prepare_end = script.index("\n}\n\nprobe_prepared_origin_edge()", prepare_start) + 2
        restore_start = script.index("restore_previous_runtime() {")
        restore_end = script.index("\n}\n\nif ! discover_running_origin_edge_binding", restore_start) + 2
        cleanup_start = script.index("cleanup() {")
        cleanup_end = script.index("\n}\n\nterminate_promote_signal()", cleanup_start) + 2
        outer_start = script.index("target_allow_origin=1\ntarget_origin_mode=none")
        outer_end = script.index('\nif [ "$rollback_mode" = 1 ] &&', outer_start)
        # Execute the real outer gate, cleanup and complete restore function.
        # Only add a restore-entry observation; do not mock away its stop chain.
        restore = script[restore_start:restore_end].replace(
            "  restore_failed=0", '  printf "%s\\n" restore-entered >> "$log_file"\n  restore_failed=0', 1)
        harness = r'''set -u
log_file=$1
promote_signal_phase=$2
origin_edge_replacement_active=$3
binding=$4
rollback_mode=0
colour=green
colour_env=target.env
colour_config_root=target-config
target_has_origin_edge=1
target_has_mailer=0
previous_has_origin_edge=1
previous_has_mailer=0
previous_env=previous.env
previous_config_root=previous-config
previous_colour=blue
previous_service=public-api-blue
previous_services='caddy origin-edge cloudflared'
origin_edge_network=ps-origin0
origin_edge_internal_network=ps-origin1
origin_edge_retained_env=older-listener.env
origin_edge_retained_config_root=older-listener-config
origin_edge_retained_colour=green
origin_edge_prestart_failure_preserve=0
origin_edge_equivalence_failed_unchanged=0
expected_live_env=older-listener.env
if [ "$binding" = previous ]; then
  origin_edge_retained_env=
  expected_live_env=previous.env
fi
validate_docker_dns_security_floor() { :; }
validate_origin_edge_network() { :; }
validate_origin_edge_material() { :; }
running_origin_edge_matches_snapshot() { [ "$1" = "$expected_live_env" ]; }
origin_tls_root_for_env() { printf '%s\n' /etc/project-snow/origin-edge/releases/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; }
origin_edge_snapshots_equivalent() { printf '%s\n' compare-failed >> "$log_file"; return 1; }
stop_known_origin_edge() { printf '%s\n' STOP-listener >> "$log_file"; }
stop_snapshot_service() { printf '%s\n' STOP-snapshot >> "$log_file"; }
restore_replaced_origin_edge() { printf '%s\n' restore-replacement >> "$log_file"; }
previous_compose() { printf '%s\n' previous-api >> "$log_file"; }
switch_edge() { printf '%s\n' switch >> "$log_file"; }
run_origin_firewall() { printf '%s\n' firewall >> "$log_file"; }
docker() {
  case "$1" in
    network) return 0 ;;
    inspect) printf '%s\n' true ;;
    compose) printf '%s\n' container ;;
    *) printf '%s\n' UNEXPECTED-docker-mutation >> "$log_file"; return 99 ;;
  esac
}
''' + script[prepare_start:prepare_end] + "\n" + restore + "\n" + script[cleanup_start:cleanup_end] + \
            "\ntrap cleanup EXIT\n" + script[outer_start:outer_end] + "\nexit 99\n"
        for binding in ("saved", "previous"):
            for phase, replacement in (("pre-switch", "0"), ("switching", "0"), ("pre-switch", "1")):
                with self.subTest(binding=binding, phase=phase, replacement=replacement), tempfile.TemporaryDirectory() as temporary:
                    log = Path(temporary) / "events.log"
                    result = DeploymentContractTests.run_posix_shell(self, harness, log.as_posix(), phase, replacement, binding)
                    events = log.read_text().splitlines()
                    self.assertEqual(result.returncode, 72, result.stderr)
                    if phase == "pre-switch" and replacement == "0":
                        self.assertEqual(events, ["compare-failed"])
                        self.assertIn("validated live listener remains unchanged", result.stderr)
                    else:
                        self.assertIn("restore-entered", events)
                        self.assertIn("STOP-listener", events)


class RetainedOriginCoordinatesTests(TestCase):
    @classmethod
    def setUpClass(cls):
        app = Path(__file__).resolve().parents[1]
        source = (app / "ops/promote.sh").read_text(encoding="utf-8")
        prepare_start = source.index("prepare_or_retain_origin_edge() {")
        prepare_end = source.index("\n}\n\nprobe_prepared_origin_edge()", prepare_start) + 2
        switch_start = source.index("switch_edge() {")
        switch_end = source.index("\n}\n\nstop_snapshot_service()", switch_start) + 2
        cls.functions = source[prepare_start:prepare_end] + "\n" + source[switch_start:switch_end]
        candidates = ("C:/Program Files/Git/bin/bash.exe", shutil.which("sh"), shutil.which("bash"))
        cls.shell = next(
            (candidate for candidate in candidates if candidate and Path(candidate).is_file()), None,
        )

    def execute(self, fault="none", rollback="1"):
        self.assertIsNotNone(self.shell, "A POSIX shell is required for deployment tests.")
        harness = r'''set -u
fault=$1
rollback_mode=$2
runtime_root=$3
target_env=/synthetic/runtime/colours/green.compose.env
target_root=/synthetic/releases/configurations/7ce0205f1f9d6fad275b6542c853541ef1224db6
durable_env=/synthetic/runtime/origin-edge/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.compose.env
origin_edge_network=ps-origin0
origin_edge_internal_network=ps-origin1
origin_edge_tunnel_retain=0
origin_edge_retained_env=
origin_edge_retained_config_root=
origin_edge_retained_colour=
live_origin_edge_binding_loaded=1
live_origin_edge_binding=/synthetic/live-origin-edge-config.json
container_checks=0
service_list_has() { [ "$2" = origin-edge ]; }
validate_docker_dns_security_floor() { :; }
validate_origin_edge_network() { :; }
running_origin_edge_matches_snapshot() {
  [ "$1" = "$target_env" ] && [ "$2" = "$target_root" ] && [ "$3" = green ]
}
persist_live_origin_edge_binding() {
  [ "$1" = "$target_env" ] && [ "$2" = "$target_root" ] && [ "$3" = green ] || return 90
  # The real publisher copies equal environment bytes to a content-addressed
  # path. Earlier tests incorrectly returned the slot path and hid this defect.
  origin_edge_retained_env=$durable_env
  origin_edge_retained_config_root=$target_root
  origin_edge_retained_colour=green
  [ "$fault" != empty-environment ] || origin_edge_retained_env=
  [ "$fault" != wrong-configuration ] || origin_edge_retained_config_root=/synthetic/wrong
  [ "$fault" != wrong-colour ] || origin_edge_retained_colour=blue
  printf '%s\n' binding-persisted
}
validate_origin_edge_material() {
  printf '%s\n' material-check
  [ "$fault" != tls ] && { [ "$1" = "$durable_env" ] || [ "$1" = "$target_env" ]; } &&
    [ "$2" = "$target_root" ]
}
validate_origin_edge_container() {
  container_checks=$((container_checks + 1))
  printf 'container-check:%s\n' "$container_checks"
  { [ "$1" = "$durable_env" ] || [ "$1" = "$target_env" ]; } && [ "$2" = "$target_root" ] &&
    [ "$3" = green ] && [ "$4" = true ] || return 91
  [ "$fault" != policy ] || return 92
  [ "$fault" != policy-late ] || [ "$container_checks" -ne 2 ]
}
validate_running_origin_edge_caddy() {
  printf '%s\n' caddy-check
  [ "$fault" != caddy ]
}
validate_live_origin_edge_binding() {
  printf '%s\n' binding-check
  [ "$fault" != binding ] || return 93
  [ "$fault" != binding-drift ] || origin_edge_retained_env=/synthetic/changed.env
}
ensure_caddy_origin_backend() { printf '%s\n' backend-check; }
grep() { return 1; }
docker() {
  case "$1" in
    network) return 0 ;;
    inspect) printf '%s\n' true ;;
    ps) printf '%s\n' synthetic-origin ;;
    compose)
      case "$*" in
        *'ps --all --quiet origin-edge') printf '%s\n' synthetic-origin ;;
        *'up -d --no-deps --force-recreate caddy egress-proxy') printf '%s\n' edge-reconcile ;;
        *) printf '%s\n' forbidden-docker-command >&2; return 99 ;;
      esac ;;
    *) printf '%s\n' forbidden-docker-command >&2; return 99 ;;
  esac
}
''' + self.functions + r'''
prepare_or_retain_origin_edge "$target_env" "$target_root" green || exit $?
printf 'prepared:%s\n' "$origin_edge_prestart_mode"
status=0
switch_edge "$target_env" "$target_root" green "caddy origin-edge" 1 "$origin_edge_prestart_mode" || status=$?
printf 'result:%s\n' "$status"
exit "$status"
'''
        with tempfile.TemporaryDirectory(prefix="origin-coordinate-contract-") as temporary:
            script = Path(temporary) / "contract.sh"
            script.write_text(harness, encoding="utf-8", newline="\n")
            command = [str(self.shell), str(script), fault, rollback, str(Path(temporary) / "runtime")]
            return subprocess.run(command, capture_output=True, text=True, check=False, timeout=10)

    def test_matching_listener_uses_persisted_coordinates_for_forward_and_rollback(self):
        for rollback in ("0", "1"):
            with self.subTest(rollback=rollback):
                result = self.execute(rollback=rollback)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertIn("prepared:retain\n", result.stdout)
                self.assertIn(
                    "container-check:1\nedge-reconcile\nbackend-check\ncontainer-check:2\n", result.stdout,
                )
                self.assertIn("caddy-check\nbinding-check\nresult:0\n", result.stdout)

    def test_invalid_durable_coordinates_and_policy_fail_before_edge_reconcile(self):
        for fault in ("empty-environment", "wrong-configuration", "wrong-colour", "tls", "policy"):
            with self.subTest(fault=fault):
                result = self.execute(fault)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("prepared:retain\n", result.stdout)
                self.assertNotIn("edge-reconcile", result.stdout)
                self.assertNotIn("forbidden-docker-command", result.stderr)

    def test_runtime_and_binding_revalidation_still_refuse_late_changes(self):
        for fault in ("policy-late", "caddy", "binding", "binding-drift"):
            with self.subTest(fault=fault):
                result = self.execute(fault)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("edge-reconcile\n", result.stdout)
                self.assertIn("container-check:2\n", result.stdout)
                self.assertNotIn("forbidden-docker-command", result.stderr)
