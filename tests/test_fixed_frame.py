import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class ControlledA20TerminalTest(unittest.TestCase):
    def setUp(self):
        self.header = {"character": "WATCHER", "ascension": 20}
        self.start = {"command": "start WATCHER 20 3", "original": {"in_game": True, "game_state": {
            "class": "WATCHER", "ascension_level": 20, "act": 1, "floor": 0, "room_type": "NeowRoom"}}}
        self.intermission = {"command": "play 1", "original": {"in_game": True, "game_state": {
            "screen_type": "COMPLETE", "act": 3, "floor": 50, "room_type": "MonsterRoomBoss"}}}

    def test_intermission_and_prefix_are_not_terminal(self):
        from tools import oracle_replay

        for rows in ([self.start], [self.start, self.intermission]):
            with self.assertRaisesRegex(ValueError, "terminal result"):
                oracle_replay.require_a20_terminal(self.header, rows)

    def test_distinguishes_heart_and_defeat_and_allows_one_return_to_menu(self):
        from tools import oracle_replay

        heart = {"command": "play 1", "original": {"game_state": {
            "screen_type": "COMPLETE", "act": 4, "floor": 56, "room_type": "MonsterRoomBoss"}}}
        defeat = {"command": "end", "original": {"game_state": {
            "screen_type": "GAME_OVER", "act": 1, "floor": 4, "screen_state": {"victory": False}}}}
        menu = {"command": "proceed", "original": {"in_game": False, "game_state": None}}
        self.assertEqual(oracle_replay.require_a20_terminal(self.header, [self.start, heart]), ("heart_kill", 4, 56))
        self.assertEqual(oracle_replay.require_a20_terminal(self.header, [self.start, defeat, menu]), ("defeat", 1, 4))
        with self.assertRaisesRegex(ValueError, "after the terminal result"):
            oracle_replay.require_a20_terminal(self.header, [self.start, defeat, dict(menu, command="choose 0")])
        with self.assertRaisesRegex(ValueError, "A20"):
            oracle_replay.require_a20_terminal({**self.header, "ascension": 0}, [self.start, heart])


class FixedFrameTest(unittest.TestCase):
    def test_artifact_hash_and_manifest(self):
        from tools.oracle_smoke import fixed_frame_header

        with tempfile.TemporaryDirectory() as directory:
            jar = Path(directory) / "clock.jar"
            with zipfile.ZipFile(jar, "w") as archive:
                archive.writestr("ModTheSpire.json", '{"modid":"sts-fixed-60hz","version":"1.0.0"}')
            digest = hashlib.sha256(jar.read_bytes()).hexdigest()
            self.assertEqual(fixed_frame_header(jar, digest), {
                "frame_timing": "fixed_60hz", "fixed_frame_mod_sha256": digest,
                "fixed_frame_mod_version": "1.0.0",
            })
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                fixed_frame_header(jar, "0" * 64)
            with zipfile.ZipFile(jar, "w") as archive:
                archive.writestr("ModTheSpire.json", '{"modid":"stsrecorder","version":"1.0.0"}')
            with self.assertRaisesRegex(ValueError, "sts-fixed-60hz"):
                fixed_frame_header(jar, hashlib.sha256(jar.read_bytes()).hexdigest())

    def test_startup_needs_the_clock_hook_and_the_exact_mod_list(self):
        from tools.oracle_smoke import verify_fixed_frame_startup

        mods = {"basemod": "5.56.0", "CommunicationMod": "1.2.1", "sts-fixed-60hz": "1.0.0"}
        mod_list = "Mod list:\n" + "".join(f" - {mod} ({version})\n" for mod, version in mods.items())
        marker = "[sts-fixed-60hz] active delta=0x1.111112p-6 raw=0x1.111112p-6\n"
        verify_fixed_frame_startup(mod_list + "\n" + marker, mods)
        with self.assertRaisesRegex(ValueError, "clock hook"):
            verify_fixed_frame_startup(mod_list + "\n", mods)
        with self.assertRaisesRegex(ValueError, "loaded mods"):
            verify_fixed_frame_startup(mod_list + " - stsrecorder (0.1.0)\n\n" + marker, mods)

    def test_controlled_replay_rejects_native_and_diagnostic_evidence(self):
        from tools.oracle_replay import require_fixed_frame

        digest = "a" * 64
        controlled = {"frame_timing": "fixed_60hz", "fixed_frame_mod_sha256": digest,
                      "fixed_frame_mod_version": "1.0.0"}
        require_fixed_frame(controlled, digest)
        for rejected in ({}, dict(controlled, frame_timing="native"), dict(controlled, mode="diagnostic"),
                         dict(controlled, fixed_frame_mod_sha256="b" * 64)):
            with self.subTest(rejected=rejected), self.assertRaises(ValueError):
                require_fixed_frame(rejected, digest)

    def test_builder_checks_pinned_inputs_before_invoking_javac(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jar = root / "mts.jar"
            jar.write_bytes(b"unverified")
            (root / "TARGET.json").write_text('{"files":{"ModTheSpire":{"sha256":"wrong"}}}')
            out = root / "clock.jar"
            result = subprocess.run([sys.executable, "-m", "tools.build_fixed_frame_mod", "--toolkit", str(root),
                                     "--modthespire", str(jar), "--desktop-jar", str(root / "missing.jar"),
                                     "--out", str(out), "--javac", str(root / "missing-javac")],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("ModTheSpire SHA-256 differs", result.stderr)
            self.assertFalse(out.exists())

    def test_pinned_communication_mod_is_allowed_for_labeled_recorder_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            options = [arg for name in ('game', 'workshop', 'communication-mod', 'java', 'toolkit', 'replay')
                       for arg in (f'--{name}', str(root / 'missing'))]
            from tools import oracle_smoke
            from unittest.mock import patch
            argv = ['oracle_smoke', *options, '--out', str(root / 'trace'),
                    '--communication-mod-sha256', 'a' * 64]
            with patch.object(sys, 'argv', argv), patch.object(sys, 'stderr'), self.assertRaises(SystemExit):
                oracle_smoke.main()
            with patch.object(sys, 'argv', argv + ['--diagnostic-recorder', str(root / 'recorder.jar')]), \
                    patch.object(sys, 'path', sys.path.copy()), patch.dict('os.environ'), \
                    patch.object(oracle_smoke, 'prepare_game', side_effect=RuntimeError('staging')) as stage:
                with self.assertRaisesRegex(RuntimeError, 'staging'):
                    oracle_smoke.main()
                self.assertEqual(stage.call_args.args[0].frame_header, {'frame_timing': 'recorder'})

    def test_mismatched_hash_fails_before_opening_the_game(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jar = root / "clock.jar"
            jar.write_bytes(b"different bytes")
            out = root / "trace.jsonl"
            options = [arg for name in ("game", "workshop", "communication-mod", "java", "toolkit", "replay")
                       for arg in (f"--{name}", str(root / "missing"))]
            result = subprocess.run([sys.executable, "-m", "tools.oracle_smoke", *options, "--out", str(out),
                                     "--fixed-frame-mod", str(jar), "--fixed-frame-sha256", "0" * 64],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("SHA-256", result.stderr)
            self.assertFalse(out.exists())
