// Euri Home — Fase 1. Vanilla Web Components, nessuna dipendenza.
// Il frontend parla SOLO con il servizio Euri Home (stessa origine). Mai con Strata.

import { Voce } from "./voce.js";

// La chiave d'accesso: in localStorage se il telefono e' ricordato, altrimenti finche' la scheda e' aperta.
const chiave = {
  leggi: () => localStorage.getItem("euri_token") || sessionStorage.getItem("euri_token"),
  salva: (token, ricordato) => { chiave.togli(); (ricordato ? localStorage : sessionStorage).setItem("euri_token", token); },
  togli: () => { for (const m of [localStorage, sessionStorage]) { m.removeItem("euri_token"); m.removeItem("euri_display"); } },
};
// per trovare un ricordo: senza maiuscole ne' accenti
const piano = t => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const IRRAGGIUNGIBILE = "Non raggiungo Euri. Controlla di essere sul Wi-Fi di casa; se si sta riavviando, riprova tra un minuto.";

// Testo sempre da textContent, mai da innerHTML
const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls;
  if (txt !== undefined) e.textContent = txt; return e; };
const bott = (txt, cls, fn) => { const b = el("button", "rbtn " + cls, txt); b.type = "button";
  b.onclick = () => { b.disabled = true; fn(); }; return b; };

const api = (path, opts = {}) => {
  const h = opts.headers || {};
  const tok = chiave.leggi();
  if (tok) h["Authorization"] = "Bearer " + tok;
  return fetch(path, { ...opts, headers: h });
};

// ---------- <euri-status> : che cosa sta facendo il Xavier; toccandolo, i dettagli ----------
const numero = n => n.toLocaleString("it-IT");
class EuriStatus extends HTMLElement {
  connectedCallback() {
    this.className = "status";
    this.b = el("button", "stbtn"); this.b.type = "button"; this.b.setAttribute("aria-expanded", "false");
    this.lbl = el("span", "lbl", "…"); this.b.append(el("span", "dot"), this.lbl);
    this.det = el("div", "stdet"); this.det.hidden = true;
    this.append(this.b, this.det);
    this.b.onclick = () => this.apri(this.det.hidden);
    this._fuori = e => { if (!this.contains(e.target)) this.apri(false); };
    this._esc = e => { if (e.key === "Escape" && !this.det.hidden) { this.apri(false); this.b.focus(); } };
    this._vis = () => { if (!document.hidden) this.tick(); };
    document.addEventListener("click", this._fuori); document.addEventListener("keydown", this._esc);
    document.addEventListener("visibilitychange", this._vis);
    this.tick();
    this._t = setInterval(() => { if (!document.hidden) this.tick(); }, 2000);
  }
  disconnectedCallback() {
    clearInterval(this._t); document.removeEventListener("click", this._fuori);
    document.removeEventListener("keydown", this._esc); document.removeEventListener("visibilitychange", this._vis);
  }
  apri(si) { this.det.hidden = !si; this.b.setAttribute("aria-expanded", String(si)); }
  async tick() {
    if (this._attesa) return;                 // una richiesta alla volta
    this._attesa = true;
    try { this.mostra(await (await fetch("api/status", { signal: AbortSignal.timeout?.(12000) })).json()); }
    catch { this.mostra({ fase: "errore", detail: IRRAGGIUNGIBILE }); }
    finally { this._attesa = false; }
  }
  mostra(j) {
    this.dataset.s = j.fase;
    this.lbl.textContent = { libero: "Libero", scrive: "Sta scrivendo", errore: "Non risponde",
      legge: "Sta leggendo" + (j.letto ? ` ${j.letto}%` : "") }[j.fase] || "Non so";
    const righe = [];
    if (j.fase === "errore" || j.fase === "ignoto") righe.push(["Stato", j.detail]);
    if (j.posti) righe.push(["Richieste in corso", `${j.lavori} su ${j.posti}`]);
    if (j.velocita !== undefined) righe.push(["Velocità", `${numero(j.velocita)} token/s`]);
    if (j.gpu !== undefined) righe.push(["Processore grafico", `${j.gpu}%`, j.gpu]);
    if (j.memoria) righe.push(["Memoria libera", `${numero(j.memoria_libera)} di ${numero(j.memoria)} GB`]);
    if (j.gradi !== undefined) righe.push(["Temperatura", `${j.gradi} °C`]);
    this.det.replaceChildren(el("p", "sttit", "Xavier"), ...righe.map(([k, v, barra]) => {
      const r = el("div", "striga"); r.append(el("span", "", k), el("b", "", v));
      if (barra !== undefined) { const f = el("i", "stbarra"), g = el("i"); g.style.width = barra + "%"; f.append(g); r.append(f); }
      return r;
    }));
  }
}
customElements.define("euri-status", EuriStatus);

