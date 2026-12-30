// Parlare con Euri: microfono, trascrizione, ascolto delle frasi. Il servizio decide chi puo'; l'audio non si salva.
const RATE = 16000, MAX = 20000;
const wav = x => {
  const v = new DataView(new ArrayBuffer(44 + x.length * 2)), t = (p, s) => [...s].forEach((c, k) => v.setUint8(p + k, c.charCodeAt(0)));
  t(0, "RIFF"); v.setUint32(4, 36 + x.length * 2, true); t(8, "WAVEfmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, RATE, true); v.setUint32(28, RATE * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); t(36, "data"); v.setUint32(40, x.length * 2, true);
  x.forEach((y, k) => v.setInt16(44 + k * 2, Math.max(-1, Math.min(1, y)) * 32767, true)); return new Blob([v], { type: "audio/wav" });
};

export class Voce {
  constructor(api, cambia) { this.api = api; this.cambia = cambia; this.stato = "ferma"; this.zittisci(); }
  segna(s) { this.stato = s; this.cambia(s); }

  // ---- ascolto della persona
  // iPhone: senza questo, con la suoneria spenta Euri resterebbe muta
  uso(tipo) { try { if (navigator.audioSession) navigator.audioSession.type = tipo; } catch {} }
  async ascolta() {
    this.uso("play-and-record");
    this.ctx = this.ctx || new AudioContext(); this.ctx.resume();          // dentro il tocco: dopo, il browser non lo permette
    this.segna("prepara");
    try { this.flusso = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (e) { this.segna("ferma"); throw Error(e.name === "NotAllowedError" ? "Il browser non ha il permesso di usare il microfono." : "Non trovo un microfono."); }
    this.api("api/voce/inizio", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
    const r = this.reg = new MediaRecorder(this.flusso), pezzi = []; r.ondataavailable = e => pezzi.push(e.data);
    this.fatto = new Promise(ok => { r.onstop = () => { this.flusso.getTracks().forEach(t => t.stop()); this.uso("playback"); ok(new Blob(pezzi)); }; });
    r.start(); this.scade = setTimeout(() => this.scaduto && this.scaduto(), MAX); this.segna("ascolta");
  }
  async finisci() {                                                       // -> testo riconosciuto
    clearTimeout(this.scade); this.segna("capisce"); this.t0 = performance.now(); this.reg.stop();
    try {
      const a = await this.ctx.decodeAudioData(await (await this.fatto).arrayBuffer());
      const o = new OfflineAudioContext(1, Math.max(1, Math.ceil(a.duration * RATE)), RATE), s = o.createBufferSource(); s.buffer = a; s.connect(o.destination); s.start();
      const r = await this.api("api/voce/testo", { method: "POST", headers: { "Content-Type": "audio/wav" }, body: wav((await o.startRendering()).getChannelData(0)) });
      if (!r.ok) throw Error((await r.json()).error || "Non riesco ad ascoltare adesso.");
      return (await r.json()).testo;
    } finally { this.segna("ferma"); }
  }
  annulla() { clearTimeout(this.scade); if (this.reg && this.reg.state === "recording") this.reg.stop(); this.segna("ferma"); }

  // ---- voce di Euri: le frasi si chiedono appena pronte e si ascoltano in ordine
  comincia() { this.zittisci(); this.g = { turno: null, coda: Promise.resolve(), udite: 0, attese: 0, finita: false }; }
  frase(turno, n) {
    const g = this.g; if (!g) return; g.turno = turno; g.attese++;
    const audio = this.api(`api/voce/frase?turno=${turno}&n=${n}`).then(async r => { if (!r.ok) throw Error(); return this.ctx.decodeAudioData(await r.arrayBuffer()); });
    audio.catch(() => {});
    g.coda = g.coda.then(async () => {
      if (g !== this.g) return;
      try { await this.suona(g, await audio); } catch { g.errore = true; }
      if (g === this.g) { g.udite++; this.forse(g); }
    });
  }
  suona(g, a) {
    return new Promise(ok => {
      if (g !== this.g) return ok();
      if (this.ctx.state !== "running") this.ctx.resume().catch(() => {});
      const s = this.nodo = this.ctx.createBufferSource(); s.buffer = a; s.connect(this.ctx.destination); s.onended = ok; s.start();
      if (!g.udibile) { g.udibile = true; this.attesa = this.t0 ? (performance.now() - this.t0) / 1000 : null; this.segna("parla"); }
    });
  }
  scritta() { if (this.g) { this.g.finita = true; this.forse(this.g); } }   // la risposta e' completa
  forse(g) { if (g.finita && g.udite >= g.attese) { this.g = null; this.detto(g); this.segna("ferma"); } }
  detto(g) { return g.turno ? this.api("api/voce/detto", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ turno: g.turno, frasi: g.udite }) }).catch(() => {}) : Promise.resolve(); }
  zittisci() {                                                            // subito, senza aspettare il servizio
    const g = this.g; this.g = null; if (this.nodo) { try { this.nodo.stop(); } catch {} this.nodo = null; }
    if (!g) return Promise.resolve(); this.segna("ferma"); return this.detto(g);
  }
  get parla() { return !!this.g; }
}
