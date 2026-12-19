"""Regression tests for the optional, isolated CoreS3 host-first profile."""

from pathlib import Path
import os
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "sdkconfig.defaults.profile.champion-host"


class HostProfileTests(unittest.TestCase):
    def make_dry_run(self, *args):
        # CI itself exports PROFILE=champion-host for the subsequent build.
        # Test each Makefile invocation independently of ambient build flags.
        env = os.environ.copy()
        for key in ("PROFILE", "BOARD", "BUILD_DIR", "RELEASE_DIR", "MAKEFLAGS", "MFLAGS"):
            env.pop(key, None)
        return subprocess.run(
            ["make", "-n", *args], cwd=ROOT, env=env, capture_output=True, text=True
        )

    def test_board_default_unchanged(self):
        result = self.make_dry_run("build", "BOARD=cores3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("-B build-cores3 ", result.stdout)
        self.assertNotIn(PROFILE, result.stdout)
        board = (ROOT / "sdkconfig.defaults.cores3").read_text()
        self.assertIn("CONFIG_STACKCHAN_CAMERA_ENABLED=y", board)
        self.assertIn("CONFIG_JTTS_ENABLE_HMM=y", board)
        self.assertIn("CONFIG_JTTS_ENABLE_SANOTTS=y", board)
        self.assertIn("CONFIG_STACKCHAN_ASR_ENABLED=y", board)

    def test_profile_is_post_board_and_isolated(self):
        result = self.make_dry_run("build", "BOARD=cores3", "PROFILE=champion-host")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("sdkconfig.defaults.cores3;" + PROFILE, result.stdout)
        self.assertIn("-B build-cores3-champion-host ", result.stdout)
        self.assertIn("-DSDKCONFIG=build-cores3-champion-host/sdkconfig", result.stdout)

    def test_pack_profile_without_layout_change(self):
        result = self.make_dry_run("pack", "BOARD=cores3", "PROFILE=champion-host", "VERSION=test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--board cores3", result.stdout)
        self.assertIn("--main-build build-cores3-champion-host", result.stdout)
        self.assertIn("--out release/cores3-champion-host", result.stdout)

    def test_invalid_profiles_rejected(self):
        for args in (("BOARD=atoms3r", "PROFILE=champion-host"), ("PROFILE=typo",)):
            with self.subTest(args=args):
                self.assertNotEqual(self.make_dry_run("build", *args).returncode, 0)

    def test_profile_flags_are_explicit_and_preserve_host_io(self):
        cfg = (ROOT / PROFILE).read_text()
        expected = {
            "CONFIG_STACKCHAN_CONVERSATION_ENABLED": "y",
            "CONFIG_STACKCHAN_CAMERA_ENABLED": "y",
            "CONFIG_STACKCHAN_ASR_ENABLED": "n",
            "CONFIG_JTTS_ENABLE_HMM": "n",
            "CONFIG_JTTS_ENABLE_SANOTTS": "n",
            "CONFIG_SR_WN_WN9L_JA_KONNICHIHAESP_TTS3": "n",
        }
        active = dict(
            line.split("=", 1) for line in cfg.splitlines()
            if line.startswith("CONFIG_")
        )
        self.assertEqual(active, expected)

    def test_disabled_hmm_does_not_store_or_map_voice(self):
        source = (ROOT / "main/hmm_voice.cpp").read_text()
        init = source.split("bool init()", 1)[1].split("const char* store", 1)[0]
        self.assertLess(init.index("return false;"), init.index("find_partition()"))
        store = source.split("const char* store", 1)[1]
        self.assertLess(store.index("HMM engine is not built"), store.index("esp_partition_erase_range"))

    def test_disabled_asr_falls_back_to_local_not_network_mode(self):
        source = (ROOT / "main/app_main.cpp").read_text()
        fallback = source.split("An upgrade can preserve", 1)[1].split("#endif", 1)[0]
        self.assertIn("OperationMode::AsrLocal", fallback)
        self.assertIn("cfg.operation_mode = stackchan::config::OperationMode::MicLipSync;", fallback)
        self.assertNotIn("config::save", fallback)

    def test_ci_checks_effective_config(self):
        workflow = (ROOT / ".github/workflows/champion-cores3.yml").read_text()
        self.assertIn("cfg=build-cores3-champion-host/sdkconfig", workflow)
        self.assertIn("champion-host-cores3-firmware", workflow)


if __name__ == "__main__":
    unittest.main()
