"""Test file cache consistency and buffer differences with and without SIMD."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from uewasm.recomp.build import emsdk_env, jspi_flag


class WasmCacheTests(unittest.TestCase):
    def test_files_and_buffers(self):
        env, emcc, node = emsdk_env()
        runtime = ROOT / "runtime"
        for simd in (True, False):
            with self.subTest(simd=simd), tempfile.TemporaryDirectory() as directory:
                js = Path(directory) / "test.js"
                subprocess.run([
                    emcc, "-O2", "-sJSPI", "-sENVIRONMENT=node", "-sFORCE_FILESYSTEM",
                    *(["-msimd128"] if simd else []), "-I", str(runtime),
                    str(Path(__file__).with_name("cache_fixture.c")), str(runtime / "host_fs.c"),
                    str(runtime / "host_remote.c"), "--js-library", str(runtime / "web/uew_host.js"),
                    "-o", str(js),
                ], check=True, env=env)
                subprocess.run([node, *jspi_flag(node), str(js)], check=True, env=env)


if __name__ == "__main__":
    unittest.main()
