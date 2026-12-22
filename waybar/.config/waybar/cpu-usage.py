#!/usr/bin/env python3
"""Waybar custom/cpu module: live CPU usage, per-core bars, temp, load, and top processes."""

import glob
import html
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

WARNING_THRESHOLD = 70
CRITICAL_THRESHOLD = 90
TEMP_WARNING = 75
TEMP_CRITICAL = 85
INTERVAL_SECONDS = 3.0
MONITOR_APP_ID = "com.jpaz.sysmon"


def read_cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    raw = line.split(":", 1)[1].strip()
                    clean = re.sub(r"\((R|TM|tm|r)\)", "", raw)
                    clean = re.sub(r"\s+CPU\s+@.*$", "", clean)
                    clean = re.sub(r"\s+", " ", clean).strip()
                    return clean
    except OSError:
        pass
    return "CPU"


def read_proc_stat() -> tuple[tuple[int, int], list[tuple[int, int]]]:
    """Return ((total_active, total_all), [(core_active, core_all), ...])."""
    total = (0, 0)
    cores: list[tuple[int, int]] = []
    with open("/proc/stat", encoding="utf-8") as f:
        for line in f:
            if not line.startswith("cpu"):
                break
            parts = line.split()
            vals = [int(x) for x in parts[1:]]
            # idle = idle + iowait; active = total - idle
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            all_time = sum(vals)
            active = all_time - idle
            if parts[0] == "cpu":
                total = (active, all_time)
            else:
                cores.append((active, all_time))
    return total, cores


def compute_usage(
    prev: tuple[tuple[int, int], list[tuple[int, int]]],
    curr: tuple[tuple[int, int], list[tuple[int, int]]],
) -> tuple[int, list[int]]:
    def pct(a: tuple[int, int], b: tuple[int, int]) -> int:
        da = b[0] - a[0]
        dt = b[1] - a[1]
        if dt <= 0:
            return 0
        return max(0, min(100, round(100.0 * da / dt)))

    total_pct = pct(prev[0], curr[0])
    core_pcts = [
        pct(p, c) for p, c in zip(prev[1], curr[1])
    ]
    return total_pct, core_pcts


def read_core_freqs_ghz(num_cores: int) -> list[float | None]:
    freqs: list[float | None] = []
    for i in range(num_cores):
        path = f"/sys/devices/system/cpu/cpu{i}/cpufreq/scaling_cur_freq"
        try:
            with open(path, encoding="utf-8") as f:
                khz = int(f.read().strip())
                freqs.append(khz / 1_000_000.0)
        except (OSError, ValueError):
            freqs.append(None)
    return freqs


def read_cpu_temp_c() -> float | None:
    preferred_types = ("x86_pkg_temp", "k10temp", "coretemp", "acpitz")
    zones: dict[str, float] = {}
    for type_path in sorted(glob.glob("/sys/class/thermal/thermal_zone*/type")):
        zone_dir = os.path.dirname(type_path)
        temp_path = os.path.join(zone_dir, "temp")
        try:
            with open(type_path, encoding="utf-8") as f:
                ztype = f.read().strip()
            with open(temp_path, encoding="utf-8") as f:
                millideg = int(f.read().strip())
            if millideg > 0:
                zones[ztype] = millideg / 1000.0
        except (OSError, ValueError):
            continue

    for pref in preferred_types:
        if pref in zones:
            return zones[pref]

    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            with open(os.path.join(hwmon, "name"), encoding="utf-8") as f:
                name = f.read().strip()
            if name in ("coretemp", "k10temp", "zenpower"):
                with open(os.path.join(hwmon, "temp1_input"), encoding="utf-8") as f:
                    return int(f.read().strip()) / 1000.0
        except (OSError, ValueError):
            continue
    return None


def read_loadavg() -> str:
    try:
        with open("/proc/loadavg", encoding="utf-8") as f:
            parts = f.read().split()
            return f"{parts[0]} {parts[1]} {parts[2]}"
    except OSError:
        return "N/A"


