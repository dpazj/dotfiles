#!/usr/bin/env python3
"""Waybar custom/displays module: shows connected displays and toggles wdisplays."""

import html
import json
import shutil
import signal
import subprocess
import sys

WDISPLAYS_APP_IDS = {"wdisplays", "network.cycles.wdisplays"}


def sway_json(msg_type: str):
    result = subprocess.run(
        ["swaymsg", "-t", msg_type, "-r"],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def format_mode(output: dict) -> str:
    mode = output.get("current_mode")
    if not output.get("active") or not mode:
        return "-"
    width = mode.get("width", 0)
    height = mode.get("height", 0)
    refresh_mhz = mode.get("refresh", 0)
    refresh_hz = round(refresh_mhz / 1000) if refresh_mhz else 0
    return f"{width}x{height}@{refresh_hz}Hz" if refresh_hz else f"{width}x{height}"


def format_scale(output: dict) -> str:
    if not output.get("active"):
        return "-"
    scale = output.get("scale", 1.0)
    return f"{scale:g}x"


def format_pos(output: dict) -> str:
    if not output.get("active"):
        return "-"
    rect = output.get("rect") or {}
    return f"{rect.get('x', 0)},{rect.get('y', 0)}"


def format_state(output: dict) -> tuple[str, str]:
    if not output.get("active"):
        return "disabled", "#6c7086"
    transform = output.get("transform", "normal")
    label = "active" if transform in ("normal", None, "") else f"active ({transform})"
    return label, "#a6e3a1"


def build_tooltip(outputs: list[dict]) -> str:
    rows = []
    for out in outputs:
        state_text, state_color = format_state(out)
        rows.append(
            {
                "name": out.get("name", "?"),
                "mode": format_mode(out),
                "scale": format_scale(out),
                "pos": format_pos(out),
                "state": state_text,
                "state_color": state_color,
            }
        )

    name_w = max([len("Output")] + [len(r["name"]) for r in rows])
    mode_w = max([len("Mode")] + [len(r["mode"]) for r in rows])
    scale_w = max([len("Scale")] + [len(r["scale"]) for r in rows])
    pos_w = max([len("Pos")] + [len(r["pos"]) for r in rows])
    state_w = max([len("State")] + [len(r["state"]) for r in rows])

    header = (
        f"{'Output':<{name_w}}  "
        f"{'Mode':<{mode_w}}  "
        f"{'Scale':>{scale_w}}  "
        f"{'Pos':>{pos_w}}  "
        f"{'State':<{state_w}}"
    )
    sep = "─" * len(header)

    lines = [
        f"<span foreground='#a6adc8'>{html.escape(header)}</span>",
        f"<span foreground='#45475a'>{sep}</span>",
    ]

    for r in rows:
        prefix = html.escape(
            f"{r['name']:<{name_w}}  "
            f"{r['mode']:<{mode_w}}  "
            f"{r['scale']:>{scale_w}}  "
            f"{r['pos']:>{pos_w}}  "
        )
        state_padded = f"{r['state']:<{state_w}}"
        state_markup = (
            f"<span foreground='{r['state_color']}'>"
            f"{html.escape(state_padded)}"
            f"</span>"
        )
        lines.append(f"{prefix}{state_markup}")

    lines.append("")
    lines.append("<span foreground='#a6adc8'>Click to open wdisplays</span>")
    return "<tt>" + "\n".join(lines) + "</tt>"


def build_payload() -> dict:
    try:
        outputs = sway_json("get_outputs")
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        return {
            "text": "DISP: N/A",
            "tooltip": "Unable to query Sway outputs",
            "class": "error",
        }

    total = len(outputs)
    active = sum(1 for o in outputs if o.get("active"))

    if total == 0:
        text = "DISP: 0"
        css_class = "none"
        tooltip = "No displays detected\nClick to open wdisplays"
    else:
        text = f"DISP: {active}" if active == total else f"DISP: {active}/{total}"
        css_class = "multi" if total > 1 else "single"
        tooltip = build_tooltip(outputs)

    return {
        "text": text,
        "tooltip": tooltip,
        "class": css_class,
    }


def find_wdisplays_node(node: dict) -> dict | None:
    if node.get("app_id") in WDISPLAYS_APP_IDS:
        return node
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, []):
            found = find_wdisplays_node(child)
            if found is not None:
                return found
    return None


def open_or_toggle_wdisplays() -> int:
    try:
        tree = sway_json("get_tree")
        existing = find_wdisplays_node(tree)
    except (subprocess.SubprocessError, json.JSONDecodeError, FileNotFoundError):
        existing = None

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

    binary = shutil.which("wdisplays")
    if not binary:
        msg = "wdisplays is not installed. Run: sudo apt install -y wdisplays"
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "Display Config", msg], check=False)
        elif shutil.which("swaynag"):
            subprocess.Popen(
                ["swaynag", "-t", "warning", "-m", msg],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            print(msg, file=sys.stderr)
        return 1

    subprocess.Popen(
        [binary],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return 0


def emit() -> None:
    print(json.dumps(build_payload()), flush=True)


def run_module() -> int:
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(0)))
    emit()
    proc = subprocess.Popen(
        ["swaymsg", "-t", "subscribe", "-m", '["output"]'],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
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


def main() -> int:
    if "--open" in sys.argv:
        return open_or_toggle_wdisplays()
    if "--once" in sys.argv:
        emit()
        return 0
    return run_module()


if __name__ == "__main__":
    sys.exit(main())
