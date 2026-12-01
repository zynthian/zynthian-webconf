#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ********************************************************************
# ZYNTHIAN PROJECT: Zynthian Web Configurator
#
# HTTPS certificate management
#
# Each zynthian has its own local certification authority (CA), created on first use:
#
#   cert/ca.pem, cert/ca-key.pem  => CA, valid for 20 years. Its root certificate is offered at
#                                    /cert/zynthian-ca.crt: installed in a browser / OS, the
#                                    zynthian's HTTPS pages open without any warning.
#   cert/cert.pem, cert/key.pem   => server certificate, signed by the CA, for the zynthian's
#                                    names (hostname, hostname.local, localhost) and IP addresses.
#                                    Renewed when these change and before it expires.
#
# The CA is restricted (X.509 name constraints) to local names (*.local, the hostname, localhost)
# and private IP addresses, so trusting it can't be abused to impersonate any other site.
#
# Run as a script to create / renew the certificates (--force: new CA & certificate).
#
# ********************************************************************
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License as
# published by the Free Software Foundation; either version 2 of
# the License, or any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# For a full copy of the GNU General Public License see the LICENSE.txt file.
#
# ********************************************************************

import os
import sys
import ssl
import socket
import logging
import datetime
import ipaddress
import subprocess

CERT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cert")
CA_CERT_FPATH = os.path.join(CERT_DIR, "ca.pem")
CA_KEY_FPATH = os.path.join(CERT_DIR, "ca-key.pem")
CERT_FPATH = os.path.join(CERT_DIR, "cert.pem")
KEY_FPATH = os.path.join(CERT_DIR, "key.pem")

CA_DAYS = 20 * 365
CERT_DAYS = 397                 # Max. accepted by all browsers / OSes for server certificates
RENEW_DAYS = 30                 # Renew the server certificate when it expires in less than this
CHECK_INTERVAL = 60             # Seconds between checks of names / addresses / expiration

# Services using the same certificate (direct noVNC access): restarted when it's renewed
CERT_SERVICES = ("novnc0", "novnc1")

PERMITTED_DOMAINS = ("local", "localhost")
PERMITTED_NETS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",
    "127.0.0.0/8", "fc00::/7", "fe80::/10", "::1/128")]

# ------------------------------------------------------------------------------
# Names & addresses
# ------------------------------------------------------------------------------


def get_hostname():
    return socket.gethostname().split(".")[0].lower()


def get_ip_addresses():
    """Local IP addresses that the CA may certify (private ones)"""
    ips = {ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")}
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5).stdout
        for a in out.split():
            try:
                ips.add(ipaddress.ip_address(a.split("%")[0]))
            except ValueError:
                pass
    except Exception as e:
        logging.warning(f"Can't get IP addresses => {e}")
    return {ip for ip in ips if any(ip in net for net in PERMITTED_NETS)}


def get_wanted_names():
    hostname = get_hostname()
    return {hostname, f"{hostname}.local", "localhost"}, get_ip_addresses()

# ------------------------------------------------------------------------------
# Certificates
# ------------------------------------------------------------------------------


def _write(fpath, data, private=False):
    tmp = fpath + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, fpath)


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _load_ca():
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    with open(CA_CERT_FPATH, "rb") as fh:
        ca_cert = x509.load_pem_x509_certificate(fh.read())
    with open(CA_KEY_FPATH, "rb") as fh:
        ca_key = serialization.load_pem_private_key(fh.read(), None)
    return ca_cert, ca_key


def ca_ok(ca_cert, hostname):
    from cryptography import x509
    if ca_cert.not_valid_after_utc - _now() < datetime.timedelta(days=365):
        return False
    try:
        nc = ca_cert.extensions.get_extension_for_class(x509.NameConstraints).value
        domains = {n.value for n in nc.permitted_subtrees if isinstance(n, x509.DNSName)}
    except x509.ExtensionNotFound:
        return False
    return hostname in domains


def create_ca(hostname):
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Zynthian"),
        x509.NameAttribute(NameOID.COMMON_NAME, f"Zynthian {hostname} local CA")])
    now = _now()
    permitted = [x509.DNSName(d) for d in (hostname,) + PERMITTED_DOMAINS]
    permitted += [x509.IPAddress(net) for net in PERMITTED_NETS]
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    _write(CA_KEY_FPATH, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()), private=True)
    _write(CA_CERT_FPATH, cert.public_bytes(serialization.Encoding.PEM))
    logging.info(f"Created a new local CA for '{hostname}'")
    return cert, key


