// Controlla se questo dispositivo si fida gia' dell'indirizzo sicuro di Euri: se una sua immagine si carica da li', e' pronto.
const $ = id => document.getElementById(id);
const mac = /Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints < 2;      // l'iPad si presenta come un Mac, ma ha il tocco
$(/Android/i.test(navigator.userAgent) ? "android" : mac ? "mac" : "iphone").open = true;
let porta = null, pronto = false;
const carica = u => new Promise(ok => { const i = new Image(); const t = setTimeout(() => ok(false), 6000);
  i.onload = () => { clearTimeout(t); ok(true); }; i.onerror = () => { clearTimeout(t); ok(false); }; i.src = u; });
async function controlla() {
  if (pronto) return;
  const e = $("esito");
  try { porta = (await (await fetch("api/sicuro")).json()).porta; }
  catch { e.textContent = "Non raggiungo Euri. Controlla di essere sul Wi-Fi di casa."; return; }
  if (!porta) { e.textContent = "L'indirizzo sicuro non è attivo su questa Euri."; return; }
  const u = `https://${location.hostname}:${porta}/`;
  pronto = await carica(u + "icone/euri-192.png?" + Date.now());
  if (!pronto) { e.textContent = "Questo dispositivo non è ancora pronto: segui i passaggi qui sotto."; return; }
  const a = document.createElement("a"); a.className = "vai"; a.href = u; a.textContent = "Apri Euri con la voce";
  const p = document.createElement("p"); p.textContent = "Questo dispositivo è pronto."; p.style.marginTop = "0";
  e.replaceChildren(p, a); $("passi").hidden = true;
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) controlla(); });
window.addEventListener("pageshow", controlla);
