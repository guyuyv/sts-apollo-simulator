# Extended CommunicationMod observation

The Apollo build updates the existing CommunicationMod `GameStateConverter` and `GameStateListener`. It keeps the `CommunicationMod` mod ID, existing commands and response structure. In-game replies add:

| JSON path | Value |
| --- | --- |
| `game_state.observation_extension` | `5` (independent of v10 policy schema) |
| `ModTheSpire.json` version | `1.2.1-apollo.6` |
| `game_state.keys` | `ruby`, `emerald`, `sapphire` booleans |
| `game_state.emerald_node` | Visible burning-elite `{x,y}`, or `{}` if absent or the emerald key is already acquired |
| `game_state.combat_state.player.stance` | Original game stance ID, e.g. `Neutral` or `Calm` |
| card objects | `base_damage`, displayed `damage` (schema 2+); `base_block`, displayed `block` (schema 3+); `retain` (schema 4) |
| `game_state.combat_state.player.lightning`, `.frost` | Counts channeled this combat (schema 4) |
| potion objects | `potency` (schema 4) |
| `game_state.screen_state.selected_clicks` | Hand selection only: private screen coordinates in `selected` order for the existing `click left` command. Not a policy feature. |
| `game_state.screen_state.match_face_up` | Match and Keep board only (schema 5): `[]` or one `{position, id}`. Position is the original zero-based board position, not the compact `choose` index. |

## Match and Keep

The upstream option list omits the current face-up card. Apollo `.6` (local SHA-256 `f8c838fb46d893e261412bc7b139390cd0f644bd9dfaebd00e15be619dd08501`) reports only a face-up card already marked revealed by the UI patch. It does not export hidden card IDs or UUIDs. The host checks the position against the first selection, remembers prior reveals, and removes both positions from command numbering on a match. A smaller board can be visible before the reward reaches the deck; the host polls `state` for insertion or an Omamori charge spent. Older recordings cannot establish a previously unseen first flip from a later reply.

## Same-screen readiness

`1.2.1-apollo.5` (local build SHA-256 `941b43483faf1351b67064f6d2cb2fcf09875a07dc939896f231ac4b5b1017fa`) also notifies the host when an outstanding command changes the decision without changing the screen:

- `GRID`: a confirmation preview was up and selectable cards are available again. A confirm-only screen does not qualify.
- Combat `CARD_REWARD`: the previous and current offers are nonempty and have no card UUIDs in common. Names may repeat. Empty, unchanged and partially overlapping offers do not trigger this rule.

The listener snapshots the decision when it signals a change, not on every `state` query. The host consumes the pushed reply and checks the expected transition before sending another action. Sending a concurrent `state` poll can leave a second reply queued for the next command. The unmodified upstream Mod still uses the polling path for these cases.

Schema 4 (`1.2.1-apollo.4`, SHA-256 `16d119509d384a12daf57d241e0a7e7a1f76611beb1f2f9e67af55b1fa47c6a2`) was verified in live short captures. `tools.oracle_smoke.await_ready` polls read-only `state` up to 60 times, never repeating the action. A ready flag alone is insufficient for a moving hand selection (require two consecutive matching selected UUID lists and click coordinates) or a live monster still showing `DEBUG` on the combat screen (except hidden intents under Runic Dome). On timeout the capture fails. Old unstable replies are not retroactively marked ready. See [v10 acceptance](v10-acceptance.md).

This additive schema change is versioned independently of `OBS_VERSION`. It changes serialization, not game rules or legal commands. The legacy raw wire data still contains fields such as seed and draw-pile order; **do not send it directly to a policy**. A separate Python encoding step in the same runner must whitelist player-visible inputs and give draw-pile contents in canonical order. This extension does not implement the PPO encoder or action translation.

## Optional dependencies

No game files or Java runtime are needed for the standalone simulator. For live comparisons, use your own Steam copy of V2.3.4, BaseMod and ModTheSpire from Workshop, and a Java 8 runtime. Set `STEAMAPPS` to your Steam library's `steamapps` directory and `JAVA8` to the Java 8 executable. Use paths without whitespace for the toolkit and Python interpreter. Start in the repository root.

```sh
export TOOLKIT="$PWD/../sts-lightspeed-toolkit"
git clone https://github.com/bpblakely/sts-lightspeed-toolkit.git "$TOOLKIT"
git -C "$TOOLKIT" checkout --detach f46fed59175646254b284c27e677a9b32ca5b748
GAME="${STEAMAPPS:?set STEAMAPPS}/common/SlayTheSpire"
WORKSHOP="$STEAMAPPS/workshop/content/646570"
```

Offline replay of an existing capture needs the toolkit but not the game, Java or the following build steps.

## Build from pinned source

Use JDK 9+ (`javac --release 8`), `patch`, Python 3 and the artifacts from the pinned toolkit's `TARGET.json`. The builder checks both source files and the three input JAR hashes, then replaces only the compiled `GameStateConverter` and `GameStateListener` classes in the CommunicationMod JAR, adding the MIT license and updating the manifest version. No game files are bundled. Choose a new output path; the builder does not overwrite existing JARs.

```sh
BUILD=$(mktemp -d)
UPSTREAM_COMMUNICATION_MOD="$BUILD/upstream.jar"
curl -fLSs https://github.com/ForgottenArbiter/CommunicationMod/releases/download/v1.2.1/CommunicationMod.jar \
    -o "$UPSTREAM_COMMUNICATION_MOD"
UPSTREAM=https://raw.githubusercontent.com/ForgottenArbiter/CommunicationMod/70ca84b1e8daff3eb4fe7f66775ce39926133c7f/src/main/java/communicationmod
curl -fLSs "$UPSTREAM/GameStateConverter.java" -o "$BUILD/GameStateConverter.java"
curl -fLSs "$UPSTREAM/GameStateListener.java" -o "$BUILD/GameStateListener.java"
APOLLO_COMMUNICATION_MOD="$BUILD/CommunicationMod.jar"
python3 -m tools.build_communication_mod --toolkit "$TOOLKIT" \
    --source "$BUILD/GameStateConverter.java" --listener "$BUILD/GameStateListener.java" \
    --desktop-jar "$GAME/desktop-1.0.jar" --basemod "$WORKSHOP/1605833019/BaseMod.jar" \
    --communication-mod "$UPSTREAM_COMMUNICATION_MOD" --out "$APOLLO_COMMUNICATION_MOD"
```

Use the normal [60 Hz comparison command](fixed-frame.md), passing the rebuilt JAR as `--communication-mod` and its expected SHA-256 as `--communication-mod-sha256`. The launcher stages it only into the temporary isolated game directory; the installed/Workshop mod is untouched. The hash and version are recorded in the trace header, and live replies must carry the new fields. The unmodified upstream CommunicationMod remains supported for historical comparisons when the SHA-256 override is omitted. For assisted routing only, a pinned CommunicationMod may also be paired with `--diagnostic-recorder` instead of `--fixed-frame-mod`. The CommunicationMod hash, manifest and live fields are checked as before; the trace is still `mode=diagnostic`, `frame_timing=recorder`, and cannot satisfy the independent fixed-clock gate.
