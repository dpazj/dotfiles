#!/usr/bin/env python3
"""Waybar custom/disk module: shows root usage in bar and all mounted disks on hover."""

import html
import json
import subprocess
import sys

EXCLUDED_FSTYPES = {
    "tmpfs",
    "devtmpfs",
    "squashfs",
    "efivarfs",
    "overlay",
    "proc",
    "sysfs",
    "devpts",
    "cgroup",
    "cgroup2",
    "mqueue",
    "hugetlbfs",
    "debugfs",
    "tracefs",
    "securityfs",
    "pstore",
    "autofs",
    "rpc_pipefs",
    "fusectl",
    "configfs",
    "ramfs",
    "fuse.portal",
    "fuse.gvfsd-fuse",
    "fuse.snapfuse",
}

NETWORK_FSTYPES = {"nfs", "nfs4", "cifs", "smb3", "fuse.sshfs", "fuse.rclone"}

WARNING_THRESHOLD = 80
CRITICAL_THRESHOLD = 90


def fmt_size(num_bytes: int) -> str:
    """Format bytes into compact binary units matching df -h."""
    units = ["B", "K", "M", "G", "T", "P"]
    value = float(num_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit in ("B", "K", "M"):
                return f"{value:.0f}{unit}"
            return f"{value:.0f}{unit}" if value >= 100 else f"{value:.1f}{unit}"
        value /= 1024.0
    return f"{num_bytes}B"


def get_disks() -> list[dict]:
    cmd = ["df", "-P", "-T", "-B1"]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    by_device: dict[str, dict] = {}

    for line in result.stdout.splitlines()[1:]:
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        source, fstype, total_s, used_s, avail_s, pct_s, mount = parts

        if fstype in EXCLUDED_FSTYPES:
            continue
        if source.startswith("/dev/loop"):
            continue
        if not (source.startswith("/dev/") or fstype in NETWORK_FSTYPES):
            continue

        try:
            total = int(total_s)
            used = int(used_s)
            avail = int(avail_s)
            pct = int(pct_s.rstrip("%"))
        except ValueError:
            continue

        if total <= 0:
            continue

        entry = {
            "source": source,
            "fstype": fstype,
            "total": total,
            "used": used,
            "avail": avail,
            "pct": pct,
            "mount": mount,
        }

        existing = by_device.get(source)
        if existing is None or mount == "/" or (
            existing["mount"] != "/" and len(mount) < len(existing["mount"])
        ):
            by_device[source] = entry

    disks = list(by_device.values())
    disks.sort(key=lambda d: (0 if d["mount"] == "/" else 1, d["mount"]))
    return disks


def state_class(pct: int) -> str:
    if pct >= CRITICAL_THRESHOLD:
        return "critical"
    if pct >= WARNING_THRESHOLD:
        return "warning"
    return "normal"


def build_tooltip(disks: list[dict]) -> str:
    rows = []
    for d in disks:
        rows.append(
            {
                "mount": d["mount"],
                "usage": f"{fmt_size(d['used'])} / {fmt_size(d['total'])}",
                "avail": fmt_size(d["avail"]),
                "pct": d["pct"],
                "pct_str": f"{d['pct']}%",
            }
        )

    mount_w = max([len("Mount")] + [len(r["mount"]) for r in rows])
    usage_w = max([len("Used / Total")] + [len(r["usage"]) for r in rows])
    avail_w = max([len("Free")] + [len(r["avail"]) for r in rows])
    pct_w = max([len("Use%")] + [len(r["pct_str"]) for r in rows])

    header = (
        f"{'Mount':<{mount_w}}  "
        f"{'Used / Total':>{usage_w}}  "
        f"{'Free':>{avail_w}}  "
        f"{'Use%':>{pct_w}}"
    )
    sep = "─" * len(header)

    lines = [
        f"<span foreground='#a6adc8'>{html.escape(header)}</span>",
        f"<span foreground='#45475a'>{sep}</span>",
    ]

    for r in rows:
        pct_text = html.escape(f"{r['pct_str']:>{pct_w}}")
        if r["pct"] >= CRITICAL_THRESHOLD:
            pct_markup = f"<span foreground='#f38ba8'>{pct_text}</span>"
        elif r["pct"] >= WARNING_THRESHOLD:
            pct_markup = f"<span foreground='#f9e2af'>{pct_text}</span>"
        else:
            pct_markup = pct_text

        prefix = html.escape(
            f"{r['mount']:<{mount_w}}  "
            f"{r['usage']:>{usage_w}}  "
            f"{r['avail']:>{avail_w}}  "
        )
        lines.append(f"{prefix}{pct_markup}")

    return "<tt>" + "\n".join(lines) + "</tt>"


def main() -> int:
    disks = get_disks()
    if not disks:
        print(
            json.dumps(
                {
                    "text": "DISK: N/A",
                    "tooltip": "No mounted disks found",
                    "class": "normal",
                }
            )
        )
        return 0

    primary = next((d for d in disks if d["mount"] == "/"), disks[0])
    text = f"DISK: {fmt_size(primary['used'])}/{fmt_size(primary['total'])}"
    payload = {
        "text": text,
        "tooltip": build_tooltip(disks),
        "percentage": primary["pct"],
        "class": state_class(primary["pct"]),
    }
    print(json.dumps(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
