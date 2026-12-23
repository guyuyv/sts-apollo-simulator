# A20H v10 acceptance — v0.1.0

**Scope:** The source release does not include raw original-game recordings, game text archives, save files or model weights. The archive results here describe maintainer checks, not what a fresh clone can reproduce on its own. The five known differences below remain open.

**Passed the v10 cutover gate.** The rebuilt `sts_env.Env` and `sts_env.VecEnv` default to `OBS_VERSION=10`. See [migration and examples](env.md#v10-policy-default) for the breaking change to action submission. `policy_schema()` describes 15 tables, 190 columns across those tables, 14,808 float32 values per frame and 146 public action rows. This is not a checkpoint migration, a training run or an A20H win-rate result.

## What ran

| Check | Result | Scope |
| --- | --- | --- |
| Build | Passed | `sts_env`, `sts_replay`, `sts_env_check`, `sts_capacity_check` |
| Public test suite | 164 passed, 72 skipped | Run after building, without the local archive. |
| With local archive | 236 passed, 0 skipped | Same test suite with the 114 local fixture files and the pinned replay toolkit. |
| `test_policy_matrix`, `test_original_policy`, `test_oracle_smoke` | 143 passed | Included in discovery. Covers unstable successors, paired reruns, protocol-specific gaps, event variants, selection tasks, hidden cards, controls and duplicate prefixes. |
| `check` (v10) and `legacy-check` | Both passed 200 A20 games per character | Determinism, eight-thread parity, clone and hidden-state checks. v10 perturbed states: Ironclad 1,325; Silent 1,527; Defect 1,358; Watcher 1,097. |
| `control 20` and `legacy-control 20` | Both planted leaks caught in both modes | v10: 65/193 and 139/193 affected states. The intentional leak must be the only failure. |

The boundary tests exercise the last valid row and first invalid row of every public table, the 64-choice execution limit, hidden draws, unopened rewards and reopening after skip. Batch tests cover stale generations, unaligned arrays, equivalent native dtypes, mixed rejection, truncation and true terminal frames. They do not substitute for original UI evidence.

The native checker compares each clone with the uncopied run at the fork and on every subsequent step (up to 200). It fails on a rejected action. In a separate fault-injection build, making both copies lose the live state passed the previous copy-vs-copy comparison; the revised check failed on the first frame. This injected failure is not counted as a game result.

## Original UI evidence

The recordings below use [schemas 4 and 5](communication-observation.md). They are short branches, not complete runs. Steps refer to the reply **after** each command. The fixed-frame recordings run at 60 Hz; recorder-assisted branches are diagnostic only. The earlier header-only capture, a rejected off-page `skip` and any partial captures are excluded.

| Fixture under `tests/fixtures/` (suffix `.jsonl.gz`) | Verified behavior |
| --- | --- |
| `a20-fixed-frame/silent-1c-survivor-reselect` | Steps 8–12: Survivor, select `Defend_G`, click the selected copy, select the other `Defend_G`, confirm. The returned copy moved to the end of the remaining hand; the second command is `choose 2`, not the original display row 3. Step 13 discards a potion. Entropic Brew shows potency 2, not 0. |
| `a20-fixed-frame/silent-6twh0ifx2-shop-purchases` | Steps 35–38: open removal, cancel back to the shop, buy Well-Laid Plans, buy a Strength Potion. Gold 111 → 111 → 69 → 15. This cancels the grid, not a selected-card preview. |
| `a20-fixed-frame/watcher-mbgc2cyxs-scry-reselect` | Steps 39–42: open Scry, select, deselect, confirm. Three earlier monster rows still reported `DEBUG`; their intent, damage and hit count are missing, not matches. |
| `a20-fixed-frame/defect-42103-orange-pellets` | Step 6: polling `state` resolves two `DEBUG` intents to `ATTACK` and `ATTACK_DEBUFF`. Steps 48–49: Golden Shrine gives the displayed 50 gold. Steps 52–53: Orange Pellets costs 162 (182 → 20). Blizzard and Mind Blast offers have known zero base damage. |
| `a20-diagnostic/ironclad-22222-singing-bowl` | Steps 15–16: The Cleric offers 18 healing for 35 gold and removal for 75. Healing caps at 75 HP. Steps 49–50: `choose 3` selects Singing Bowl, raising current and max HP from 75 to 77. |
| `a20-diagnostic/ironclad-22222-boss-skip` | Steps 135–138: open the boss chest, skip, then proceed. Before the fix, step 137 put native `run[0].act` at 2 instead of 1. `skip` now returns to a chest with open and proceed available; only `proceed` enters Act II. Reopening the same offer is also checked natively. |
| `a20-diagnostic/silent-1c-nightmare-upgraded` | Steps 8–9: BaseMod `hand add Night Terror`, `hand add Adrenaline 1 1`. Steps 10–13: `play 8`, `choose 7`, `confirm`, `end`. No power before confirmation; then Nightmare ×3 points to Adrenaline+ (upgrade 1). Next turn: three Adrenaline+ copies, no Nightmare power. |
| `a20-diagnostic/silent-1c-nightmare-reselect` | Step 8: only `hand add Night Terror`. Steps 9–14: play it, pick `Defend_G`, click it back to the end, `choose 4` (Neutralize), confirm and end. The power and all three next-turn copies reference Neutralize (upgrade 0), not the rejected Defend. |
| `a20-fixed-frame/ironclad-yycureqgd-match` | Schema 5. Steps 57–68: first flip, miss, three pairs, exit. Matching Clumsy at positions 2 and 0 leaves ten choices. `choose 1` now flips Bash at position 3. Clumsy, Reaper and Burning Pact enter the deck (13 → 16 cards). |
| `a20-fixed-frame/watcher-mbgc2cyxs-scry-reselect-settled` | Schema 5. Same 42 commands as the earlier Scry branch. Read-only refresh resolves two attacks of 8 at step 6 and one of 12 at step 35. Selection, deselection and confirmation at steps 39–42 still agree. |

**Console setup vs behavior.** Both Nightmare captures use the original game at 60 Hz. Only the setup cards came from the console. Replay applies the command independently to each simulator, not by reading the resulting hand. Setup changes the decision ID but earns no action credit; these diagnostic files cannot establish an unassisted run. Before the fix, choosing a target immediately returned native play to combat (step 11 upgraded, step 10 reselect). The original still offered confirmation, deselection and potions. The two traces now match through the next turn, including all six selection frames.

All ten branches aligned on both routes in isolation. The counts below come from a separate scan with shared prefixes deduplicated. Both replay routes decode the private deselection click from the preceding stable reply. An off-target click is rejected. The original projection preserves entity identity independently of changing command indices. Schema 4 supplies actual hand previews, retain flags, potion potency and combat orb counters; old traces still lack those fields.

## Archive replay

The **105-file** scan exited **0** with identical reports before and after the switch. Legacy: 100 aligned and 5 exact expected differences. v10: **92 aligned (including 8 reruns), 5 exact expected differences, 8 historical unready**. All eight originals retain their failure status and link to their verified reruns. No unexpected first differences, missing controls or replay errors. Aligned means the reported cells and legal actions matched through the available recording, not that every field was supplied.

- **44/44 required action branches** have a matched successor. Three additional branches matched: discard during GRID, HAND_SELECT and COMBAT_REWARD. Between bosses, proceed matched 5 times, use and discard once each. GRID and HAND_SELECT have 12 and 21 uses, 82 and 100 confirmations respectively. The Nightmare branches contributed ten actions after deduplication: two plays, three picks, one deselection, two confirmations and two turn ends.
- **190/190 columns** have at least one applicable match. `powers.card_id` and `powers.upgrades` have two each. Other counts include `hand.retain` (1,421), potion potency and its known flag (406 each), combat lightning and frost counters (328 each), exhaust base and current damage (5 each), event HP costs (19) and Shining Light upgrade count (1). A match can be a real zero. Field counts are not proof of every distinct computation or page.
- **4,730 distinct frames** (9 terminal), **4,454 matched actions** and **3,920,916 applicable cells**. Shared prefixes accounted for 8,527 repeated frames and 7,910 repeated actions. The scan rechecked them but only credited newly observed cells. It also logged 214 folded transitions and 87 last frames; a last frame cannot establish an outgoing action.

**Fixed projection:** `a20-diagnostic/watcher-3-ritual-dagger-growth` step 232, `hand[4].block_known` was 1 vs 0. Ritual Dagger's Java block cache (15/11) is not a displayed block effect. The projection now retains the visible damage (15/115, later 18/88), without treating missing values as observed. The assisted trace matched through step 261, contributing 180 distinct actions in scan order. Other recorded spot checks include Claw `1A` step 17 (5/5), Genetic Algorithm `78` step 35 (3/3 block), Glass Knife `2N` step 18 (6/4) and Shining Light `32` step 19 (21 HP, two upgrades). Repeated copies of this event are not independent evidence.

**Negative controls:** each must be present and hit its own exact first difference on both routes. Values are original → native. Paths below omit `.jsonl.gz`.

| Fixture | Step | Legacy first difference | Public first difference |
| --- | ---: | --- | --- |
| `a20-fixed-frame/defect-42103-first-diff` | 128 | `/keys/keys[2]` false → true | `run[0].blue_key` 0 → 1 |
| `a20-random/DEFECT-5HFQK2BXT` | 86 | `/combat/hand[0][0]` Heatsinks → Echo Form | `hand[0].card_id` Heatsinks → Echo Form |
| `a20-random/IRONCLAD-YYCUREQGD` | 85 | `/combat/exhaust[1][0]` Strike_R → Offering | `hand[0].card_id` Offering → Strike_R |
| `a20-random/THE_SILENT-LYZK027GE` | 97 | `/deck[len]` 15 → 16 | `run[0].deck_size` 15 → 16 |
| `a20-random/THE_SILENT-VKA287M4K` | 44 | `/deck[len]` 16 → 17 | `run[0].deck_size` 16 → 17 |

**Unstable replies:** these files lack a stable result for the indicated command. Stop there; do not credit the command, skip to another decision, or change the archive.

| Directory | Fixture and first blocked step | Page / command |
| --- | --- | --- |
| `a20-diagnostic` | `defect-32-smith-cancel` 87, `defect-32-smith-exit` 87, `watcher-3-bonfire-cancel` 67 | GRID / `cancel` |
| `a20-fixed-frame` | `ironclad-22222-neow-transform-cancel` 5, `silent-6twh0ifx2-purge-cancel` 37, `silent-gp023644l-neow-upgrade-cancel` 5, `silent-lyzk027ge-transform-cancel` 97 | GRID / `cancel` |
| `a20-diagnostic` | `silent-8b-open-offer-potion` 10 | CARD_REWARD / `choose 0` |

### Same-screen decisions: 8/8 reruns aligned

With Apollo `.4`, Ironclad `22222` (cancel) and Silent `8B` (queued potion) still returned `ready_for_command=false` after 60 read-only refreshes. The decision had changed but the screen type had not. [Apollo `.5`](communication-observation.md#same-screen-readiness) recognizes those transitions. The host consumes the pushed reply instead of racing it with a `state` request. An intermediate polling run on Silent `GP023644L` returned a stale preview after confirmation and was excluded.

Each file above has a sibling ending in `-ready.jsonl.gz`, captured from the original game with `.5`. Both smith routes and Bonfire were captured with the polling host; the other five used the updated push path. `test_same_screen_reruns_recover_the_original_decisions` checks the same seed, character, mode, timing and command sequence, then compares visible choices, available commands, HP, gold, deck and hand across each pair. All 415 new replies were ready. All eight reruns aligned independently on both replay paths, with no missing applicable cells.

- All eight preview cancellations restored a selectable GRID, including both shop cancellations (37 and 41). Smith and Neow upgraded a Strike; the transforms replaced Defend with Dual Wield and Strike with Wraith Form. Bonfire removed a Strike. The shop kept 111 gold until the confirmed purge reduced it to 36.
- The second cancel in `defect-32-smith-exit` (88) returned to REST without upgrading a card. The old file ended unready.
- In `silent-8b-open-offer-potion` (10), choosing Cloak and Dagger exposed the next offer. After the next pick, both Cloak and Dagger and Wraith Form were in hand.

These ten replies were unready in the old files. Only the new recordings provide stable successors. The comparison also exposed missing block previews for Escape Plan and Stack, and a bottle-selection task identifiable from the newly acquired relic. These projections were corrected without changing game rules.

## Field audit

`frames_by_extension` and `missing_by_extension` count projected replies before prefix deduplication, not unique decisions. The scan stops at each file's first difference or unready reply. Protocol 0 denotes an unextended reply.

| Extension | Projected replies | Distinct missing column/command names | Missing occurrences |
| --- | ---: | ---: | ---: |
| 0 | 10,555 | 52 | 2,543,872 |
| 1 | 1,455 | 45 | 225,327 |
| 2 | 52 | 26 | 3,213 |
| 3 | 349 | 9 | 1,510 |
| 4 | 745 | 3 | 9 |
| 5 | 106 | 0 | 0 |

- **Event values:** `choices.param0` omissions fell from 90 to 0 across 16 recorded events. The original projection parses the displayed English numbers; native uses rule-layer values. For example, Scrap Ooze at steps 53, 54 and 56 of `ironclad-42101-prefix` shows 5 HP/25%, 6 HP/35% and 8 HP/55%. The roll comparison was not changed. Alternate Golden Wing, Mind Bloom, Blood Vial, Red Mask and We Meet Again offers were checked against original strings, branch logic and regression tests, not five additional live captures.
- **Selection tasks:** `run.task` omissions fell from 164 to 0. Inputs include the preceding event, newly acquired relics and visible retain power at turn end. Confirmation clears the old task; a queued potion can supply the new one. Unknown tasks still block online commands.
- **Private commands and identities:** all 256 missing deselection coordinates are from protocols 0 and 1. The seven missing `choices.id` values are first flips in protocols 0 and 3. They remain missing. Schema 5 exposes only the already revealed card. Hidden-card perturbation leaves the native frame and mask unchanged.
- **Monster intents:** the nine schema 4 omissions are intent, damage and hit count for the three `DEBUG` monsters on the old Scry route. Replaying that file first and the settled rerun second adds exactly nine matching cells and zero actions. The complete scan orders the settled file first; the totals are order independent.

The two schema 5 captures include 110 ready replies, four folded transitions and 106 projected frames. No missing fields in **these two branches** does not imply full-game coverage.

## Release gate

The original all-files gate exited 1 on the eight historical `unready` traces. The approved replacement rule applies only to the [eight verified pairs](#same-screen-decisions-88-reruns-aligned). `HISTORICAL_PAIRS` in `tools/policy_matrix.py` pins both decompressed recordings together by SHA-256. The paired regression checks setup, commands and visible results. On every scan the original must still align in legacy replay and reach its unstable reply without a native replay error. The `-ready` sibling must align on both routes with zero missing applicable cells.

A verified original receives `replaced_by`, not action credit for an unstable reply. The stable recording supplies the successor under normal prefix deduplication. An absent or changed file, incomplete replay, unmatched pair or new unready result fails the gate. `unresolved_pairs`, `missing_negatives`, `uncovered_fields` and `uncovered_actions` were all empty. The five exact negative controls are still required; their underlying historical differences are not fixed by this switch.

## Reproduction

[Build and run the public tests](../README.md#build-and-test). To repeat the native checks, run from the repository root:

```bash
set -e
for mode in check legacy-check; do
  for c in IRONCLAD SILENT DEFECT WATCHER; do
    build/sts_env_check "$mode" 200 20 "$c"
  done
done
build/sts_env_check control 20
build/sts_env_check legacy-control 20
```

The control modes intentionally inject leaks: expect `LEAK` / `FAIL` diagnostics followed by `caught` and an exit code of zero. Ordinary checks must print `OK`.

To compare a new recording, use [the single-trace tools](fixed-frame.md). `python3 -m tools.policy_matrix --toolkit "$TOOLKIT" --replay build/sts_replay --root tests/fixtures` is the **full archive gate**, not a test for an arbitrary set of traces. It requires the original pinned corpus and [toolkit](communication-observation.md#optional-dependencies).
