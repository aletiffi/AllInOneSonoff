#!/usr/bin/env python3
"""Configures new Sonoff devices (access point "SonoffAllInOne") with the default settings.

Usage: python3 scripts/provision.py [--config FILE]

Linux only (NetworkManager, nmcli). For each new Sonoff it asks the hostname, the WiFi network,
the model and the mode (the other settings have defaults, an advanced menu is available), connects
the PC to its access point, sends the settings and finally brings the PC back to its WiFi network.

The defaults (with the passwords) are in scripts/provision.local.json, not committed:
see scripts/provision.example.json.
"""

import argparse
import getpass
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(HERE, "provision.local.json")

NEW_DEVICE_SSID = "SonoffAllInOne"   # DEFAULT_AP_NAME in include/Config.h
DEVICE_IP = "192.168.4.1"
NM_PROFILE = "aio-provision"         # temporary NetworkManager profile, deleted at the end
MAX_LENGTH_SETTING = 20              # include/Config.h
MAX_LENGTH_URL = 150
AP_PASSWORD_MIN_LENGTH = 8
# Color_Order setting of the LedStrip mode (lib/AppLogic/ColorLogic.h), default BRG
COLOR_ORDERS = ["RGB", "RBG", "GRB", "GBR", "BRG", "BGR"]


# ---------------------------------------------------------------- input

def ask(prompt, default=None, validate=None):
    """Asks a value; Enter = default. validate returns an error message or None."""
    while True:
        suffix = f" [{default}]" if default not in (None, "") else ""
        value = input(f"{prompt}{suffix}: ").strip()
        if value == "" and default is not None:
            value = default
        error = validate(value) if validate else (None if value else "required")
        if error is None:
            return value
        print(f"  ! {error}")


def ask_secret(prompt, validate=None):
    while True:
        value = getpass.getpass(f"{prompt}: ").strip()
        error = validate(value) if validate else (None if value else "required")
        if error is None:
            return value
        print(f"  ! {error}")


def choose(prompt, options, default=1):
    """options: list of labels. Returns the 0-based index."""
    print(prompt)
    for i, label in enumerate(options, 1):
        print(f"  {i}) {label}")
    valid = [str(i) for i in range(1, len(options) + 1)]
    value = ask("Choice", str(default), lambda v: None if v in valid else f"1-{len(options)}")
    return int(value) - 1


def yes(prompt, default=False):
    value = ask(f"{prompt} (y/n)", "y" if default else "n",
                lambda v: None if v.lower() in ("y", "n", "s") else "y or n")
    return value.lower() in ("y", "s")


def check_setting(value):
    if not value:
        return "required"
    if len(value) > MAX_LENGTH_SETTING:
        return f"max {MAX_LENGTH_SETTING} characters"
    return None


def check_hostname(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,19}", value or ""):
        return f"1-{MAX_LENGTH_SETTING} characters: letters, numbers and '-' (not first)"
    if value == NEW_DEVICE_SSID:
        return f"choose a name other than {NEW_DEVICE_SSID}"
    return None


def check_ap_password(value):
    if not (AP_PASSWORD_MIN_LENGTH <= len(value) <= MAX_LENGTH_SETTING):
        return f"{AP_PASSWORD_MIN_LENGTH}-{MAX_LENGTH_SETTING} characters"
    if any(not (0x20 <= ord(c) <= 0x7e) for c in value):
        return "letters, numbers and symbols only"
    return None


def check_optional(max_len):
    # Empty = keep, "-" = delete (same rule as the web page)
    return lambda v: None if len(v) <= max_len else f"max {max_len} characters"


# ---------------------------------------------------------------- nmcli

