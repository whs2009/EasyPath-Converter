"""Check that the General writer's receipt represents a completed pixel replay."""
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from easypath.wsi.ep_container import EPFile
from easypath.wsi.ep_format import EPError, EPLevel, EPMetadata, SOLID_STORAGE, pyramid_levels
from easypath.wsi.ep_generation import generation_threads
from easypath.wsi.ep_quality import LOSSY_PROFILE
from easypath.wsi.ep_stream_writer import write_ep_streaming_artifact


def check():
    rgb = np.arange(189, dtype=np.uint8).reshape(9, 7, 3)
    meta = EPMetadata(source_color_policy="declared-srgb", levels=(EPLevel(width=7, height=9),))
    def write(path):
        return write_ep_streaming_artifact(path, meta, lambda p, x, y, w, h: rgb[y:y+h, x:x+w],
                                           max_file_bytes=10_000_000, max_workspace_bytes=10_000_000)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "single.partial"
        report = write(path)
        assert report["verified"] is True and report["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        with EPFile(path) as f:
            np.testing.assert_array_equal(f.read_region(0, 0, 0, 7, 9), rgb)
        with patch.object(EPFile, "validate_all_tiles", lambda *a, **kw: None):
            try:
                write(Path(tmp) / "incomplete.partial")
            except EPError as exc:
                if "missed tiles" not in str(exc): raise
            else:
                raise AssertionError("Missing final pixel replay was accepted")


def check_parallel():
    for cores, on, off in [(1, 1, 1), (7, 1, 1), (8, 2, 2), (12, 6, 2), (32, 26, 2)]:
        with patch("easypath.wsi.ep_generation.available_cpus", return_value=cores):
            assert (generation_threads(True), generation_threads(False)) == (on, off)
    rgb = np.random.default_rng(8).integers(0, 256, (775, 1061, 3), dtype=np.uint8)
    rgb[:512, :512] = 240
    with TemporaryDirectory() as tmp, patch("easypath.wsi.ep_generation.available_cpus", return_value=10):
        for mode, options in (("lossless", {}), ("lossy", dict(profile=LOSSY_PROFILE, maximum_nrmse_percent=5)),
                              ("reduced", dict(profile="rgb-jxl-precision-v1", channel_bits=7, maximum_nrmse_percent=0))):
            meta = EPMetadata(source_color_policy="declared-srgb", levels=pyramid_levels(1061, 775),
                              storage_encoding=SOLID_STORAGE, **options)
            def write(name, parallel, progress):
                return write_ep_streaming_artifact(Path(tmp) / (name + ".partial"), meta,
                    lambda p, x, y, w, h: rgb[y:y+h, x:x+w], max_file_bytes=64_000_000,
                    max_workspace_bytes=64_000_000, parallel_generate=parallel, progress=progress)

            results = []
            for parallel in (False, True):
                steps = []
                result = write(mode + str(parallel), parallel, lambda n, total: steps.append(n))
                assert steps == list(range(1, result["tile_count"] * 3 + 1))
                assert result["verified"] and result["streaming"]["codec_lanes"] == (3 if parallel else 1)
                results.append((result["sha256"], result["rgb_sse"]))
            assert results[0] == results[1], (mode, results)

        def cancel(n, total):
            if n == 2:
                raise InterruptedError("Canceled")
        try:
            write("canceled", True, cancel)
        except InterruptedError:
            pass
        else:
            raise AssertionError("Canceled write completed")


if __name__ == "__main__":
    check()
    check_parallel()
