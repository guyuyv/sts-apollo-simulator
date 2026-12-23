# Apollo Replay v1: diagnostic hand-selection clip

A clip starts at the **reply** to an earlier command. It is not a full run, a policy input or a standalone replay from Neow. See `tests/test_apollo_replay.py` for a synthetic round trip. The original-game recordings are not distributed.

UTF-8 JSON Lines (plain or gzip with `.gz` suffix), at most 1 MiB per line and 16 MiB total after decompression. `tools.apollo_replay.write_clip(path, records)` exclusively creates a new file. `read_clip(path)` returns `(records, 'clip')` for a closed segment or `(records, 'prefix')` for valid records ending before `end`. Malformed or unsupported records raise `ValueError` with a 1-based line number; prefix does not mean corruption was ignored.

| Record | Pilot contract |
|---|---|
| header | Format/version, diagnostic origin, segment start, character, ascension, clock and field list. Not fed to a policy. |
| frame | Main branch, original step, act/floor/turn, screen, remaining hand and selected `[initial_hand_row, card_id]` pairs, potions `[id, can_use, can_discard]` in slot order, supported legal actions. |
| decision | Main branch, original command step, preceding frame seq, source `unknown`, action `['pick','hand',initial_row]`, `['use','potions',slot]` or `['confirm']`. References bind before the command. |
| end | `segment_end`, not a terminal game result. |

`seq` starts at zero. Frames alternate with decisions. The next frame shows the result. The projection only covers single hand selection, confirmation and untargeted potion use. UUIDs are used inside the legacy adapter, never exported. No seed, recorder state, hidden piles or player metadata is copied.
