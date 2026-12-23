"""Bounded JSONL contract for the diagnostic, single-branch selection pilot."""
import gzip
import json
import zlib
from pathlib import Path

LINE, TOTAL = 1 << 20, 16 << 20
FIELDS = ['hand', 'selected', 'potions', 'actions']
KEYS = {
    'header': 'format version origin start character ascension clock fields',
    'frame': 'branch step act floor turn screen hand selected potions actions',
    'decision': 'branch step before source action',
    'end': 'reason',
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def natural(x):
    return type(x) is int and x >= 0


def validate(row, prev, seq, before=None):
    require(isinstance(row, dict) and natural(row.get('seq')) and row['seq'] == seq, 'wrong seq')
    kind = row.get('type')
    allowed = {None: ('header',), 'header': ('frame',), 'decision': ('frame',),
               'frame': ('decision', 'end'), 'end': ()}
    require(kind in allowed[prev and prev['type']], 'unexpected record type')
    require(set(row) == {'seq', 'type', *KEYS[kind].split()}, 'missing or unknown field')
    if kind == 'header':
        require(type(row['version']) is int and row['version'] == 1 and row['format'] == 'apollo-replay', 'unknown format/version')
        require((row['origin'], row['start'], row['character'], row['ascension'], row['clock'], row['fields']) ==
                ('diagnostic', 'segment', 'THE_SILENT', 20, 'recorder', FIELDS) and natural(row['ascension']), 'unsupported pilot header')
        return
    if kind == 'end':
        require(row['reason'] == 'segment_end', 'unknown end reason')
        return
    require(row['branch'] == 'main' and natural(row['step']), 'invalid source position')
    if kind == 'decision':
        require(natural(row['before']) and row['before'] == seq-1 and row['step'] == prev['step']+1, 'wrong before frame or step')
        require(row['source'] == 'unknown' and json.dumps(row['action']) in map(json.dumps, prev['actions']), 'action not in preceding frame')
        return
    require(prev['type'] == 'header' or row['step'] == prev['step'], 'wrong result step')
    require(all(natural(row[k]) for k in ('act', 'floor', 'turn')) and row['screen'] in ('HAND_SELECT', 'NONE'), 'invalid location')
    require(all(isinstance(row[k], list) for k in FIELDS), 'invalid entity or action table')
    refs = set()
    for card in row['hand'] + row['selected']:
        require(isinstance(card, list) and len(card) == 2 and natural(card[0]) and card[0] not in refs and isinstance(card[1], str) and card[1], 'invalid card row')
        refs.add(card[0])
    require(len(row['selected']) <= 1 and (not row['selected'] or row['screen'] == 'HAND_SELECT'), 'invalid selection')
    if prev['type'] == 'header':
        require(row['screen'] == 'HAND_SELECT' and not row['selected'] and
                [c[0] for c in row['hand']] == list(range(len(row['hand']))), 'invalid initial hand references')
    if prev['type'] == 'decision':
        action = prev['action']
        require(row['screen'] == ('NONE' if action == ['confirm'] else 'HAND_SELECT'), 'unexpected result screen')
        chosen = [card for card in before['hand'] if action == ['pick', 'hand', card[0]]]
        expected_selected = [] if action == ['confirm'] else chosen or before['selected']
        require(row['hand'] == [c for c in before['hand'] if c not in chosen] and row['selected'] == expected_selected,
                'wrong hand or selected entity after action')
    for p in row['potions']:
        require(isinstance(p, list) and len(p) == 3 and isinstance(p[0], str) and p[0] and all(type(b) is bool for b in p[1:]), 'invalid potion row')
    legal = [['use', 'potions', i] for i,p in enumerate(row['potions']) if p[1]]
    if row['screen'] == 'HAND_SELECT':
        legal += [['confirm']] if row['selected'] else [['pick','hand',i] for i,_ in row['hand']]
    actions = list(map(json.dumps, row['actions']))
    require(len(set(actions)) == len(actions) and set(actions) <= set(map(json.dumps, legal)), 'invalid action reference')


def read_clip(path: Path) -> tuple[list[dict], str]:
    records, size = [], 0
    try:
        with (gzip.open if path.suffix == '.gz' else open)(path, 'rb') as f:
            while line := f.readline(LINE+1):
                size += len(line)
                require(len(line) <= LINE and size <= TOTAL, 'decompressed size limit exceeded')
                row = json.loads(line.decode('utf-8'))
                validate(row, records[-1] if records else None, len(records), records[-2] if len(records) >= 2 else None)
                records.append(row)
        require(records, 'missing header')
    except (ValueError, EOFError, gzip.BadGzipFile, zlib.error, RecursionError) as exc:
        raise ValueError(f'line {len(records)+1}: {exc}') from exc
    return records, 'clip' if records[-1]['type'] == 'end' else 'prefix'


def write_clip(path: Path, records: list[dict]) -> None:
    require(records, 'missing header')
    lines, size = [], 0
    for i, row in enumerate(records):
        try:
            validate(row, records[i-1] if i else None, i, records[i-2] if i >= 2 else None)
            line = (json.dumps(row, separators=(',', ':'), allow_nan=False)+'\n').encode()
            size += len(line)
            require(len(line) <= LINE and size <= TOTAL, 'decompressed size limit exceeded')
        except ValueError as exc:
            raise ValueError(f'line {i+1}: {exc}') from exc
        lines.append(line)
    with (gzip.open if path.suffix == '.gz' else open)(path, 'xb') as f:
        f.writelines(lines)
