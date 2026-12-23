"""Tests of scripts/check_mirror.py, which checks every linux-64 package of every workflow's
pixi.lock exists in the conda-forge OCI mirror PowerShift installs from. These run offline:
the registry is stood in for."""

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_mirror  # noqa: E402

LOCK = """version: 6
environments:
  default:
    channels:
    - url: https://conda.anaconda.org/conda-forge/
    packages:
      linux-64:
      - conda: https://conda.anaconda.org/conda-forge/linux-64/python-3.13.18-hf47f18c_101_cp313.conda
      - conda: https://conda.anaconda.org/conda-forge/linux-64/ld_impl_linux-64-2.46.1-default_hbd61a6d_103.conda
      - conda: https://conda.anaconda.org/conda-forge/noarch/ca-certificates-2026.11.20-hbd8a1cb_0.conda
      - conda: https://conda.anaconda.org/conda-forge/linux-64/tk-8.6.13-noxft_h1df4ec4_4.conda
      osx-arm64:
      - conda: https://conda.anaconda.org/conda-forge/osx-arm64/python-3.13.18-h0_cp313.conda
packages: []
"""


class PackagesTest(unittest.TestCase):
    def test_linux_64_packages_of_every_environment_with_their_folder(self):
        with tempfile.TemporaryDirectory() as d:
            lock = pathlib.Path(d) / "pixi.lock"
            lock.write_text(LOCK)
            self.assertEqual(sorted(check_mirror.packages(lock)), [
                ("linux-64", "ld_impl_linux-64", "2.46.1", "default_hbd61a6d_103"),
                ("linux-64", "python", "3.13.18", "hf47f18c_101_cp313"),
                ("linux-64", "tk", "8.6.13", "noxft_h1df4ec4_4"),
                ("noarch", "ca-certificates", "2026.11.20", "hbd8a1cb_0"),
            ])

    def test_a_name_starting_with_an_underscore_is_kept_under_zzz(self):
        self.assertEqual(check_mirror.repository("linux-64", "_openmp_mutex"), "channel-mirrors/conda-forge/linux-64/zzz_openmp_mutex")
        self.assertEqual(check_mirror.repository("noarch", "tzdata"), "channel-mirrors/conda-forge/noarch/tzdata")

    def test_tags_escape_what_oci_tags_cannot_hold(self):
        self.assertEqual(check_mirror.tag("1.0+cpu", "py_0"), "1.0__p__cpu-py_0")
        self.assertEqual(check_mirror.tag("2!1.0", "h=1"), "2__e__1.0-h__eq__1")


class MissingTest(unittest.TestCase):
    def test_reports_each_package_the_mirror_lacks(self):
        have = {("linux-64", "python", "3.13.18-hf47f18c_101_cp313"), ("noarch", "ca-certificates", "2026.11.20-hbd8a1cb_0")}
        pkgs = {("linux-64", "python", "3.13.18", "hf47f18c_101_cp313"),
                ("noarch", "ca-certificates", "2026.11.20", "hbd8a1cb_0"),
                ("linux-64", "libstdcxx", "16.2.0", "h934c35e_10")}
        found = check_mirror.missing(pkgs, lambda sub, name, t: (sub, name, t) in have)
        self.assertEqual(found, [("linux-64", "libstdcxx", "16.2.0", "h934c35e_10")])


if __name__ == "__main__":
    unittest.main()
