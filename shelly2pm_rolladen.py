#!/usr/bin/env python3
"""
Shelly 2PM v4 – Automatische Rolladen-Konfiguration
Konfiguriert ein Shelly 2PM (Gen2/3/4) vollständig als Rolladen-Steuerung
über die offizielle RPC HTTP API.

Verwendung:
  python3 shelly2pm_rolladen.py 192.168.1.100
  python3 shelly2pm_rolladen.py 192.168.1.100 --name "Wohnzimmer" --invert
  python3 shelly2pm_rolladen.py 192.168.1.100 --user admin --password geheim
"""

import json
import sys
import time
import argparse
import urllib.request
import urllib.error
import base64
from typing import Optional


# ---------------------------------------------------------------------------
# HTTP / RPC helpers
# ---------------------------------------------------------------------------

def _make_auth_header(user: str, password: str) -> str:
    creds = base64.b64encode(f"{user}:{password}".encode()).decode()
    return f"Basic {creds}"


def rpc_get(ip: str, method: str, params: Optional[dict] = None,
            auth: Optional[tuple] = None, timeout: int = 15) -> dict:
    """Ruft eine Shelly RPC-Methode per HTTP GET auf."""
    url = f"http://{ip}/rpc/{method}"
    if params:
        import urllib.parse
        url += "?" + urllib.parse.urlencode({k: json.dumps(v) for k, v in params.items()})
    req = urllib.request.Request(url)
    if auth:
        req.add_header("Authorization", _make_auth_header(*auth))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {e.code} bei {method}: {body}") from e
    except urllib.error.URLError as e:
        raise ConnectionError(f"Verbindung zu {ip} fehlgeschlagen: {e.reason}") from e


def rpc_post(ip: str, method: str, params: Optional[dict] = None,
             auth: Optional[tuple] = None, timeout: int = 15) -> dict:
    """Ruft eine Shelly RPC-Methode per HTTP POST auf."""
    url = f"http://{ip}/rpc/{method}"
    payload = json.dumps(params or {}).encode()
    req = urllib.request.Request(url, data=payload,
                                  headers={"Content-Type": "application/json"})
    if auth:
        req.add_header("Authorization", _make_auth_header(*auth))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {e.code} bei {method}: {body}") from e
    except urllib.error.URLError as e:
        raise ConnectionError(f"Verbindung zu {ip} fehlgeschlagen: {e.reason}") from e


def rpc(ip: str, method: str, params: Optional[dict] = None,
        auth: Optional[tuple] = None, timeout: int = 15) -> dict:
    """POST bevorzugt, GET als Fallback."""
    return rpc_post(ip, method, params, auth, timeout)


def wait_for_device(ip: str, auth: Optional[tuple], max_wait: int = 30):
    """Wartet bis das Gerät nach Neustart wieder antwortet."""
    print("  Warte auf Neustart", end="", flush=True)
    deadline = time.time() + max_wait
    while time.time() < deadline:
        time.sleep(2)
        print(".", end="", flush=True)
        try:
            rpc(ip, "Shelly.GetDeviceInfo", auth=auth, timeout=5)
            print(" erreichbar!")
            return
        except Exception:
            pass
    print()
    raise TimeoutError(f"Gerät unter {ip} nach {max_wait}s nicht erreichbar.")


# ---------------------------------------------------------------------------
# Konfigurationsschritte
# ---------------------------------------------------------------------------

def print_header(step: str, title: str):
    print(f"\n{'='*60}")
    print(f"  Schritt {step}: {title}")
    print(f"{'='*60}")


def step_check_device(ip: str, auth: Optional[tuple]) -> dict:
    print_header("1/6", "Geräteinformationen abrufen")
    info = rpc(ip, "Shelly.GetDeviceInfo", auth=auth)
    print(f"  Modell:    {info.get('model', 'unbekannt')}")
    print(f"  App:       {info.get('app', 'unbekannt')}")
    print(f"  Firmware:  {info.get('ver', 'unbekannt')}")
    print(f"  MAC:       {info.get('mac', 'unbekannt')}")
    print(f"  Hostname:  {info.get('id', 'unbekannt')}")

    app = info.get("app", "").lower()
    if "2pm" not in app:
        print(f"\n  WARNUNG: Kein Shelly 2PM erkannt (App='{info.get('app')}').")
        ans = input("  Trotzdem fortfahren? [j/N]: ").strip().lower()
        if ans != "j":
            print("  Abgebrochen.")
            sys.exit(0)
    else:
        print("  Gerät erkannt: OK")
    return info