def cert_names(cert):
    from cryptography import x509
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return set(), set()
    return set(san.get_values_for_type(x509.DNSName)), set(san.get_values_for_type(x509.IPAddress))


def cert_ok(cert, ca_cert, names, ips):
    """Server certificate signed by the CA, covering all the wanted names & addresses, not expiring soon"""
    try:
        cert.verify_directly_issued_by(ca_cert)
    except Exception:
        return False
    if cert.not_valid_after_utc - _now() < datetime.timedelta(days=RENEW_DAYS):
        return False
    cnames, cips = cert_names(cert)
    return names <= cnames and ips <= cips


def create_cert(ca_cert, ca_key, names, ips):
    from cryptography import x509
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    hostname = get_hostname()
    now = _now()
    san = [x509.DNSName(n) for n in sorted(names)] + [x509.IPAddress(ip) for ip in sorted(ips, key=str)]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{hostname}.local")]))
            .issuer_name(ca_cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=CERT_DAYS))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    _write(KEY_FPATH, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()), private=True)
    _write(CERT_FPATH, cert.public_bytes(serialization.Encoding.PEM))
    logging.info(f"Created a new server certificate for {sorted(names)} {sorted(str(ip) for ip in ips)}")
    return cert


def ensure_certificates(force=False):
    """Create / renew the CA and the server certificate if needed. Returns True if the server certificate changed."""
    from cryptography import x509
    os.makedirs(CERT_DIR, exist_ok=True)
    hostname = get_hostname()
    names, ips = get_wanted_names()
    try:
        if force:
            raise FileNotFoundError
        ca_cert, ca_key = _load_ca()
        if not ca_ok(ca_cert, hostname):
            raise ValueError("CA expiring or not valid for this hostname")
    except Exception as e:
        if not force and not isinstance(e, FileNotFoundError):
            logging.info(f"Replacing the local CA => {e}")
        ca_cert, ca_key = create_ca(hostname)
    try:
        with open(CERT_FPATH, "rb") as fh:
            cert = x509.load_pem_x509_certificate(fh.read())
        if cert_ok(cert, ca_cert, names, ips) and os.path.isfile(KEY_FPATH):
            return False
    except Exception:
        pass
    create_cert(ca_cert, ca_key, names, ips)
    return True

# ------------------------------------------------------------------------------
# Webconf integration
# ------------------------------------------------------------------------------


class WebconfTLS:
    """SSL context for the webconf HTTPS server, updated in place when the certificate is renewed"""

    def __init__(self):
        try:
            ensure_certificates()
        except Exception as e:
            # Keep going with the current certificate, if any
            logging.error(f"Can't create / renew the HTTPS certificate => {e}")
        self.ssl_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.ssl_context.load_cert_chain(CERT_FPATH, KEY_FPATH)

    def check(self):
        try:
            if ensure_certificates():
                self.ssl_context.load_cert_chain(CERT_FPATH, KEY_FPATH)
                subprocess.Popen(["systemctl", "try-restart"] + [f"{s}.service" for s in CERT_SERVICES],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            logging.error(f"Can't renew the HTTPS certificate => {e}")

    def start_monitor(self):
        import tornado.ioloop
        # Off the event loop: getting the addresses runs a command
        loop = tornado.ioloop.IOLoop.current()
        tornado.ioloop.PeriodicCallback(lambda: loop.run_in_executor(None, self.check),
                                        CHECK_INTERVAL * 1000).start()


try:
    import tornado.web

    class CACertHandler(tornado.web.RequestHandler):
        """Root certificate of the local CA, to install in browsers / OSes"""

        def get(self, fname):
            try:
                with open(CA_CERT_FPATH, "rb") as fh:
                    data = fh.read()
            except OSError:
                raise tornado.web.HTTPError(404)
            self.set_header("Content-Type", "application/x-x509-ca-cert")
            self.set_header("Content-Disposition", f"attachment; filename=\"{get_hostname()}-ca.crt\"")
            self.set_header("Cache-Control", "no-store")
            self.write(data)
except ImportError:
    pass

# ------------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(format='%(levelname)s: %(message)s', level=logging.INFO)
    ensure_certificates(force="--force" in sys.argv)
