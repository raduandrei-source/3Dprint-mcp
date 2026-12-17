"""Talking to a Bambu Lab printer on the local network (LAN Mode).

MQTT over TLS on port 8883 (user “bblp”, password = the access code shown on the
printer's screen) for status and commands; implicit FTPS on port 990 for files.
Starting, pausing and stopping need Developer Mode turned on in the printer.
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


class MissingConfig(RuntimeError):
    pass


def check_config(cfg: dict) -> dict:
    b = cfg.get("bambu") or {}
    missing = [k for k in ("ip", "serial", "access_code") if not str(b.get(k, "")).strip()]
    if missing:
        raise MissingConfig(
            "Missing from config.json, under “bambu”: " + ", ".join(missing)
            + ". The IP, serial number and access code are on the printer's screen "
              "(Settings → Network / LAN Mode).")
    return b


def _ctx() -> ssl.SSLContext:
    # the printer's certificate is signed by Bambu, not by a public authority
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


# ---------------------------------------------------------------- MQTT

class _Session:
    def __init__(self, b: dict):
        self.b = b
        self.report: dict = {}
        self.received = threading.Event()
        self.connected = threading.Event()
        self.error: str | None = None
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                             client_id=f"print-mcp-{int(time.time())}", protocol=mqtt.MQTTv311)
        self.c.username_pw_set("bblp", str(b["access_code"]))
        self.c.tls_set_context(_ctx())
        self.c.tls_insecure_set(True)
        self.c.on_connect = self._on_connect
        self.c.on_message = self._on_message

    def _on_connect(self, c, u, flags, rc, props=None):
        if rc == 0 or getattr(rc, "value", 1) == 0:
            c.subscribe(f"device/{self.b['serial']}/report")
            self.connected.set()
        else:
            self.error = f"The MQTT connection was refused ({rc}). Check the access code and LAN Mode."
            self.connected.set()

    def _on_message(self, c, u, msg):
        try:
            d = json.loads(msg.payload.decode("utf-8", "replace"))
        except ValueError:
            return
        for k, v in d.items():
            if isinstance(v, dict) and isinstance(self.report.get(k), dict):
                self.report[k].update(v)
            else:
                self.report[k] = v
        if "print" in d and ("gcode_state" in d["print"] or "mc_percent" in d["print"]):
            self.received.set()

    def __enter__(self):
        try:
            self.c.connect(self.b["ip"], int(self.b.get("mqtt_port", 8883)), keepalive=30)
        except (OSError, socket.timeout) as e:
            raise RuntimeError(f"Cannot reach the printer at {self.b['ip']}: {e}") from e
        self.c.loop_start()
        if not self.connected.wait(10):
            raise RuntimeError("The printer did not answer the connection within 10 s.")
        if self.error:
            raise RuntimeError(self.error)
        return self

    def __exit__(self, *a):
        self.c.loop_stop()
        self.c.disconnect()

    def send(self, payload: dict):
        info = self.c.publish(f"device/{self.b['serial']}/request", json.dumps(payload), qos=1)
        info.wait_for_publish(5)

    def request_all(self, timeout: float = 8.0) -> dict:
        self.send({"pushing": {"sequence_id": "0", "command": "pushall"}})
        self.received.wait(timeout)
        return self.report


def _summarize(r: dict) -> dict:
    p = r.get("print", {}) or {}
    keys = ["gcode_state", "mc_percent", "mc_remaining_time", "layer_num", "total_layer_num",
            "subtask_name", "gcode_file", "print_error", "nozzle_temper", "nozzle_target_temper",
            "bed_temper", "bed_target_temper", "chamber_temper", "spd_lvl", "wifi_signal",
            "print_type", "sdcard", "stg_cur"]
    o = {k: p[k] for k in keys if k in p}
    if "mc_remaining_time" in o:
        o["minutes_left"] = o.pop("mc_remaining_time")
    if p.get("hms"):
        o["hms_alerts"] = p["hms"]
    ams = (p.get("ams") or {}).get("ams") or []
    trays = []
    for u in ams:
        for t in u.get("tray", []) or []:
            if t.get("tray_type"):
                trays.append({"ams": u.get("id"), "tray": t.get("id"), "type": t.get("tray_type"),
                              "color": t.get("tray_color"), "remaining_percent": t.get("remain"),
                              "name": t.get("tray_sub_brands") or t.get("tray_id_name")})
    if trays:
        o["ams"] = trays
    vt = p.get("vt_tray") or {}
    if vt.get("tray_type"):
        o["external_spool"] = {"type": vt.get("tray_type"), "color": vt.get("tray_color")}
    dev = p.get("device") or r.get("device")
    if isinstance(dev, dict) and dev.get("extruder"):
        o["extruders"] = dev["extruder"]
    return o


def status(cfg: dict, raw: bool = False) -> dict:
    b = check_config(cfg)
    with _Session(b) as s:
        r = s.request_all()
    if not r:
        raise RuntimeError("Connected, but the printer sent no status within 8 s.")
    return r if raw else _summarize(r)


def command(cfg: dict, action: str) -> dict:
    if action not in ("pause", "resume", "stop"):
        raise ValueError("The action must be: pause, resume or stop.")
    b = check_config(cfg)
    with _Session(b) as s:
        s.send({"print": {"sequence_id": "0", "command": action, "param": ""}})
        time.sleep(2)
        r = s.request_all(5)
    return {"sent": action, "status_after": _summarize(r)}


def start(cfg: dict, file: str, *, plate: int = 1, use_ams: bool = True,
          ams_mapping: list[int] | None = None, bed_leveling: bool = True,
          timelapse: bool = False, bed_type: str = "auto") -> dict:
    b = check_config(cfg)
    prefix = b.get("url_prefix", "file:///sdcard/")
    name = Path(file).name
    payload = {"print": {
        "sequence_id": "0", "command": "project_file",
        "param": f"Metadata/plate_{int(plate)}.gcode",
        "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
        "subtask_name": name.replace(".gcode.3mf", "").replace(".3mf", ""),
        "file": name, "url": prefix + name, "md5": "",
        "timelapse": bool(timelapse), "bed_type": bed_type, "bed_levelling": bool(bed_leveling),
        "bed_leveling": bool(bed_leveling), "flow_cali": False, "vibration_cali": False,
        "layer_inspect": False, "use_ams": bool(use_ams),
        "ams_mapping": list(ams_mapping) if ams_mapping else ([0] if use_ams else []),
    }}
    with _Session(b) as s:
        s.send(payload)
        time.sleep(4)
        r = s.request_all(6)
    return {"sent": payload["print"], "status_after": _summarize(r)}


# ---------------------------------------------------------------- FTPS

class _ImplicitFTPS(ftplib.FTP_TLS):
    """Implicit FTPS; the printer requires the TLS session to be reused on the data channel."""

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


def _ftp(b: dict) -> _ImplicitFTPS:
    f = _ImplicitFTPS(context=_ctx(), timeout=30)
    f.connect(b["ip"], int(b.get("ftp_port", 990)))
    f.login("bblp", str(b["access_code"]))
    f.prot_p()
    return f


def upload(cfg: dict, path: str | Path) -> dict:
    b = check_config(cfg)
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    f = _ftp(b)
    try:
        dest = b.get("ftp_folder", "/").rstrip("/") + "/" + path.name
        with path.open("rb") as fh:
            f.storbinary(f"STOR {dest}", fh)
        listing = f.nlst(b.get("ftp_folder", "/"))
    finally:
        try:
            f.quit()
        except Exception:
            f.close()
    return {"uploaded": dest, "bytes": path.stat().st_size,
            "found_on_printer": any(path.name in x for x in listing)}


def list_files(cfg: dict) -> list[str]:
    b = check_config(cfg)
    f = _ftp(b)
    try:
        return f.nlst(b.get("ftp_folder", "/"))
    finally:
        try:
            f.quit()
        except Exception:
            f.close()
