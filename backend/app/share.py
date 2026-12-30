"""Starts the application for other computers on the same network: python -m app.share

Other computers use an encrypted address (https). This computer also keeps its usual address, because browsers store the list of results per address."""
import asyncio
import datetime as dt
import ipaddress
import os
import socket
import sys
from pathlib import Path

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app import settings, store

LOCAL_PORT = 8100
SHARED_PORT = 8443
EVERY_ADDRESS = "0.0.0.0"
VALID_DAYS = 397          # the longest that browsers accept
RENEW_DAYS = 30
STOP_SECONDS = 5           # open browser connections must not keep the application from stopping


def network_addresses() -> list[str]:
    """This computer's IPv4 addresses that others on the network can use."""
    found = {entry[4][0] for entry in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    return sorted(a for a in found if not (ipaddress.ip_address(a).is_loopback or ipaddress.ip_address(a).is_link_local))


def _still_good(path: Path, names: list[str]) -> bool:
    certificate = x509.load_pem_x509_certificate(path.read_bytes())
    covered = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    known = {str(entry.value) for entry in covered}
    return set(names) <= known and certificate.not_valid_after_utc > dt.datetime.now(dt.UTC) + dt.timedelta(days=RENEW_DAYS)


def certificate_for(names: list[str], folder: Path) -> tuple[Path, Path]:
    """The certificate and its private key. Both are kept until a name is missing or the end is near, so that browsers that accepted it do not ask again."""
    certificate_file, key_file = folder / "amend-certificate.crt", folder / "private-key.pem"
    if certificate_file.exists() and key_file.exists() and _still_good(certificate_file, names):
        return certificate_file, key_file
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{settings.APP_NAME} on this network")])
    now = dt.datetime.now(dt.UTC)
    certificate = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=VALID_DAYS - 1))
        .add_extension(x509.SubjectAlternativeName([_alternative_name(n) for n in names]), critical=False)
        # Not an authority: a computer that trusts this certificate trusts this application only, and no other certificates made with the key.
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256()))
    folder.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return certificate_file, key_file


def _alternative_name(name: str) -> x509.GeneralName:
    try:
        return x509.IPAddress(ipaddress.ip_address(name))
    except ValueError:
        return x509.DNSName(name)


def fingerprint(certificate_file: Path) -> str:
    return x509.load_pem_x509_certificate(certificate_file.read_bytes()).fingerprint(hashes.SHA256()).hex(" ").upper()


def _listen(address: str, port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind((address, port))
    except OSError as error:
        listener.close()
        sys.exit(f"Port {port} cannot be used ({error.strerror}). Is the application still running in another window? Stop it there with Ctrl+C first.")
    return listener


async def _serve(local: socket.socket, shared: socket.socket, certificate_file: Path, key_file: Path) -> None:
    """Both addresses are served by one process, because the locks around training and samples only work inside one."""
    application = "app.server:app"
    servers = [(uvicorn.Server(uvicorn.Config(application, timeout_graceful_shutdown=STOP_SECONDS)), local),
               (uvicorn.Server(uvicorn.Config(application, timeout_graceful_shutdown=STOP_SECONDS,
                                               ssl_certfile=certificate_file, ssl_keyfile=key_file)), shared)]
    running = [asyncio.create_task(server.serve(sockets=[listener])) for server, listener in servers]
    await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
    for server, _ in servers:
        server.should_exit = True
    await asyncio.gather(*running)


def main(shared_address: str = EVERY_ADDRESS) -> None:
    computer = socket.gethostname().lower()
    addresses = network_addresses()
    if not addresses:
        sys.exit("This computer is not connected to a network, so other computers cannot reach it.")
    local, shared = _listen("127.0.0.1", LOCAL_PORT), _listen(shared_address, SHARED_PORT)
    names = [computer, *addresses]
    certificate_file, key_file = certificate_for(names, store.DATA / "network")
    os.environ["PATTERN_HOSTS"] = ",".join(names)          # read by app.server, which is imported when the servers start
    print("On this computer:   ", f"http://127.0.0.1:{LOCAL_PORT}")
    for name in names:
        print("On other computers: ", f"https://{name}:{SHARED_PORT}")
    print("Certificate SHA-256:", fingerprint(certificate_file), flush=True)
    try:
        asyncio.run(_serve(local, shared, certificate_file, key_file))
    except KeyboardInterrupt:
        pass                                               # Ctrl+C is the normal way to stop; both servers have closed by now


if __name__ == "__main__":
    main()