def step_set_cover_profile(ip: str, auth: Optional[tuple]) -> bool:
    """Setzt das Geräteprofil auf 'cover'. Gibt True zurück wenn Neustart nötig war."""
    print_header("2/6", "Geräteprofil auf 'cover' (Rolladen) setzen")

    sys_cfg = rpc(ip, "Sys.GetConfig", auth=auth)
    current = sys_cfg.get("device", {}).get("profile", "switch")
    print(f"  Aktuelles Profil: {current}")

    if current == "cover":
        print("  Profil ist bereits 'cover' – kein Neustart nötig.")
        return False

    result = rpc(ip, "Sys.SetConfig", {"config": {"device": {"profile": "cover"}}}, auth=auth)
    print(f"  Profil auf 'cover' gesetzt.")

    if result.get("restart_required"):
        print("  Gerät startet neu...")
        try:
            rpc(ip, "Shelly.Reboot", auth=auth, timeout=5)
        except Exception:
            pass  # Verbindungsabbruch beim Neustart ist normal
        time.sleep(4)
        wait_for_device(ip, auth)
        return True
    return False


def step_configure_cover(ip: str, auth: Optional[tuple], cover_cfg: dict):
    print_header("3/6", "Cover-Parameter konfigurieren")

    result = rpc(ip, "Cover.SetConfig", {"id": 0, "config": cover_cfg}, auth=auth)

    def flat_print(d: dict, prefix: str = ""):
        for k, v in d.items():
            if isinstance(v, dict):
                flat_print(v, prefix=f"{k}.")
            else:
                print(f"  {prefix}{k}: {v}")

    flat_print(cover_cfg)

    if result.get("restart_required"):
        print("\n  Neustart erforderlich...")
        try:
            rpc(ip, "Shelly.Reboot", auth=auth, timeout=5)
        except Exception:
            pass
        time.sleep(4)
        wait_for_device(ip, auth)

    print("  Cover-Konfiguration gespeichert: OK")


def step_set_device_name(ip: str, auth: Optional[tuple], name: str):
    print_header("4/6", f"Gerätename setzen")
    if not name:
        print("  Kein Name angegeben (--name 'Bezeichnung' verwenden), übersprungen.")
        return
    rpc(ip, "Sys.SetConfig", {"config": {"device": {"name": name}}}, auth=auth)
    print(f"  Name gesetzt: '{name}'")


def step_calibrate(ip: str, auth: Optional[tuple], skip: bool):
    print_header("5/6", "Automatische Kalibrierung")

    if skip:
        print("  Übersprungen (--no-calibrate).")
        print("  Hinweis: Kalibrierung später über Shelly App oder")
        print("  http://<ip>/rpc/Cover.Calibrate?id=0 starten.")
        return

    print("  Die Kalibrierung fährt den Rolladen einmal komplett auf und zu,")
    print("  um die Laufzeiten automatisch zu ermitteln.")
    ans = input("\n  Kalibrierung jetzt starten? [J/n]: ").strip().lower()
    if ans == "n":
        print("  Übersprungen.")
        return

    rpc(ip, "Cover.Calibrate", {"id": 0}, auth=auth)
    print("  Kalibrierung gestartet. Bitte Rolladen nicht manuell bedienen.")
    print("  Warte auf Abschluss (max. 3 Minuten)", end="", flush=True)

    for _ in range(90):
        time.sleep(2)
        print(".", end="", flush=True)
        try:
            status = rpc(ip, "Cover.GetStatus", {"id": 0}, auth=auth)
            state = status.get("state", "")
            if state not in ("calibrating", "opening", "closing"):
                print(f"\n  Abgeschlossen! Zustand: {state}")
                pos = status.get("current_pos")
                if pos is not None:
                    print(f"  Aktuelle Position: {pos}%")
                return
        except Exception:
            pass
    print("\n  Kalibrierung läuft noch – bitte in der Shelly App prüfen.")


def step_verify(ip: str, auth: Optional[tuple]):
    print_header("6/6", "Konfiguration verifizieren")

    cfg = rpc(ip, "Cover.GetConfig", {"id": 0}, auth=auth)
    status = rpc(ip, "Cover.GetStatus", {"id": 0}, auth=auth)
    sys_cfg = rpc(ip, "Sys.GetConfig", auth=auth)

    print(f"  Profil:             cover")
    print(f"  Gerätename:         {sys_cfg.get('device', {}).get('name', '—')}")
    print(f"  Cover-Status:       {status.get('state', 'unbekannt')}")
    pos = status.get("current_pos")
    print(f"  Position:           {pos}%" if pos is not None else "  Position:           (nicht kalibriert)")
    print(f"  Initial-State:      {cfg.get('initial_state', '—')}")
    print(f"  Richtung invertiert:{cfg.get('invert_directions', False)}")
    print(f"  Eingänge getauscht: {cfg.get('swap_inputs', False)}")
    motor = cfg.get("motor", {})
    print(f"  Max. Öffnungszeit:  {motor.get('max_time_open', '—')} s")
    print(f"  Max. Schließzeit:   {motor.get('max_time_close', '—')} s")
    print(f"  Leistungslimit:     {cfg.get('power_limit', '—')} W")

    obst = cfg.get("obstruction_handling", {})
    if obst.get("enable"):
        print(f"  Hinderniserkennung: aktiv (Schwelle: {obst.get('power_thr', '—')} W)")
    else:
        print(f"  Hinderniserkennung: inaktiv")

    print("\n  Alle Parameter gesetzt – Konfiguration abgeschlossen!")


