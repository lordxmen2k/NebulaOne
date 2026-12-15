import subprocess
import unittest

from nebulaone_server.vram import (
    MIN_REQUIRED_MIB,
    TIERS,
    GpuInfo,
    parse_smi_output,
    plan_for,
    query_gpu,
    stop_ollama,
)

SMI_ROW = "NVIDIA GeForce RTX 4070 SUPER, 12282, 4205, 7793, 610.60\n"


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def runner_returning(proc):
    def runner(*args, **kwargs):
        return proc

    return runner


class ParseSmiTests(unittest.TestCase):
    def test_parse_row(self):
        gpu = parse_smi_output(SMI_ROW)
        self.assertEqual(
            gpu,
            GpuInfo(
                name="NVIDIA GeForce RTX 4070 SUPER",
                total_mib=12282,
                used_mib=4205,
                free_mib=7793,
                driver="610.60",
            ),
        )

    def test_uses_first_nonempty_line_and_strips(self):
        gpu = parse_smi_output("   \n  GPU X , 100 , 40 , 60 , 1.2 \nGPU Y, 1, 1, 0, 9.9\n")
        self.assertEqual(gpu.name, "GPU X")
        self.assertEqual(gpu.free_mib, 60)

    def test_float_like_memory_is_accepted(self):
        gpu = parse_smi_output("GPU, 12282.0, 0.0, 12282.0, d\n")
        self.assertEqual(gpu.total_mib, 12282)

    def test_bad_outputs_raise(self):
        for text in ["", "   \n", "GPU, 1, 2, 3\n", "GPU, a, b, c, d\n"]:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_smi_output(text)


class PlanTests(unittest.TestCase):
    def test_tier_table_matches_plan(self):
        self.assertEqual([t.name for t in TIERS], ["A", "B", "C"])
        self.assertEqual([t.min_free_mib for t in TIERS], [4500, 6000, 8000])
        self.assertEqual(MIN_REQUIRED_MIB, 4500)

    def test_blocked_below_tier_a(self):
        for free in (0, 1000, 3000, 4499):
            with self.subTest(free=free):
                plan = plan_for(free)
                self.assertTrue(plan["blocked"])
                self.assertIsNone(plan["recommended"])
                self.assertEqual(plan["fitting"], [])
                self.assertIn("Insufficient free VRAM", plan["message"])
                self.assertIn("4500", plan["message"])
                self.assertTrue(all(not t["fits"] for t in plan["tiers"]))

    def test_tier_a_exactly(self):
        plan = plan_for(4500)
        self.assertFalse(plan["blocked"])
        self.assertEqual(plan["recommended"], "A")
        self.assertEqual(plan["fitting"], ["A"])

    def test_tier_boundaries(self):
        self.assertEqual(plan_for(5999)["fitting"], ["A"])
        self.assertEqual(plan_for(6000)["fitting"], ["A", "B"])
        self.assertEqual(plan_for(7999)["fitting"], ["A", "B"])
        self.assertEqual(plan_for(8000)["fitting"], ["A", "B", "C"])

    def test_measured_machine_free_vram_plan(self):
        plan = plan_for(7793)  # measured free VRAM on the dev box, 2026-12-15
        self.assertFalse(plan["blocked"])
        self.assertEqual(plan["recommended"], "A")
        self.assertEqual(plan["fitting"], ["A", "B"])
        self.assertIn("OK", plan["message"])


class QueryGpuTests(unittest.TestCase):
    def test_success(self):
        gpu, err = query_gpu(runner_returning(FakeProc(stdout=SMI_ROW)))
        self.assertIsNone(err)
        self.assertEqual(gpu.free_mib, 7793)

    def test_nvidia_smi_missing(self):
        def runner(*args, **kwargs):
            raise FileNotFoundError

        gpu, err = query_gpu(runner)
        self.assertIsNone(gpu)
        self.assertEqual(err, "nvidia-smi not found on PATH")

    def test_nonzero_exit(self):
        gpu, err = query_gpu(runner_returning(FakeProc(returncode=9, stderr="no devices were found")))
        self.assertIsNone(gpu)
        self.assertIn("code 9", err)
        self.assertIn("no devices were found", err)

    def test_timeout(self):
        def runner(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd="nvidia-smi", timeout=8)

        gpu, err = query_gpu(runner)
        self.assertIsNone(gpu)
        self.assertIn("timed out", err)

    def test_unparseable(self):
        gpu, err = query_gpu(runner_returning(FakeProc(stdout="garbage, here\n")))
        self.assertIsNone(gpu)
        self.assertIn("could not parse", err)


class StopOllamaTests(unittest.TestCase):
    def test_stops_each_loaded_model(self):
        calls = []
        ps_out = (
            "NAME                     ID       SIZE      PROCESSOR    UNTIL\n"
            "qwen3.5:9b               abc      6.6 GB    GPU          5 minutes ago\n"
            "qwen2.5:7b-instruct-q4_K_M def    4.7 GB    CPU          2 hours ago\n"
        )

        def runner(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[:2] == ["ollama", "ps"]:
                return FakeProc(stdout=ps_out)
            return FakeProc(returncode=0)

        stopped = stop_ollama(runner)
        self.assertEqual(stopped, ["qwen3.5:9b", "qwen2.5:7b-instruct-q4_K_M"])
        self.assertEqual(calls[0], ["ollama", "ps"])
        self.assertIn(["ollama", "stop", "qwen3.5:9b"], calls)
        self.assertIn(["ollama", "stop", "qwen2.5:7b-instruct-q4_K_M"], calls)

    def test_no_models_loaded(self):
        calls = []

        def runner(cmd, **kwargs):
            calls.append(list(cmd))
            return FakeProc(stdout="NAME    ID    SIZE    PROCESSOR    UNTIL\n")

        self.assertEqual(stop_ollama(runner), [])
        self.assertEqual(calls, [["ollama", "ps"]])

    def test_ps_failure_returns_empty(self):
        calls = []

        def runner(cmd, **kwargs):
            calls.append(list(cmd))
            return FakeProc(returncode=1, stderr="not running")

        self.assertEqual(stop_ollama(runner), [])
        self.assertEqual(len(calls), 1)

    def test_ollama_missing(self):
        def runner(cmd, **kwargs):
            raise FileNotFoundError

        self.assertEqual(stop_ollama(runner), [])


if __name__ == "__main__":
    unittest.main()
