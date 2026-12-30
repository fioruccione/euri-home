#!/usr/bin/env python3
"""https per il telefono: solo dalla rete indicata, e chi si collega e tace non ferma gli altri."""
import http.client, os, socket, ssl, subprocess, tempfile, threading, unittest
from unittest import mock
import euri_service as e


class Prova(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.c, k = (os.path.join(self.d.name, x) for x in ("c.pem", "k.pem")); cnf = os.path.join(self.d.name, "c.cnf")
        with open(cnf, "w") as f: f.write("[req]\ndistinguished_name=d\nprompt=no\nx509_extensions=v\n[d]\nCN=prova\n[v]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", k, "-out", self.c, "-days", "2", "-config", cnf], check=True, stderr=subprocess.DEVNULL); self.k = k

    def tearDown(self): self.d.cleanup()

    def apri(self, rete):
        s = e.Sicuro(("127.0.0.1", 0), self.c, self.k, rete); threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.server_close); self.addCleanup(s.shutdown); return s.server_port

    def chiedi(self, porta):
        c = http.client.HTTPSConnection("127.0.0.1", porta, timeout=4, context=ssl.create_default_context(cafile=self.c)); c.request("GET", "/api/me"); r = c.getresponse(); r.read(); c.close(); return r.status

    def test_risponde_anche_con_uno_che_tace(self):
        p = self.apri("127.0.0.0/8"); muto = socket.create_connection(("127.0.0.1", p)); self.addCleanup(muto.close); self.assertEqual(self.chiedi(p), 401)

    def test_fuori_dalla_rete_no(self):
        with self.assertRaises(OSError): self.chiedi(self.apri("0.0.0.0/32"))

    def test_senza_https_non_risponde(self):
        p = self.apri("127.0.0.0/8"); c = http.client.HTTPConnection("127.0.0.1", p, timeout=4)
        with self.assertRaises((OSError, http.client.HTTPException)), mock.patch("sys.stderr"): c.request("GET", "/api/me"); c.getresponse()


class Pagina(unittest.TestCase):
    """La pagina che prepara il telefono: da' solo il certificato pubblico, e solo se c'e'."""
    def chiedi(self, via):
        s = e.ThreadingHTTPServer(("127.0.0.1", 0), e.H); threading.Thread(target=s.serve_forever, daemon=True).start(); self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=4); c.request("GET", via); r = c.getresponse(); x = r.read(); c.close(); return r.status, r.getheader("Content-Type"), x

    def test_certificato(self):
        with tempfile.NamedTemporaryFile() as f, mock.patch.object(e, "TLS_CERT", "x"):
            f.write(b"pubblico"); f.flush()
            with mock.patch.object(e, "TLS_CA", f.name): self.assertEqual(self.chiedi("/euri-home.cer"), (200, "application/x-x509-ca-cert", b"pubblico")); self.assertIn(b'"porta": 8801', self.chiedi("/api/sicuro")[2])
        self.assertEqual(self.chiedi("/euri-home.cer")[0], 404); self.assertIn(b"null", self.chiedi("/api/sicuro")[2]); self.assertEqual(self.chiedi("/telefono")[0], 200)


if __name__ == "__main__":
    unittest.main()
