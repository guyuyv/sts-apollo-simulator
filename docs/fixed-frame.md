# Controlled 60 Hz original-game comparisons

The original V2.3.4 Discovery action generates fresh candidates on every update, even after the offer is displayed. These draws advance the shared card RNG. The simulator models the original's `1/60`-second logical frame. For controlled comparisons, `sts-fixed-60hz` supplies that interval to both original LWJGL delta getters. The display can render at a different rate.

The clock Mod changes the delta getters and logs their activation once. It has no RNG, game-state or command integration. Keep it separate from the diagnostic recorder. Report controlled results with this frame protocol and the recorded Mod version and SHA-256. Native-clock original runs can diverge at the same seed and action sequence.

## Build and launch

First follow [CommunicationMod setup](communication-observation.md#optional-dependencies). Continue from the repository root in the same shell with `JAVA8` set. The original desktop and ModTheSpire JARs are checked against `TARGET.json` in `TOOLKIT`. Record the built JAR digests for the comparison; independently verify them before reusing artifacts.

```sh
CLOCK_JAR="$BUILD/clock.jar"
python3 -m tools.build_fixed_frame_mod --toolkit "$TOOLKIT" \
  --desktop-jar "$GAME/desktop-1.0.jar" \
  --modthespire "$WORKSHOP/1605060445/ModTheSpire.jar" \
  --out "$CLOCK_JAR"
```

The launcher needs a graphical session and native game runtime dependencies. It creates a temporary game directory and a fresh profile. Choose new paths for the trace and its companion `.log` on each run. Keep captures private: they may contain game text and unrevealed state.

```sh
CLOCK_SHA256=$(sha256sum "$CLOCK_JAR" | cut -d' ' -f1)
MOD_SHA256=$(sha256sum "$APOLLO_COMMUNICATION_MOD" | cut -d' ' -f1)
TRACE="$BUILD/start.jsonl"
python3 -m tools.oracle_smoke --game "$GAME" --workshop "$WORKSHOP" \
  --communication-mod "$APOLLO_COMMUNICATION_MOD" --communication-mod-sha256 "$MOD_SHA256" \
  --java "${JAVA8:?set JAVA8}" \
  --toolkit "$TOOLKIT" --replay build/sts_replay --out "$TRACE" \
  --character IRONCLAD --ascension 20 --seed YYCUREQGD --steps 1 \
  --fixed-frame-mod "$CLOCK_JAR" --fixed-frame-sha256 "$CLOCK_SHA256"
python3 -m tools.oracle_replay "$TRACE" --toolkit "$TOOLKIT" --expect-steps 1 \
  --require-fixed-frame-sha256 "$CLOCK_SHA256"
```

Before sending `start`, the launcher verifies the hash of the staged Mod, the exact loaded mod IDs and versions, and the runtime marker for both clock getters. The trace header records `frame_timing: fixed_60hz` and the checked version and digest. The offline `--require-fixed-frame-sha256` check requires those fields and a forward-only command log. The command above captures a startup prefix. A full-run result also requires a terminal frame. On a CPU-limited machine, `--reply-timeout` raises the per-command wall-clock deadline while keeping the logical frame interval fixed.
