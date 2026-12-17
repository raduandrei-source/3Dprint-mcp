# 3Dprint mcp: imprimare 3D cu Claude

Ghidul (engleză, cu variantă în română): https://raduandrei-source.github.io/3Dprint-mcp/ · sursa în `docs/` (engleza în `index.html`, româna în `ro/index.html`, stilul și scriptul comune în `ghid.css`, `ghid.js`, `tema.js`).

MCP local (Python) pentru Bambu Lab H2D și Zortrax M300:

- **verifica_model**: unități, model închis, normale, dacă încape, grosimea pereților față de linie.
- **orienteaza**: caută orientarea cu cele mai puține suporturi și scrie STL-uri rotite plus o imagine (roșu = suport, verde = placă, albastru = fețe protejate). Ține cont de fețele care trebuie să iasă curate, de direcția de încărcare și de stabilitatea pe placă. Adaugă ca variantă și auto-orientarea din OrcaSlicer și, la cerere, le feliază pe toate ca să compare timpul și gramele reale.
- **taie_model**: taie cu un plan și închide tăieturile.
- **profile_orca**, **feliaza**, **compara_setari**: felierea pentru H2D în OrcaSlicer 2.5.4, cu orice profil Bambu și orice setare suprascrisă. Scrie un `.gcode.3mf` gata de trimis.
- **deschide_in_orca**: aceleași modele și setări, ca proiect OrcaSlicer nefeliat (`…_proiect.3mf`), deschis în fereastra OrcaSlicer pe profilurile Bambu, cu setările schimbate marcate.
- **imprimanta_stare / _fisiere / _trimite_fisier / _porneste / _comanda**: H2D prin rețeaua locală (MQTT + FTPS).

- **stickuri_usb / copiaza_pe_stick / scoate_stick**: pentru lucrul fără rețea. Copiază fișierul feliat în rădăcina stickului, verifică copia (SHA-256; la 3MF și că arhiva e întreagă și feliată), refuză să suprascrie fără acord, avertizează la NTFS sau la stick lent și îl poate scoate în siguranță. Printarea o pornești din meniul de fișiere al imprimantei.

Fișierele rezultate se scriu lângă model, în folderul `print\`.

## Zortrax M300

Z-SUITE nu are linie de comandă, deci aici doar se pregătește modelul: `verifica_model` și `orienteaza` cu `imprimanta_cheie: "m300"`. STL-ul rotit se deschide în Z-SUITE, care păstrează orientarea.

## Profilurile OrcaSlicer

OrcaSlicer 2.5 ține profilurile în pachete `.opc` binare. Din linia de comandă, un profil de sistem numit doar prin nume primește valori generice: placă de 200×200 și G-code de pornire generic, nu cel de H2D. De aceea MCP-ul citește profilurile JSON originale din `profile\_sursa`, luate din depozitul OrcaSlicer (eticheta v2.5.4), și îi dă slicerului profiluri complete. Când actualizezi OrcaSlicer, rulează din nou `instaleaza.ps1`: citește versiunea instalată și aduce profilurile ei. De mână, cu eticheta versiunii noi în locul lui `v2.5.4`:

```powershell
git -C "profile\_sursa" fetch --depth 1 origin tag v2.5.4; git -C "profile\_sursa" checkout v2.5.4
```

Placa implicită e `Textured PEI Plate` (în `config.json`, `imprimante.h2d.orca.placa`). Cu `Cool Plate`, PETG-ul e refuzat de slicer.

## Legătura cu imprimanta H2D

0. **Un stick USB în imprimantă** (nu vine în cutie): USB 2.0 sau mai nou, scriere peste 10 MB/s, FAT32 sau exFAT, unul singur, fără hub. Fără el, după FAQ-ul Bambu pentru H2D, printarea nu poate fi pornită prin LAN și fișierele nu pot fi trimise la imprimantă.
1. Pe imprimantă: Setări → Rețea → **LAN Mode** activat, apoi **Developer Mode** activat. Fără Developer Mode merge doar citirea stării, iar pornirea, pauza și oprirea sunt refuzate de firmware. În Developer Mode, imprimanta nu mai merge prin cloud și nici din aplicația Bambu Handy.
2. Treci în `config.json`, la `bambu`, IP-ul, numărul de serie și codul de acces (Access Code) de pe ecranul imprimantei.
3. Dacă pornirea nu găsește fișierul, schimbă `prefix_url` din `file:///sdcard/` în `ftp:///`.

Partea de imprimantă e scrisă după protocolul cunoscut al imprimantelor Bambu (LAN), dar **nu a fost încă încercată pe H2D-ul tău**. Prima pornire se face cu tine de față.

## Instalare

Pe Windows, într-un PowerShell. Comanda instalează ce lipsește (Git, Python 3.11, OrcaSlicer 2.5.4, Claude Code, prin winget), descarcă MCP-ul în `%USERPROFILE%\3Dprint-mcp`, îi face mediul Python, aduce profilurile Bambu potrivite versiunii OrcaSlicer, îl înregistrează la Claude Code ca `print` și rulează proba:

```powershell
irm https://raw.githubusercontent.com/raduandrei-source/3Dprint-mcp/main/instaleaza.ps1 | iex
```

În alt folder:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/raduandrei-source/3Dprint-mcp/main/instaleaza.ps1))) -Folder "D:\3Dprint-mcp"
```

Din depozitul deja descărcat: `powershell -ExecutionPolicy Bypass -File instaleaza.ps1`. Opțiuni: `-FaraProba` (sare peste probă), `-FaraClaude` (nu instalează și nu înregistrează Claude Code). Scriptul se poate rula din nou oricând; după o actualizare a OrcaSlicer aduce profilurile versiunii noi.

La prima rulare, `config.json` se creează din `config.exemplu.json`. Nu intră în git, pentru că ține codul de acces al imprimantei.

Proba de capăt la capăt: `.venv\Scripts\python.exe teste\proba.py`. Construiește o arcadă de test și trece prin toate uneltele, mai puțin imprimanta.
