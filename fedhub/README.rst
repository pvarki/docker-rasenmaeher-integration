==============
Federation Hub
==============

The Compose profile ``fedhub`` adds a TAK Federation Hub to a deployment.
Only a deployment that is the hub for other deployments needs it.
Without the profile, the deployment does not change.

To start the hub, set ``COMPOSE_PROFILES=fedhub`` in ``.env``.

Services
--------

``fedhubinit``
  A one-shot service. At the first start, it makes these items in the volume ``fedhub_data``:

  - the hub CA;
  - the hub server certificate ``fedhub.<SERVER_DOMAIN>``;
  - the hub configuration, with random passwords for the key stores and the database.

  Each run copies the hub CA certificate to ``ca_public``.
  nginx serves it at ``https://<SERVER_DOMAIN>/ca/public/fedhub_ca.pem``.

``fedhubdb``
  The MongoDB database of the hub. At its first start, it reads its password from ``fedhub_data``.

``fedhub``
  The hub.

  - Port 9102 accepts federation connections (protocol 2).
  - Port 9100 is the management API.
  - On ``taknet``, the hub also has the name ``fedhub.<SERVER_DOMAIN>``.
    The TAK Server of the same deployment uses this name to connect directly.

Image
-----

The image ``ghcr.io/pvarki/fedhub-server`` must contain the ``tak`` folder of the tak.gov file
``takserver-fedhub-docker-5.9-RELEASE-24.zip`` in ``/opt/tak``.
Use the base image from ``docker/Dockerfile.fedhub`` in the same file.

Settings
--------

``FEDHUB_ADMIN_CERT_PEM_B64`` and ``FEDHUB_ADMIN_CA_PEM_B64``
  Optional. A client certificate and its CA, PEM, base64-encoded.
  Set both or neither.
  At the first start, ``fedhubinit`` adds the CA to ``truststore-root.jks``.
  It also adds the exact certificate to ``authorized_users.yml``.
  Then this client can use the management API on port 9100.
  The hub refuses other certificates from the same CA with HTTP 401.
  The broker on port 9102 does not trust this CA.

Firewall
--------

- Open TCP 9102 for the TAK Servers that federate through the hub.
- Open TCP 9100 only for the management client.

TAK Servers
-----------

A TAK Server joins a hub at its first start with the ``TAK_FEDHUB_*`` settings (see ``takserver/README.rst``):

- ``TAK_FEDHUB_ADDRESS``: ``fedhub.<SERVER_DOMAIN of the hub deployment>``;
- ``TAK_FEDHUB_CA_FINGERPRINT``: the SHA-256 fingerprint of ``fedhub_ca.pem``;
- ``TAK_FEDHUB_CA_PEM_B64``: ``fedhub_ca.pem``, base64-encoded;
- ``TAK_FEDHUB_RECONNECT_INTERVAL``: optional, default 30 seconds.

The hub CA does not exist before the hub deployment starts.
So the TAK Server of the hub deployment joins its own hub later, through the TAK admin API.

The hub accepts a TAK Server when two conditions are true:

- the hub trusts the CA of the TAK Server (``addNewGroupCa``, then ``restartBroker``);
- the active hub policy contains that CA.

Until then, the TAK Server tries again.

State and backup
----------------

All hub state is in ``fedhub_data``: the CA and keys, the configuration, ``authorized_users.yml`` and the policies.
The hub uses fixed paths for some of these files.
``fedhub.sh start`` links these paths to the volume.

- Back up ``fedhub_data``.
  If it is lost, ``fedhubinit`` makes a new hub CA.
  Then each TAK Server needs the new CA.
- Remove ``fedhub_data`` and ``fedhub_db`` together.
  The database password is in ``fedhub_data``.

Change the admin client
-----------------------

The admin settings work only at the first start.
To trust a different client later, run these commands in the ``fedhub`` container.
The password is ``truststorePassword`` in ``/data/configs/federation-hub-ui.yml``::

    keytool -importcert -noprompt -alias <name> -file <ca.pem> -keystore /data/certs/truststore-root.jks -storepass <password>
    java -jar /opt/tak/federation-hub/jars/federation-hub-manager.jar <cert.pem> /data/configs/authorized_users.yml

Then restart the ``fedhub`` service.
