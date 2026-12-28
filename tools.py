#!/usr/bin/env python3
"""Index the tools installed in this Kali box, read from the package database.

  tools.py search KEYWORDS     installed packages whose command/name/summary match
  tools.py have NAME           print the package and summary if NAME is installed
  tools.py index [FILE]        write a browsable index (default: next to this file)

Only commands on PATH (/usr/bin, /usr/sbin, /bin, /sbin) are indexed, so library and
data packages are left out. "kali" marks a package the Kali team maintains, which is a
good hint that it is a security tool rather than a general system utility.
"""
import argparse, os, pathlib, re, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parent
BINDIRS = ("/usr/bin/", "/usr/sbin/", "/bin/", "/sbin/")


def packages():
    """Every installed package that puts at least one command on PATH.

    Yields dicts: name, section, summary, kali (bool), commands (sorted list)."""
    out = subprocess.run(
        ["dpkg-query", "-W", "-f",
         "${binary:Package}\t${Section}\t${Maintainer}\t${binary:Summary}\n"],
        capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        name, section, maint, summary = parts
        # The file listing a package's contents; may be arch-qualified (name:arm64.list).
        info = pathlib.Path("/var/lib/dpkg/info")
        listing = info / f"{name}.list"
        if not listing.exists():
            listing = next(iter(info.glob(f"{name.split(':')[0]}:*.list")), None)
        cmds = set()
        if listing and listing.exists():
            for p in listing.read_text(errors="replace").splitlines():
                if p.startswith(BINDIRS) and not p.endswith("/"):
                    cmds.add(p.rsplit("/", 1)[1])
        if cmds:
            yield {"name": name, "section": section, "summary": summary,
                   "kali": "kali" in maint.lower(), "commands": sorted(cmds)}


def load():
    return sorted(packages(), key=lambda p: p["name"])


def rank(pkgs, words):
    """Packages matching the keywords, best first. Prefers all words, but a package
    matching only some still ranks (so 'smb enumerate' surfaces the SMB tools)."""
    words = [w.lower() for w in words if w]
    scored = []
    for p in pkgs:
        cmds = {c.lower() for c in p["commands"]}
        hay_cmds = " ".join(cmds)
        hay_all = f"{p['name']} {p['summary']} {hay_cmds}".lower()
        matched = sum(w in hay_all for w in words)
        if not matched:
            continue
        score = 0
        for w in words:
            if w in cmds or w == p["name"].lower():
                score += 100                       # exact command or package name
            elif w in hay_cmds or w in p["name"].lower():
                score += 10                        # partial command or name
            elif w in hay_all:
                score += 1                         # summary only
        score += 5 if p["kali"] else 0
        # All keywords matched beats a partial match, whatever the score.
        scored.append((-matched, -score, p["name"], p))
    return [p for *_, p in sorted(scored)]


def fmt(p):
    cmds = ", ".join(p["commands"][:12]) + (" …" if len(p["commands"]) > 12 else "")
    tag = "[kali] " if p["kali"] else ""
    return f"{tag}{p['name']} — {p['summary']}\n    commands: {cmds}"


def cmd_search(a):
    words = a.keywords
    hits = rank(load(), words)
    if not hits:
        sys.exit(f"no installed package matches: {' '.join(words)}")
    for p in hits[:a.n]:
        print(fmt(p))


def cmd_have(a):
    name = a.name.strip("`[] ")
    which = subprocess.run(["bash", "-lc", f"command -v {name!r} >/dev/null"]).returncode == 0
    for p in load():
        if name in p["commands"] or name == p["name"]:
            print(f"{p['name']} — {p['summary']} (command: {name})")
            return
    sys.exit(f"{name} is not installed in this Kali"
             + ("" if not which else " as a package, but is on PATH"))


def cmd_index(a):
    pkgs = load()
    dest = pathlib.Path(a.file) if a.file else HERE / "TOOLS.md"
    kali = [p for p in pkgs if p["kali"]]
    other = [p for p in pkgs if not p["kali"]]
    lines = [
        "# Installed tools",
        "",
        f"Read from the Kali package database: {len(pkgs)} installed packages provide "
        f"commands, {len(kali)} of them maintained by the Kali team (the security tools). "
        "Only commands on PATH are listed, not libraries or data files.",
        "",
        "Search from the assistant with `search_tools`, or here with "
        "`python3 tools.py search <keywords>`. This is a snapshot; regenerate after "
        "`apt install` with `./htb tools`.",
        "",
        "## Kali security tools",
        "",
    ]
    lines += [f"- {fmt(p)}" for p in kali]
    lines += ["", "## Other command-line packages", ""]
    lines += [f"- {p['name']} — {p['summary']}" for p in other]
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {dest} ({len(pkgs)} packages, {len(kali)} Kali-maintained)")


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search"); s.add_argument("keywords", nargs="+"); s.add_argument("-n", type=int, default=10)
    s = sub.add_parser("have"); s.add_argument("name")
    s = sub.add_parser("index"); s.add_argument("file", nargs="?")
    a = p.parse_args()
    {"search": cmd_search, "have": cmd_have, "index": cmd_index}[a.cmd](a)


if __name__ == "__main__":
    main()
