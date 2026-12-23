"""Offline v10 gate. Legacy replay and original-only inventory are not v10 matches."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from .oracle_replay import (CLAW_CARD_SPEC, GENETIC_BLOCK_SPEC, GLASS_KNIFE_CARD_SPEC, RITUAL_DAGGER_CARD_SPEC,
                            card_observation_delta, card_observation_rows, read_env_observation, read_recording,
                            shining_light_delta, shining_light_rows)
from .oracle_smoke import projected_delta, simulator_header
from .original_policy import OriginalPolicy, page_of


# Exact first historical differences, not a blanket exemption for a file or a step.
NEGATIVES = {
    'a20-random/DEFECT-5HFQK2BXT.jsonl.gz': (86, ['/combat/hand[0][0]', 'Heatsinks', 'Echo Form'],
                                             ('hand', 0, 'card_id', 'Heatsinks', 'Echo Form')),
    'a20-random/IRONCLAD-YYCUREQGD.jsonl.gz': (85, ['/combat/exhaust[1][0]', 'Strike_R', 'Offering'],
                                               ('hand', 0, 'card_id', 'Offering', 'Strike_R')),
    'a20-random/THE_SILENT-LYZK027GE.jsonl.gz': (97, ['/deck[len]', 15, 16], ('run', 0, 'deck_size', 15, 16)),
    'a20-random/THE_SILENT-VKA287M4K.jsonl.gz': (44, ['/deck[len]', 16, 17], ('run', 0, 'deck_size', 16, 17)),
    'a20-fixed-frame/defect-42103-first-diff.jsonl.gz': (128, ['/keys/keys[2]', False, True], ('run', 0, 'blue_key', 0, 1)),
}
# SHA256 of the two concatenated binary SHA256 digests (original, then -ready),
# over decompressed JSONL. test_same_screen_reruns_recover_the_original_decisions
# independently checks every command, ready flag and visible outcome in these exact files.
HISTORICAL_PAIRS = {
    'a20-diagnostic/defect-32-smith-cancel.jsonl.gz': '2d4aabfcb5e28cfd8db3aee24de69dfb1e60c4c859b5bd3e7c22673498220fbf',
    'a20-diagnostic/defect-32-smith-exit.jsonl.gz': '41a3cd058dd68ee28eae64c6f46247d69398348fca220c351ea2da6d4fc12f7b',
    'a20-diagnostic/silent-8b-open-offer-potion.jsonl.gz': 'b4768be4e87523342a8218a1c10cee62720eb7e5e5fcc74970a5aa834da6d586',
    'a20-diagnostic/watcher-3-bonfire-cancel.jsonl.gz': 'c3a6744dbe8e501c8ad5a8baf181b123470327b02ee6f8a9fa9595d13b8a59a5',
    'a20-fixed-frame/ironclad-22222-neow-transform-cancel.jsonl.gz': '2659ba39bfe87efa7f4c87889be3978256964bccee83a6cd47126414ba43671d',
    'a20-fixed-frame/silent-6twh0ifx2-purge-cancel.jsonl.gz': 'b5e79515f409ca36483cd4a60c9dfa2aa709e9b1c6c5f2809b9fbc79039d2094',
    'a20-fixed-frame/silent-gp023644l-neow-upgrade-cancel.jsonl.gz': 'fda2e22612f862390e295bed3c2145b9046e3328a61a6ea848089c032eae932e',
    'a20-fixed-frame/silent-lyzk027ge-transform-cancel.jsonl.gz': '3753f4e07d6a10b4e60608b8750af06c25b529a9539b37e744fcda08f45543aa',
}
REQUIRED = {
    'COMBAT': 'play use discard end', 'EVENT': 'select.NEOW_OPTION select.EVENT_OPTION select.MATCH_CARD',
    'MAP': 'select.MAP_NODE', 'COMBAT_REWARD': 'select.CARD_REWARD select.GOLD select.POTION select.RELIC select.KEY proceed',
    'CARD_REWARD': 'select.CARD select.SINGING_BOWL skip use', 'BOSS_REWARD': 'select.RELIC skip',
    'REST': 'select.REST_OPTION proceed', 'CHEST': 'select.OPEN_CHEST proceed', 'SHOP_ROOM': 'select.OPEN_SHOP proceed',
    'SHOP_SCREEN': 'select.CARD_REMOVE select.CARD select.RELIC select.POTION leave',
    'GRID': 'select.CARD deselect.CARD confirm cancel use', 'HAND_SELECT': 'select.CARD deselect.CARD confirm use',
    'BOSS_INTERMISSION': 'proceed use discard', 'COMPLETE': 'proceed',
}


def legacy_status(path, step, delta):
    expected = NEGATIVES.get('/'.join(Path(path).parts[-2:]))
    if delta is None:
        return 'unexpected_pass' if expected else 'aligned'
    if expected and json.dumps(expected[:2]) == json.dumps([step, delta]):
        return 'expected_difference'
    return 'difference'


def _delta(table, row, column, original, native):
    return dict(table=table, row=row, column=column, original=original, native=native)


def public_status(path, delta, schema):
    expected = NEGATIVES.get('/'.join(Path(path).parts[-2:]))
    if delta is None:
        return 'unexpected_pass' if expected else 'aligned'
    if expected:
        step, _, (table, row, column, left, right) = expected
        if column == 'card_id':
            cards = schema['enums']['card']
            left, right = cards.index(left), cards.index(right)
        if delta == dict(step=step, **_delta(table, row, column, left, right)):
            return 'expected_difference'
    return 'difference'


def compare_frames(original, native, schema, *, previously_missing=None):
    """Compare the entire public layout, counting only observed, applicable cells on real rows."""
    fields = Counter()
    result = dict(matched_fields=0, fields=fields, difference=None)
    missing = original.get('missing', {})
    for spec in schema['tables']:
        name = spec['name']
        left, right = original['tables'][name], native['tables'][name]
        columns = [c['name'] for c in spec['columns']]
        if len(left) != spec['rows'] or len(right) != spec['rows']:
            result['difference'] = _delta(name, None, 'rows', len(left), len(right))
            return result
        for i, (a, b) in enumerate(zip(left, right)):
            if len(a) != len(columns) or len(b) != len(columns):
                result['difference'] = _delta(name, i, 'width', len(a), len(b))
                return result
            present = columns[0] not in ('present', 'legal') or a[0]
            if not present and a == b:
                continue
            for col, x, y in zip(spec['columns'], a, b):
                key = col['name']
                path = f'{name}.{i}.{key}'
                if path in missing:
                    continue
                if x != y:
                    result['difference'] = _delta(name, i, key, x, y)
                    return result
                if not present or (previously_missing is not None and path not in previously_missing):
                    continue
                # Outside combat the player row has only health and gold; turn numbers start at one.
                if name == 'player' and key not in ('present', 'hp', 'max_hp', 'gold') and not a[columns.index('turn')]:
                    continue
                applies = col.get('applicability')
                if applies in columns and not a[columns.index(applies)]:
                    continue
                if applies == 'attack_intent' and (f'monsters.{i}.intent' in missing or not
                        schema['enums']['intent'][int(a[columns.index('intent')])].startswith('ATTACK')):
                    continue
                if name == 'choices':
                    kind = schema['enums']['choice'][int(a[columns.index('kind')])]
                    if key in ('cost_known', 'block_known', 'damage_known', 'upgrades') and kind != 'CARD':
                        continue
                    if key in ('lose_hp', 'upgrade_count') and (kind != 'EVENT_OPTION' or not x):
                        continue
                    if key == 'price' and not x:
                        continue
                if name == 'potions' and key == 'potency_known' and not x:
                    continue
                if name == 'powers' and key in ('card_id', 'upgrades') and not a[columns.index('card_id')]:
                    continue
                fields[f'{name}.{key}'] += 1
                result['matched_fields'] += 1
    a, b = original['mask'], native['mask']
    if len(a) != len(b):
        result['difference'] = _delta('mask', None, 'rows', len(a), len(b))
    elif a != b:
        i = next(i for i in range(len(a)) if a[i] != b[i])
        result['difference'] = _delta('mask', i, 'legal', a[i], b[i])
    return result


def _branch(policy, frame, action, schema):
    row = dict(zip(policy.columns['actions'], frame['tables']['actions'][action]))
    verb = schema['enums']['action'][row['kind']]
    if verb in ('select', 'deselect'):
        choice = frame['tables']['choices'][row['source_row']]
        verb += '.' + schema['enums']['choice'][choice[policy.columns['choices'].index('kind')]]
    return f'{policy.page}.{verb}'


def _transition(reply):
    g = reply.get('game_state') or {}
    s = g.get('screen_state') or {}
    # CM-only acknowledgement screens. Never fold an offer, shop opening or actionable potion.
    if not g:
        return True
    if 'potion' in reply['available_commands'] or (g.get('act') == 3 and g.get('floor') in (51, 52)):
        return False
    if s.get('event_id') == 'Neow Event' and g.get('choice_list') in (['talk'], ['leave']):
        return True
    return (s.get('event_id') == 'Spire Heart' or page_of(reply) == 'COMPLETE' or
            (g.get('screen_type') == 'REST' and s.get('has_rested')) or
            (g.get('screen_type') == 'CHEST' and s.get('chest_open') and s.get('chest_type') != 'BossChest'))


def compare_rows(rows, schema, native, *, identity='', seen=None):
    """Pair response i with command i+1, committing evidence only after its successor matches."""
    policy = OriginalPolicy(schema)
    prefix = hashlib.sha256(identity.encode())
    seen = {} if seen is None else seen
    result = dict(status='aligned', difference=None, compared_actions=0, matched_fields=0, duplicate_actions=0,
                  fields=Counter(), actions=Counter(), missing_by_extension={}, frames_by_extension=Counter(),
                  pages=Counter(), transitions=0,
                  original_actions=Counter(), original_pages=Counter(), duplicate_frames=0, last_frames=0)
    pending = None
    next_token = None
    for index, row in enumerate(rows):
        command, reply, step = row['command'], row['original'], row['step']
        if command != 'state':
            prefix.update((next_token or command).encode() + b'\0')
        next_token = None
        try:
            if reply.get('game_state') and reply.get('ready_for_command') is not True:
                # No stable successor: neither credit the pending action nor skip across a real decision.
                result.update(status='unready', difference=dict(step=step, command=command, page=page_of(reply)))
                break
            policy.advance(command, reply)
            if _transition(reply):
                result['transitions'] += 1
                continue
            original = policy.observe(reply)
            page = policy.page
            result['original_pages'][page] += 1
            # Count raw replies, including repeated prefixes. Zero denotes the unextended protocol.
            version = str((reply.get('game_state') or {}).get('observation_extension', 0))
            result['frames_by_extension'][version] += 1
            missing = result['missing_by_extension'].setdefault(version, Counter())
            for path in original['missing']:
                missing['.'.join(x for x in path.split('.') if not x.isdigit())] += 1
            if native is not None:
                actual = native(row)
                digest = prefix.digest()
                remaining = seen.get(digest)
                comparison = compare_frames(original, actual, schema, previously_missing=remaining)
                if comparison['difference']:
                    result.update(status='difference', difference=dict(step=step, **comparison['difference']))
                    break
                if isinstance(native, _PublicReplay) and native.aligned is not None:
                    aligned = compare_frames(original, native.aligned, schema)
                    if aligned['difference']:
                        result.update(status='difference', difference=dict(step=step, route='legacy', **aligned['difference']))
                        break
                # Recheck the entire prefix, but only credit cells a previous recording lacked.
                if remaining is None:
                    seen[digest] = set(original['missing'])
                    result['pages'][page] += 1
                else:
                    remaining.intersection_update(original['missing'])
                    result['duplicate_frames'] += 1
                result['matched_fields'] += comparison['matched_fields']
                result['fields'].update(comparison['fields'])
                if pending:
                    branch, edge = pending
                    if edge in seen:
                        result['duplicate_actions'] += 1
                    else:
                        seen[edge] = None
                        result['actions'][branch] += 1
                        result['compared_actions'] += 1
                    pending = None
            if index + 1 == len(rows):
                result['last_frames'] += 1
                continue
            next_command = rows[index+1]['command']
            if page == 'TERMINAL' or next_command.startswith(('rec_', 'console ')) or next_command == 'state':
                continue
            action = policy.recorded_action(next_command)
            branch = _branch(policy, original, action, schema)
            result['original_actions'][branch] += 1
            if native is not None:
                if hasattr(native, 'step'):
                    native.step(actual['decision_id'], action)
                # At the same decision, command aliases resolve to the same public row.
                next_token = f'action {action}'
                pending = branch, (digest, action)
        except (ValueError, KeyError, IndexError, TypeError, OSError, RuntimeError) as exc:
            result.update(status='error', difference=dict(step=step, command=command, error=str(exc)))
            break
    result['missing'] = sum(result['missing_by_extension'].values(), Counter())
    if native is None and result['status'] == 'aligned':
        result['status'] = 'unavailable'
    return result


def _rpc(proc, op, **kwargs):
    proc.stdin.write(json.dumps(dict(op=op, **kwargs)) + '\n')
    proc.stdin.flush()
    response = json.loads(proc.stdout.readline())
    if not response.get('ok'):
        raise RuntimeError(f"{op}: {response.get('error')}")
    return response


def legacy_context(sim):
    return dict(multi_sel=sim.hand_sel or sim.pile_sel or sim.grid_sel or sim.seek_sel,
                match_first=-1 if sim.match_first is None else sim.match_first,
                reward_index=-1 if sim.card_screen is None else sim.card_screen, shop_open=sim.shop_open)


class _PublicReplay:
    """Separate session: public row numbers never enter legacy GameAction/Env decoders."""
    def __init__(self, proc, rows, sim):
        self.proc, self.rows, self.index = proc, rows, 0
        self.sim = sim
        self.previous = self.aligned = None

    def __call__(self, row):
        from verify.lightspeed_adapter import REC_STRENGTH
        from .oracle_adapter import console_setup
        for r in self.rows[self.index:row['step']]:
            self.sim.step_recorded(self.rows, r)
            if r['command'].startswith('console '):
                _rpc(self.proc, **console_setup(r['command']))
            elif r['command'] == 'rec_strength':
                _rpc(self.proc, 'strength', amount=REC_STRENGTH)
            elif r['command'] == 'rec_heal':
                _rpc(self.proc, 'heal')
        self.index = row['step']
        # Cross-check emulated page state without seeding the public step session with the answer.
        self.aligned = None
        if page_of(row['original']) in ('GRID', 'HAND_SELECT', 'CARD_REWARD', 'SHOP_SCREEN', 'COMBAT_REWARD'):
            self.aligned = _rpc(self.sim.proc, 'policy_observe', **legacy_context(self.sim))['frame']
        frame = _rpc(self.proc, 'policy_observe')['frame']
        if frame['decision_id'] == self.previous:
            raise ValueError('policy_step did not advance decision_id')
        return frame

    def step(self, decision_id, action_id):
        _rpc(self.proc, 'policy_step', decision_id=decision_id, action_id=action_id)
        self.previous = decision_id


def _legacy_probes(sim, row, evidence):
    """Independent, value-level controls even on builds that only export the schema."""
    reply = row['original']
    game = reply.get('game_state') or {}
    options = shining_light_rows(game)
    if options:
        native = read_env_observation(sim.proc, event_choices=True)
        delta = shining_light_delta(game, native['event_choices'], native['mask'])
        if delta:
            return delta
        evidence.append(dict(step=row['step'], table='choices', label='Shining Light', rows=options))
    if 'end' not in reply.get('available_commands', ()):
        return []
    for name, spec in (('claw', CLAW_CARD_SPEC), ('genetic', GENETIC_BLOCK_SPEC),
                       ('glass_knife', GLASS_KNIFE_CARD_SPEC), ('ritual_dagger', RITUAL_DAGGER_CARD_SPEC)):
        if game.get('observation_extension', 0) < spec['extension']:
            continue
        cards = card_observation_rows(reply, **spec)
        if cards:
            native = getattr(sim, name + '_preview_observation')()
            delta = card_observation_delta(reply, native[name + '_previews'], **spec)
            if delta:
                return delta
            evidence.append(dict(step=row['step'], table='hand', label=spec['label'], rows=cards))
    return []


def compare_trace(path, schema, replay, toolkit, *, seen=None):
    from_toolkit = str(Path(toolkit).resolve())
    if from_toolkit not in sys.path:
        sys.path.insert(0, from_toolkit)
    os.environ['STS_REPLAY_EXE'] = str(Path(replay).resolve())
    from verify.replay import SimStop
    from .oracle_adapter import A20Adapter
    with gzip.open(path, 'rt') as f:
        lines = f.readlines()
    header, rows = read_recording(iter(lines), len(lines)-1)
    if not rows or not rows[0]['command'].startswith('start '):
        raise ValueError('empty recording or missing start')
    sim = A20Adapter(sections=('run', 'combat'))
    # The toolkit caches EXE at import time. Explicitly bind each trace to the requested binary.
    sim.proc = subprocess.Popen([str(replay)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        sim.reset(simulator_header(header))
        delta = None
        evidence = []
        for row in rows:
            try:
                state = sim.step_recorded(rows, row)
                differences = projected_delta(row['original'], sim, state)
                if not differences:
                    probe = _legacy_probes(sim, row, evidence)
                    if probe:
                        differences = [['preview', probe[0]]]
            except SimStop as exc:
                differences = [['adapter', str(exc)]]
            if differences:
                delta = list(differences[0])
                break
        legacy = dict(status=legacy_status(path, row['step'], delta), step=row['step'], difference=delta,
                      evidence=evidence)
        identity = json.dumps([header[k] for k in ('seed', 'character', 'ascension')])
        with subprocess.Popen([str(replay)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
            _rpc(proc, 'reset', seed=sim._seed, character=sim._character, asc=sim._asc, game_tips=sim._game_tips,
                 speedrun_pace=sim._speedrun_pace, interactive_boss_transition=True,
                 final_act=True if sim._final_act is None else sim._final_act)
            try:
                _rpc(proc, 'policy_observe')['frame']
            except RuntimeError as exc:
                result = compare_rows(rows[:legacy['step']], schema, None)
                result['native_error'] = str(exc)
            else:
                sim.reset(simulator_header(header))
                result = compare_rows(rows[:legacy['step']], schema, _PublicReplay(proc, rows, sim), identity=identity, seen=seen)
                if result['status'] in ('aligned', 'difference'):
                    result['status'] = public_status(path, result['difference'], schema)
        result.update(file=str(path), legacy=legacy, sha256=hashlib.sha256(''.join(lines).encode()).hexdigest())
        return result
    finally:
        stdout = sim.proc.stdout
        sim.close()
        stdout.close()


def scan(paths, schema, replay, toolkit):
    seen = {}
    report = dict(traces=[], duplicate_actions=0, duplicate_frames=0, missing_by_extension={})
    counters = ('actions', 'fields', 'pages', 'missing', 'original_actions', 'original_pages', 'frames_by_extension')
    report.update({name: Counter() for name in counters})
    for path in paths:
        try:
            result = compare_trace(path, schema, replay, toolkit, seen=seen)
        except Exception as exc:  # isolate malformed archives and failed processes at the file boundary
            result = dict(file=str(path), status='error', error=str(exc))
        result['missing_cells'] = sum(result.get('missing', {}).values())
        report['traces'].append(result)
        for name in counters:
            report[name].update(result.pop(name, {}))
        for version, missing in result.pop('missing_by_extension', {}).items():
            report['missing_by_extension'].setdefault(version, Counter()).update(missing)
        for name in ('duplicate_actions', 'duplicate_frames'):
            report[name] += result.get(name, 0)
    expected = {f'{page}.{verb}' for page, verbs in REQUIRED.items() for verb in verbs.split()}
    report['uncovered_actions'] = sorted(expected - report['actions'].keys())
    report['uncovered_fields'] = [f"{t['name']}.{col['name']}" for t in schema.get('tables', ()) for col in t['columns']
                                  if not report['fields'][f"{t['name']}.{col['name']}"]]
    controls = {'/'.join(Path(r['file']).parts[-2:]) for r in report['traces'] if r['status'] == 'expected_difference'}
    report['missing_negatives'] = sorted(NEGATIVES.keys() - controls)
    traces = {Path(t['file']): t for t in report['traces'] if 'file' in t}
    unresolved = set(HISTORICAL_PAIRS)
    for path, old in traces.items():
        name = '/'.join(path.parts[-2:])
        if (name not in unresolved or old['status'] != 'unready' or 'native_error' in old
                or old.get('legacy', {}).get('status') != 'aligned'):
            continue
        stable = traces.get(path.with_name(path.name.replace('.jsonl.gz', '-ready.jsonl.gz')))
        if not stable or stable['status'] != 'aligned' or stable['legacy']['status'] != 'aligned' or stable['missing_cells']:
            continue
        digest = hashlib.sha256(bytes.fromhex(old['sha256'] + stable['sha256'])).hexdigest()
        if digest == HISTORICAL_PAIRS[name]:
            old['replaced_by'] = stable['file']
            unresolved.remove(name)
    report['unresolved_pairs'] = sorted(unresolved)
    report['ok'] = bool(report['traces'] and report['pages']['TERMINAL'] and not report['missing_negatives'] and
                        not unresolved and not report['uncovered_fields'] and not report['uncovered_actions'] and
                        all('replaced_by' in r or (r['status'] in ('aligned', 'expected_difference') and
                            r.get('legacy', {}).get('status') == r['status']) for r in report['traces']))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('toolkit', 'replay', 'root'):
        parser.add_argument('--' + arg, type=Path, required=True)
    args = parser.parse_args()
    response = subprocess.check_output([str(args.replay)], input=b'{"op":"policy_schema"}\n')
    schema = json.loads(response)['schema']
    report = scan(sorted(args.root.glob('a20-*/*.jsonl.gz')), schema, args.replay, args.toolkit)
    print(json.dumps(report, sort_keys=True))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
