"""Project only the archived Silent 1C diagnostic hand-selection segment."""
from .apollo_replay import FIELDS, require, validate


def selection_clip(header: dict, rows: list[dict]) -> list[dict]:
    require((header.get('character'), header.get('ascension'), header.get('seed'), header.get('mode'), header.get('frame_timing')) ==
            ('THE_SILENT', 20, '1C', 'diagnostic', 'recorder') and len(rows) == 12, 'unsupported recording')
    records = []

    def append(kind, **fields):
        r = dict(type=kind, seq=len(records), **fields)
        validate(r, records[-1] if records else None, len(records), records[-2] if len(records) >= 2 else None)
        records.append(r)

    append('header', format='apollo-replay', version=1, origin='diagnostic', start='segment',
           character=header['character'], ascension=header['ascension'], clock=header['frame_timing'], fields=FIELDS.copy())
    identities = {}
    for step, row in enumerate(rows[7:], 8):
        try:
            require(row['step'] == step, 'wrong source step')
            action = None
            if step > 8:
                before = records[-1]
                cmd = row['command'].split()
                if len(cmd) == 2 and cmd[0] == 'choose' and cmd[1].isascii() and cmd[1].isdecimal():
                    action = ['pick', 'hand', before['hand'][int(cmd[1])][0]]
                elif len(cmd) == 3 and cmd[:2] == ['potion', 'use'] and cmd[2].isascii() and cmd[2].isdecimal():
                    action = ['use', 'potions', int(cmd[2])]
                elif cmd == ['confirm']:
                    action = ['confirm']
                else:
                    raise ValueError('unsupported selection command')
                append('decision', branch='main', source='unknown', step=step, before=before['seq'], action=action)
            original = row['original']; game = original['game_state']; combat = game['combat_state']
            screen, commands = game['screen_type'], original['available_commands']
            require(screen == ('NONE' if step == 12 else 'HAND_SELECT'), 'unsupported screen')
            if screen == 'HAND_SELECT':
                s = game['screen_state']
                require(s['max_cards'] == 1 and not s['can_pick_zero'], 'unsupported selection type')
                hand, selected = s['hand'], s['selected']
            else:
                hand, selected = combat['hand'], []
            if step == 8:
                require(not selected, 'already selected')
                for i, card in enumerate(hand):
                    uid = card['uuid']
                    require(isinstance(uid,str) and uid and uid not in identities, 'invalid or duplicate UUID')
                    identities[uid] = [i, card['id']]
            def project(cards):
                result = [identities[c['uuid']] for c in cards]
                require([c['id'] for c in cards] == [pair[1] for pair in result], 'card identity changed')
                return result
            hand, selected = project(hand), project(selected)
            potions = [[p['id'], p['can_use'], p['can_discard']] for p in game['potions']]
            require(not any(p['requires_target'] for p in game['potions']), 'targeted potion unsupported')
            if 'choose' in commands:
                require(game.get('choice_list') == [c['name'].lower() for c in game['screen_state']['hand']], 'choice order differs from hand')
            actions = [['pick','hand',i] for i,_ in hand] if 'choose' in commands else []
            if 'confirm' in commands: actions.append(['confirm'])
            if 'potion' in commands: actions.extend(['use','potions',i] for i,p in enumerate(potions) if p[1])
            append('frame', branch='main', step=step, act=game['act'], floor=game['floor'], turn=combat['turn'],
                   screen=screen, hand=hand, selected=selected, potions=potions, actions=actions)
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f'legacy step {step}: {exc}') from exc
    append('end', reason='segment_end')
    return records
