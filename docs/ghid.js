{
  const RO = document.documentElement.lang === "ro";
  let TOOLS, BARS, L;
  if (RO) {
    TOOLS = [
      ["verifica_model", "Unități, model închis, normale, corpuri separate, dacă încape, grosimea pereților."],
      ["orienteaza", "Orientările cu cele mai puține suporturi, STL-uri rotite, imagine; opțional feliate."],
      ["taie_model", "Taie cu un plan și închide tăieturile: două STL-uri."],
      ["profile_orca", "Numele exacte ale profilurilor Bambu (imprimantă, proces, filament)."],
      ["feliaza", "Feliere pentru H2D în OrcaSlicer: .gcode.3mf, timp, straturi, grame."],
      ["compara_setari", "Același model cu mai multe seturi de setări, pus alături."],
      ["deschide_in_orca", "Proiect nefeliat cu exact aceleași setări, deschis în fereastra OrcaSlicer."],
      ["stickuri_usb", "Stickurile conectate, sistemul de fișiere, spațiul liber."],
      ["copiaza_pe_stick", "Copiere verificată (SHA-256) pe stick; opțional îl scoate."],
      ["scoate_stick", "Scoatere în siguranță din Windows."],
      ["imprimanta_stare", "Starea H2D: progres, timp rămas, temperaturi, erori, AMS."],
      ["imprimanta_fisiere", "Fișierele de pe stocarea imprimantei (prin FTPS)."],
      ["imprimanta_trimite_fisier", "Urcă .gcode.3mf-ul pe imprimantă, fără să pornească."],
      ["imprimanta_porneste", "Pornește printarea; numai după confirmarea ta."],
      ["imprimanta_comanda", "Pauză, reluare sau oprire; numai după confirmarea ta."]
    ];
    BARS = [["Varianta 1", 50.4, "50 min · 26,6 g"], ["Varianta 2", 59.4, "59 min · 28,0 g"],
                  ["Varianta 3", 63.9, "1 h 04 · 29,9 g"], ["OrcaSlicer auto", 81.1, "1 h 21 · 35,8 g"]];
    L = { toLight: "Treci la tema luminoasă", toDark: "Treci la tema întunecată", light: "Temă luminoasă", dark: "Temă întunecată",
                none: q => "Nimic pentru „" + q + "”.", one: " rezultat", many: " rezultate" };
  } else {
    TOOLS = [
      ["verifica_model", "Units, closed mesh, normals, separate bodies, whether it fits, wall thickness."],
      ["orienteaza", "The orientations with the least support, rotated STLs, a picture; optionally sliced."],
      ["taie_model", "Cuts with a plane and closes the cuts: two STLs."],
      ["profile_orca", "The exact names of the Bambu profiles (printer, process, filament)."],
      ["feliaza", "Slicing for the H2D in OrcaSlicer: .gcode.3mf, time, layers, grams."],
      ["compara_setari", "The same model with several sets of settings, side by side."],
      ["deschide_in_orca", "An unsliced project with exactly the same settings, opened in the OrcaSlicer window."],
      ["stickuri_usb", "The connected sticks, their file system, free space."],
      ["copiaza_pe_stick", "Verified copy (SHA-256) to the stick; optionally ejects it."],
      ["scoate_stick", "Safe removal from Windows."],
      ["imprimanta_stare", "H2D status: progress, time left, temperatures, errors, AMS."],
      ["imprimanta_fisiere", "The files on the printer's storage (over FTPS)."],
      ["imprimanta_trimite_fisier", "Uploads the .gcode.3mf to the printer without starting it."],
      ["imprimanta_porneste", "Starts the print; only after your confirmation."],
      ["imprimanta_comanda", "Pause, resume or stop; only after your confirmation."]
    ];
    BARS = [["Option 1", 50.4, "50 min · 26.6 g"], ["Option 2", 59.4, "59 min · 28.0 g"],
                  ["Option 3", 63.9, "1 h 04 · 29.9 g"], ["OrcaSlicer auto", 81.1, "1 h 21 · 35.8 g"]];
    L = { toLight: "Switch to the light theme", toDark: "Switch to the dark theme", light: "Light theme", dark: "Dark theme",
                none: q => "Nothing for “" + q + "”.", one: " result", many: " results" };
  }
  const esc = s => s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  document.getElementById("tools").innerHTML = TOOLS.map(t => `<tr><td><code>${t[0]}</code></td><td>${esc(t[1])}</td></tr>`).join("");
  const mx = Math.max(...BARS.map(b => b[1]));
  document.getElementById("bars").innerHTML = BARS.map((b, i) =>
    `<div class="bar"><span>${b[0]}</span><i class="${i ? "" : "best"}" data-w="${(b[1] / mx * 100).toFixed(1)}"></i><span class="v">${b[2]}</span></div>`).join("");
  document.querySelectorAll(".bar i").forEach(i => { i.style.width = i.dataset.w + "%"; });

  const d = document.documentElement;
  const sync = () => {
    const dark = d.getAttribute("data-theme") === "dark";
    document.querySelectorAll(".theme-btn").forEach(b => { b.setAttribute("aria-label", dark ? L.toLight : L.toDark); b.title = b.getAttribute("aria-label"); });
    document.querySelectorAll(".theme-txt").forEach(s => { s.textContent = dark ? L.light : L.dark; });
  };
  document.querySelectorAll(".theme-btn").forEach(b => b.addEventListener("click", () => {
    const next = d.getAttribute("data-theme") === "dark" ? "light" : "dark";
    d.setAttribute("data-theme", next);
    try { localStorage.setItem("printmcp-docs-theme", next); } catch (e) {}
    sync();
  }));
  sync();

  /* meniul: secțiunile (h2), cu cea vizibilă evidențiată */
  const heads = [...document.querySelectorAll(".doc h2[id]")];
  const toc = document.getElementById("toc");
  toc.innerHTML = heads.map(h => `<li><a href="#${h.id}">${esc(h.textContent)}</a></li>`).join("");
  const links = [...toc.querySelectorAll("a")];
  const mark = () => {
    let cur = null;
    heads.forEach((h, i) => { if (h.getBoundingClientRect().top < 140) cur = links[i]; });
    links.forEach(a => a.classList.toggle("on", a === cur));
  };
  addEventListener("scroll", mark, { passive: true }); mark();

  /* telefon */
  const side = document.getElementById("side"), btn = document.getElementById("menuBtn"), scrim = document.getElementById("scrim");
  const open = v => { side.classList.toggle("open", v); scrim.hidden = !v; btn.setAttribute("aria-expanded", v ? "true" : "false"); };
  btn.addEventListener("click", () => open(!side.classList.contains("open")));
  scrim.addEventListener("click", () => open(false));
  side.addEventListener("click", e => { if (e.target.closest("a") && innerWidth < 900) open(false); });

  /* căutare pe secțiuni (h2 și h3) */
  const norm = s => (s || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const idx = [];
  let cur = null;
  document.querySelectorAll(".doc > *").forEach(n => {
    if (n.tagName === "H2" || n.tagName === "H3") {
      cur = { id: n.id, head: n.textContent, page: n.tagName === "H3" && cur ? (cur.top || cur.head) : n.textContent, top: n.tagName === "H2" ? n.textContent : (cur ? (cur.top || cur.head) : ""), text: "" };
      idx.push(cur);
    } else if (cur) cur.text += " " + n.textContent;
  });
  idx.forEach(e => { e.text = e.text.replace(/\s+/g, " ").trim(); e.n = { head: norm(e.head), page: norm(e.page), text: norm(e.text) }; });
  const q = document.getElementById("q"), box = document.getElementById("results"), nav = document.getElementById("nav");
  let sel = -1;
  const snippet = (text, words) => {
    const t = norm(text); let at = -1;
    words.forEach(w => { const i = t.indexOf(w); if (i >= 0 && (at < 0 || i < at)) at = i; });
    const a = Math.max(0, at - 50); let h = esc(text.slice(a, a + 150));
    words.forEach(w => { h = h.replace(new RegExp("(" + w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "ig"), "<mark>$1</mark>"); });
    return (a > 0 ? "… " : "") + h + (a + 150 < text.length ? " …" : "");
  };
  const search = () => {
    const words = norm(q.value).split(/\s+/).filter(Boolean);
    sel = -1;
    if (!words.length) { box.hidden = true; nav.hidden = false; box.innerHTML = ""; return; }
    const hits = [];
    idx.forEach(e => {
      const all = e.n.page + " " + e.n.head + " " + e.n.text; let s = 0;
      for (const w of words) {
        if (all.indexOf(w) < 0) return;
        s += (e.n.head.includes(w) ? 6 : 0) + (e.n.page.includes(w) ? 3 : 0) + Math.min(5, e.n.text.split(w).length - 1);
      }
      hits.push({ e, s });
    });
    hits.sort((a, b) => b.s - a.s);
    nav.hidden = true; box.hidden = false;
    if (!hits.length) { box.innerHTML = '<p class="r-none">' + esc(L.none(q.value)) + '</p>'; return; }
    box.innerHTML = '<p class="r-count">' + hits.length + (hits.length === 1 ? L.one : L.many) + "</p>" +
      hits.slice(0, 14).map((h, i) => `<a class="r" role="option" id="r${i}" href="#${h.e.id}"><span class="r-where">${esc(h.e.top && h.e.top !== h.e.head ? h.e.top + " › " + h.e.head : h.e.head)}</span><span class="r-snip">${snippet(h.e.text || h.e.head, words)}</span></a>`).join("");
  };
  let t0 = null;
  q.addEventListener("input", () => { clearTimeout(t0); t0 = setTimeout(search, 90); });
  q.addEventListener("keydown", ev => {
    const items = box.querySelectorAll("a.r");
    if (ev.key === "Escape") { q.value = ""; search(); q.blur(); return; }
    if (!items.length) return;
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      sel = (sel + (ev.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items.forEach((a, i) => a.classList.toggle("sel", i === sel));
      items[sel].scrollIntoView({ block: "nearest" });
    } else if (ev.key === "Enter") { ev.preventDefault(); items[sel >= 0 ? sel : 0].click(); }
  });
  box.addEventListener("click", ev => { if (ev.target.closest("a.r")) setTimeout(() => { q.value = ""; search(); }, 0); });
  document.addEventListener("keydown", ev => {
    if (ev.key === "/" && document.activeElement !== q && !/input|textarea/i.test(document.activeElement.tagName)) {
      ev.preventDefault(); if (innerWidth < 900) open(true); q.focus();
    }
  });

  const tt = document.querySelector(".totop");
  const tog = () => tt.classList.toggle("on", scrollY > 500);
  addEventListener("scroll", tog, { passive: true }); tog();
}
