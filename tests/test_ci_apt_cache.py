"""Check the CI APT cache without installing system packages."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


class AptCacheTest(unittest.TestCase):
    def test_cache_is_prepared_before_system_dependencies(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        steps = workflow["jobs"]["test"]["steps"]
        by_name = {step.get("name"): step for step in steps}
        prepare = by_name["Prepare APT cache"]
        cache = by_name["Cache APT downloads"]
        self.assertLess(steps.index(prepare), steps.index(cache))
        self.assertLess(
            steps.index(cache), steps.index(by_name["Install CI dependencies"])
        )
        self.assertEqual(cache["with"]["path"], "~/.cache/apt-ci/staging/*.deb")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sudo = root / "sudo"
            sudo.write_text(
                '#!/bin/sh\n[ "$#" -eq 2 ] && [ "$1" = tee ] && '
                '[ "$2" = /etc/apt/apt.conf.d/99-openwisp-cache ] || exit 1\n'
                'cat > "$APT_CONFIG"\n'
            )
            sudo.chmod(0o755)
            config = root / "apt.conf"
            result = subprocess.run(
                ["bash", "-e", "-c", prepare["run"]],
                env={
                    **os.environ,
                    "HOME": directory,
                    "PATH": f"{directory}:{os.environ['PATH']}",
                    "APT_CONFIG": str(config),
                },
                check=True,
                capture_output=True,
            )
            self.assertEqual(result.stdout, b"")
            self.assertEqual(result.stderr, b"")
            self.assertTrue((root / ".cache/apt-ci/staging/partial").is_dir())
            self.assertEqual(
                config.read_text(),
                f'Dir::Cache::archives "{directory}/.cache/apt-ci/staging/";\n'
                'Binary::apt::APT::Keep-Downloaded-Packages "true";\n',
            )
