"""Networking helpers for phone access: local HTTPS certificates, access key, addresses.

Phone browsers only allow the microphone on HTTPS pages. JuSpeakUp makes its
own small certificate authority (CA) once, and signs a server certificate for
every address this computer has (localhost, LAN IPs, hostname.local, Tailscale
name). Installing the CA on your phone once makes the page fully trusted; you
can also just accept the browser warning.

Nothing here talks to the internet. Tailscale is only detected, never required.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import secrets
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

from juspeakup.paths import config_dir

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window flashes on Windows


def certs_dir() -> Path:
    return config_dir() / "certs"


# ---------------- addresses ----------------

def lan_ips() -> list[str]:
    """IPv4 addresses of this machine that other devices can reach (no loopback)."""
    ips: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; picks the default route
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    good = []
    for ip in ips:
        a = ipaddress.ip_address(ip)
        if not (a.is_loopback or a.is_link_local):
            good.append(ip)
    return sorted(good, key=lambda x: (not x.startswith(("192.168.", "10.")), x))


@dataclass
class Tailscale:
    """This machine on a Tailscale network, if Tailscale is installed and up."""

    ip: str | None
    dns_name: str | None


def tailscale() -> Tailscale | None:
    """Detect Tailscale (free for personal use). Returns None if not installed or not running."""
    exe = shutil.which("tailscale")
    if not exe:
        for p in (r"C:\Program Files\Tailscale\tailscale.exe", "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
            if Path(p).exists():
                exe = p
                break
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=5, check=False, creationflags=NO_WINDOW)
        data = json.loads(out.stdout)
        me = data.get("Self") or {}
        ips = [i for i in me.get("TailscaleIPs", []) if ":" not in i]
        dns = (me.get("DNSName") or "").rstrip(".") or None
        if data.get("BackendState") != "Running":
            return None
        return Tailscale(ips[0] if ips else None, dns)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def server_names() -> list[str]:
    """Every name/IP the certificate should cover."""
    host = socket.gethostname().lower()
    names = ["localhost", "127.0.0.1", host, f"{host}.local", *lan_ips()]
    ts = tailscale()
    if ts:
        names += [n for n in (ts.ip, ts.dns_name) if n]
    seen: list[str] = []
    for n in names:
        if n not in seen:
            seen.append(n)
    return seen


# ---------------- certificates ----------------

def _write_private(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def ensure_ca() -> tuple[Path, Path]:
    """Create (once) a local CA. Returns (ca_cert_pem, ca_key_pem)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    d = certs_dir()
    crt, key = d / "ca.pem", d / "ca-key.pem"
    if crt.exists() and key.exists():
        return crt, key
    d.mkdir(parents=True, exist_ok=True)
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, f"JuSpeakUp local CA ({socket.gethostname()[:40]})"),  # max 64 chars
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "JuSpeakUp (this computer only)"),
    ])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(k.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                     content_commitment=False, key_encipherment=False, data_encipherment=False,
                                     key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()), critical=False)
        .sign(k, hashes.SHA256())
    )
    _write_private(key, k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return crt, key


def ensure_server_cert(names: list[str] | None = None) -> tuple[Path, Path]:
    """Server certificate for `names`, signed by the local CA. Re-issued when names change.

    Validity is 825 days, the most iOS accepts for a certificate from a
    user-installed CA.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    names = names or server_names()
    d = certs_dir()
    crt, key, meta = d / "server.pem", d / "server-key.pem", d / "server.json"
    now = dt.datetime.now(dt.UTC)
    if crt.exists() and key.exists() and meta.exists():
        m = json.loads(meta.read_text())
        if set(names) <= set(m["names"]) and dt.datetime.fromisoformat(m["expires"]) > now + dt.timedelta(days=30):
            return crt, key

    ca_crt, ca_key = ensure_ca()
    ca = x509.load_pem_x509_certificate(ca_crt.read_bytes())
    ca_k = serialization.load_pem_private_key(ca_key.read_bytes(), password=None)
    k = ec.generate_private_key(ec.SECP256R1())
    sans: list[x509.GeneralName] = []
    for n in names:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            sans.append(x509.DNSName(n))
    expires = now + dt.timedelta(days=825)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0][:64])]))
        .issuer_name(ca.subject).public_key(k.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(expires)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_k.public_key()), critical=False)
        .sign(ca_k, hashes.SHA256())
    )
    _write_private(key, k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    meta.write_text(json.dumps({"names": names, "expires": expires.isoformat()}))
    return crt, key


def ca_der() -> bytes:
    """The CA certificate in DER form (what phones expect when installing)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    crt, _ = ensure_ca()
    return x509.load_pem_x509_certificate(crt.read_bytes()).public_bytes(serialization.Encoding.DER)


# ---------------- access key ----------------

def access_key() -> str:
    """A random key that devices other than this computer must present. Created once."""
    p = config_dir() / "access_key"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    p.parent.mkdir(parents=True, exist_ok=True)
    k = secrets.token_urlsafe(18)
    _write_private(p, k.encode())
    return k


def reset_access_key() -> str:
    (config_dir() / "access_key").unlink(missing_ok=True)
    return access_key()
