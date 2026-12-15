"""Check the vendored guest packages against their recorded upstream wheels.

For every entry in licenses/vendored-python.json:

1. drift    - fetch the recorded wheel, verify its sha256, and compare its
              importable files with the copy under runtime/guest/
              (byte-for-byte; __pycache__ and *.dist-info are ignored).
2. outdated - ask PyPI for the newest release of the package.
3. advisory - ask OSV (osv.dev) for known vulnerabilities in the pinned
              version.

Drift and advisories fail the check (exit 1). A newer release only
reports, unless --strict. Needs network access; wheels are cached in
--cache (default ~/.cache/anybao-vendored).
"""

import argparse
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "licenses/vendored-python.json"
GUEST = ROOT / "runtime/guest"
OSV_QUERY = "https://api.osv.dev/v1/query"
UA = {"User-Agent": "anybao-check-vendored"}


def fetch(url, data=None):
    headers = dict(UA)
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def wheel_bytes(artifact, cache):
    path = cache / artifact["filename"]
    if path.exists():
        data = path.read_bytes()
    else:
        data = fetch(artifact["url"])
        cache.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    got = hashlib.sha256(data).hexdigest()
    if got != artifact["sha256"]:
        raise ValueError(f"wheel sha256 {got} != recorded {artifact['sha256']}")
    return data


def wheel_files(data):
    """Importable files of a wheel: path -> bytes, dist-info dropped."""
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as whl:
        for name in whl.namelist():
            if name.endswith("/") or ".dist-info/" in name:
                continue
            out[name] = whl.read(name)
    return out


def vendored_files(roots):
    """Files under runtime/guest/ for the wheel's top-level names."""
    out = {}
    for top in roots:
        path = GUEST / top
        if path.is_file():
            out[top] = path.read_bytes()
        elif path.is_dir():
            for f in path.rglob("*"):
                if f.is_file() and "__pycache__" not in f.parts:
                    out[str(f.relative_to(GUEST))] = f.read_bytes()
    return out


def check_drift(pkg, cache):
    upstream = wheel_files(wheel_bytes(pkg["artifact"], cache))
    roots = {name.split("/")[0] for name in upstream}
    local = vendored_files(roots)
    missing = sorted(set(upstream) - set(local))
    extra = sorted(set(local) - set(upstream))
    changed = sorted(n for n in set(upstream) & set(local) if upstream[n] != local[n])
    return roots, len(upstream), missing, extra, changed


def latest(name):
    info = json.loads(fetch(f"https://pypi.org/pypi/{name}/json"))
    return info["info"]["version"]


def advisories(name, version):
    body = json.dumps({"package": {"name": name, "ecosystem": "PyPI"}, "version": version})
    vulns = json.loads(fetch(OSV_QUERY, body.encode())).get("vulns", [])
    out = []
    for v in vulns:
        aliases = [a for a in v.get("aliases", []) if a.startswith("CVE-")]
        out.append((v["id"], ",".join(aliases), v.get("summary", "").strip()))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache/anybao-vendored")
    parser.add_argument("--strict", action="store_true", help="a newer release also fails")
    parser.add_argument("--offline", action="store_true", help="drift only, cached wheels")
    args = parser.parse_args()

    failed = False
    for pkg in json.loads(RECORD.read_text()):
        name, version = pkg["name"], pkg["version"]
        print(f"== {name} {version}")
        try:
            roots, count, missing, extra, changed = check_drift(pkg, args.cache)
            ok = not (missing or extra or changed)
            where = ", ".join(sorted(roots))
            print(f"   drift:    {'ok' if ok else 'DRIFT'} ({count} files in {where})")
            for label, names in (("missing", missing), ("extra", extra), ("changed", changed)):
                for n in names:
                    print(f"     {label}: {n}")
            failed |= not ok
        except Exception as error:  # noqa: BLE001 - report and keep going
            print(f"   drift:    ERROR {error}")
            failed = True
        if args.offline:
            continue
        try:
            newest = latest(name)
            behind = newest != version
            print(f"   latest:   {newest}{'  <- newer release' if behind else ''}")
            failed |= behind and args.strict
        except Exception as error:  # noqa: BLE001
            print(f"   latest:   ERROR {error}")
        try:
            found = advisories(name, version)
            print(f"   advisory: {'none' if not found else f'{len(found)} KNOWN'}")
            for vid, cves, summary in found:
                print(f"     {vid} {cves} {summary[:90]}")
            failed |= bool(found)
        except Exception as error:  # noqa: BLE001
            print(f"   advisory: ERROR {error}")
            failed = True
    print("FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
