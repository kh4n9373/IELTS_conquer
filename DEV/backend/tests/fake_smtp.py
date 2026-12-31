"""An SMTP server on this machine, with its own certificate authority. No test connects to a real one."""

import base64
import contextlib
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

USER, APP_PASSWORD = "panxg@test.local", "zorbzorbzorbzorb"


def make_certificates(folder: Path) -> None:
    """ca.pem, and one <name>.pem signed by it for each name."""

    def name(text: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_id = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    for host in ("ca", "localhost", "other.test"):
        key = ca_key if host == "ca" else ec.generate_private_key(ec.SECP256R1())
        ca = host == "ca"
        usage = x509.KeyUsage(not ca, False, False, False, False, ca, ca, False, False)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name(host))
            .issuer_name(name("ca"))
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
            .add_extension(usage, critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_id), critical=False
            )
            .sign(ca_key, hashes.SHA256())
        )
        pem = cert.public_bytes(serialization.Encoding.PEM)
        if host != "ca":
            pem += key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        (folder / f"{host}.pem").write_bytes(pem)


def address(line: str) -> str:
    return line.partition("<")[2].partition(">")[0]


@dataclass
class FakeSmtp:
    """`refuses` names a command that gets an error, `hangs` one that gets no answer."""

    certificates: Path
    tls: str = "starttls"  # or "implicit", "none"
    certificate: str = "localhost"
    refuses: str = ""
    code: str = "550"  # what `refuses` answers
    hangs: str = ""
    takes: float = 0  # seconds for each mail
    seen: list[str] = field(default_factory=list)  # every command, without what follows it
    mails: list[tuple[str, str, EmailMessage]] = field(default_factory=list)
    raw: list[bytes] = field(default_factory=list)

    def __enter__(self) -> "FakeSmtp":
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.closing = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self.closing.set()
        with contextlib.suppress(OSError):  # Linux: an accept that already waits outlives a close
            self.listener.shutdown(socket.SHUT_RDWR)
        self.listener.close()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                threading.Thread(target=self._serve, args=(self.listener.accept()[0],), daemon=True).start()

    def _wrap(self, conn: socket.socket) -> socket.socket:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.certificates / f"{self.certificate}.pem")
        return context.wrap_socket(conn, server_side=True)

    def _serve(self, conn: socket.socket) -> None:
        with contextlib.suppress(OSError, ValueError):
            try:
                self._talk(conn)
            finally:
                conn.close()

    def _talk(self, conn: socket.socket) -> None:
        secure = self.tls == "implicit"
        if secure:
            conn = self._wrap(conn)
        lines = conn.makefile("rb")

        def say(text: str) -> None:
            conn.sendall(text.encode() + b"\r\n")

        if self.hangs == "CONNECT":
            self.closing.wait()
        say("220 fake")
        sender = to = ""
        while line := lines.readline().decode().strip():
            command = line.split()[0].upper()
            self.seen.append(command)
            if command == self.hangs:
                self.closing.wait()
            if command == self.refuses:
                # Real servers repeat what they were sent.
                say(f"{self.code} 5.7.1 refused {USER} {to} {line}")
            elif command == "EHLO":
                offers = ["fake", "AUTH PLAIN LOGIN" if secure else "SIZE 1000000"]
                offers += ["STARTTLS"] if self.tls == "starttls" and not secure else []
                say("\r\n".join(f"250{' ' if o is offers[-1] else '-'}{o}" for o in offers))
            elif command == "STARTTLS":
                say("220 go")
                conn = self._wrap(conn)
                lines, secure = conn.makefile("rb"), True
            elif command == "AUTH":
                given = base64.b64decode(line.split()[2]).decode()
                say("235 ok" if given == f"\0{USER}\0{APP_PASSWORD}" else f"535 5.7.8 not accepted {given!r}")
            elif command == "MAIL":
                sender = address(line)
                say("250 ok")
            elif command == "RCPT":
                to = address(line)
                say("250 ok")
            elif command == "DATA":
                say("354 go")
                data = b""
                while (part := lines.readline()) != b".\r\n":
                    data += part
                time.sleep(self.takes)
                self.raw.append(data)
                text = data.replace(b"\r\n", b"\n")
                self.mails.append((sender, to, message_from_bytes(text, policy=policy.default)))
                say("250 taken")
            else:
                say("221 bye")
                return
