"""PyInstaller runtime hook: tell OpenSSL where the CA certificates are.

The bundled OpenSSL looks for them where the build machine's Python kept them
(/usr/lib/ssl on Ubuntu, inside the Python framework on macOS). On most other
computers nothing is there and every HTTPS request fails with
CERTIFICATE_VERIFY_FAILED. Windows is not affected: Python reads the system's
certificate store there.
"""

import os
import sys


def _set_certificate_file():
    if sys.platform == "win32":
        return
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return
    candidates = []
    if sys.platform.startswith("linux"):
        # The system's own list first: it is kept up to date, and has any
        # certificates the user or their employer added.
        candidates += [
            "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch
            "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL
            "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # newer Fedora
            "/etc/ssl/ca-bundle.pem",  # openSUSE
            "/etc/ssl/cert.pem",  # Alpine
        ]
    candidates.append(os.path.join(sys._MEIPASS, "certifi", "cacert.pem"))
    for path in candidates:
        if os.path.isfile(path):
            os.environ["SSL_CERT_FILE"] = path
            return


_set_certificate_file()
del _set_certificate_file