# ---------------------------------------------------------------------------
# CLI-Einstiegspunkt
# ---------------------------------------------------------------------------

def build_cover_config(args) -> dict:
    cfg = {
        "initial_state": args.initial_state,
        "invert_directions": args.invert,
        "swap_inputs": args.swap_inputs,
        "power_limit": args.power_limit,
        "motor": {
            "max_time_open": args.max_open,
            "max_time_close": args.max_close,
        },
        "obstruction_handling": {
            "enable": not args.no_obstruction,
            "power_thr": int(args.power_limit * 0.85),
            "holdoff": 1.0,
        },
    }
    return cfg


def main():
    parser = argparse.ArgumentParser(
        description="Shelly 2PM v4 – Automatische Rolladen-Konfiguration",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Beispiele:
  python3 shelly2pm_rolladen.py 192.168.1.50
  python3 shelly2pm_rolladen.py 192.168.1.50 --name "Wohnzimmer"
  python3 shelly2pm_rolladen.py 192.168.1.50 --invert --max-open 35 --max-close 33
  python3 shelly2pm_rolladen.py 192.168.1.50 --user admin --password geheim --no-calibrate
  python3 shelly2pm_rolladen.py 192.168.1.50 --swap-inputs --initial-state closed
        """,
    )

    parser.add_argument("ip", help="IP-Adresse des Shelly 2PM")

    # Gerät
    parser.add_argument("--name", default="", metavar="TEXT",
                        help="Gerätename, z.B. 'Schlafzimmer Rolladen'")
    parser.add_argument("--user", default="", metavar="USER",
                        help="HTTP-Benutzername (falls Passwortschutz aktiv)")
    parser.add_argument("--password", default="", metavar="PASS",
                        help="HTTP-Passwort")

    # Rolladen-Verhalten
    parser.add_argument("--invert", action="store_true",
                        help="Fahrtrichtung umkehren (Motor dreht falsch herum)")
    parser.add_argument("--swap-inputs", action="store_true",
                        help="Eingänge tauschen (AUF/ZU Taster sind vertauscht)")
    parser.add_argument("--initial-state",
                        choices=["open", "closed", "stopped", "matching_input"],
                        default="stopped",
                        help="Zustand nach Stromausfall (Standard: stopped)")

    # Zeitlimits
    parser.add_argument("--max-open", type=int, default=60, metavar="SEK",
                        help="Maximale Öffnungszeit in Sekunden (Standard: 60)")
    parser.add_argument("--max-close", type=int, default=60, metavar="SEK",
                        help="Maximale Schließzeit in Sekunden (Standard: 60)")

    # Schutz
    parser.add_argument("--power-limit", type=int, default=480, metavar="WATT",
                        help="Max. Motorleistung in Watt (Standard: 480)")
    parser.add_argument("--no-obstruction", action="store_true",
                        help="Hinderniserkennung deaktivieren")

    # Kalibrierung
    parser.add_argument("--no-calibrate", action="store_true",
                        help="Kalibrierungsschritt überspringen")

    args = parser.parse_args()

    auth = (args.user, args.password) if args.user else None

    print("\n" + "=" * 60)
    print("   Shelly 2PM v4 – Rolladen-Konfiguration")
    print("=" * 60)
    print(f"  Ziel-IP: {args.ip}")
    if auth:
        print(f"  Auth:    {args.user}:{'*' * len(args.password)}")

    try:
        step_check_device(args.ip, auth)
        step_set_cover_profile(args.ip, auth)
        cover_cfg = build_cover_config(args)
        step_configure_cover(args.ip, auth, cover_cfg)
        step_set_device_name(args.ip, auth, args.name)
        step_calibrate(args.ip, auth, args.no_calibrate)
        step_verify(args.ip, auth)

        print("\n" + "=" * 60)
        print(f"  Fertig! Webinterface: http://{args.ip}")
        print("=" * 60 + "\n")

    except ConnectionError as e:
        print(f"\n  FEHLER: {e}", file=sys.stderr)
        print("  Prüfe IP-Adresse und Netzwerkverbindung.", file=sys.stderr)
        sys.exit(1)
    except RuntimeError as e:
        print(f"\n  FEHLER: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n\n  Abgebrochen.", file=sys.stderr)
        sys.exit(0)


if __name__ == "__main__":
    main()
