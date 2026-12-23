"""Checks every linux-64 package pinned in every workflow's pixi.lock exists in the conda-forge
OCI mirror PowerShift installs from (ghcr.io/channel-mirrors/conda-forge). A build missing
there cannot be installed in a run, however correct the lock is.

Each package is one OCI repository, conda-forge/<subdir>/<name> (a name starting with _ is
kept as zzz<name>), tagged <version>-<build> with + as __p__, ! as __e__ and = as __eq__. An anonymous pull token is fetched per
repository (once), and the manifests are checked with HEAD, many at once.

Usage: python scripts/check_mirror.py [pixi.lock ...]   (default: every workflow's)
"""

import concurrent.futures
import functools
import json
import pathlib
import sys
import urllib.error
import urllib.request

import yaml

REGISTRY = "https://ghcr.io"
MIRROR = "channel-mirrors/conda-forge"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
TIMEOUT = 20


def packages(lock):
    """(subdir, name, version, build) of every linux-64 package the lock pins, in any
    environment. A linux-64 environment also holds noarch packages, kept in noarch."""
    found = set()
    for env in (yaml.safe_load(pathlib.Path(lock).read_text()).get("environments") or {}).values():
        for entry in (env.get("packages") or {}).get("linux-64", []):
            url = entry.get("conda") if isinstance(entry, dict) else None
            if not url:
                continue
            subdir, filename = url.rstrip("/").split("/")[-2:]
            stem = filename.removesuffix(".conda").removesuffix(".tar.bz2")
            name, version, build = stem.rsplit("-", 2)
            found.add((subdir, name, version, build))
    return found


def repository(subdir, name):
    """The package's repository in the mirror. OCI names cannot start with _, so the mirror
    keeps such a package as zzz<name> (_openmp_mutex is zzz_openmp_mutex)."""
    return f"{MIRROR}/{subdir}/{'zzz' + name if name.startswith('_') else name}"


def tag(version, build):
    return f"{version}-{build}".replace("+", "__p__").replace("!", "__e__").replace("=", "__eq__")


def missing(pkgs, exists):
    """The packages exists(subdir, name, tag) says the mirror lacks, sorted; checked at once."""
    pkgs = sorted(pkgs)
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        there = list(pool.map(lambda p: exists(p[0], p[1], tag(p[2], p[3])), pkgs))
    return [p for p, ok in zip(pkgs, there) if not ok]


@functools.lru_cache(maxsize=None)
def token(repo):
    """An anonymous pull token for one repository, fetched once."""
    with urllib.request.urlopen(f"{REGISTRY}/token?scope=repository:{repo}:pull", timeout=TIMEOUT) as r:
        return json.load(r)["token"]


def registry_exists(subdir, name, ref):
    """Whether the mirror has the manifest, with an anonymous token for its repository. A
    failure to reach the registry is tried twice more, then counts as missing."""
    repo = repository(subdir, name)
    for attempt in range(3):
        try:
            req = urllib.request.Request(f"{REGISTRY}/v2/{repo}/manifests/{ref}", method="HEAD",
                                         headers={"Authorization": f"Bearer {token(repo)}", "Accept": MANIFEST})
            with urllib.request.urlopen(req, timeout=TIMEOUT):
                return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
            if attempt == 2:
                return False
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 2:
                return False


def main(argv):
    root = pathlib.Path(__file__).resolve().parents[1]
    locks = [pathlib.Path(a) for a in argv] or sorted(root.glob("workflows/*/pixi.lock"))
    where = {}
    for lock in locks:
        for p in packages(lock):
            where.setdefault(p, []).append(lock.parent.name)
    gone = missing(where, registry_exists)
    for subdir, name, version, build in gone:
        print(f"{name} {version} {build} ({subdir}): not in the mirror; used by "
              f"{', '.join(sorted(where[(subdir, name, version, build)]))}")
    if gone:
        print(f"{len(gone)} of {len(where)} packages are missing from {REGISTRY}/{MIRROR}: relock those "
              "workflows against the mirror (see the README's Development section).")
        return 1
    print(f"All {len(where)} linux-64 packages are in {REGISTRY}/{MIRROR}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