// ---------- <euri-app> : orchestratore (login <-> chat) ----------
class EuriApp extends HTMLElement {
  connectedCallback() {
    this.profiles = [];
    this.sel = null;
    this.messages = [];
    this.controller = null;       // AbortController del turno in corso
    this.streaming = false;
    this.renderShell();
    if (chiave.leggi()) this.showChat();
    else this.showLogin();
  }

  renderShell() {
    this.innerHTML = `
      <header class="hdr">
        <span class="logo">Euri</span><span class="sub" id="who">Home</span>
        <span class="spacer"></span>
        <button class="linkbtn" id="menuBtn" aria-expanded="false" aria-controls="menu" hidden>Menu</button>
        <euri-status></euri-status>
      </header>
      <nav id="menu" class="menu" hidden>
        <button id="ricBtn" hidden>Ricordi</button>
        <button id="senBtn" hidden>Sentinella</button>
        <button id="movBtn" hidden>Movimenti</button>
        <button id="uteBtn" hidden>Utenti e PIN</button>
        <button id="cfgBtn" hidden>Configura la casa</button>
        <button id="telBtn" hidden>Attiva la voce su questo dispositivo</button>
        <button id="esciBtn">Esci da questo dispositivo</button>
      </nav>
      <button id="guardia" class="guardia" hidden></button>
      <main id="view"></main>`;
    this.view = this.querySelector("#view");
    this.ricBtn = this.querySelector("#ricBtn");
    this.uteBtn = this.querySelector("#uteBtn");
    this.menuBtn = this.querySelector("#menuBtn");
    this.menu = this.querySelector("#menu");
    this.menuBtn.onclick = () => this.pannello ? this.chiudiPannello() : this.apriMenu(this.menu.hidden);
    this.ricBtn.onclick = () => { this._trova = ""; this.apriPannello(); this.ricordi(); };
    this.senBtn = this.querySelector("#senBtn"); this.guardia = this.querySelector("#guardia");
    this.senBtn.onclick = this.guardia.onclick = () => { if (this.pannello) this.chiudiPannello(); this.apriPannello(); this.sentinella(); };
    this.movBtn = this.querySelector("#movBtn"); this.movBtn.onclick = () => { this.apriPannello(); this.movimenti(7); };
    this.uteBtn.onclick = () => { this.apriPannello(); this.utenti(); };
    this.cfgBtn = this.querySelector("#cfgBtn"); this.cfgBtn.onclick = () => { location.href = "configura/"; };
    this.telBtn = this.querySelector("#telBtn"); this.telBtn.onclick = () => { location.href = "telefono"; };
    this.querySelector("#esciBtn").onclick = async () => {
      try { await api("api/logout", { method: "POST" }); } catch {}
      this.logout();
    };
    this.addEventListener("keydown", e => { if (e.key === "Escape" && !this.menu.hidden) { this.apriMenu(false); this.menuBtn.focus(); } });
    this.addEventListener("click", e => { if (!this.menu.hidden && !e.target.closest("#menu,#menuBtn")) this.apriMenu(false); });
  }

  apriMenu(si) { this.menu.hidden = !si; this.menuBtn.setAttribute("aria-expanded", String(si)); }

  // ---- RICORDI (M3) : ogni testo passa da textContent, mai da innerHTML ----
  apriPannello() {
    this.apriMenu(false);
    this.pannello = document.createElement("section");
    this.pannello.className = "ricordi";
    this.appendChild(this.pannello);
    this.view.hidden = true;
    this.menuBtn.textContent = "Torna alla chat";
  }

  chiudiPannello() {
    clearTimeout(this._ric);
    if (this.pannello) this.pannello.remove();
    this.pannello = null;
    this.view.hidden = false;
    this.menuBtn.textContent = "Menu";
  }

