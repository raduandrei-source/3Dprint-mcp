"""Legătura cu o imprimantă Bambu Lab în rețeaua locală (LAN Mode).

MQTT peste TLS pe portul 8883 (utilizator „bblp”, parola = codul de acces de pe
ecranul imprimantei) pentru stare și comenzi; FTPS implicit pe portul 990 pentru
fișiere. Pornirea, pauza și oprirea cer Developer Mode activat pe imprimantă.
"""
from __future__ import annotations

import ftplib
import json
import socket
import ssl
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt


class ConfigLipsa(RuntimeError):
    pass


def verifica_config(cfg: dict) -> dict:
    b = cfg.get("bambu") or {}
    lipsa = [k for k in ("ip", "serial", "cod_acces") if not str(b.get(k, "")).strip()]
    if lipsa:
        raise ConfigLipsa(
            "Lipsesc din config.json, la „bambu”: " + ", ".join(lipsa)
            + ". IP-ul, numărul de serie și codul de acces sunt pe ecranul imprimantei "
              "(Setări → Rețea / LAN Mode).")
    return b


def _ctx() -> ssl.SSLContext:
    # imprimanta are un certificat semnat de Bambu, nu de o autoritate publică
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


# ---------------------------------------------------------------- MQTT

class _Sesiune:
    def __init__(self, b: dict):
        self.b = b
        self.raport: dict = {}
        self.primit = threading.Event()
        self.conectat = threading.Event()
        self.eroare: str | None = None
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                             client_id=f"print-mcp-{int(time.time())}", protocol=mqtt.MQTTv311)
        self.c.username_pw_set("bblp", str(b["cod_acces"]))
        self.c.tls_set_context(_ctx())
        self.c.tls_insecure_set(True)
        self.c.on_connect = self._on_connect
        self.c.on_message = self._on_message

    def _on_connect(self, c, u, flags, rc, props=None):
        if rc == 0 or getattr(rc, "value", 1) == 0:
            c.subscribe(f"device/{self.b['serial']}/report")
            self.conectat.set()
        else:
            self.eroare = f"Conexiunea MQTT a fost refuzată ({rc}). Verifică codul de acces și LAN Mode."
            self.conectat.set()

    def _on_message(self, c, u, msg):
        try:
            d = json.loads(msg.payload.decode("utf-8", "replace"))
        except ValueError:
            return
        for k, v in d.items():
            if isinstance(v, dict) and isinstance(self.raport.get(k), dict):
                self.raport[k].update(v)
            else:
                self.raport[k] = v
        if "print" in d and ("gcode_state" in d["print"] or "mc_percent" in d["print"]):
            self.primit.set()

    def __enter__(self):
        try:
            self.c.connect(self.b["ip"], int(self.b.get("port_mqtt", 8883)), keepalive=30)
        except (OSError, socket.timeout) as e:
            raise RuntimeError(f"Nu ajung la imprimantă pe {self.b['ip']}: {e}") from e
        self.c.loop_start()
        if not self.conectat.wait(10):
            raise RuntimeError("Imprimanta nu a răspuns la conectare în 10 s.")
        if self.eroare:
            raise RuntimeError(self.eroare)
        return self

    def __exit__(self, *a):
        self.c.loop_stop()
        self.c.disconnect()

    def trimite(self, payload: dict):
        info = self.c.publish(f"device/{self.b['serial']}/request", json.dumps(payload), qos=1)
        info.wait_for_publish(5)

    def cere_tot(self, timeout: float = 8.0) -> dict:
        self.trimite({"pushing": {"sequence_id": "0", "command": "pushall"}})
        self.primit.wait(timeout)
        return self.raport


def _rezuma(r: dict) -> dict:
    p = r.get("print", {}) or {}
    chei = ["gcode_state", "mc_percent", "mc_remaining_time", "layer_num", "total_layer_num",
            "subtask_name", "gcode_file", "print_error", "nozzle_temper", "nozzle_target_temper",
            "bed_temper", "bed_target_temper", "chamber_temper", "spd_lvl", "wifi_signal",
            "print_type", "sdcard", "stg_cur"]
    o = {k: p[k] for k in chei if k in p}
    if "mc_remaining_time" in o:
        o["minute_ramase"] = o.pop("mc_remaining_time")
    if p.get("hms"):
        o["alerte_hms"] = p["hms"]
    ams = (p.get("ams") or {}).get("ams") or []
    tavi = []
    for u in ams:
        for t in u.get("tray", []) or []:
            if t.get("tray_type"):
                tavi.append({"ams": u.get("id"), "tava": t.get("id"), "tip": t.get("tray_type"),
                             "culoare": t.get("tray_color"), "ramas_procent": t.get("remain"),
                             "nume": t.get("tray_sub_brands") or t.get("tray_id_name")})
    if tavi:
        o["ams"] = tavi
    vt = p.get("vt_tray") or {}
    if vt.get("tray_type"):
        o["bobina_externa"] = {"tip": vt.get("tray_type"), "culoare": vt.get("tray_color")}
    dev = p.get("device") or r.get("device")
    if isinstance(dev, dict) and dev.get("extruder"):
        o["extrudere"] = dev["extruder"]
    return o


