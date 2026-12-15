"""Check the vendored guest packages against their upstreams.

For every entry in licenses/vendored-python.json:

1. drift    - fetch the recorded wheel, verify its sha256, and compare its
              importable files with the copy under runtime/guest/
              (byte-for-byte; __pycache__ and *.dist-info are ignored).
2. outdated - ask PyPI for the newest release of the package.
3. advisory - ask OSV (osv.dev) AND the package's own GitHub repository
              (the `github` field) for advisories that cover the pinned
              version. Both: an advisory published on a repository may
              reach OSV late or never.

Drift, advisories and a check that could not run fail (exit 1). A newer
release only reports, unless --strict. Needs network access; wheels are
cached in --cache. GH_TOKEN, when set, raises GitHub's rate limit.
--report writes the findings as Markdown for tools/vendored-issue.sh.
"""

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "licenses/vendored-python.json"
GUEST = ROOT / "runtime/guest"
OSV_QUERY = "https://api.osv.dev/v1/query"
GITHUB = "https://api.github.com/"
# other packages that share a vendored package's repository
OTHER_PACKAGES = {"pypdf2"}


def fetch(url, data=None):
    """(body, next page url or None); a transient failure is retried."""
    headers = {"User-Agent": "vendored-check"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if url.startswith(GITHUB) and os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    req = urllib.request.Request(url, data=data, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                link = re.search(r'<([^>]+)>; rel="next"', resp.headers.get("Link") or "")
                return resp.read(), link and link.group(1)
        except OSError as error:
            gone = isinstance(error, urllib.error.HTTPError) and error.code < 500
            if gone or attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def wheel_bytes(artifact, cache):
    path = cache / artifact["filename"]
    data = path.read_bytes() if path.exists() else fetch(artifact["url"])[0]
    got = hashlib.sha256(data).hexdigest()
    if got != artifact["sha256"]:
        raise ValueError(f"wheel sha256 {got} != recorded {artifact['sha256']}")
    cache.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def wheel_files(data):
    """Importable files of a wheel: path -> bytes, dist-info dropped."""
    with zipfile.ZipFile(io.BytesIO(data)) as whl:
        return {n: whl.read(n) for n in whl.namelist()
                if not n.endswith("/") and ".dist-info/" not in n}


def vendored_files(roots):
    """Files under runtime/guest/ for the wheel's top-level names."""
    out = {}
    for top in roots:
        path = GUEST / top
        for f in [path] if path.is_file() else path.rglob("*"):
            if f.is_file() and "__pycache__" not in f.parts:
                out[f.relative_to(GUEST).as_posix()] = f.read_bytes()
    return out


def drift(pkg, cache):
    """["changed: pypdf/_page.py", …]; empty when the copy is verbatim."""
    upstream = wheel_files(wheel_bytes(pkg["artifact"], cache))
    local = vendored_files({name.split("/")[0] for name in upstream})
    return ([f"missing: {n}" for n in sorted(set(upstream) - set(local))]
            + [f"extra: {n}" for n in sorted(set(local) - set(upstream))]
            + [f"changed: {n}" for n in sorted(set(upstream) & set(local))
               if upstream[n] != local[n]])


def affected(version, ranges):
    """Does a GitHub `vulnerable_version_range` cover `version`? The field
    is typed by hand: "< 7.0", ">= 2.0, <= 4.1.1", "= 4.1.2", a bare
    "2.8.4". A range nobody can read counts as affected, so that a person
    looks at it."""
    parts = [p.strip() for p in (ranges or "").split(",") if p.strip()]
    parts = [re.sub(r"^=?(?=\s*\d)", "==", p) if re.match(r"=?\s*\d", p) else p for p in parts]
    try:
        return not parts or SpecifierSet(",".join(parts)).contains(version, prereleases=True)
    except InvalidSpecifier:
        return True


def osv_advisories(name, version):
    """id -> (summary, every id it goes by)"""
    body = json.dumps({"package": {"name": name, "ecosystem": "PyPI"}, "version": version})
    vulns = json.loads(fetch(OSV_QUERY, body.encode())[0]).get("vulns", [])
    return {v["id"]: (v.get("summary") or "", {v["id"], *v.get("aliases", [])}) for v in vulns}


def repo_advisories(repo, version):
    """The same, from the repository. An entry is skipped only for a name
    in OTHER_PACKAGES: the name is typed by hand too, and some of pypdf's
    say "pypi"."""
    out, url = {}, f"{GITHUB}repos/{repo}/security-advisories?per_page=100"
    while url:
        body, url = fetch(url)
        for a in json.loads(body):
            entries = a.get("vulnerabilities") or [{}]
            hit = any(affected(version, v.get("vulnerable_version_range")) for v in entries
                      if ((v.get("package") or {}).get("name") or "").lower()
                      not in OTHER_PACKAGES)
            if a.get("withdrawn_at") or not hit:
                continue
            out[a["ghsa_id"]] = (a.get("summary") or "", {a["ghsa_id"], a.get("cve_id")})
    return out


def advisories(pkg):
    """[(id, summary)], an advisory both sources know listed once."""
    found = osv_advisories(pkg["name"], pkg["version"])
    if pkg["github"]:
        known = set().union(*(ids for _, ids in found.values()))
        for gid, (summary, ids) in repo_advisories(pkg["github"], pkg["version"]).items():
            if not ids & known:
                found[gid] = (summary, ids)
    return sorted((i, summary) for i, (summary, _) in found.items())


def check(pkg, cache, offline=False):
    """(findings [(key, text)], newest release or None)"""
    name = pkg["name"]
    findings, newest = [], None

    def step(what, fn):
        try:
            return fn()
        except Exception as error:  # noqa: BLE001 - a blind check is a finding
            findings.append((f"error:{name}:{what}", f"the {what} check could not run: {error}"))

    changed = step("drift", lambda: drift(pkg, cache))
    if changed:
        more = f" (and {len(changed) - 5} more)" if len(changed) > 5 else ""
        findings.append((f"drift:{name}", "differs from its wheel: " + "; ".join(changed[:5])
                         + more))
    if not offline:
        newest = step("release", lambda: json.loads(
            fetch(f"https://pypi.org/pypi/{name}/json")[0])["info"]["version"])
        for vid, summary in step("advisory", lambda: advisories(pkg)) or []:
            findings.append((f"{vid}:{name}", f"{vid} {summary}".strip()))
    return findings, newest


def plain(text):
    """Text from outside, safe in an issue: one line, no markup, no @mention."""
    text = re.sub(r"[\[\]<>`*|]", "", " ".join(text.split()))
    return text.replace("@", "(at)")[:300]


def report(rows):
    """Markdown. The first line carries the findings' keys: the issue
    script compares it to tell a new finding from a known one."""
    keys = sorted(key for _, findings, _ in rows for key, _ in findings)
    lines = [f"<!-- vendored-check: {' '.join(keys)} -->",
             "`make vendored-check` found problems in the packages vendored into the "
             "guest kernel (`runtime/guest/VENDORED.md`).", "",
             "| package | vendored | newest | findings |", "|---|---|---|---|"]
    lines += [f"| {p['name']} | {p['version']} | {newest or '?'} | {len(findings)} |"
              for p, findings, newest in rows]
    for p, findings, _ in rows:
        if findings:
            lines += ["", f"**{p['name']} {p['version']}**", ""]
            lines += [f"- {plain(text)}" for _, text in findings]
    lines += ["", "To upgrade, follow `licenses/README.md` (Kernel or vendored Python updates). "
                  "The weekly check closes this issue when nothing is left."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache/anybao-vendored")
    parser.add_argument("--strict", action="store_true", help="a newer release also fails")
    parser.add_argument("--offline", action="store_true", help="drift only, cached wheels")
    parser.add_argument("--report", type=Path, help="write the findings as Markdown")
    args = parser.parse_args()

    rows, failed = [], False
    for pkg in json.loads(RECORD.read_text()):
        findings, newest = check(pkg, args.cache, args.offline)
        rows.append((pkg, findings, newest))
        behind = newest is not None and newest != pkg["version"]
        failed |= bool(findings) or (behind and args.strict)
        print(f"{pkg['name']} {pkg['version']}: {len(findings)} finding(s)"
              + (f", newest release {newest}" if behind else "")
              + ("" if pkg["github"] or args.offline else " (OSV only: no GitHub repository)"))
        for _, text in findings:
            print(f"  - {text}")
    if args.report:
        args.report.write_text(report(rows))
    print("FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
