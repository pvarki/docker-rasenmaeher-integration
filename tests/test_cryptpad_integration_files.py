"""Regression tests for CryptPad integration glue files."""

import json
from pathlib import Path
import subprocess

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
NGINX_TEMPLATE = REPO_ROOT / "nginx" / "templates_consolidated" / "default.conf.template"
RMAPI_CONTAINER_INIT = REPO_ROOT / "api" / "docker" / "container-init.sh"
LOCAL_COMPOSE = REPO_ROOT / "docker-compose-local.yml"
MAIN_COMPOSE = REPO_ROOT / "docker-compose.yml"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_products_vhost_is_tls_default_server() -> None:
    """Keep non-SNI traffic on the shared product vhost."""
    template = _read(NGINX_TEMPLATE)
    assert "listen ${NGINX_HTTPS_PORT} ssl default_server;" in template


def test_rmcryptpad_proxy_forwards_client_verify_header() -> None:
    """rmcryptpad expects the verification result header on protected routes."""
    template = _read(NGINX_TEMPLATE)
    _, rmcryptpad_server = template.split("server_name rmcryptpad.${NGINX_HOST};", maxsplit=1)
    rmcryptpad_server, _ = rmcryptpad_server.split("\nserver {", maxsplit=1)
    assert "proxy_set_header X-SSL-Client-Verify $ssl_client_verify;" in rmcryptpad_server


@pytest.mark.skip(reason="I do not see how we can avoid having this and have localmaeher dev env work")
def test_rmapi_submodule_stays_free_of_cryptpad_specific_local_host_hacks() -> None:
    """The integration must not require local-only rmcryptpad host edits in the api submodule."""
    bootstrap = _read(RMAPI_CONTAINER_INIT)
    assert "rmcryptpad.localmaeher.dev.pvarki.fi" not in bootstrap


def test_local_compose_keeps_cryptpad_manifest_hosts_explicit() -> None:
    """MiniWerk needs explicit host overrides for CryptPad's non-standard hostnames."""
    compose = _read(LOCAL_COMPOSE)
    assert 'MW_CRYPTPAD__API_HOST: "rmcryptpad"' in compose
    assert 'MW_CRYPTPAD__USER_HOST: "mtls.cryptpad"' in compose


def test_main_compose_keeps_cryptpad_manifest_hosts_explicit() -> None:
    """Production compose should generate the same CryptPad manifest hosts."""
    compose = _read(MAIN_COMPOSE)
    assert 'MW_CRYPTPAD__API_HOST: "rmcryptpad"' in compose
    assert 'MW_CRYPTPAD__USER_HOST: "mtls.cryptpad"' in compose


@pytest.mark.parametrize("filename", [LOCAL_COMPOSE, MAIN_COMPOSE])
def test_cryptpad_keycloak(filename: Path, tmp_path: Path) -> None:
    """The adapter, registration and browser must agree on the issuer and public URLs."""
    result = subprocess.run(
        ["docker", "compose", "-f", str(filename), "config", "--no-interpolate", "--format", "json"],
        check=True,
        capture_output=True,
        text=True,
    )
    services = json.loads(result.stdout)["services"]
    server = services["cryptpad"]
    init = services["cryptpad_register"]
    adapter = services["rmcryptpad"]["environment"]
    env = server["environment"]
    issuer = services["mas"]["environment"]["KC_ISSUER"]
    assert issuer.startswith("https://kc.${SERVER_DOMAIN") and issuer.endswith(":9443/realms/${KCP_REALM:-RASENMAEHER}")
    assert env["CPAD_SSO_ISSUER"] == adapter["RMCRYPTPAD_OIDC_ISSUER"] == issuer
    registration = init["environment"]
    assert issuer == f"https://{registration['KCDOMAIN']}:9443/realms/{registration['KCREALM']}"
    assert env["CRYPTPAD_PUBLIC_ORIGIN"] == adapter["RMCRYPTPAD_PUBLIC_URL"]
    assert env["CRYPTPAD_SANDBOX_ORIGIN"] == adapter["RMCRYPTPAD_PUBLIC_SANDBOX_URL"]
    assert env["CRYPTPAD_PUBLIC_ORIGIN"].startswith("https://mtls.cryptpad.${SERVER_DOMAIN")
    assert env["CRYPTPAD_SANDBOX_ORIGIN"].startswith("https://mtls.sandbox.cryptpad.${SERVER_DOMAIN")
    assert env["NODE_EXTRA_CA_CERTS"] == "/cryptpad/data/stack-ca.pem"
    assert server["depends_on"]["cryptpad_register"]["condition"] == "service_completed_successfully"
    identity = services["cryptpad_data_perms"]
    assert identity["depends_on"]["rmnginx"]["condition"] == "service_healthy"
    assert "/kw_product_init --datapath /cryptpad/data init /pvarki/kraftwerk-init.json" in identity["command"][0]
    assert init["image"] == server["image"]
    assert init["depends_on"]["cryptpad_data_perms"]["condition"] == "service_completed_successfully"
    assert "kcnet" in init["networks"] and "kcnet" in server["networks"]
    assert services["keycloak"]["networks"]["kcnet"]["aliases"][0] in issuer
    assert any(v["source"] == "kraftwerk_shared_cryptpad" and v["read_only"] for v in init["volumes"])
    for service in (server, init, identity):
        assert any(v["source"] == "cryptpad_data" and v["target"] == "/cryptpad/data" for v in service["volumes"])

    _check_registration(init["command"][0].replace("$$", "$"), tmp_path)


