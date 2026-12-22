#!/usr/bin/env python3
"""Waybar custom/network module: live status tooltip and NetworkManager GUI/TUI launcher."""

import html
import json
import select
import shutil
import signal
import subprocess
import sys

GUI_APP_IDS = {"nm-connection-editor", "org.gnome.nm-connection-editor"}
TUI_APP_ID = "com.jpaz.nmtui"

INCLUDED_DEVICE_TYPES = {"wifi", "ethernet", "wireguard", "tun", "vpn", "gsm", "bt"}
TYPE_LABELS = {
    "wifi": "WiFi",
    "ethernet": "Eth",
    "wireguard": "VPN",
    "tun": "VPN",
    "vpn": "VPN",
    "gsm": "Cell",
    "bt": "BT",
}

SIGNAL_REFRESH_SECONDS = 15


def split_nmcli(line: str) -> list[str]:
    fields: list[str] = []
    buf: list[str] = []
    escaped = False
    for ch in line:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    fields.append("".join(buf))
    return fields


def get_ipv4_map() -> dict[str, str]:
    try:
        res = subprocess.run(
            ["ip", "-j", "-4", "addr", "show"],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(res.stdout)
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        return {}

    ip_map: dict[str, str] = {}
    for iface in data:
        name = iface.get("ifname")
        if not name:
            continue
        for addr in iface.get("addr_info") or []:
            if addr.get("family") == "inet" and addr.get("local"):
                prefix = addr.get("prefixlen")
                ip_map[name] = (
                    f"{addr['local']}/{prefix}" if prefix is not None else addr["local"]
                )
                break
    return ip_map


def get_wifi_signals() -> dict[str, tuple[str, int]]:
    """Return {device: (ssid, signal_pct)} for currently active Wi-Fi links."""
    try:
        res = subprocess.run(
            ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,DEVICE", "dev", "wifi", "list", "--rescan", "no"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return {}

    signals: dict[str, tuple[str, int]] = {}
    for line in res.stdout.splitlines():
        parts = split_nmcli(line)
        if len(parts) < 4:
            continue
        in_use, ssid, sig_s, dev = parts[:4]
        if in_use.strip() != "*":
            continue
        try:
            sig = int(sig_s)
        except ValueError:
            sig = 0
        signals[dev] = (ssid, sig)
    return signals


def get_devices() -> list[dict]:
    res = subprocess.run(
        ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"],
        capture_output=True,
        text=True,
        check=True,
    )
    ip_map = get_ipv4_map()
    wifi_signals = get_wifi_signals()

    devices: list[dict] = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = split_nmcli(line)
        if len(parts) < 4:
            continue
        dev, dev_type, state, conn = parts[:4]
        if dev_type not in INCLUDED_DEVICE_TYPES:
            continue

        base_state = state.split(" ", 1)[0]
        signal = None
        ssid = None
        if dev_type == "wifi" and dev in wifi_signals:
            ssid, signal = wifi_signals[dev]

        devices.append(
            {
                "device": dev,
                "type": dev_type,
                "type_label": TYPE_LABELS.get(dev_type, dev_type),
                "state": base_state,
                "connection": conn if conn and conn != "--" else "-",
                "ssid": ssid,
                "signal": signal,
                "ip": ip_map.get(dev, "-"),
            }
        )

    # Sort: connected first, then ethernet/wifi before others
    state_rank = {"connected": 0, "connecting": 1}
    type_rank = {"ethernet": 0, "wifi": 1, "wireguard": 2, "tun": 2, "vpn": 2}
    devices.sort(
        key=lambda d: (
            state_rank.get(d["state"], 2),
            type_rank.get(d["type"], 3),
            d["device"],
        )
    )
    return devices


def state_color(state: str) -> str:
    if state == "connected":
        return "#a6e3a1"
    if state == "connecting":
        return "#f9e2af"
    return "#6c7086"


def build_tooltip(devices: list[dict]) -> str:
    rows = []
    for d in devices:
        conn = d["connection"]
        if d["type"] == "wifi" and d["state"] == "connected":
            label = d["ssid"] or conn
            conn_str = f"{label} ({d['signal']}%)" if d["signal"] is not None else label
        else:
            conn_str = conn

        rows.append(
            {
                "iface": d["device"],
                "type": d["type_label"],
                "conn": conn_str,
                "ip": d["ip"],
                "state": d["state"],
                "color": state_color(d["state"]),
            }
        )

    iface_w = max([len("Interface")] + [len(r["iface"]) for r in rows])
    type_w = max([len("Type")] + [len(r["type"]) for r in rows])
    conn_w = max([len("Connection")] + [len(r["conn"]) for r in rows])
    ip_w = max([len("IP")] + [len(r["ip"]) for r in rows])
    state_w = max([len("State")] + [len(r["state"]) for r in rows])

    header = (
        f"{'Interface':<{iface_w}}  "
        f"{'Type':<{type_w}}  "
        f"{'Connection':<{conn_w}}  "
        f"{'IP':<{ip_w}}  "
        f"{'State':<{state_w}}"
    )
    sep = "─" * len(header)

    lines = [
        f"<span foreground='#a6adc8'>{html.escape(header)}</span>",
        f"<span foreground='#45475a'>{sep}</span>",
    ]

    for r in rows:
        prefix = html.escape(
            f"{r['iface']:<{iface_w}}  "
            f"{r['type']:<{type_w}}  "
            f"{r['conn']:<{conn_w}}  "
            f"{r['ip']:<{ip_w}}  "
        )
        state_padded = html.escape(f"{r['state']:<{state_w}}")
        state_markup = f"<span foreground='{r['color']}'>{state_padded}</span>"
        lines.append(f"{prefix}{state_markup}")

    lines.append("")
    lines.append(
        "<span foreground='#a6adc8'>Left-click: Network Manager UI  ·  Right-click: nmtui (Wi-Fi)</span>"
    )
    return "<tt>" + "\n".join(lines) + "</tt>"


def build_payload() -> dict:
    try:
        devices = get_devices()
    except (subprocess.SubprocessError, FileNotFoundError):
        return {
            "text": "NET N/A",
            "tooltip": "Unable to query NetworkManager",
            "class": "disconnected",
        }

    if not devices:
        return {
            "text": "Disconnected",
            "tooltip": "No network interfaces found",
            "class": "disconnected",
        }

    connected = [d for d in devices if d["state"] == "connected"]
    if not connected:
        return {
            "text": "Disconnected",
            "tooltip": build_tooltip(devices),
            "class": "disconnected",
        }

    primary = next(
        (d for d in connected if d["type"] in ("ethernet", "wifi")),
        connected[0],
    )
    if primary["type"] == "wifi":
        ssid = primary["ssid"] or primary["connection"]
        text = (
            f"{ssid} ({primary['signal']}%)"
            if primary["signal"] is not None
            else ssid
        )
        css_class = "wifi"
    else:
        text = primary["ip"] if primary["ip"] != "-" else primary["connection"]
        css_class = "ethernet"

    return {
        "text": text,
        "tooltip": build_tooltip(devices),
        "class": css_class,
    }


def emit() -> None:
    print(json.dumps(build_payload()), flush=True)


def run_status() -> int:
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(0)))
    emit()
    proc = subprocess.Popen(
        ["nmcli", "monitor"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        while True:
            ready, _, _ = select.select([fd], [], [], SIGNAL_REFRESH_SECONDS)
            if ready:
                line = proc.stdout.readline()
                if not line:
                    break
                # Drain any burst of immediate monitor lines before emitting once
                while select.select([fd], [], [], 0.05)[0]:
                    extra = proc.stdout.readline()
                    if not extra:
                        break
            emit()
    except (KeyboardInterrupt, BrokenPipeError, SystemExit):
        pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
    return 0


def notify(title: str, message: str) -> None:
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", title, message], check=False)
    elif shutil.which("swaynag"):
        subprocess.Popen(
            ["swaynag", "-t", "warning", "-m", message],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def find_app_node(node: dict, app_ids: set[str]) -> dict | None:
    if node.get("app_id") in app_ids:
        return node
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, []):
            found = find_app_node(child, app_ids)
            if found is not None:
                return found
    return None


def toggle_existing(app_ids: set[str]) -> bool:
    try:
        tree_out = subprocess.run(
            ["swaymsg", "-t", "get_tree", "-r"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        existing = find_app_node(json.loads(tree_out), app_ids)
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        return False

    if existing is None:
        return False

    con_id = existing["id"]
    if existing.get("focused"):
        subprocess.run(["swaymsg", f"[con_id={con_id}] kill"], check=False)
    else:
        subprocess.run(
            ["swaymsg", f"[con_id={con_id}] move to workspace current, focus"],
            check=False,
        )
    return True


def launch(cmd: list[str]) -> int:
    subprocess.Popen(
        cmd,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return 0


def open_gui() -> int:
    if toggle_existing(GUI_APP_IDS):
        return 0
    binary = shutil.which("nm-connection-editor")
    if not binary:
        notify(
            "Network Manager",
            "nm-connection-editor is not installed. Run: sudo apt install -y network-manager-gnome",
        )
        return 1
    return launch([binary])


def open_tui() -> int:
    if toggle_existing({TUI_APP_ID}):
        return 0
    nmtui = shutil.which("nmtui")
    if not nmtui:
        notify("Network Manager", "nmtui is not installed.")
        return 1
    ghostty = shutil.which("ghostty")
    if not ghostty:
        notify("Network Manager", "ghostty terminal not found.")
        return 1
    return launch(
        [
            ghostty,
            f"--class={TUI_APP_ID}",
            "--gtk-single-instance=false",
            "--window-width=85",
            "--window-height=26",
            "--title=Network Manager",
            "-e",
            nmtui,
        ]
    )


def main() -> int:
    if "--status" in sys.argv:
        return run_status()
    if "--once" in sys.argv:
        emit()
        return 0
    if "--tui" in sys.argv:
        return open_tui()
    return open_gui()


if __name__ == "__main__":
    sys.exit(main())