def nmcli(*args, check=True):
    result = subprocess.run(["nmcli", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"nmcli {' '.join(args)}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def split_terse(line):
    """Splits an 'nmcli -t' line: ':' separates the fields, '\\:' is a ':' inside a field."""
    fields, current, escaped = [], "", False
    for c in line:
        if escaped:
            current += c
            escaped = False
        elif c == "\\":
            escaped = True
        elif c == ":":
            fields.append(current)
            current = ""
        else:
            current += c
    fields.append(current)
    return fields


def wifi_device():
    for line in nmcli("-t", "-f", "DEVICE,TYPE", "device").splitlines():
        device, kind = split_terse(line)[:2]
        if kind == "wifi":
            return device
    raise RuntimeError("no WiFi adapter found")


def active_connection(device):
    for line in nmcli("-t", "-f", "NAME,DEVICE", "connection", "show", "--active").splitlines():
        name, dev = split_terse(line)[:2]
        if dev == device and name != NM_PROFILE:
            return name
    return None


def scan_new_devices(device):
    """BSSID and signal of the access points of the new Sonoff devices."""
    out = nmcli("-t", "-f", "BSSID,SSID,SIGNAL", "device", "wifi", "list",
                "ifname", device, "--rescan", "yes")
    found = {}
    for line in out.splitlines():
        bssid, ssid, signal = split_terse(line)[:3]
        if ssid == NEW_DEVICE_SSID:
            found[bssid] = int(signal or 0)
    return sorted(found.items(), key=lambda item: -item[1])


def delete_profile():
    nmcli("connection", "delete", NM_PROFILE, check=False)


def connect_to_device(device, bssid):
    delete_profile()
    nmcli("--wait", "30", "device", "wifi", "connect", bssid, "ifname", device, "name", NM_PROFILE)


def restore_connection(device, previous):
    delete_profile()
    if previous:
        print(f"\nReconnecting the PC to {previous}...")
        result = subprocess.run(["nmcli", "--wait", "30", "connection", "up", previous],
                                capture_output=True, text=True)
        print("  ok" if result.returncode == 0 else f"  ! {result.stderr.strip()}")
    else:
        nmcli("device", "disconnect", device, check=False)


# ---------------------------------------------------------------- device http

def http(path, body=None, timeout=10, host=DEVICE_IP):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"http://{host}{path}", data=data,
                                     headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode()


def wait_for_device(attempts=10):
    for _ in range(attempts):
        try:
            return json.loads(http("/info", timeout=5))
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(2)
    raise RuntimeError(f"the Sonoff does not answer on {DEVICE_IP}")


# ---------------------------------------------------------------- settings

def load_config(path):
    if not os.path.exists(path):
        sys.exit(f"Missing {path}: copy scripts/provision.example.json and fill it in")
    with open(path, encoding="utf-8") as f:
        config = json.load(f)
    if config.get("color_order", "BRG") not in COLOR_ORDERS:
        sys.exit(f"{path}: color_order must be one of {', '.join(COLOR_ORDERS)}")
    return config


def ask_settings(config, last):
    """Questions for one Sonoff. last: answers of the previous Sonoff (as defaults)."""
    s = {}
    print()
    s["Hostname"] = ask("Hostname (also the name of its access point)", validate=check_hostname)

    networks = config.get("wifi_networks", [])
    labels = [n["ssid"] for n in networks] + ["Other network (type it)"]
    index = choose("WiFi network:", labels, last.get("wifi_choice", 1))
    last["wifi_choice"] = index + 1
    if index < len(networks):
        s["Ssid"] = networks[index]["ssid"]
        s["Password"] = networks[index]["password"]
    else:
        s["Ssid"] = ask("Ssid", validate=check_setting)
        s["Password"] = ask_secret("WiFi password", check_setting)

    model = choose("Sonoff model:", ["Basic R1 (free pin GPIO14)", "Basic R2 (free pin GPIO2, Switch only)"],
                   last.get("model_choice", 1))
    last["model_choice"] = model + 1
    s["Sonoff_Model"] = ["R1", "R2"][model]
    if s["Sonoff_Model"] == "R1":
        mode = choose("Device mode:", ["Switch", "LedStrip"], last.get("mode_choice", 1))
        last["mode_choice"] = mode + 1
        s["Device_Mode"] = ["Switch", "LedStrip"][mode]
        if s["Device_Mode"] == "LedStrip":
            default_order = COLOR_ORDERS.index(config.get("color_order", "BRG")) + 1
            order = choose("Color order of the strip (WS2812B: usually GRB):", COLOR_ORDERS,
                           last.get("order_choice", default_order))
            last["order_choice"] = order + 1
            s["Color_Order"] = COLOR_ORDERS[order]
    else:
        print("Device mode: Switch (the only one on the R2)")
        s["Device_Mode"] = "Switch"

    ap_default = config["ap_password"]
    ap = ask("Access point password (Enter = default, or type a custom one)", "default",
             lambda v: None if v == "default" else check_ap_password(v))
    s["AP_Password"] = ap_default if ap == "default" else ap

    s["MQTT_Server"] = ask("MQTT server", config["mqtt_server"], check_setting)
    s["MQTT_User"] = ask("MQTT user", config["mqtt_user"], check_setting)
    if s["MQTT_User"] == config["mqtt_user"]:
        s["MQTT_Password"] = config["mqtt_password"]
    else:
        s["MQTT_Password"] = ask_secret(f"MQTT password of {s['MQTT_User']}", check_setting)

    if yes("Advanced settings (MQTT topics, OTA url)?"):
        print("  Enter = leave as it is, '-' = delete")
        for key, label, max_len in (("MQTT_Sub", "MQTT command topic", MAX_LENGTH_SETTING),
                                    ("MQTT_Pub", "MQTT state topic", MAX_LENGTH_SETTING),
                                    ("OTA_URL", "OTA manifest url ('off' = no updates)", MAX_LENGTH_URL)):
            value = ask(f"  {label}", "", check_optional(max_len))
            if value:
                s[key] = value
    return s


def print_summary(s):
    hidden = {"Password", "MQTT_Password", "AP_Password"}
    print("\nSettings:")
    for key, value in s.items():
        print(f"  {key:<14} {'****' if key in hidden else value}")


def provision(device, bssid, settings):
    print(f"\nConnecting to {NEW_DEVICE_SSID} ({bssid})...")
    connect_to_device(device, bssid)
    info = wait_for_device()
    print(f"  Sonoff {info.get('model')} - {info.get('mode')} mode - fw {info.get('version')}")
    print("Sending the settings...")
    try:
        answer = http("/settings", settings, timeout=8)
    except (urllib.error.URLError, OSError):
        # Normal: once saved, the Sonoff connects to the WiFi network and its access point moves to
        # that channel, the PC loses it before the answer arrives. Checked at the end on the home network
        print("  sent (no answer: the access point changed channel), checked at the end")
        return
    print(f"  {answer}")
    if "saved" not in answer.lower():
        raise RuntimeError(answer)


def verify(settings, wait_seconds=90):
    """Looks for the Sonoff on the home network as <hostname>.local (mDNS)."""
    host = f"{settings['Hostname'].lower()}.local"
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        try:
            ip = socket.gethostbyname(host)
            info = json.loads(http("/info", timeout=5, host=ip))
            if info.get("hostname") == settings["Hostname"]:
                mqtt = "connected" if info.get("mqtt_connected") else "NOT connected"
                print(f"  {settings['Hostname']}: ip {ip}, {info.get('model')} {info.get('mode')}, MQTT {mqtt}")
                return True
        except (OSError, urllib.error.URLError, ValueError):
            pass
        time.sleep(3)
    print(f"  ! {settings['Hostname']}: not found as {host} in {wait_seconds} s "
          f"(check the WiFi network and password, or its access point {settings['Hostname']})")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="defaults file (provision.local.json)")
    args = parser.parse_args()
    config = load_config(args.config)

    device = wifi_device()
    previous = active_connection(device)
    last = {}
    done = []
    configured = []
    try:
        while True:
            print(f"\nLooking for new Sonoff devices ({NEW_DEVICE_SSID})...")
            found = [d for d in scan_new_devices(device) if d[0] not in done]
            if not found:
                print("  none found: power on the Sonoff (a new one starts its access point)")
                if yes("Search again?", True):
                    continue
                break
            if len(found) == 1:
                bssid = found[0][0]
                print(f"  found {bssid} (signal {found[0][1]}%)")
            else:
                index = choose("Which one?", [f"{b} (signal {sig}%)" for b, sig in found])
                bssid = found[index][0]

            settings = ask_settings(config, last)
            print_summary(settings)
            if yes("Send these settings?", True):
                try:
                    provision(device, bssid, settings)
                    done.append(bssid)
                    configured.append(settings)
                    print(f"\n{settings['Hostname']}: settings sent, it is now connecting to {settings['Ssid']}")
                except (RuntimeError, urllib.error.URLError, OSError) as e:
                    print(f"  ! Failed: {e}")
            if not yes("Configure another Sonoff?"):
                break
    except KeyboardInterrupt:
        print("\nInterrupted")
    finally:
        restore_connection(device, previous)
    if configured:
        if not previous:
            print("\nThe PC was not on a WiFi network: the Sonoff devices are not checked")
            return
        print("\nChecking the Sonoff devices on the home network...")
        ok = sum(verify(s) for s in configured)
        print(f"\nConfigured and found: {ok} of {len(configured)}")


if __name__ == "__main__":
    main()
