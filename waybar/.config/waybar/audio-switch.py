#!/usr/bin/env python3
"""Waybar custom/audio module: live status tooltip, rofi output switcher, and pavucontrol toggle."""

import html
import json
import shutil
import signal
import subprocess
import sys

PAVUCONTROL_APP_IDS = {"pavucontrol", "org.pulseaudio.pavucontrol"}


def pactl_json(resource: str) -> list[dict]:
    result = subprocess.run(
        ["pactl", "-f", "json", "list", resource],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def get_default_sink() -> str:
    result = subprocess.run(
        ["pactl", "get-default-sink"],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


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


def sink_display_name(sink: dict) -> str:
    desc = sink.get("description") or sink.get("name", "Unknown")
    active_port = sink.get("active_port")
    port_desc = ""
    if active_port:
        for port in sink.get("ports") or []:
            if port.get("name") == active_port:
                port_desc = port.get("description") or ""
                break
    if port_desc and port_desc.lower() not in desc.lower():
        return f"{desc} ({port_desc})"
    return desc


def sink_type_label(sink: dict) -> str:
    props = sink.get("properties") or {}
    bus = (props.get("device.bus") or "").lower()
    name = (sink.get("name") or "").lower()
    port = (sink.get("active_port") or "").lower()
    if bus == "bluetooth" or "bluez" in name:
        return "BT"
    if "hdmi" in name or "hdmi" in port:
        return "HDMI"
    if bus == "usb":
        return "USB"
    if bus == "pci":
        return "Built-in"
    return "Audio"


def sink_volume_pct(sink: dict) -> int | None:
    volume = sink.get("volume") or {}
    for ch in volume.values():
        pct = ch.get("value_percent")
        if pct and pct.endswith("%"):
            try:
                return int(pct[:-1])
            except ValueError:
                pass
    return None


def sink_volume_label(sink: dict) -> str:
    if sink.get("mute"):
        return "muted"
    pct = sink_volume_pct(sink)
    return f"{pct}%" if pct is not None else "-"


def sink_rofi_label(sink: dict, is_default: bool) -> str:
    desc = sink_display_name(sink)
    tags = []
    sink_type = sink_type_label(sink)
    if sink_type == "BT":
        tags.append("BT")
    vol = sink_volume_label(sink)
    if vol and vol != "-":
        tags.append(vol)
    suffix = f" [{' · '.join(tags)}]" if tags else ""
    prefix = "* " if is_default else "  "
    return f"{prefix}{desc}{suffix}"


def build_tooltip(sinks: list[dict], default_sink: str) -> str:
    rows = []
    for sink in sinks:
        is_default = sink.get("name") == default_sink
        is_muted = bool(sink.get("mute"))
        rows.append(
            {
                "name": sink_display_name(sink),
                "type": sink_type_label(sink),
                "vol": sink_volume_label(sink),
                "muted": is_muted,
                "state": "active" if is_default else "idle",
                "state_color": "#a6e3a1" if is_default else "#6c7086",
            }
        )

    name_w = max([len("Output")] + [len(r["name"]) for r in rows])
    type_w = max([len("Type")] + [len(r["type"]) for r in rows])
    vol_w = max([len("Vol")] + [len(r["vol"]) for r in rows])
    state_w = max([len("State")] + [len(r["state"]) for r in rows])

    header = (
        f"{'Output':<{name_w}}  "
        f"{'Type':<{type_w}}  "
        f"{'Vol':>{vol_w}}  "
        f"{'State':<{state_w}}"
    )
    sep = "─" * len(header)

    lines = [
        f"<span foreground='#a6adc8'>{html.escape(header)}</span>",
        f"<span foreground='#45475a'>{sep}</span>",
    ]

    for r in rows:
        prefix = html.escape(f"{r['name']:<{name_w}}  {r['type']:<{type_w}}  ")
        vol_padded = html.escape(f"{r['vol']:>{vol_w}}")
        if r["muted"]:
            vol_markup = f"<span foreground='#f38ba8'>{vol_padded}</span>"
        else:
            vol_markup = vol_padded
        state_padded = html.escape(f"{r['state']:<{state_w}}")
        state_markup = f"<span foreground='{r['state_color']}'>{state_padded}</span>"
        lines.append(f"{prefix}{vol_markup}  {state_markup}")

    lines.append("")
    lines.append(
        "<span foreground='#a6adc8'>Left-click: switch output  ·  Right-click: pavucontrol</span>"
    )
    return "<tt>" + "\n".join(lines) + "</tt>"


def build_payload() -> dict:
    try:
        sinks = pactl_json("sinks")
        default_sink = get_default_sink()
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        return {
            "text": "VOL N/A",
            "tooltip": "Unable to query audio outputs",
            "class": "error",
        }

    if not sinks:
        return {
            "text": "VOL N/A",
            "tooltip": "No audio outputs available",
            "class": "none",
        }

    active = next((s for s in sinks if s.get("name") == default_sink), sinks[0])
    is_muted = bool(active.get("mute"))
    pct = sink_volume_pct(active)

    if is_muted:
        text = "VOL Muted"
        css_class = "muted"
    else:
        text = f"VOL {pct}%" if pct is not None else "VOL --"
        css_class = "bluetooth" if sink_type_label(active) == "BT" else "normal"

    payload: dict = {
        "text": text,
        "tooltip": build_tooltip(sinks, default_sink),
        "class": css_class,
    }
    if pct is not None:
        payload["percentage"] = pct
    return payload


def emit() -> None:
    print(json.dumps(build_payload()), flush=True)


def run_status() -> int:
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(0)))
    emit()
    proc = subprocess.Popen(
        ["pactl", "subscribe"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if " on sink " in line or " on server " in line or " on card " in line:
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


def switch_to_sink(sink_name: str) -> None:
    subprocess.run(["pactl", "set-default-sink", sink_name], check=True)
    try:
        inputs = pactl_json("sink-inputs")
    except (subprocess.SubprocessError, json.JSONDecodeError):
        return
    for stream in inputs:
        idx = stream.get("index")
        if idx is not None:
            subprocess.run(
                ["pactl", "move-sink-input", str(idx), sink_name],
                check=False,
            )


def pick_sink_rofi() -> int:
    try:
        sinks = pactl_json("sinks")
        default_sink = get_default_sink()
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        notify("Audio Output", "Failed to query audio outputs via pactl")
        return 1

    if not sinks:
        notify("Audio Output", "No audio outputs available")
        return 0

    lines = []
    active_idx = 0
    for idx, sink in enumerate(sinks):
        is_default = sink.get("name") == default_sink
        if is_default:
            active_idx = idx
        lines.append(sink_rofi_label(sink, is_default))

    cmd = [
        "rofi",
        "-dmenu",
        "-i",
        "-p",
        "Audio Output",
        "-format",
        "i",
        "-a",
        str(active_idx),
        "-selected-row",
        str(active_idx),
        "-l",
        str(min(len(lines), 8)),
    ]
    result = subprocess.run(
        cmd,
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return 0

    choice = result.stdout.strip()
    if not choice.isdigit():
        return 0

    chosen = sinks[int(choice)]
    switch_to_sink(chosen["name"])
    return 0


def cycle_sink() -> int:
    sinks = pactl_json("sinks")
    if len(sinks) < 2:
        return 0
    default_sink = get_default_sink()
    names = [s["name"] for s in sinks]
    cur = names.index(default_sink) if default_sink in names else -1
    next_sink = sinks[(cur + 1) % len(sinks)]
    switch_to_sink(next_sink["name"])
    return 0


def find_app_node(node: dict, app_ids: set[str]) -> dict | None:
    if node.get("app_id") in app_ids:
        return node
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, []):
            found = find_app_node(child, app_ids)
            if found is not None:
                return found
    return None


def open_or_toggle_mixer() -> int:
    existing = None
    try:
        tree_out = subprocess.run(
            ["swaymsg", "-t", "get_tree", "-r"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        existing = find_app_node(json.loads(tree_out), PAVUCONTROL_APP_IDS)
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        pass

    if existing is not None:
        con_id = existing["id"]
        if existing.get("focused"):
            subprocess.run(["swaymsg", f"[con_id={con_id}] kill"], check=False)
        else:
            subprocess.run(
                ["swaymsg", f"[con_id={con_id}] move to workspace current, focus"],
                check=False,
            )
        return 0

    binary = shutil.which("pavucontrol")
    if not binary:
        notify(
            "Audio Mixer",
            "pavucontrol is not installed. Run: sudo apt install -y pavucontrol",
        )
        return 1

    subprocess.Popen(
        [binary],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return 0


def main() -> int:
    if "--status" in sys.argv:
        return run_status()
    if "--once" in sys.argv:
        emit()
        return 0
    if "--mixer" in sys.argv:
        return open_or_toggle_mixer()
    if "--cycle" in sys.argv:
        return cycle_sink()
    if "--list" in sys.argv:
        sinks = pactl_json("sinks")
        default_sink = get_default_sink()
        for sink in sinks:
            print(sink_rofi_label(sink, sink.get("name") == default_sink))
        return 0
    return pick_sink_rofi()


if __name__ == "__main__":
    sys.exit(main())
