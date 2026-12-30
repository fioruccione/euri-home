"""La copia su un'installazione nuova, e la prova di ripristino che deve saper dire di no."""
import hashlib, os, shutil, sqlite3, subprocess, sys, tarfile, tempfile, unittest

QUI = os.path.dirname(os.path.abspath(__file__))


class Copia(unittest.TestCase):
    def setUp(self):
        self.b = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.b)
        for d in ("copia_proxmox", "euri-home/dati", "euri_webapp/service", "copie"): os.makedirs(os.path.join(self.b, d))
        shutil.copy(os.path.join(QUI, "esporta_copia.py"), self.b + "/copia_proxmox/")
        c = sqlite3.connect(self.b + "/euri-home/dati/home.db"); c.execute("create table t(x)"); c.executemany("insert into t values(?)", [("riga %d" % i * 40,) for i in range(900)]); c.commit(); c.close()
        open(self.b + "/euri_webapp/service/profiles.test.json", "w").write("{}")

    def esporta(self):
        with open(self.b + "/copie/euri-1.tar.gz", "wb") as f:
            return subprocess.run([sys.executable, self.b + "/copia_proxmox/esporta_copia.py"], stdout=f, stderr=subprocess.PIPE)

    def nomi(self):
        with tarfile.open(self.b + "/copie/euri-1.tar.gz") as t: return {os.path.basename(n) for n in t.getnames()}

    def test_installazione_nuova(self):
        r = self.esporta(); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("home.db", self.nomi()); self.assertNotIn("home.erasure.jsonl", self.nomi())

    def test_installazione_usata(self):
        os.makedirs(self.b + "/euri-home/dati/resoconti"); os.makedirs(self.b + "/euri-home/config")
        for f in ("dati/home.erasure.jsonl", "dati/resoconti/a.md", "config/casa.json", "config/schede.json"): open(self.b + "/euri-home/" + f, "w").write("x")
        self.assertEqual(self.esporta().returncode, 0); self.assertLessEqual({"home.erasure.jsonl", "a.md", "casa.json", "schede.json", "SHA256SUMS"}, self.nomi())

    def test_configurazione_senza_token(self):
        d = self.b + "/euri-home/config/configura"; os.makedirs(d + "/versioni")
        for f in ("casa_configurata.json", "carta_della_casa.md", "bozza.json", "trovati.json", "collegamento.json", "collegamento.json.nuovo", "versioni/v.json"):
            with open(d + "/" + f, "w") as x: x.write("segretissimo" if "collegamento" in f else "x")
        self.assertEqual(self.esporta().returncode, 0); n = self.nomi(); self.assertLessEqual({"casa_configurata.json", "carta_della_casa.md", "bozza.json", "trovati.json"}, n); self.assertFalse([x for x in n if "collegamento" in x])
        with tarfile.open(self.b + "/copie/euri-1.tar.gz") as t: self.assertFalse([m for m in t.getmembers() if m.isfile() and b"segretissimo" in t.extractfile(m).read()])
        self.assertEqual(self.prova().returncode, 0)

    def prova(self):
        if not shutil.which("sha256sum"):            # sul Mac si chiama shasum
            os.makedirs(self.b + "/bin", exist_ok=True); p = self.b + "/bin/sha256sum"
            open(p, "w").write('#!/bin/bash\nexec shasum -a 256 -s -c SHA256SUMS\n'); os.chmod(p, 0o700)
        return subprocess.run(["bash", os.path.join(QUI, "prova_ripristino.sh")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env=dict(os.environ, DIR=self.b + "/copie", PATH=self.b + "/bin:" + os.environ["PATH"]))

    def test_ripristino_buono(self):
        self.esporta(); r = self.prova(); self.assertEqual(r.returncode, 0, r.stdout)

    def test_ripristino_danneggiato(self):
        """Impronte giuste ma archivio rotto: le tabelle si leggono ancora, eppure deve fallire."""
        d = self.b + "/x/euri"; os.makedirs(d); shutil.copy(self.b + "/euri-home/dati/home.db", d)
        c = sqlite3.connect(d + "/home.db"); c.execute("create index i on t(x)"); c.commit(); r = c.execute("select rootpage from sqlite_master where name='i'").fetchone()[0]
        c.execute("pragma writable_schema=1"); c.execute("update sqlite_master set sql='CREATE INDEX i on t(x) where x is null' where name='i'"); c.commit(); c.close()
        h = hashlib.sha256(open(d + "/home.db", "rb").read()).hexdigest(); open(d + "/SHA256SUMS", "w").write(h + "  home.db\n")
        with tarfile.open(self.b + "/copie/euri-1.tar.gz", "w:gz") as t: t.add(d, "euri")
        r = self.prova(); self.assertNotEqual(r.returncode, 0, r.stdout); self.assertIn(b"DANNEGGIATA", r.stdout)


if __name__ == "__main__":
    unittest.main()