def _check_registration(script: str, tmp_path: Path) -> None:
    """A failed token request must leave no tokens behind or overwrite a saved registration."""
    assert "/kc_client_init register_oidc" in script
    script = script.replace("/cryptpad/data", str(tmp_path)).replace("/ca_public", str(tmp_path))
    helper = tmp_path / "kc_client_init"
    script = script.replace("/kc_client_init", str(helper))
    helper.write_text(
        '#!/bin/sh\nset -eu\ntest "$1" = get_jwt\ntest "$2" = --datapath\n'
        'echo sensitive > "$3/public/token.jwt"\necho sensitive\nexit 42\n',
        encoding="utf-8",
    )
    helper.chmod(0o700)
    (tmp_path / "ca_chain.pem").write_bytes(b"stack")
    (tmp_path / "miniwerk_ca.pem").write_bytes(b"local")
    result = subprocess.run(["sh", "-ec", script], capture_output=True, check=False)
    assert result.returncode == 42
    assert b"sensitive" not in result.stdout + result.stderr
    assert not list((tmp_path / "oidc").iterdir())
    saved = tmp_path / "oidc/registration.json"
    saved.write_bytes(b"existing")
    subprocess.run(["sh", "-ec", script], check=True)
    assert saved.read_bytes() == b"existing"
    assert (tmp_path / "stack-ca.pem").read_bytes() == b"stack\nlocal"


def test_productsnginx_advertises_cryptpad_fqdns_on_docker_networks() -> None:
    """CryptPad callback exchange uses public OIDC endpoint URLs and needs them resolvable in-container."""
    local_compose = _read(LOCAL_COMPOSE)
    main_compose = _read(MAIN_COMPOSE)
    for compose in (local_compose, main_compose):
        assert '- "rmcryptpad.${SERVER_DOMAIN' in compose
        assert '- "mtls.cryptpad.${SERVER_DOMAIN' in compose
        assert '- "mtls.sandbox.cryptpad.${SERVER_DOMAIN' in compose


def test_cryptpad_uses_shared_product_port_in_compose_and_nginx() -> None:
    """CryptPad should share the standard product ingress port instead of reserving its own."""
    local_compose = _read(LOCAL_COMPOSE)
    main_compose = _read(MAIN_COMPOSE)
    template = _read(NGINX_TEMPLATE)
    for compose in (local_compose, main_compose):
        assert "NGINX_HTTPS_CRYPTPAD_PORT" not in compose
        assert "NGINX_CRYPTPAD_PORT" not in compose
        assert "${NGINX_HTTPS_PRODUCT_PORT:-4626}:${NGINX_HTTPS_PRODUCT_PORT:-4626}" in compose
    assert "listen ${NGINX_CRYPTPAD_PORT} ssl;" not in template
