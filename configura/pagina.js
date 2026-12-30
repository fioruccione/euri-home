// Pagina di configurazione. Ogni testo entra come testo, mai come HTML.
// Da sola si entra col codice mostrato all'avvio; dentro Euri (/configura/) vale la sessione dell'amministratore, con il suo PIN per cio' che cambia Euri.
const DENTRO = location.pathname.startsWith("/configura/");
const codice = DENTRO ? localStorage.getItem("euri_token") || sessionStorage.getItem("euri_token") || "" : location.hash.slice(1), qui = document.getElementById("qui"), segno = document.getElementById("salvato");
const PASSI = [["collegamento", "Collegamento"], ["persone", "Persone"], ["stanze", "Stanze"], ["dispositivi", "Dispositivi"], ["riepilogo", "Riepilogo"]];
const TIPI = {light: "luce", switch: "interruttore", climate: "termostato o valvola", camera: "telecamera", media_player: "audio o video", cover: "tapparella o portone", lock: "serratura", vacuum: "aspirapolvere", siren: "sirena", alarm_control_panel: "allarme",
  temperature: "temperatura", humidity: "umidità", power: "potenza", energy: "energia", motion: "movimento", door: "apertura", window: "apertura", doorbell: "campanello", connectivity: "collegamento", data_rate: "traffico", moisture: "acqua", smoke: "fumo", gas: "gas", illuminance: "luminosità", occupancy: "presenza", presence: "presenza"};
let S = null, attesa = null, passo = 0, timer = 0, coda = Promise.resolve(), cambi = 0, filtro = "dubbi";

const el = (tag, attr = {}, ...figli) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attr)) { if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else if (k in n && k !== "list") n[k] = v; else n.setAttribute(k, v); }
  n.append(...figli.filter(x => x !== null && x !== undefined)); return n;
};
async function chiedi(via, corpo) {
  let r;
  try { r = await fetch(via, {method: corpo ? "POST" : "GET", headers: {...(DENTRO ? {Authorization: "Bearer " + codice} : {"X-Codice": codice}), "Content-Type": "application/json"}, body: corpo ? JSON.stringify(corpo) : undefined}); }
  catch { throw new Error("Il programma di configurazione non risponde."); }
  const d = await r.json(); if (!r.ok) throw new Error(d.errore || d.error); return d;
}
const pin = DENTRO ? el("input", {type: "password", inputMode: "numeric", maxLength: 8, autocomplete: "off"}) : null;
const mioPin = () => { if (!DENTRO) return {}; const p = pin.value; pin.value = ""; return {mio_pin: p}; };
const chiediPin = () => DENTRO ? el("label", {}, "Il tuo PIN, per confermare", pin) : null;
const cfg = () => S.config, nuovoId = l => { let i = 0; while (l.some(x => x.id === l[0].id[0] + i)) i++; return l[0].id[0] + i; };
// I campi a video modificano l'oggetto S.config: non si sostituisce mai mentre sono aperti. La versione ripulita dal programma aspetta il disegno successivo.
function salva() {                                     // le richieste vanno in fila: l'ultima scritta e' sempre la piu' recente
  clearTimeout(timer);
  coda = coda.catch(() => {}).then(async () => {
    const mio = cambi, d = await chiedi("api/salva", {config: cfg()});
    const {config, ...resto} = d; Object.assign(S, resto);
    if (mio === cambi) { attesa = config; segno.textContent = "Bozza salvata"; }
    menu();
  });
  coda.catch(e => { segno.textContent = "Non salvato: " + e.message; }); return coda;
}
function cambia(f) { f(); cambi++; attesa = null; segno.textContent = "Salvo…"; clearTimeout(timer); timer = setTimeout(salva, 500); }
function sostituisci(d) { S = d; attesa = null; }
const campo = (nome, valore, f, attr = {}) => el("label", {}, nome, el("input", {value: valore, maxLength: 200, autocomplete: "off", ...attr, oninput: e => cambia(() => f(e.target.value))}));
const scelta = (nome, valore, voci, f) => el("label", {}, nome, el("select", {onchange: e => f(e.target.value)}, ...voci.map(([v, t]) => el("option", {value: v, selected: v === valore}, t))));