def read_top_processes(limit: int = 5) -> list[tuple[str, str, float]]:
    try:
        res = subprocess.run(
            ["ps", "-eo", "pid,comm,%cpu", "--sort=-%cpu", "--no-headers"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return []

    my_pid = str(os.getpid())
    procs: list[tuple[str, str, float]] = []
    for line in res.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) < 3:
            continue
        pid = parts[0]
        cpu_s = parts[-1]
        comm = " ".join(parts[1:-1])
        if pid == my_pid or comm == "ps":
            continue
        try:
            cpu_val = float(cpu_s)
        except ValueError:
            continue
        if cpu_val <= 0.0:
            continue
        procs.append((comm, pid, cpu_val))
        if len(procs) >= limit:
            break
    return procs


def usage_color(pct: int) -> str:
    if pct >= CRITICAL_THRESHOLD:
        return "#f38ba8"
    if pct >= WARNING_THRESHOLD:
        return "#f9e2af"
    return "#a6e3a1"


def temp_color(temp_c: float) -> str:
    if temp_c >= TEMP_CRITICAL:
        return "#f38ba8"
    if temp_c >= TEMP_WARNING:
        return "#f9e2af"
    return "#a6e3a1"


def usage_bar(pct: int, width: int = 6) -> str:
    filled = max(0, min(width, round(pct * width / 100.0)))
    return "█" * filled + "░" * (width - filled)


def state_class(pct: int) -> str:
    if pct >= CRITICAL_THRESHOLD:
        return "critical"
    if pct >= WARNING_THRESHOLD:
        return "warning"
    return "normal"


def format_core_cell(idx: int, pct: int, freq: float | None) -> str:
    label = f"CPU{idx:<2}"
    bar = usage_bar(pct)
    color = usage_color(pct)
    pct_str = f"{pct:>3}%"
    freq_str = f"{freq:>3.1f}GHz" if freq is not None else "   -  "
    return (
        f"{html.escape(label)} "
        f"<span foreground='{color}'>{bar}</span> "
        f"<span foreground='{color}'>{pct_str}</span> "
        f"<span foreground='#a6adc8'>{html.escape(freq_str)}</span>"
    )


def build_tooltip(
    model: str,
    core_pcts: list[int],
    freqs: list[float | None],
    temp_c: float | None,
    load_str: str,
    procs: list[tuple[str, str, float]],
) -> str:
    valid_freqs = [f for f in freqs if f is not None]
    avg_freq = sum(valid_freqs) / len(valid_freqs) if valid_freqs else None

    meta_parts = [f"<span foreground='#a6adc8'>Load:</span> {html.escape(load_str)}"]
    if avg_freq is not None:
        meta_parts.append(
            f"<span foreground='#a6adc8'>Avg:</span> {avg_freq:.2f} GHz"
        )
    if temp_c is not None:
        tc = temp_color(temp_c)
        meta_parts.append(
            f"<span foreground='#a6adc8'>Temp:</span> "
            f"<span foreground='{tc}'>{temp_c:.0f}°C</span>"
        )

    lines = [
        f"<b>{html.escape(model)}</b>",
        "   ".join(meta_parts),
        "",
    ]

    # Per-core table (2 columns if >4 cores, 1 column otherwise)
    num_cores = len(core_pcts)
    if num_cores > 4:
        col_header = f"{'Core':<5} {'Usage':<11} {'Freq':<6}"
        header = f"{col_header}   {col_header}"
        sep = "─" * len(header)
        lines.append(f"<span foreground='#a6adc8'>{html.escape(header)}</span>")
        lines.append(f"<span foreground='#45475a'>{sep}</span>")
        half = (num_cores + 1) // 2
        for row in range(half):
            left = format_core_cell(row, core_pcts[row], freqs[row])
            right_idx = row + half
            if right_idx < num_cores:
                right = format_core_cell(
                    right_idx, core_pcts[right_idx], freqs[right_idx]
                )
                lines.append(f"{left}   {right}")
            else:
                lines.append(left)
        table_w = len(header)
    else:
        header = f"{'Core':<5} {'Usage':<11} {'Freq':<6}"
        sep = "─" * len(header)
        lines.append(f"<span foreground='#a6adc8'>{html.escape(header)}</span>")
        lines.append(f"<span foreground='#45475a'>{sep}</span>")
        for i in range(num_cores):
            lines.append(format_core_cell(i, core_pcts[i], freqs[i]))
        table_w = max(len(header), 36)

    if procs:
        lines.append("")
        pid_w = max([len("PID")] + [len(p[1]) for p in procs])
        cpu_w = max([len("CPU%")] + [len(f"{p[2]:.1f}%") for p in procs])
        name_w = max(16, table_w - pid_w - cpu_w - 4)
        p_header = f"{'Top Processes':<{name_w}}  {'PID':>{pid_w}}  {'CPU%':>{cpu_w}}"
        p_sep = "─" * len(p_header)
        lines.append(f"<span foreground='#a6adc8'>{html.escape(p_header)}</span>")
        lines.append(f"<span foreground='#45475a'>{p_sep}</span>")
        for comm, pid, cpu_val in procs:
            trimmed = comm[:name_w]
            cpu_str = f"{cpu_val:.1f}%"
            c_color = (
                "#f38ba8"
                if cpu_val >= 90.0
                else "#f9e2af"
                if cpu_val >= 50.0
                else "#ededed"
            )
            prefix = html.escape(f"{trimmed:<{name_w}}  {pid:>{pid_w}}  ")
            cpu_markup = (
                f"<span foreground='{c_color}'>{html.escape(f'{cpu_str:>{cpu_w}}')}</span>"
            )
            lines.append(f"{prefix}{cpu_markup}")

    lines.append("")
    lines.append("<span foreground='#a6adc8'>Click to open system monitor</span>")
    return "<tt>" + "\n".join(lines) + "</tt>"


def build_payload(
    model: str,
    prev: tuple[tuple[int, int], list[tuple[int, int]]],
    curr: tuple[tuple[int, int], list[tuple[int, int]]],
) -> dict:
    total_pct, core_pcts = compute_usage(prev, curr)
    freqs = read_core_freqs_ghz(len(core_pcts))
    temp_c = read_cpu_temp_c()
    load_str = read_loadavg()
    procs = read_top_processes(5)
    return {
        "text": f"CPU: {total_pct}%",
        "tooltip": build_tooltip(model, core_pcts, freqs, temp_c, load_str, procs),
        "percentage": total_pct,
        "class": state_class(total_pct),
    }


def find_app_node(node: dict, app_id: str) -> dict | None:
    if node.get("app_id") == app_id:
        return node
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, []):
            found = find_app_node(child, app_id)
            if found is not None:
                return found
    return None


