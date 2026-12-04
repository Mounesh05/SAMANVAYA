"""Pytest plugin: point the benchmark runner at the separately tagged Phase 3 images (MAS-01 isolation)."""
import os
from intelligence.algorithms import runner

tag = os.environ["PHASE3_IMAGE_TAG"]
runner.IMAGES.update(python=f"samanvaya-benchmark-python:{tag}", javascript=f"samanvaya-benchmark-node:{tag}",
                     typescript=f"samanvaya-benchmark-node:{tag}")
assert all(v.endswith(tag) for v in runner.IMAGES.values())
