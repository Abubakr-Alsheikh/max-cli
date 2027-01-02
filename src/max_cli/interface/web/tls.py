"""HTTPS for `max serve`, with a certificate the user brings.

Max doesn't make one: a phone shows a full-page warning for a certificate it
doesn't know, and people learn to tap through it. mkcert or Tailscale give one
the phone trusts.
"""

import re
import socket
import ssl
from pathlib import Path

from max_cli.common.exceptions import ValidationError

# What a read or a write raises when the browser went away.
BROWSER_LEFT = (ConnectionError, socket.timeout, ssl.SSLError)
HOST_NAME = re.compile(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?")


def context_for(certificate: Path, key: Path) -> ssl.SSLContext:
    """The server's side of HTTPS. Raises ValidationError when the files don't
    hold a certificate and its key."""
    for path in (certificate, key):
        if not path.is_file():
            raise ValidationError(f"Not found: {path}")

    def no_password() -> str:
        # Without this, OpenSSL stops and asks in the terminal.
        raise ValidationError(f"{key.name} has a password. Use a key without one.")

    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(certificate, key, password=no_password)
    except (ssl.SSLError, OSError) as e:
        raise ValidationError(
            f"Can't use {certificate.name} with {key.name}: they must be a"
            f" certificate and its own key, in PEM format. ({e})"
        ) from None
    return context


def host_name(name: str) -> str:
    """The name in the certificate, as browsers send it."""
    name = name.strip().lower()
    if not HOST_NAME.fullmatch(name):
        raise ValidationError(
            f"'{name}' isn't a name for a computer. Give it without https:// or"
            " a port, e.g. laptop.example.ts.net."
        )
    return name