  async ricordi(corpo) {
    clearTimeout(this._ric);
    const qui = this.pannello;
    let j, errore = "";
    try {
      const r = await api("api/ricordi", corpo ? { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) } : {});
      if (r.status === 401) { this.logout(); return; }
      j = await r.json();
      if (!r.ok) {
        errore = j.error || "Non riuscito.";
        j = corpo ? await (await api("api/ricordi")).json() : {};
      }
    } catch { errore = "Memoria non raggiungibile."; j = this._ultimi || {}; }
    if (!qui || qui !== this.pannello) return;
    this._ultimi = j;
    this.disegnaRicordi(j, errore);
    if (j.ricerca && j.ricerca.in_corso) this._ric = setTimeout(() => this.ricordi(), 3000);
  }

  disegnaRicordi(j, errore) {
    const p = this.pannello; const su = p.scrollTop;
    const scriveva = document.activeElement && document.activeElement.id === "trova" ? document.activeElement.selectionStart : null;
    // chi sta correggendo un testo non deve perderlo a ogni aggiornamento
    if (p.querySelector("textarea") && !errore && j.ricerca && j.ricerca.in_corso) return;
    p.replaceChildren(el("h2", "", "Ricordi"),
      el("p", "nota", "Euri usa solo quelli che confermi. Qui vedi soltanto i tuoi."));
    const c = j.ricerca || {};
    const barra = el("div", "barra");
    const cerca = bott(c.in_corso ? "Sto leggendo… " + c.fatti + " di " + c.totale : "Cerca nei messaggi nuovi", "",
      () => this.ricordi({ azione: "cerca" }));
    cerca.disabled = !!c.in_corso;
    barra.append(cerca);
    if (j.ultimo_esito && !c.in_corso) barra.append(el("span", "nota", j.ultimo_esito));
    p.append(barra);
    if (errore) { const e = el("div", "err", errore); e.setAttribute("role", "alert"); p.append(e); }
    const scheda = (f, nuovo) => {
      const s = el("article", "ricordo");
      const testo = el("p", "fatto", f.fatto);
      s.append(testo);
      if (f.giorno) s.append(el("p", "impegno", new Date(f.giorno + "T12:00").toLocaleDateString("it-IT",
        { weekday: "long", day: "numeric", month: "long", year: "numeric" }) + (f.ora ? ", ore " + f.ora : "")));
      if (f.citazione) s.append(el("p", "nota", "Hai scritto: «" + f.citazione + "», " +
        new Date(f.quando * 1000).toLocaleString("it-IT", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" })));
      const az = el("div", "azioni");
      if (nuovo) az.append(bott("Conferma", "ok", () => this.ricordi({ azione: "conferma", id: f.id })));
      const corr = bott("Correggi", "", () => {
        const t = el("textarea"); t.value = f.fatto; t.rows = 3; t.maxLength = 300;
        t.setAttribute("aria-label", "Correggi il ricordo");
        testo.replaceWith(t); t.focus();
        const campo = (tipo, valore, nome) => { const x = el("input"); x.type = tipo; x.value = valore; x.setAttribute("aria-label", nome); return x; };
        const g = f.giorno && campo("date", f.giorno, "Giorno"), o = f.giorno && campo("time", f.ora || "", "Ora, se c'è");
        if (g) { const r = el("div", "azioni"); r.append(g, o); (s.querySelector(".impegno") || t).replaceWith(r); }
        az.replaceChildren(bott("Salva", "ok", () => this.ricordi({ azione: "correggi", id: f.id, testo: t.value, ...(g ? { giorno: g.value, ora: o.value } : {}) })),
          bott("Annulla", "", () => this.ricordi()));
      });
      az.append(corr, bott(nuovo ? "Non ricordarlo" : "Dimentica", "no", () => this.ricordi({ azione: "rifiuta", id: f.id })));
      s.append(az);
      s.testo = piano([...s.querySelectorAll("p")].map(x => x.textContent).join(" "));
      return s;
    };
    // Trova: nasconde le schede che non contengono tutte le parole; non chiede niente al servizio e non tocca chi sta correggendo
    const gruppi = [], trova = el("input"), esito = el("span", "nota"); esito.setAttribute("role", "status");
    const filtra = () => {
      const parole = piano(trova.value).split(/\s+/).filter(Boolean); let n = 0, tutti = 0;
      this._trova = trova.value;
      gruppi.forEach(g => {
        let qui = 0;
        g.schede.forEach(s => { s.hidden = !parole.every(w => s.testo.includes(w)) && !s.querySelector("textarea"); if (!s.hidden) qui++; });
        g.titolo.hidden = parole.length > 0 && !qui; if (g.vuoto) g.vuoto.hidden = parole.length > 0;
        n += qui; tutti += g.schede.length;
      });
      esito.textContent = !parole.length ? "" : n ? n + " di " + tutti : "Nessun ricordo con queste parole.";
    };
    if ((j.da_confermare || []).length + (j.confermati || []).length > 5) {
      trova.type = "search"; trova.id = "trova"; trova.value = this._trova || ""; trova.placeholder = "Trova un ricordo"; trova.autocomplete = "off";
      trova.setAttribute("aria-label", "Trova un ricordo"); trova.oninput = filtra;
      const r = el("div", "barra"); r.append(trova, esito); p.append(r);
    }
    const lista = (titolo, voci, nuovo, vuoto) => {
      const g = { titolo: el("h3", "", titolo + (voci.length ? " (" + voci.length + ")" : "")), vuoto: voci.length ? null : el("p", "nota", vuoto), schede: voci.map(f => scheda(f, nuovo)) };
      p.append(g.titolo, ...(g.vuoto ? [g.vuoto] : []), ...g.schede); gruppi.push(g);
    };
    lista("Da confermare", j.da_confermare || [], true, "Niente in attesa.");
    lista("Confermati", j.confermati || [], false, "Ancora nessuno.");
    filtra();
    if (scriveva !== null && trova.id) { trova.focus(); trova.setSelectionRange(scriveva, scriveva); }
    p.scrollTop = su;
  }

  // ---- SENTINELLA : accesa o spenta la vede tutta la famiglia ----
  async sentinella(corpo) {
    const qui = this.pannello;
    let j, errore = "";
    try {
      const r = await api("api/sentinella", corpo ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) } : {});
      if (r.status === 401) { this.logout(); return; }
      j = await r.json();
      if (!r.ok) { errore = j.error || "Non riuscito."; j = corpo ? await (await api("api/sentinella")).json() : {}; }
    } catch { errore = IRRAGGIUNGIBILE; j = {}; }
    this.striscia(j.sensori === undefined ? null : j);
    if (!qui || qui !== this.pannello) return;
    const p = this.pannello;
    p.replaceChildren(el("h2", "", "Sentinella"));
    if (errore) { const e = el("div", "err", errore); e.setAttribute("role", "alert"); p.append(e); }
    if (j.sensori === undefined) return;
    if (!j.attiva) {
      p.append(el("p", "nota", "Da accesa controlla " + j.sensori.join(", ") + " e avvisa sul telefono di chi gestisce la casa. Chi è in casa la vede accesa in questa pagina. Si spegne da sola all'ora che scegli."));
      if (!j.collegata) p.append(el("p", "nota", "In questo momento non riceve i sensori: riprova tra poco."));
      if (!j.puo) { p.append(el("p", "nota", "La accende un adulto della famiglia.")); return; }
      const ora = el("input"); ora.type = "time"; ora.value = "02:00"; ora.id = "senOra";
      const l = el("label", "", "Accesa fino alle "); l.htmlFor = "senOra";
      const r = el("div", "barra"); r.append(l, ora, bott("Accendi", "ok", () => this.sentinella({ azione: "accendi", fino: ora.value }))); p.append(r);
    } else {
      p.append(el("p", "", `Accesa da ${j.chi} fino alle ${j.fino_ora}.`), el("p", "nota", "Controlla " + j.sensori.join(", ") + "."));
      if (!j.collegata) p.append(el("p", "err", "In questo momento non riceve i sensori."));
      (j.nota || []).forEach(x => p.append(el("p", "nota", "All'accensione: " + x + ".")));
      p.append(el("h3", "", "Finora"));
      if (!j.scatti.length) p.append(el("p", "nota", "Nessuno scatto."));
      j.scatti.forEach(x => p.append(el("p", "", `${x.nome}: ${x.ore.join(", ")}`)));
      if (j.puo) { const r = el("div", "azioni"); r.append(bott("Spegni", "no", () => this.sentinella({ azione: "spegni" }))); p.append(r); }
    }
    p.append(el("p", "nota", "Non è un antifurto: se mancano corrente o Internet gli avvisi non arrivano."));
  }

  striscia(j) {
    if (!j) {                                  // non risponde: se risultava accesa si dice, non si lascia credere che controlli
      if (!this.guardia.hidden) this.guardia.textContent = "La sentinella non risponde: la casa potrebbe non essere controllata";
      return;
    }
    this.guardia.hidden = !j.attiva;
    if (j.attiva) this.guardia.textContent = (j.collegata ? "Sentinella accesa fino alle " : "Sentinella accesa ma senza sensori, fino alle ") + j.fino_ora;
  }

  async guardaSentinella() {
    clearTimeout(this._sen);
    if (!chiave.leggi()) return;
    try {
      const r = await api("api/sentinella");
      this.senBtn.hidden = r.status === 401 || r.status === 403 || r.status === 404;
      this.striscia(r.ok ? await r.json() : null);
    } catch { this.striscia(null); }
    this._sen = setTimeout(() => this.guardaSentinella(), 60000);
  }

  // ---- MOVIMENTI (solo amministratore; lo decide il servizio) ----
  async movimenti(giorni) {
    const qui = this.pannello;
    let j = {}, errore = "";
    try {
      const r = await api("api/movimenti?giorni=" + giorni);
      if (r.status === 401) { this.logout(); return; }
      j = await r.json();
      if (!r.ok) errore = j.error || "Non riuscito.";
    } catch { errore = IRRAGGIUNGIBILE; }
    if (!qui || qui !== this.pannello) return;
    const p = this.pannello, barra = el("div", "barra");
    [7, 30, 90].forEach(n => { const b = bott(n + " giorni", n === giorni ? "ok" : "", () => this.movimenti(n)); b.setAttribute("aria-pressed", String(n === giorni)); barra.append(b); });
    barra.append(bott("Aggiorna", "", () => this.movimenti(giorni)));
    p.replaceChildren(el("h2", "", "Movimenti"), el("p", "nota", "Solo luogo e ora, anche a sentinella spenta. Non si sa chi o che cosa fosse. Li vedi soltanto tu."), barra);
    if (errore || !j.giorni) { const e = el("div", "err", errore || "Non riuscito."); e.setAttribute("role", "alert"); p.append(e); return; }
    const oggi = new Date();
    j.giorni.forEach((g, k) => {
      const d = new Date(g.giorno + "T12:00:00"), nome = d.toLocaleDateString("it-IT", { weekday: "long", day: "numeric", month: "long" });
      p.append(el("h3", "", d.toDateString() === oggi.toDateString() ? "Oggi, " + nome : nome[0].toUpperCase() + nome.slice(1)));
      const fermi = [], ignoti = [];
      g.voci.forEach(v => {
        const n = v.nome[0].toUpperCase() + v.nome.slice(1);
        if (!v.ore) ignoti.push(v.nome);
        else if (!v.ore.length) fermi.push(v.nome);
        else p.append(el("p", "", `${n} (${v.ore.length}): ${v.ore.join(", ")}`));
      });
      if (fermi.length) p.append(el("p", "nota", "Niente registrato: " + fermi.join(", ") + "."));
      if (ignoti.length) p.append(el("p", "nota", "Ancora nessun dato: " + ignoti.join(", ") + "."));
      if (g.scoperti >= 5) p.append(el("p", "nota", `Per ${g.scoperti} minuti i sensori non arrivavano: può mancare qualcosa.`));
      if (g.recuperato) p.append(el("p", "nota", "Recuperati in parte dalla memoria di Home Assistant: può mancare qualcosa."));
    });
    p.append(el("p", "nota", `Dopo ${j.conservati} giorni si cancellano da soli.`));
  }

  // ---- UTENTI E PIN (solo amministratore; lo decide il servizio, non questa pagina) ----
  async utenti(corpo) {
    const qui = this.pannello;
    try {
      const r = await api("api/utenti", corpo ? { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) } : {});
      if (r.status === 401) { this.logout(); return; }
      const j = await r.json();
      if (!r.ok) return j.error || "Non riuscito.";
      if (qui && qui === this.pannello) this.disegnaUtenti(j, corpo ? "Fatto." : "");
    } catch {
      if (!corpo && qui && qui === this.pannello) qui.replaceChildren(el("h2", "", "Utenti e PIN"), el("div", "err", IRRAGGIUNGIBILE));
      return IRRAGGIUNGIBILE;
    }
  }

  disegnaUtenti(j, esito) {
    const TIPI = { admin: "Amministratore", adult: "Adulto", limited: "Ragazzo", guest: "Ospite" };
    const p = this.pannello; const su = p.scrollTop;
    const campo = (nome, extra) => { const l = el("label", "campo", nome); const i = el("input");
      Object.assign(i, { autocomplete: "off" }, extra); l.append(i); return [l, i]; };
    const campoPin = nome => campo(nome, { type: "password", inputMode: "numeric", maxLength: 8, autocomplete: "new-password" });
    const tipi = ora => { const l = el("label", "campo", "Tipo"); const s = el("select");
      for (const [k, v] of Object.entries(TIPI)) { const o = el("option", "", v); o.value = k; o.selected = k === ora; s.append(o); }
      l.append(s); return [l, s]; };
    // ogni modifica chiede di nuovo il PIN dell'amministratore
    const modulo = (dove, spiega, campi, ok, dati, rosso) => {
      const f = el("form", "modulo"); const [lm, mio] = campoPin("Il tuo PIN, per confermare");
      const err = el("div", "err"); err.setAttribute("role", "alert");
      const vai = el("button", "rbtn " + (rosso ? "no" : "ok"), ok); vai.type = "submit";
      const az = el("div", "azioni"); az.append(vai, bott("Annulla", "", () => this.disegnaUtenti(j, "")));
      if (spiega) f.append(el("p", "nota", spiega));
      f.append(...campi, lm, err, az);
      f.onsubmit = async e => { e.preventDefault(); const d = dati(); if (typeof d === "string") { err.textContent = d; return; }
        vai.disabled = true; const x = await this.utenti({ ...d, mio_pin: mio.value });
        vai.disabled = false; if (x) { err.textContent = x; mio.value = ""; } };
      dove.replaceChildren(f); const primo = f.querySelector("input,select"); primo.focus();
    };
    const nuovoPin = () => { const [a, x] = campoPin("Nuovo PIN (da 4 a 8 cifre)"), [b, y] = campoPin("Ripeti il nuovo PIN");
      return [[a, b], () => x.value === y.value ? x.value : null]; };
    p.replaceChildren(el("h2", "", "Utenti e PIN"),
      el("p", "nota", "I PIN non si possono rileggere, solo cambiare. Le conversazioni degli altri qui non si vedono."));
    if (esito) { const e = el("p", "esito", esito); e.setAttribute("role", "status"); p.append(e); }
    const nuovo = el("div", "barra");
    nuovo.append(bott("Aggiungi utente", "ok", () => {
      const [ln, n] = campo("Nome", { maxLength: 24 }), [lt, t] = tipi("adult"), [lp, pin] = nuovoPin();
      modulo(nuovo, "", [ln, lt, ...lp], "Aggiungi", () => pin() === null ? "I due PIN non coincidono."
        : { azione: "aggiungi", display: n.value, level: t.value, pin: pin() });
    }));
    p.append(nuovo);
    const scheda = u => {
      const s = el("article", "ricordo"); s.dataset.k = u.key;
      s.append(el("p", "fatto forte", u.display + (u.key === j.io ? " (tu)" : "")));
      const d = u.dispositivi.map(x => x.nome + ", usato il " + new Date(x.visto * 1000).toLocaleDateString("it-IT", { day: "numeric", month: "long" }));
      s.append(el("p", "nota", TIPI[u.level] + (u.attivo ? "" : ", disattivato")));
      if (d.length) s.append(el("p", "nota", "Dispositivi collegati: " + d.join("; ")));
      const az = el("div", "azioni"); const k = u.key;
      const semplice = (txt, azione, spiega, rosso) => bott(txt, rosso ? "no" : "", () => modulo(az, spiega, [], txt, () => ({ azione, key: k }), rosso));
      if (!u.attivo) az.append(semplice("Riattiva", "riattiva", "Potrà entrare di nuovo con il suo PIN."));
      else {
        az.append(bott("Cambia PIN", "", () => { const [c, pin] = nuovoPin();
          modulo(az, "I suoi dispositivi dovranno rientrare con il nuovo PIN" + (k === j.io ? ", tranne questo." : "."), c, "Cambia PIN",
            () => pin() === null ? "I due PIN non coincidono." : { azione: "pin", key: k, pin: pin() }); }),
          bott("Modifica nome", "", () => { const [l, n] = campo("Nome", { maxLength: 24, value: u.display });
            modulo(az, "", [l], "Salva", () => ({ azione: "nome", key: k, display: n.value })); }));
        if (k !== j.io) az.append(bott("Cambia tipo", "", () => { const [l, t] = tipi(u.level);
          modulo(az, "Un ospite non ha ricordi e non resta collegato. Un amministratore può gestire tutti gli utenti.", [l], "Salva",
            () => ({ azione: "livello", key: k, level: t.value })); }));
        if (d.length) az.append(semplice(k === j.io ? "Scollega gli altri dispositivi" : "Scollega dispositivi", "scollega", "Servirà di nuovo il PIN."));
        if (k !== j.io) az.append(semplice("Disattiva", "disattiva", "Non potrà più entrare. Conversazioni e ricordi restano in archivio e puoi riattivarlo.", true));
      }
      s.append(az); return s;
    };
    p.append(el("h3", "", "Attivi")); j.utenti.filter(u => u.attivo).forEach(u => p.append(scheda(u)));
    const spenti = j.utenti.filter(u => !u.attivo);
    if (spenti.length) { p.append(el("h3", "", "Disattivati")); spenti.forEach(u => p.append(scheda(u))); }
    p.scrollTop = su;
  }

  // ---- LOGIN ----
  async showLogin() {
    this.view.innerHTML = `
      <section class="login">
        <h1>Ciao</h1>
        <p>Scegli il profilo ed entra</p>
        <div class="profiles" id="profs"></div>
        <div class="pin"><input id="pin" inputmode="numeric" maxlength="8" placeholder="PIN" type="password"></div>
        <label class="ricordami" id="ricLab"><input type="checkbox" id="ricordami"> Resta collegato su questo dispositivo</label>
        <button class="btn" id="enter" style="width:auto;border-radius:14px;height:46px;padding:0 22px;margin:auto">Entra</button>
        <div class="err" id="err"></div>
      </section>`;
    try {
      const j = await (await fetch("api/profiles")).json();
      this.profiles = j.profiles || [];
    } catch { this.profiles = []; this.view.querySelector("#err").textContent = IRRAGGIUNGIBILE; }
    const box = this.view.querySelector("#profs");
    box.replaceChildren(...this.profiles.map(p => { const b = el("button", "pbtn", p.display); b.dataset.k = p.key; return b; }));
    box.querySelectorAll(".pbtn").forEach(b => b.onclick = () => {
      this.sel = b.dataset.k;
      box.querySelectorAll(".pbtn").forEach(x => x.setAttribute("aria-pressed", x === b));
    });
    const doLogin = () => this.login();
    this.view.querySelector("#enter").onclick = doLogin;
    this.view.querySelector("#pin").addEventListener("keydown", e => { if (e.key === "Enter") doLogin(); });
  }

  async login() {
    const err = this.view.querySelector("#err");
    const pin = this.view.querySelector("#pin").value.trim();
    if (!this.sel) { err.textContent = "Seleziona un profilo."; return; }
    try {
      const r = await fetch("api/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile: this.sel, pin, ricordami: this.view.querySelector("#ricordami").checked }),
      });
      const j = await r.json();
      if (!r.ok) { err.textContent = j.error || "Accesso non riuscito."; return; }
      chiave.salva(j.token, j.ricordato);
      this.showChat();
    } catch { err.textContent = IRRAGGIUNGIBILE; }
  }

  // ---- CHAT ----
  showChat() {
    api("api/ricordi").then(r => { this.ricBtn.hidden = !r.ok; }).catch(() => {});
    api("api/movimenti?giorni=7").then(r => { this.movBtn.hidden = !r.ok; }).catch(() => {});
    this.guardaSentinella();
    this.menuBtn.hidden = false;
    this.riprendi();
    this.view.innerHTML = `
      <div class="chat" id="chat"><div class="empty" id="empty">Scrivi a Euri per iniziare.</div></div>
      <form class="composer" id="composer">
        <textarea id="input" rows="1" placeholder="Messaggio a Euri…" autocomplete="off"></textarea>
        <button class="btn mic" id="mic" type="button" title="Parla" aria-label="Parla" hidden><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path fill="currentColor" d="M12 15a3.5 3.5 0 0 0 3.5-3.5v-5a3.5 3.5 0 0 0-7 0v5A3.5 3.5 0 0 0 12 15Zm6.5-3.5a1 1 0 0 0-2 0 4.5 4.5 0 0 1-9 0 1 1 0 0 0-2 0 6.5 6.5 0 0 0 5.5 6.4V21a1 1 0 0 0 2 0v-3.1a6.5 6.5 0 0 0 5.5-6.4Z"/></svg></button>
        <button class="btn" id="send" type="submit" title="Invia">➤</button>
      </form>
      <p class="voce" id="voceStato" role="status"></p>`;
    this.chat = this.view.querySelector("#chat");
    this.input = this.view.querySelector("#input");
    this.sendBtn = this.view.querySelector("#send");
    this.micBtn = this.view.querySelector("#mic"); this.voceStato = this.view.querySelector("#voceStato");
    if (this.voce) this.voce.zittisci();
    this.voce = new Voce(api, s => this.mostraVoce(s)); this.voce.scaduto = () => this.finisciVoce();
    this.micBtn.onclick = () => this.parla();
    this.input.addEventListener("input", () => {
      this.input.style.height = "auto";
      this.input.style.height = Math.min(this.input.scrollHeight, 140) + "px";
    });
    this.input.addEventListener("keydown", e => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); this.onSubmit(); }
    });
    this.view.querySelector("#composer").addEventListener("submit", e => { e.preventDefault(); this.onSubmit(); });
  }

  // riaprendo l'app si ritrova il filo, invece di una pagina vuota
  async riprendi() {
    const chat = () => this.chat;
    try {
      const r = await api("api/storia");
      if (r.status === 401) { this.logout(); return; }
      if (!r.ok) return;
      const j = await r.json();
      this.querySelector("#who").textContent = j.display;
      this.uteBtn.hidden = j.level !== "admin";
      this.cfgBtn.hidden = !j.configura;
      this.telBtn.hidden = !(j.voce && !isSecureContext);
      this.micBtn.hidden = !(j.voce && navigator.mediaDevices && window.MediaRecorder);     // senza HTTPS il browser non da' il microfono
      if (chat() && chat().querySelector("#empty")) for (const m of j.messaggi) this.addMsg(m.role, m.content);
    } catch { const v = chat() && chat().querySelector("#empty"); if (v) v.textContent = IRRAGGIUNGIBILE; }
  }

  addMsg(role, text) {
    const empty = this.chat.querySelector("#empty");
    if (empty) empty.remove();
    const el = document.createElement("div");
    el.className = "msg " + (role === "user" ? "me" : "euri");
    el.textContent = text;
    this.chat.appendChild(el);
    this.chat.scrollTop = this.chat.scrollHeight;
    return el;
  }

  // ---- VOCE : un tocco per parlare, uno per finire; toccando mentre Euri parla, tace e ascolta
  mostraVoce(s) {
    if (!this.micBtn) return;
    this.micBtn.classList.toggle("va", s === "ascolta"); this.micBtn.disabled = s === "prepara" || s === "capisce";
    this.micBtn.title = s === "ascolta" ? "Ho finito" : s === "parla" ? "Interrompi e parla" : "Parla"; this.micBtn.setAttribute("aria-label", this.micBtn.title);
    this.voceStato.textContent = { prepara: "Un momento…", ascolta: "Ti ascolto. Tocca di nuovo quando hai finito.", capisce: "Sto capendo…",
      parla: "Euri sta parlando." + (this.voce && this.voce.attesa ? ` Ha iniziato dopo ${this.voce.attesa.toFixed(1).replace(".", ",")} secondi.` : "") }[s] || "";
    this.setStreaming(this.streaming);
  }
  async parla() {
    if (this.voce.stato === "ascolta") { this.finisciVoce(); return; }
    try {
      if (this.voce.parla || this.streaming) await this.stop();
      await this.voce.ascolta();
    } catch (e) { this.voceStato.textContent = e.message; }
  }
  async finisciVoce() {
    try {
      const testo = await this.voce.finisci();
      if (!testo) { this.voceStato.textContent = "Non ho sentito bene. Riprova."; return; }
      if (this.streaming) { this.input.value = testo; return; }
      this.addMsg("user", testo); this.voce.comincia(); await this.send(testo, true);
    } catch (e) { this.voceStato.textContent = e.message || "Non ho sentito bene. Riprova."; }
  }

  onSubmit() {
    if (this.streaming || (this.voce && this.voce.parla)) { this.stop(); return; }
    if (this.voce && this.voce.stato !== "ferma") return;
    const text = this.input.value.trim();
    if (!text) return;
    this.input.value = ""; this.input.style.height = "auto";
    this.addMsg("user", text);
    this.send(text);
  }

  setStreaming(on) {
    this.streaming = on;
    on = on || !!(this.voce && this.voce.parla);
    this.sendBtn.classList.toggle("stop", on);
    this.sendBtn.textContent = on ? "■" : "➤";
    this.sendBtn.title = on ? "Interrompi" : "Invia";
  }

  async send(text, aVoce = false) {
    const bubble = this.addMsg("euri", "");
    bubble.classList.add("streaming");
    this.setStreaming(true);
    this.controller = new AbortController();
    let acc = "";
    try {
      const res = await api("api/chat", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(aVoce ? { message: text, voce: true } : { message: text }), signal: this.controller.signal,
      });
      if (res.status === 401) { this.logout(); return; }
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const frame = buf.slice(0, i); buf = buf.slice(i + 2);
          const line = frame.split("\n").find(l => l.startsWith("data:"));
          if (!line) continue;
          const data = JSON.parse(line.slice(5).trim());
          if (data.delta) { acc += data.delta; bubble.textContent = acc; this.chat.scrollTop = this.chat.scrollHeight; }
          if (data.frase !== undefined) this.voce.frase(data.turno, data.frase);
          if (data.done) { if (data.finish === "cancel" && !acc) bubble.textContent = "(interrotto)"; }
        }
      }
    } catch (e) {
      if (e.name !== "AbortError") bubble.textContent = (acc ? acc + "\n\n" : "") + IRRAGGIUNGIBILE;
    } finally {
      bubble.classList.remove("streaming");
      if (!bubble.textContent) bubble.textContent = "(interrotto)";
      if (aVoce) this.voce.scritta();
      this.setStreaming(false);
      this.controller = null;
    }
  }

  async stop() {
    // interruzione effettiva: ferma il motore lato servizio (anche in prefill) e annulla il fetch
    const detto = this.voce ? this.voce.zittisci() : null;                // prima il silenzio
    if (this.streaming) { try { await api("api/chat/stop", { method: "POST" }); } catch {} }
    await detto;
    if (this.controller) this.controller.abort();
  }

  logout() {
    if (this.voce) { this.voce.annulla(); this.voce.zittisci(); }
    chiave.togli();
    this.chiudiPannello(); this.apriMenu(false);
    this.cfgBtn.hidden = this.telBtn.hidden = this.ricBtn.hidden = this.uteBtn.hidden = this.menuBtn.hidden = true;
    clearTimeout(this._sen); this.senBtn.hidden = this.guardia.hidden = true;
    this.querySelector("#who").textContent = "Home"; this.sel = null;
    this.showLogin();
  }
}
customElements.define("euri-app", EuriApp);
