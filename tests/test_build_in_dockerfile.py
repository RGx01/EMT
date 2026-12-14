"""
The build's settings in the Dockerfile, not build.yaml (14 Dec 2026, the Supervisor's log: "uses build.yaml which is
deprecated. Move build parameters into the Dockerfile directly").

build.yaml named the base image for each architecture (amd64-base:3.22, aarch64-base:3.22) and the image's source
label. The Dockerfile now names Home Assistant's multi-architecture base at the same Alpine, 3.22 (the same image on
both: checked in the registry the day it moved), with a plain FROM, and the label; build.yaml is gone. Deleting
build.yaml alone would have built on the Dockerfile's old default, `base:latest`, and so on whatever Alpine and Python
came next.

Discriminating: every test fails on the parent (build.yaml there; the Dockerfile's FROM is `$BUILD_FROM`, defaulting to
`base:latest`, with no label).
"""
import os
import re
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCKERFILE = open(os.path.join(_ROOT, "Dockerfile"), encoding="utf-8").read()


class TheBuild(unittest.TestCase):

    def test_build_yaml_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(_ROOT, "build.yaml")))
        self.assertFalse(os.path.exists(os.path.join(_ROOT, "build.json")))

    def test_the_base_is_pinned_to_alpine_3_22(self):
        froms = re.findall(r"^FROM\s+(\S+)", DOCKERFILE, re.M)
        self.assertEqual(froms, ["ghcr.io/home-assistant/base:3.22"])
        self.assertNotRegex(DOCKERFILE, r"(?m)^ARG BUILD_FROM")      # a Supervisor passing its own would win

    def test_the_label_names_this_repository(self):
        self.assertIn('LABEL org.opencontainers.image.source="https://github.com/RGx01/EMT"', DOCKERFILE)


if __name__ == "__main__":
    unittest.main()
