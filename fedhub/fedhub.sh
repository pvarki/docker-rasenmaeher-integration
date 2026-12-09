#!/usr/bin/env bash
# TAK Federation Hub for the Compose profile "fedhub".
#   fedhub.sh init    One-shot. At the first start: make the hub CA, the hub server
#                     certificate and the configuration. Every run publishes the hub CA.
#   fedhub.sh start   Start the hub with its state from the volume.
set -euo pipefail

HUB=/opt/tak/federation-hub
DATA=/data
NAME="fedhub.${SERVER_DOMAIN:?}"

# Replace a path in the hub folder with a link to the volume.
link() {
  [[ -L $HUB/$1 ]] || rm -rf "${HUB:?}/$1"
  ln -sfn "$2" "$HUB/$1"
}

# Trust the admin client certificate on the management API (port 9100).
admin_trust() {
  local cert=${FEDHUB_ADMIN_CERT_PEM_B64:-} ca=${FEDHUB_ADMIN_CA_PEM_B64:-} f
  [[ -n $cert || -n $ca ]] || return 0
  if [[ -z $cert || -z $ca ]]; then
    echo "Set both FEDHUB_ADMIN_CERT_PEM_B64 and FEDHUB_ADMIN_CA_PEM_B64, or neither" >&2
    return 1
  fi
  base64 -d <<<"$ca" >"$DATA/certs/admin-ca.pem"
  base64 -d <<<"$cert" >"$DATA/certs/admin.pem"
  for f in admin-ca.pem admin.pem; do
    if [[ $(grep -c 'BEGIN CERTIFICATE' "$DATA/certs/$f") != 1 ]]; then
      echo "$f must contain exactly one certificate" >&2
      return 1
    fi
  done
  openssl verify -partial_chain -CAfile "$DATA/certs/admin-ca.pem" "$DATA/certs/admin.pem"
  keytool -importcert -noprompt -alias fedhub-admin-ca -file "$DATA/certs/admin-ca.pem" \
    -keystore "$DATA/certs/truststore-root.jks" -storepass "$1"
  java -jar "$HUB/jars/federation-hub-manager.jar" "$DATA/certs/admin.pem" "$DATA/configs/authorized_users.yml"
}

first_start() {
  local pass dbpass
  pass=$(openssl rand -hex 16)
  dbpass=$(openssl rand -hex 16)
  # Start clean: an earlier try can have stopped half way.
  rm -rf "${DATA:?}"/{certs,configs,policies,ui_generated_policy.json,db_password} "$HUB/certs/files"
  mkdir -p "$DATA/policies"
  cp -a "$HUB/configs" "$DATA/configs"
  (
    cd "$HUB/certs"
    export CAPASS=$pass PASS=$pass STATE=fedhub CITY=fedhub ORGANIZATION=fedhub ORGANIZATIONAL_UNIT=fedhub
    bash makeRootCa.sh --ca-name "fedhub-ca-$(openssl rand -hex 4)"
    bash makeCert.sh server "$NAME"
  )
  cp -a "$HUB/certs/files" "$DATA/certs"
  sed -i -e "s#certs/files/takserver.jks#certs/files/$NAME.jks#" -e "s/atakatak/$pass/" \
    -e "s/^keyAlias: .*/keyAlias: $NAME/" -e "s#^authUsers: .*#authUsers: $HUB/configs/authorized_users.yml#" \
    "$DATA/configs/federation-hub-broker.yml" "$DATA/configs/federation-hub-ui.yml"
  sed -i -e "s/^dbPassword:.*/dbPassword: $dbpass/" -e "s/^dbHost:.*/dbHost: fedhubdb/" \
    "$DATA/configs/federation-hub-broker.yml"
  # The database container reads this at its first start.
  (umask 022 && printf '%s' "$dbpass" >"$DATA/db_password")
  admin_trust "$pass"
  touch "$DATA/initialized"
}

case "${1:-}" in
init)
  [[ -f $DATA/initialized ]] || first_start
  # nginx serves this file at https://<SERVER_DOMAIN>/ca/public/fedhub_ca.pem
  cp "$DATA/certs/ca.pem" /ca_public/fedhub_ca.pem
  ;;
start)
  [[ -f $DATA/initialized ]] || { echo "Run fedhub.sh init first" >&2; exit 1; }
  # The hub has fixed paths for its state. Keep all state in the volume.
  link configs "$DATA/configs"
  link policies "$DATA/policies"
  link ui_generated_policy.json "$DATA/ui_generated_policy.json"
  link certs/files "$DATA/certs"
  exec bash "$HUB/scripts/configureInDocker.sh" init
  ;;
*)
  echo "Usage: fedhub.sh init|start" >&2
  exit 2
  ;;
esac
