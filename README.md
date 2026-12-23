# STS Apollo Simulator

English · [简体中文](README.zh-CN.md)

A headless C++17 simulator for *Slay the Spire*, with Python bindings for single runs and parallel batches. Start from a seed, inspect the visible game state, then choose a legal action. The simulator advances to the next decision without rendering the game.

- Play as Ironclad, Silent, Defect or Watcher. Ascensions 0–20 are accepted; validation focuses on A20 and Act IV.
- Inspect 15 entity tables, including the hand, monsters, map and choices. A 146-row action mask tells you which moves are legal **for this decision**.
- Clone a run to compare choices, or use `VecEnv` to step multiple runs and capture their terminal observations before auto-reset.

The simulator and public tests run without Steam, Java, game files or a GPU. No trained agent is included.

On four fixed A20 runs (one per character, all ending in Act I), Apollo replayed the same actions **about 4,500× faster** than the [original game at a fixed 60 Hz](docs/fixed-frame.md), including animation and communication delays. This measures replay speed, not training speed.

## Build and test

Tested on Ubuntu 22.04, GCC 11, CPython 3.10 and NumPy 1.x. Use the system Python below; the pinned pybind11 is older than Python 3.11. Clone with submodules: GitHub's source archives omit their contents.

```bash
sudo apt install git build-essential cmake python3-dev python3-numpy
git clone --recurse-submodules --shallow-submodules https://github.com/guyuyv/sts-apollo-simulator.git
cd sts-apollo-simulator
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DSTS_PYTHON=ON -DPYTHON_EXECUTABLE=/usr/bin/python3
cmake --build build -j2
export PYTHONPATH=build
/usr/bin/python3 -m unittest discover -s tests
```

If you cloned without dependencies, run `git submodule update --init --depth 1` in the repository root. For C++ only, omit the two Python-related CMake flags. `build/sts_replay` accepts one JSON request per line; try `echo '{"op":"policy_schema"}' | build/sts_replay`.

## Take one action

Run this with `/usr/bin/python3` in the same shell:

```python
import sts_env

env = sts_env.Env()
env.reset(47, 20, character="SILENT")
frame = env.observe()
legal = frame["mask"].nonzero()[0]
print(legal.tolist())  # [0, 1, 2, 3]
row = int(legal[0])
accepted = env.step(frame["decision_id"], row)
print(accepted, env.observe()["decision_id"])  # True 2
```

Read a new frame before the next action. Reusing the previous decision ID is rejected. `Env.step` returns **success**; `VecEnv.step` returns a per-slot **rejection** mask. The [v10 API guide](docs/env.md) covers both interfaces, table offsets, missing values and terminal buffers. v10 is the observation schema version, not the package version.

## Validation and limits

[Validation report](docs/v10-acceptance.md) · [Original-game comparison](docs/fixed-frame.md) · [CommunicationMod patch](docs/communication-observation.md) · [Replay clips](docs/apollo-replay.md)

A clean checkout runs 164 tests and skips 72 that depend on local recordings. We do not redistribute original-game traces. A separate 105-trace comparison found matches for all 190 observation columns and 44 required action branches at least once. **Five known discrepancies remain**, including key acquisition and card order. This is coverage evidence, not a guarantee of identical runs or a win-rate estimate. Live comparison requires your own game installation.

## Credits and license

[MIT](LICENSE.md). This project starts from [Brian Blakely's four-character simulator at `482b3ef`](https://github.com/bpblakely/sts_lightspeed/tree/482b3ef29c93746ada7d6fd0fd16885d7cc30b1f), based on [gamerpuppy's sts_lightspeed](https://github.com/gamerpuppy/sts_lightspeed). Apollo maintains its own history from that source snapshot. Changes include game-rule fixes, the v10 interfaces, replay adapters and tests.

The optional comparison tools use [sts-lightspeed-toolkit](https://github.com/bpblakely/sts-lightspeed-toolkit) and patch [CommunicationMod](https://github.com/ForgottenArbiter/CommunicationMod) ([MIT notice](tools/communication_mod/LICENSE)). [nlohmann/json](https://github.com/nlohmann/json) and [pybind11](https://github.com/pybind/pybind11) are pinned submodules with their own licenses.

Unofficial project, not affiliated with or endorsed by Mega Crit. *Slay the Spire* and its game content belong to their respective rights holders.
