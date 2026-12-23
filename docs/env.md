# RL environment (`include/env/Env.h`, Python module `sts_env`)

One `env::Env` is one run of any character (Ironclad,
Silent, Defect, Watcher), stepped one player decision at a time. The Python module is a thin pybind11 layer (`bindings/sts_env.cpp`); no game logic lives in Python.

Build from the repository root:

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DSTS_PYTHON=ON -DPYTHON_EXECUTABLE=/usr/bin/python3
cmake --build build -j2 --target sts_env sts_replay sts_env_check sts_capacity_check
export PYTHONPATH=build
```

## v10 policy (default)

`sts_env.Env` and `sts_env.VecEnv` are the Python policy interfaces. This is a breaking change from the upstream simulator: v9 checkpoints and `step(action)` are incompatible.

`sts_env.policy_schema()` and `sts_replay` request `{"op":"policy_schema"}` (`schema` response) expose the same layout. Offsets count float32 elements. Public enums index the supplied arrays from zero, not v9's ID+1. Table IDs start at 1; an absent action endpoint is `(0,-1)`. Use `present` and the `*_known` flags rather than inferring absence from numeric zero. `actions` uses `legal` and a separate uint8 mask. Host commands and generation numbers are not features.

```python
import sts_env

env = sts_env.Env()
env.reset(1, 20, character="IRONCLAD")
frame = env.observe()
row = int(frame["mask"].nonzero()[0][0])
assert env.step(frame["decision_id"], row)
assert not env.step(frame["decision_id"], row)  # stale generation
```

`Env.reset(seed, ascension, final_act=True, character="IRONCLAD")` accepts ascensions 0–20 and a character name or index. `observe()` returns a snapshot. `step(decision_id, action_id)` returns **True on success**. A stale generation or illegal row leaves the decision unchanged. Action IDs are local to the observed decision, not legacy execution numbers. Decode `kind` through `policy_schema()['enums']['action']` and look up source/target table IDs in that same schema. A reveal, such as opening a card reward, can advance the decision without consuming an engine action.

```python
import numpy as np
import sts_env

batch = sts_env.VecEnv(2, 20, threads=2, max_steps=4096, characters=['SILENT', 'DEFECT'])
batch.reset([47, 45])
ids = batch.decision_ids
rows = batch.mask.argmax(axis=1).astype(np.int32)
rejected = batch.step(ids, rows)
assert not rejected.any()
```

`VecEnv.step(decision_ids, action_ids)` takes C-contiguous, naturally aligned `uint64[n]` generations and `int32[n]` public rows in native byte order. It returns one boolean per slot: **True means rejected**. Invalid shape, dtype, alignment or layout rejects the call before any slot advances. Save the IDs with the frame instead of fetching fresh IDs to submit old actions.

- `obs` and `final_obs` have shape `[n, OBS_SIZE]`; `OBS_LAYOUT` maps each name to `(offset, rows, width)`. `tables` and `final_tables` are read-only views of these reusable buffers. Copy data retained across steps. The corresponding `mask` and `final_mask` have shape `[n, N_ACTIONS]`.
- `terminated`, `truncated`, `won`, `floor`, `seed` and `character` are per-slot arrays. A finished slot restarts at seed + n. Only its `final_*` arrays describe the previous run, and only for that step. Termination clears the final mask; truncation preserves legal actions. Explicit reset clears all final buffers. A worker error requires resetting the batch.
- `record=True` enables `pop_episodes()`. The episode log's `actions` are engine execution numbers for diagnostics, not public v10 rows. For public replay keep the sequence of accepted policy rows, including decisions which only change the page. Use `policy_observe` and `policy_step` in `sts_replay`; `op=env` remains a legacy diagnostic.
- `tools.original_policy.OriginalPolicy` implements the independent original-game projection. Missing required fields block online commands. Per-target hover damage remains a replay diagnostic, not a policy input.

See the [acceptance report](v10-acceptance.md) for coverage and limitations.

## Mapping from the previous Apollo layout (v9, zero-based columns)

- Global 0–2 → player; 3–15 → run (screen replaced by visible page; battle indicated by page/task); 16–21 → run.potion_slots + potions by slot; 22–29 → run; 30 split into chest/preview; 31 → outcome. No hidden RNG control fields. Relic pairs → relics with counter_known. Map pairs → map with explicit coordinates and current flag.
- Class 0 → run.character; 1–2 → player; 3–32 → orbs; 33–42 → hand.retain; 43 → player.retain_amount; 44–55 → powers with card references for Nightmare; 56–65 → player named counters. Player 0–6 → player, 7 → page/task, status tail → powers. Monsters 0–9 → monsters in display order, status tail → powers with displayed owner.
- Deck and pile pairs, hand 0–5 and hand pilot → one card layout. Draw rows sorted by visible tuple. Pilot damage/block fields use explicit knowledge bits. Choice kind, four parameters and validity → choices with distinct ID, upgrade, price, parameters, enabled and entity references. Map/merchant indices are not action IDs. Play pilot 0–4 → actions; target-specific diagnostics 5–6 remain outside the policy. Old recordings retain old execution numbers.
- Capacities: `monsters` follows the original display list (up to 64 including retired entries, not just the five combat slots); only live targets can be referenced by play actions. Deck and choices use deck storage 96 (execution still checks 64), hand 10, pile budget 128 per dynamic group, relic budget one row per defined relic name, powers budget one row per status per owner plus ten deferred copies. These budgets are checked, not a claim of game maxima.