const VISTE = {
  collegamento() {
    const url = el("input", {type: "url", value: S.collegamento?.url || "", placeholder: "http://homeassistant.local:8123"}), token = el("input", {type: "password", autocomplete: "off"}), err = el("p", {className: "errore", role: "alert"});
    const vai = el("button", {type: "submit", className: "pieno"}, S.letto ? "Leggi di nuovo" : "Collega e leggi la casa");
    const invia = async e => {
      e.preventDefault(); vai.disabled = true; vai.textContent = "Leggo…"; err.textContent = "";
      try { if (S.config) await salva(); sostituisci(await chiedi("api/collega", {url: url.value, token: token.value, ...mioPin()})); mostra(); }
      catch (x) { err.textContent = x.message; vai.disabled = false; vai.textContent = "Riprova"; }
    };
    return [el("h2", {}, "Collega Home Assistant"), el("p", {}, "Euri legge soltanto nomi, tipi e stanze degli apparecchi. Non accende e non spegne nulla."),
      el("form", {onsubmit: invia}, el("label", {}, "Indirizzo", url), el("br"), el("label", {}, S.collegamento ? "Token (lascia vuoto per usare quello già salvato)" : "Token di accesso a lunga durata", token),
        el("p", {className: "piano"}, "Si crea in Home Assistant, nel tuo profilo, alla voce Sicurezza. Resta dentro Euri e non viene più mostrato."), chiediPin(), err, el("div", {className: "azioni"}, vai)),
      S.letto && el("p", {}, `Trovati ${S.letto.apparecchi} apparecchi fra ${S.letto.elementi} elementi, il ${new Date(S.letto.quando * 1000).toLocaleString("it-IT", {dateStyle: "short", timeStyle: "short"})}.`)];
  },
  persone() {
    const c = cfg(), via = i => { cambia(() => c.persone.splice(i, 1)); mostra(); };
    return [el("h2", {}, "Chi vive in casa"), el("p", {}, "Queste informazioni le vedrà tutta la famiglia: scrivi solo ciò che tutti possono sapere."),
      ...c.persone.map((p, i) => el("div", {className: "riga"}, campo("Nome", p.nome, v => p.nome = v), campo("Chi è", p.ruolo, v => p.ruolo = v, {placeholder: "figlia, nonno…"}),
        el("label", {className: "spunta"}, el("input", {type: "checkbox", checked: p.vive_qui, onchange: e => cambia(() => p.vive_qui = e.target.checked)}), "Vive qui"),
        el("label", {className: "spunta"}, el("input", {type: "checkbox", checked: p.telefono, onchange: e => cambia(() => p.telefono = e.target.checked)}), "Il telefono dice se è in casa"), el("button", {type: "button", className: "lieve", onclick: () => via(i), "aria-label": "Togli " + p.nome}, "Togli"))),
      el("div", {className: "azioni"}, el("button", {type: "button", onclick: () => { cambia(() => c.persone.push({nome: "", ruolo: "", vive_qui: true, telefono: false})); mostra(); [...qui.querySelectorAll(".riga")].pop().querySelector("input").focus(); }}, "Aggiungi una persona")),
      el("div", {className: "riga"}, campo("Animali", c.animali, v => c.animali = v), campo("Località (facoltativa)", c.localita, v => c.localita = v))];
  },
  stanze() {
    const c = cfg(), piani = [["", "Da scegliere"], ...c.piani.map(p => [p.id, p.nome])];
    const unisci = (s, id) => { const a = c.stanze.find(x => x.id === id); cambia(() => { a.altri_nomi.push(s.nome, ...s.altri_nomi); a.aree_unite.push(...[s.area, ...s.aree_unite].filter(Boolean));
      for (const d of Object.values(c.dispositivi)) if (d.stanza === s.id) d.stanza = id; c.stanze.splice(c.stanze.indexOf(s), 1); }); mostra(); };
    const togli = s => { cambia(() => { c.stanze.splice(c.stanze.indexOf(s), 1); for (const d of Object.values(c.dispositivi)) if (d.stanza === s.id) { d.stanza = ""; d.origine = ""; } }); mostra(); };
    return [el("h2", {}, "Piani e stanze"), el("p", {}, "Conta anche garage, cantina ed esterno. Quello che decidi resta qui: in Home Assistant non cambia nulla. Se due nomi indicano la stessa stanza, uniscili: Euri li riconoscerà entrambi."), el("h3", {}, "Piani"),
      ...c.piani.map((p, i) => el("div", {className: "riga"}, campo("Nome del piano", p.nome, v => p.nome = v), el("button", {type: "button", className: "lieve", "aria-label": "Togli " + p.nome, onclick: () => { cambia(() => { c.piani.splice(i, 1); c.stanze.forEach(s => { if (s.piano === p.id) s.piano = ""; }); }); mostra(); }}, "Togli"))),
      el("div", {className: "azioni"}, ...["Piano terra", "Primo piano", "Seminterrato", "Fuori"].filter(n => !c.piani.some(p => p.nome === n)).concat("").map(n => el("button", {type: "button", onclick: () => {
        cambia(() => c.piani.push({id: c.piani.length ? nuovoId(c.piani) : "p0", nome: n || "Altro piano"})); mostra(); }}, "+ " + (n || "Altro")))),
      el("h3", {}, "Stanze"),
      ...c.stanze.map(s => el("div", {className: "riga"}, campo("Nome", s.nome, v => s.nome = v), scelta("Piano", s.piano, piani, v => cambia(() => s.piano = v)),
        campo("Chiamata anche", s.altri_nomi.join(", "), v => s.altri_nomi = v.split(",").map(x => x.trim()).filter(Boolean)),
        scelta("È la stessa di", "", [["", "Nessun'altra"], ...c.stanze.filter(x => x !== s).map(x => [x.id, x.nome])], v => v && unisci(s, v)), el("button", {type: "button", className: "lieve", "aria-label": "Togli " + s.nome, onclick: () => togli(s)}, "Togli"))),
      el("div", {className: "azioni"}, el("button", {type: "button", onclick: () => { cambia(() => c.stanze.push({id: c.stanze.length ? nuovoId(c.stanze) : "s0", nome: "", piano: "", altri_nomi: [], aree_unite: [], area: null})); mostra(); [...qui.querySelectorAll(".riga")].pop().querySelector("input").focus(); }}, "Aggiungi una stanza"))];
  },
  dispositivi() {
    const c = cfg(), voci = [["", "Da scegliere"], ...c.stanze.map(s => [s.id, s.nome]), ["casa", "Tutta la casa"], ["altrove", "Non è in questa casa"], ["ignora", "Non serve a Euri"]];
    const tutti = Object.values(c.dispositivi).sort((a, b) => a.nome.localeCompare(b.nome, "it")), di = d => !d.stanza || !d.trovato ? "dubbi" : d.origine === "persona" ? "confermati" : "proposti";
    const n = k => tutti.filter(d => di(d) === k).length, mostrati = tutti.filter(d => di(d) === filtro);
    const stato = d => !d.trovato ? "Non risulta più in Home Assistant" : !d.stanza ? (d.contrasto.length ? "Indizi: " + d.contrasto.map(x => c.stanze.find(s => s.id === x)?.nome).join(" oppure ") : "Nessun indizio") : d.origine === "persona" ? "Deciso da te" : d.origine === "nome" ? "Proposta dal nome" : "Proposta da Home Assistant";
    const riga = d => { const r = el("div", {className: "riga " + (di(d) === "dubbi" ? "dubbio" : di(d) === "confermati" ? "confermato" : "")}), st = el("small", {className: "stato"}, stato(d));
      r.append(el("div", {className: "nome"}, d.nome_ha, el("small", {}, d.tipi.map(t => TIPI[t] || t).filter((x, i, l) => l.indexOf(x) === i).join(", ")), st),
        scelta("Dove si trova", d.stanza, voci, v => { cambia(() => { d.stanza = v; d.origine = v ? "persona" : ""; }); st.textContent = stato(d); r.className = "riga " + (v ? "confermato" : "dubbio"); }),
        campo("Nome per Euri", d.nome, v => d.nome = v), campo("Nota", d.nota, v => d.nota = v)); return r; };
    return [el("h2", {}, "Dispositivi"), el("p", {}, "Decidi prima quelli senza una stanza. Per gli altri c'è già una proposta: controllala e correggi se serve."),
      el("div", {className: "azioni", role: "group", "aria-label": "Quali mostrare"}, ...[["dubbi", "Da decidere"], ["proposti", "Proposti"], ["confermati", "Confermati"]].map(([k, t]) => el("button", {type: "button", className: k === filtro ? "pieno" : "", "aria-pressed": String(k === filtro), onclick: () => { filtro = k; mostra(); }}, `${t} (${n(k)})`))),
      ...mostrati.map(riga), !mostrati.length && el("p", {}, "Qui non c'è nulla."),
      filtro === "proposti" && mostrati.length && el("div", {className: "azioni"}, el("button", {type: "button", onclick: () => { cambia(() => mostrati.forEach(d => { d.origine = "persona"; })); filtro = "confermati"; mostra(); }}, "Le proposte sono tutte giuste"))];
  },
  riepilogo() {
    const c = cfg(), err = el("p", {className: "errore", role: "alert"}), prop = Object.values(c.dispositivi).filter(d => d.stanza && d.origine !== "persona").length;
    const ok = el("button", {type: "button", className: "pieno", onclick: async () => { ok.disabled = true; try { await salva(); sostituisci(await chiedi("api/approva", {config: cfg(), ...mioPin()})); mostra(); } catch (e) { err.textContent = e.message; ok.disabled = false; } }}, "Approva questa carta");
    return [el("h2", {}, "Ecco che cosa saprà Euri"),
      S.dubbi.length > 0 && el("h3", {}, S.dubbi.length === 1 ? "Resta una domanda" : `Restano ${S.dubbi.length} domande`), S.dubbi.length > 0 && el("p", {}, "Puoi approvare anche così: Euri saprà che questi punti non sono noti."),
      S.dubbi.length > 0 && el("ul", {className: "dubbi"}, ...["stanze", "dispositivi"].flatMap(k => { const l = S.dubbi.filter(d => d.passo === k), apri = () => { filtro = "dubbi"; vai(PASSI.findIndex(p => p[0] === k)); };
        return (l.length > 4 ? [{testo: k === "stanze" ? `${l.length} stanze senza piano` : `${l.length} dispositivi da sistemare`}] : l).map(d => el("li", {}, el("button", {type: "button", onclick: apri}, d.testo))); })),
      prop > 0 && el("p", {}, `${prop} posizioni sono proposte che non hai ancora controllato: approvando la carta le confermi.`),
      el("h3", {}, "Altre cose da sapere"), ...c.note.map((t, i) => el("div", {className: "riga"}, campo("Nota", t, v => c.note[i] = v, {maxLength: 300}), el("button", {type: "button", className: "lieve", onclick: () => { cambia(() => c.note.splice(i, 1)); mostra(); }}, "Togli"))),
      el("div", {className: "azioni"}, el("button", {type: "button", onclick: () => { cambia(() => c.note.push("")); mostra(); }}, "Aggiungi una nota")),
      el("h3", {}, "La carta"), el("pre", {}, S.carta), DENTRO && el("p", {}, "Approvandola, Euri la usa da subito con tutta la famiglia."), chiediPin(), err,
      el("p", {className: "piano"}, S.approvata && !S.in_uso_coerente ? "Il file della carta non corrisponde a quella approvata: approvala di nuovo." : S.uguale ? "Approvata il " + new Date(S.approvata * 1000).toLocaleString("it-IT", {dateStyle: "short", timeStyle: "short"}) + "." : S.approvata ? "Hai fatto modifiche dopo l'ultima approvazione." : "Non ancora approvata."),
      el("div", {className: "azioni"}, ok)];
  }
};
function menu() {
  const nav = document.getElementById("passi"), dov = nav.scrollLeft; nav.replaceChildren(...PASSI.map(([k, t], i) => { const n = S?.dubbi.filter(d => d.passo === k).length; return el("button", {type: "button", disabled: i > 0 && !S?.config, ...(i === passo ? {"aria-current": "step"} : {}), onclick: () => vai(i)}, n ? `${t} · ${n}` : t); }));
  nav.scrollLeft = dov; const a = nav.querySelector("[aria-current]"); if (a && (a.offsetLeft < nav.scrollLeft || a.offsetLeft + a.offsetWidth > nav.scrollLeft + nav.clientWidth + nav.offsetLeft)) nav.scrollLeft = a.offsetLeft - nav.offsetLeft - 40;
}
function mostra() {
  if (attesa) { S.config = attesa; attesa = null; }
  menu(); qui.replaceChildren(...VISTE[PASSI[passo][0]]().filter(Boolean));
  document.getElementById("indietro").disabled = passo === 0; const a = document.getElementById("avanti"); a.hidden = passo === PASSI.length - 1; a.disabled = !S.config;
}
async function vai(i) { if (S.config && passo) try { await salva(); } catch { return; } passo = i; mostra(); scrollTo(0, 0); qui.focus(); }
if (DENTRO) document.querySelector("header h1").replaceChildren(el("a", {href: "../", className: "torna"}, "‹ Euri"), " Configura la casa");
document.getElementById("indietro").onclick = () => vai(passo - 1); document.getElementById("avanti").onclick = () => vai(passo + 1);
chiedi("api/stato").then(d => { S = d; passo = S.config ? 1 : 0; mostra(); }).catch(e => { qui.replaceChildren(el("p", {className: "errore", role: "alert"}, e.message)); document.querySelector("footer").hidden = true; });