def stare(cfg: dict, brut: bool = False) -> dict:
    b = verifica_config(cfg)
    with _Sesiune(b) as s:
        r = s.cere_tot()
    if not r:
        raise RuntimeError("Conectat, dar imprimanta nu a trimis starea în 8 s.")
    return r if brut else _rezuma(r)


def comanda(cfg: dict, actiune: str) -> dict:
    cmd = {"pauza": "pause", "reia": "resume", "stop": "stop"}.get(actiune)
    if not cmd:
        raise ValueError("Acțiunea trebuie să fie: pauza, reia sau stop.")
    b = verifica_config(cfg)
    with _Sesiune(b) as s:
        s.trimite({"print": {"sequence_id": "0", "command": cmd, "param": ""}})
        time.sleep(2)
        r = s.cere_tot(5)
    return {"trimis": cmd, "stare_dupa": _rezuma(r)}


def porneste(cfg: dict, fisier: str, *, placa: int = 1, foloseste_ams: bool = True,
             mapare_ams: list[int] | None = None, nivelare: bool = True,
             timelapse: bool = False, tip_placa: str = "auto") -> dict:
    b = verifica_config(cfg)
    prefix = b.get("prefix_url", "file:///sdcard/")
    nume = Path(fisier).name
    payload = {"print": {
        "sequence_id": "0", "command": "project_file",
        "param": f"Metadata/plate_{int(placa)}.gcode",
        "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
        "subtask_name": nume.replace(".gcode.3mf", "").replace(".3mf", ""),
        "file": nume, "url": prefix + nume, "md5": "",
        "timelapse": bool(timelapse), "bed_type": tip_placa, "bed_levelling": bool(nivelare),
        "bed_leveling": bool(nivelare), "flow_cali": False, "vibration_cali": False,
        "layer_inspect": False, "use_ams": bool(foloseste_ams),
        "ams_mapping": list(mapare_ams) if mapare_ams else ([0] if foloseste_ams else []),
    }}
    with _Sesiune(b) as s:
        s.trimite(payload)
        time.sleep(4)
        r = s.cere_tot(6)
    return {"trimis": payload["print"], "stare_dupa": _rezuma(r)}


# ---------------------------------------------------------------- FTPS

class _FTPSImplicit(ftplib.FTP_TLS):
    """FTPS implicit; imprimanta cere reutilizarea sesiunii TLS pe canalul de date."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._sock = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value):
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value)
        self._sock = value

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def _ftp(b: dict) -> _FTPSImplicit:
    f = _FTPSImplicit(context=_ctx(), timeout=30)
    f.connect(b["ip"], int(b.get("port_ftp", 990)))
    f.login("bblp", str(b["cod_acces"]))
    f.prot_p()
    return f


def trimite_fisier(cfg: dict, cale: str | Path) -> dict:
    b = verifica_config(cfg)
    cale = Path(cale)
    if not cale.exists():
        raise FileNotFoundError(cale)
    f = _ftp(b)
    try:
        dest = b.get("folder_ftp", "/").rstrip("/") + "/" + cale.name
        with cale.open("rb") as fh:
            f.storbinary(f"STOR {dest}", fh)
        lista = f.nlst(b.get("folder_ftp", "/"))
    finally:
        try:
            f.quit()
        except Exception:
            f.close()
    return {"urcat": dest, "octeti": cale.stat().st_size, "gasit_pe_imprimanta": any(cale.name in x for x in lista)}


def listeaza_fisiere(cfg: dict) -> list[str]:
    b = verifica_config(cfg)
    f = _ftp(b)
    try:
        return f.nlst(b.get("folder_ftp", "/"))
    finally:
        try:
            f.quit()
        except Exception:
            f.close()