def open_or_toggle_monitor() -> int:
    try:
        tree_out = subprocess.run(
            ["swaymsg", "-t", "get_tree", "-r"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        existing = find_app_node(json.loads(tree_out), MONITOR_APP_ID)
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

    ghostty = shutil.which("ghostty")
    monitor = shutil.which("btop") or shutil.which("htop") or shutil.which("top")
    if not ghostty or not monitor:
        return 1

    subprocess.Popen(
        [
            ghostty,
            f"--class={MONITOR_APP_ID}",
            "--gtk-single-instance=false",
            "--window-width=110",
            "--window-height=34",
            "--title=System Monitor",
            "-e",
            monitor,
        ],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return 0


def run_status(once: bool = False) -> int:
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(0)))
    model = read_cpu_model()
    prev = read_proc_stat()
    try:
        time.sleep(0.25)
        while True:
            curr = read_proc_stat()
            print(json.dumps(build_payload(model, prev, curr)), flush=True)
            prev = curr
            if once:
                return 0
            time.sleep(INTERVAL_SECONDS)
    except (KeyboardInterrupt, BrokenPipeError, SystemExit):
        return 0


def main() -> int:
    if "--monitor" in sys.argv:
        return open_or_toggle_monitor()
    if "--once" in sys.argv:
        return run_status(once=True)
    return run_status(once=False)


if __name__ == "__main__":
    sys.exit(main())
