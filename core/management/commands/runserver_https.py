"""Development server over HTTPS so phones on the same Wi-Fi get the location & camera permission prompts.

    python manage.py runserver_https            # https://<laptop-ip>:8443/field/
    python manage.py runserver_https --port 9443

Browsers only allow GPS and camera on HTTPS (or localhost). Opening http://192.168.x.x:8000 on a phone
silently blocks both — that is why no permission prompt appears. This command creates a self-signed
certificate for localhost + this laptop's LAN IPs (once, in .certs/) and serves the app over HTTPS.
On the phone: open the printed https:// link → "Advanced" → "Proceed" (self-signed) → allow Location & Camera.
For the pilot use a real certificate (Caddy / nginx + Let's Encrypt).
"""
import datetime
import ipaddress
import socket
import ssl
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.management.base import BaseCommand
from django.core.servers.basehttp import WSGIRequestHandler, WSGIServer, get_internal_wsgi_application


def lan_ips():
    ips = {"127.0.0.1"}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # no packet sent; picks the outbound interface
        ips.add(s.getsockname()[0]); s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ips)


def make_cert(cert, key, ips):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NirmaanNetra dev")])
    san = [x509.DNSName("localhost")] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
         .not_valid_after(now + datetime.timedelta(days=825))
         .add_extension(x509.SubjectAlternativeName(san), critical=False)
         .sign(k, hashes.SHA256()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                    serialization.NoEncryption()))


class Command(BaseCommand):
    help = "Run the dev server over HTTPS (self-signed) so phones can grant location & camera permission"

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8443)
        parser.add_argument("--addr", default="0.0.0.0")
        parser.add_argument("--new-cert", action="store_true", help="regenerate the certificate (e.g. Wi-Fi IP changed)")

    def handle(self, *a, **o):
        d = Path(settings.BASE_DIR) / ".certs"
        d.mkdir(exist_ok=True)
        cert, key, ipfile = d / "dev-cert.pem", d / "dev-key.pem", d / "ips.txt"
        ips = lan_ips()
        if o["new_cert"] or not cert.exists() or (ipfile.read_text() if ipfile.exists() else "") != ",".join(ips):
            make_cert(cert, key, ips)
            ipfile.write_text(",".join(ips))
            self.stdout.write(f"Created self-signed certificate for localhost, {', '.join(ips)}")

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        django_app = StaticFilesHandler(get_internal_wsgi_application())

        def app(environ, start_response):  # tell Django the request arrived over HTTPS (CSRF origin check, secure cookies)
            environ["wsgi.url_scheme"] = "https"
            environ["HTTPS"] = "on"
            return django_app(environ, start_response)

        httpd = WSGIServer((o["addr"], o["port"]), WSGIRequestHandler, ipv6=False)
        httpd.daemon_threads = True
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        httpd.set_app(app)
        self.stdout.write(self.style.SUCCESS("NirmaanNetra AI over HTTPS — open on the phone (same Wi-Fi):"))
        for ip in ips:
            if ip != "127.0.0.1":
                self.stdout.write(f"   https://{ip}:{o['port']}/field/")
        self.stdout.write(f"   https://localhost:{o['port']}/   (this laptop)")
        self.stdout.write("Self-signed: tap 'Advanced' → 'Proceed', then ALLOW Location and Camera. Ctrl+C to stop.")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
