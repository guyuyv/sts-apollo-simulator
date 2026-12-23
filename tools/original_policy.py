"""Project stable CommunicationMod replies. Only schema metadata is shared with the simulator."""
from .oracle_smoke import SUPPORTED_OBSERVATION_EXTENSIONS, match_face_up, selected_click_commands
import re

from .oracle_replay import MONSTER_POWER_ALIASES, PLAYER_POWER_ALIASES, shining_light_rows
from .oracle_smoke import terminal_outcome


ROOMS = {'M': 'MONSTER', 'E': 'ELITE', '$': 'SHOP', 'R': 'REST', '?': 'EVENT', 'T': 'TREASURE', 'B': 'BOSS',
         'MonsterRoom': 'MONSTER', 'MonsterRoomElite': 'ELITE', 'MonsterRoomBoss': 'BOSS', 'EventRoom': 'EVENT',
         'NeowRoom': 'NONE', 'EmptyRoom': 'NONE', 'VictoryRoom': 'NONE', 'RestRoom': 'REST', 'ShopRoom': 'SHOP',
         'TreasureRoom': 'TREASURE', 'TreasureRoomBoss': 'BOSS_TREASURE'}
MONSTERS = {'FuzzyLouseNormal': 'RED_LOUSE', 'FuzzyLouseDefensive': 'GREEN_LOUSE', 'SlaverBlue': 'BLUE_SLAVER',
            'SlaverRed': 'RED_SLAVER', 'Healer': 'MYSTIC', 'GremlinWarrior': 'MAD_GREMLIN', 'GremlinFat': 'FAT_GREMLIN',
            'GremlinTsundere': 'SHIELD_GREMLIN', 'GremlinThief': 'SNEAKY_GREMLIN', 'SlaverBoss': 'TASKMASTER',
            'Serpent': 'SPIRE_GROWTH', 'Maw': 'THE_MAW'}
POTIONS = {'Potion Slot': 'EMPTY_POTION_SLOT', 'SteroidPotion': 'Flex Potion'}
COUNTERS = {'Storm': 'storm', 'Heatsink': 'heatsinks', 'Machine Learning': 'machine_learning', 'Repair': 'self_repair',
            'Controlled': 'mental_fortress', 'Adaptation': 'rushdown', 'Nirvana': 'nirvana', 'Study': 'study',
            'Retain Cards': 'retain_amount'}
# Raw Bonus and Drawback values from game/Neow.h. Only parse the displayed English options.
BONUSES = ('choose a card to obtain', 'obtain a random rare card', 'remove a card from your deck', 'upgrade a card',
           'transform a card', 'choose a colorless card to obtain', 'obtain 3 random potions', 'obtain a random common relic',
           'max hp', 'enemies in your next three combats have 1 hp', 'obtain 100 gold', 'choose a rare colorless card to obtain',
           'remove 2 cards', 'obtain a random rare relic', 'choose a rare card to obtain', 'gain 250 gold', 'transform 2 cards',
           'max hp double', 'obtain a random boss relic')
DRAWBACKS = (r'lose \d+ max hp ', 'lose all gold ', 'obtain a curse ', r'take \d+ damage ', 'lose your starting relic ')


# Match the public English offer, not an event's internal phase or the character's HP.
# Each # corresponds to one column in display order.
EVENT_VALUES = {
    'Cursed Tome': [('[Continue] Lose # HP.', 'lose_hp'), ('[Take] Obtain the Book. Lose # HP.', 'lose_hp'),
                    ('[Stop] Lose # HP.', 'lose_hp')],
    'Drug Dealer': [('[Become Test Subject] Transform # cards.', 'param0')],
    'FaceTrader': [('[Touch] Lose # HP, gain # Gold.', 'lose_hp param0'),
                   ('[Trade] #%: Good Face. #%: Bad Face.', 'param0 param1')],
    'Forgotten Altar': [('[Sacrifice] Gain # Max HP. Lose # HP.', 'param0 lose_hp')],
    'Golden Idol': [('[Smash] Take # Damage.', 'lose_hp'), ('[Hide] Lose # Max HP.', 'param0')],
    'Golden Wing': [('[Pray] Remove a card from your deck. Lose # HP.', 'lose_hp'),
                    ('[Destroy] Gain # - # Gold.', 'param0 param1'),
                    ('[Locked] Requires: Card with # or more damage.', 'param0')],
    'Liars Game': [('[Agree] Gain # Gold. Become Cursed - Doubt.', 'param0')],
    'MindBloom': [('[I am War] Fight a Boss from Act #. Obtain a Rare Relic.', 'param0'),
                  ('[I am Rich] Gain # Gold. Cursed - # Normality.', 'param0 param1')],
    'Nest': [('[Smash and Grab] Obtain # Gold.', 'param0'), ('[Stay in Line] Obtain Ritual Dagger. Lose # HP.', 'lose_hp')],
    'Scrap Ooze': [('[Reach Inside] Lose # HP. #%: Find a Relic.', 'lose_hp param0'),
                   ('[Deeper] Lose # HP. #%: Find a Relic.', 'lose_hp param0')],
    'The Library': [('[Read] Choose # of # cards to add to your deck.', 'param0 param1'), ('[Sleep] Heal # HP.', 'param0')],
    'The Woman in Blue': [('[Buy # Potion] # Gold.', 'param0 price'), ('[Buy # Potions] # Gold.', 'param0 price'),
                          ('[Leave] Take # Damage.', 'lose_hp')],
    'Tomb of Lord Red Mask': [('[Offer: # Gold] Lose all Gold. Obtain a Relic.', 'price'),
                              ('[Don the Red Mask] Gain # Gold.', 'param0')],
    'Vampires': [('[Accept] Remove all Strikes. Receive # Bites. Lose # Max HP.', 'param0 param1'),
                 ('[Lose Blood Vial] Remove all Strikes. Receive # Bites.', 'param0')],
    'WeMeetAgain': [('[Locked] Requires: At least # Gold.', 'param0'),
                    ('[Give Gold] Lose # Gold. Obtain a Relic.', 'price')],
    'World of Goop': [('[Gather Gold] Gain # Gold. Lose # HP.', 'param0 lose_hp'), ('[Leave It] Lose # Gold.', 'price')],
}


def _event_values(event, text):
    template = re.sub(r'\d+|\?', '#', text)
    for pattern, fields in EVENT_VALUES.get(event, ()):
        if pattern == template:
            values = [int(n) if n.isdigit() else None for n in re.findall(r'\d+|\?', text)]
            return dict(zip(fields.split(), values, strict=True))
    return {'param0': None} if re.search(r'\d', text) else {}


def _neow(text):
    text = text.strip('[] ').lower()
    drawback = 1
    for i, prefix in enumerate(DRAWBACKS, 2):
        match = re.match(prefix, text)
        if match:
            drawback, text = i, text[match.end():]
            break
    if re.fullmatch(r'max hp \+\d+', text):
        return (8 if drawback == 1 else 17), drawback
    return BONUSES.index(text), drawback


def _key(value):
    return re.sub('[^a-z0-9]', '', value.lower())


def page_of(reply):
    g = reply.get('game_state') or {}
    if terminal_outcome(reply):
        return 'TERMINAL'
    page = g.get('screen_type')
    if page == 'NONE' and g.get('combat_state'):
        return 'COMBAT'
    if page == 'COMPLETE' and g['act'] == 3 and g['floor'] == 50:
        return 'BOSS_INTERMISSION'
    return page


class OriginalPolicy:
    def __init__(self, schema):
        if schema['version'] != 10:
            raise ValueError('expected policy schema 10')
        self.ids = {t['name']: t['id'] for t in schema['tables']}
        self.columns = {t['name']: [c['name'] for c in t['columns']] for t in schema['tables']}
        self.enums = {k: {_key(name): i for i, name in enumerate(names)} for k, names in schema['enums'].items()}
        self.cards = {name: i for i, name in enumerate(schema['enums']['card'])}
        self.empty = {t['name']: [[-1 if c.endswith('_row') else 0 for c in self.columns[t['name']]]]
                      * t['rows'] for t in schema['tables']}
        self.decision_id = 0
        self._reset()

    def _reset(self):
        self._commands = []
        self._hand_order = []
        self._preview = -1
        self._node = (-1, -1)
        self._act = None
        self._event = None
        self._queued_task = None
        self._match = {}
        self._removed = set()
        self._first = -1
        self._match_positions = []
        self._task = None
        self._previous = None

    def _enum(self, kind, *names):
        for name in names:
            if name and _key(name) in self.enums[kind]:
                return self.enums[kind][_key(name)]
        raise ValueError(f'unknown {kind}: {names!r}')

    def _item(self, kind, item):
        if kind == 'potion':
            return self._enum(kind, POTIONS.get(item['id'], item['id']), item.get('name'))
        return self._enum(kind, item.get('name'), item['id'])

    def _put(self, table, **fields):
        i = self.count[table]
        rows = self.tables[table]
        if i >= len(rows):
            raise ValueError(f'{table} needs {i+1} rows, limit {len(rows)}')
        row = rows[i].copy()
        fields['legal' if table == 'actions' else 'present'] = 1
        for key, value in fields.items():
            if value is None:
                self.missing[f'{table}.{i}.{key}'] = 'not reported by original'
            else:
                row[self.columns[table].index(key)] = int(value)
        rows[i] = row
        self.count[table] += 1
        return i

    def _action(self, kind, command, source=None, row=-1, target=-1):
        self.actions.append((self._enum('action', kind), self.ids[source] if source else 0, row,
                             self.ids['monsters'] if target >= 0 else 0, target, command))

    def _choice(self, kind, index=None, *, selected=False, entity=None, verb='choose', **fields):
        enabled = index is not None and verb in self.available
        i = self._put('choices', kind=self._enum('choice', kind), position=self.count['choices'], enabled=enabled,
                      selected=selected, entity_table=self.ids[entity[0]] if entity else 0,
                      entity_row=entity[1] if entity else -1, **fields)
        if enabled:
            command = f'{verb} {index}'
            if verb == 'click':
                # Older archives identify the button but not its click location. Never issue a guessed click.
                command = None if self.clicks is None else self.clicks[index]
            self._action('deselect' if selected else 'select', command, 'choices', i)

    def command(self, decision_id: int, action_id: int) -> str:
        if type(decision_id) is not int or decision_id != self.decision_id:
            raise ValueError('stale decision')
        if type(action_id) is not int or not 0 <= action_id < len(self._commands):
            raise ValueError('invalid action')
        if self.missing:
            raise ValueError(f'missing original fields: {list(self.missing)}')
        return self._commands[action_id]

    def recorded_action(self, command):
        """Decode an existing archive command, never issue a new command from incomplete data."""
        # Older recorders supplied an ignored target for the two untargeted thrown potions.
        parts = command.split()
        if len(parts) == 4 and parts[:2] == ['potion', 'use'] and parts[2].isdigit():
            slot = int(parts[2])
            if slot < len(self.g['potions']) and self.g['potions'][slot]['id'] in ('Explosive Potion', 'SmokeBomb'):
                command = ' '.join(parts[:3])
        if command not in self._commands:
            raise ValueError(f'unmapped recorded command: {command!r}')
        return self._commands.index(command)

    def advance(self, command: str, reply: dict) -> None:
        if command == 'state':
            return
        if command.startswith('start '):
            self._reset()
        old = self._previous or {}
        g = reply.get('game_state') or {}
        screen = g.get('screen_state') or {}
        parts = command.split()
        pick = int(parts[1]) if parts[0] == 'choose' else None
        if g.get('act') != self._act:
            self._node = (-1, -1)
        if old.get('screen_type') == 'MAP' and pick is not None and old['act'] == g.get('act'):
            s = old['screen_state']
            if s['boss_available']:
                self._node = (3, 3) if old['act'] == 4 else (0, 15)
            else:
                node = s['next_nodes'][pick]
                self._node = node['x'], node['y']
        if g.get('screen_type') != 'HAND_SELECT' or command == 'confirm':
            self._hand_order = []
        elif parts[0] in ('click', 'deselect'):
            index = self.clicks.index(command) if parts[0] == 'click' else int(parts[1])
            returned = self.selected[index]
            if not screen['hand'] or screen['hand'][-1]['uuid'] != returned:
                raise ValueError('deselection did not return the clicked card to the end of the hand')
            self._hand_order.remove(returned)
            self._hand_order.append(returned)
        if screen.get('confirm_up') and old.get('screen_type') == 'GRID':
            if pick is not None:
                self._preview = pick
        else:
            self._preview = -1
        if self._match_positions and pick is not None:
            position = self._match_positions[pick]
            if self._first < 0:
                self._first = position
            else:
                # A successful pair leaves one fewer option than the first-flip screen.
                if len(screen.get('options', ())) == len(self._match_positions) - 1:
                    self._removed.update((self._first, position))
                    if self._first in self._match:
                        self._match[position] = self._match[self._first]
                self._first = -1
        if screen.get('event_id') != 'Match and Keep!':
            self._match.clear()
            self._removed.clear()
            self._first = -1
        if command == 'confirm':
            # The next selection can open immediately on the same screen.
            self._task = None
        if parts[:2] == ['potion', 'use']:
            potion = old['potions'][int(parts[2])]['id']
            task = {'ElixirPotion': 6, 'GamblersBrew': 9, 'LiquidMemories': 12}.get(potion)
            if task is not None:
                self._queued_task = task
        if g.get('screen_type') not in ('GRID', 'HAND_SELECT', 'CARD_REWARD'):
            self._task = self._queued_task = None
        elif g.get('screen_type') == 'GRID' and not g.get('combat_state') and old.get('screen_type') != 'GRID':
            # Bottle grids have no task flag; the acquired relic is already visible.
            acquired = {r['id'] for r in g['relics']} - {r['id'] for r in old['relics']} if old else set()
            event = (old.get('screen_state') or {}).get('event_id')
            self._task = {'Duplicator': 5, 'The Library': 6}.get(event) if pick == 0 else None
            if acquired & {'Bottled Flame', 'Bottled Lightning', 'Bottled Tornado'}:
                self._task = 7
            elif 'Calling Bell' in acquired and screen.get('confirm_up'):
                self._task = 0  # confirmation only, no card choice
        elif command == 'end' and g['screen_type'] == 'HAND_SELECT':
            powers = g['combat_state']['player']['powers']
            self._task = 22 if screen.get('can_pick_zero') and any(
                p['id'] == 'Retain Cards' and p['amount'] > 0 for p in powers) else None
        elif self._queued_task and (command == 'confirm' or old.get('screen_type') != g['screen_type']):
            self._task, self._queued_task = self._queued_task, None
        elif parts[0] == 'play':
            card = old['combat_state']['hand'][int(parts[1])-1]
            self._task = {'Armaments': 1, 'Dual Wield': 4, 'True Grit': 5, 'Burning Pact': 5, 'Exhume': 7,
                          'Forethought': 28 if card['upgrades'] else 8, 'Calculated Gamble': 9, 'Headbutt': 10,
                          'Hologram': 11, 'Meditate': 13, 'Night Terror': 14, 'Recycle': 15, 'Secret Technique': 16,
                          'Secret Weapon': 17, 'Seek': 18, 'Setup': 19, 'Warcry': 20, 'Survivor': 21,
                          'Acrobatics': 21, 'Dagger Throw': 21, 'Prepared': 21, 'Omniscience': 24, 'Wish': 25,
                          'ForeignInfluence': 27}.get(card['id'])
        elif g.get('screen_type') == 'CARD_REWARD' and old.get('screen_type') != 'CARD_REWARD':
            # A discovery potion queued during a discard resolves only after confirmation.
            self._task = None
        self._commands = []
        self.decision_id += 1

    def _card(self, card, choice=False, *, in_hand=False):
        data = {'id' if choice else 'card_id': self.cards[card['id']], 'upgrades': card['upgrades'],
                'cost_known': 'cost' in card or None, 'cost': card.get('cost')}
        for field in ('damage', 'block'):
            base = 'base_' + field
            data[field + '_known'] = card[base] >= 0 if base in card and field in card else None
            if field == 'block' and card['id'] == 'RitualDagger' and data['block_known']:
                # V2.3.4 applyPowers copies misc to baseBlock, but the card only displays damage and growth.
                data['block_known'] = False
            if data[field + '_known'] is None:
                data[base] = data[field] = None
            elif data[field + '_known']:
                # Only the hand has a live preview. Other zones retain stale Java combat caches.
                data[base], data[field] = card[base], card[field] if in_hand else card[base]
        return data

    def _card_table(self, table, cards, selected=()):
        entries = []
        for card in cards:
            data = self._card(card, in_hand=table == 'hand')
            data.update(targeted=card.get('has_target'), selected=card.get('uuid') in selected)
            if table == 'hand':
                has_target = not data['targeted'] or bool(self.targets)
                data.update(playable='play' in self.available and has_target and card.get('is_playable'),
                            retain=card.get('retain'))
            entries.append((data, card))
        if table == 'draw':
            entries.sort(key=lambda entry: tuple((entry[0].get(k) is not None, entry[0].get(k)) for k in self.columns[table]))
        for data, card in entries:
            i = self._put(table, **data)
            if card.get('uuid'):
                self.entities[table, card['uuid']] = i
            if table == 'hand' and data.get('playable'):
                for target in (self.targets if data['targeted'] else [-1]):
                    self._action('play', f'play {i+1}' + (f' {target}' if target >= 0 else ''), table, i, target)

    def _combat(self, combat, player):
        p = combat['player']
        orbs = p.get('orbs', [])
        player.update(block=p['block'], energy=p['energy'], turn=combat['turn'], hand_size=len(self.hand),
                      draw_size=len(combat['draw_pile']), stance=self._enum('stance', p['stance']) if 'stance' in p else None,
                      orb_slots=len(orbs), lightning=p.get('lightning'), frost=p.get('frost'))
        for orb in orbs:
            name = orb.get('id') or orb['name']
            self._put('orbs', orb_id=self._enum('orb', 'EMPTY' if name == 'Orb Slot' else name),
                      passive=orb['passive_amount'], evoke=orb['evoke_amount'])
        hidden = any(r['id'] == 'Runic Dome' for r in self.g['relics'])
        for i, m in enumerate(combat['monsters']):
            alive = not m['is_gone'] and not m.get('half_dead')
            if alive:
                self.targets.append(i)
            intent = 'NONE' if hidden or not alive or self.page == 'TERMINAL' else m.get('intent')
            unknown = intent in (None, 'DEBUG')
            attack = intent and intent.startswith('ATTACK')
            damage = m.get('move_adjusted_damage', -1)
            self._put('monsters', monster_id=self._enum('monster', MONSTERS.get(m['id'], m['id']), m.get('name')),
                      hp=m['current_hp'], max_hp=m['max_hp'], block=m['block'], dead=m['is_gone'],
                      half_dead=m.get('half_dead', False), targetable=alive,
                      intent=self._enum('intent', intent) if intent not in (None, 'DEBUG') else None,
                      damage=None if unknown else ((damage if damage >= 0 else None) if attack else 0),
                      hits=None if unknown else ((m.get('move_hits') or None) if attack else 0))
        powers = []
        for i, owner in enumerate([p] + combat['monsters']):
            if i and owner.get('is_gone') and not owner.get('half_dead'):
                continue  # CM can retain stale powers on a removed monster.
            aliases = MONSTER_POWER_ALIASES if i else PLAYER_POWER_ALIASES
            for power in owner['powers']:
                name = power['id']
                if not i and name in COUNTERS:
                    player[COUNTERS[name]] = power['amount']
                    continue
                power_id = self._enum('monster_power' if i else 'player_power', aliases.get(name, name).removesuffix('Power'),
                                      power.get('name'))
                fields = {}
                if not i and power_id == self._enum('player_power', 'Nightmare'):
                    card = power.get('card')
                    fields = dict(card_id=self.cards[card['id']] if card else None,
                                  upgrades=card['upgrades'] if card else None)
                powers.append((self.ids['monsters' if i else 'player'], max(0, i-1), power_id, power['amount'], fields))
        # Preserve the visible order of separate Nightmare copies, as on the combat bar.
        for owner, row, power_id, amount, fields in sorted(powers, key=lambda entry: entry[:3]):
            self._put('powers', owner_table=owner, owner_row=row, power_id=power_id, amount=amount, **fields)
        self._card_table('hand', self.hand, self.selected)
        for pile in ('draw', 'discard', 'exhaust'):
            self._card_table(pile, combat[pile + '_pile'])

    def _potions(self):
        for i, potion in enumerate(self.g['potions']):
            empty = potion['id'] == 'Potion Slot'
            target = potion['requires_target'] and potion['id'] not in ('Explosive Potion', 'SmokeBomb')
            usable, discardable = potion['can_use'], potion['can_discard']
            self._put('potions', potion_id=self._item('potion', potion), targeted=target, usable=usable,
                      discardable=discardable, potency_known=0 if empty else ('potency' in potion or None),
                      potency=0 if empty else potion.get('potency'))
            if 'potion' in self.available:
                if usable:
                    for t in (self.targets if target else [-1]):
                        self._action('use', f'potion use {i}' + (f' {t}' if t >= 0 else ''), 'potions', i, t)
                if discardable:
                    self._action('discard', f'potion discard {i}', 'potions', i)

    def _map(self):
        for node in sorted(self.g['map'], key=lambda n: (n['y'], n['x'])):
            edges = sum(1 << c['x'] for c in node['children'] if c['y'] < 15)
            self._put('map', x=node['x'], y=node['y'], room=self._enum('room', ROOMS[node['symbol']]),
                      edges=edges, current=(node['x'], node['y']) == self._node)

    def _shop(self):
        s = self.screen
        labels = []
        if s['purge_available']:
            enabled = s['purge_cost'] <= self.g['gold']
            self._choice('CARD_REMOVE', 0 if enabled else None, price=s['purge_cost'])
            if enabled:
                labels.append('purge')
        for kind in ('card', 'relic', 'potion'):
            for item in s[kind + 's']:
                index = None
                if item['price'] <= self.g['gold']:
                    if kind != 'potion' or self.can_take_potion:
                        index = len(labels)
                    labels.append(item['name'].lower())
                attrs = self._card(item, True) if kind == 'card' else {'id': self._item(kind, item)}
                self._choice(kind, index, price=item['price'], **attrs)
        if labels != self.labels:
            raise ValueError(f'shop inventory disagrees with choice_list: {labels} vs {self.labels}')

    def _event_choices(self):
        options = self.screen['options']
        shining = shining_light_rows(self.g)
        if self.screen['event_id'] == 'Match and Keep!' and len(options) > 1:
            if self.g.get('observation_extension') == 5:
                face = match_face_up(self.screen)
                if (face['position'] if face else -1) != self._first:
                    raise ValueError('face-up position disagrees with the first pick')
                if face:
                    self._match[self._first] = self.cards[face['id']]
            available = [i for i in range(12) if i != self._first and i not in self._removed]
            if len(available) != len(options):
                raise ValueError('unresolved Match and Keep positions')
            self._match_positions = available
            for i, option in zip(available, options):
                text = option['text']
                if text != f'card{i}':
                    self._match[i] = self.cards[text]
            for i in range(12):
                index = available.index(i) if i in available else None
                self._choice('MATCH_CARD', index, selected=i == self._first,
                             id=self._match.get(i, None if index is None else 0), param0=index is not None)
            return
        enabled = 0
        for i, option in enumerate(options):
            index = option.get('choice_index')
            if index != (None if option['disabled'] else enabled):
                raise ValueError('invalid event choice index')
            enabled += index is not None
            if self.screen['event_id'] == 'Neow Event' and len(options) == 4:
                bonus, drawback = _neow(option['text'])
                self._choice('NEOW_OPTION', index, id=bonus, param0=drawback)
            elif self.screen['event_id'] == 'The Cleric' and len(options) == 3 and i < 2:
                price = re.search(r'\b(\d+) Gold\b', option['text'])
                heal = re.search(r'\bHeal (\d+) HP\b', option['text'])
                self._choice('EVENT_OPTION', index, id=i, price=int(price[1]) if price else None,
                             param0=0 if i else (int(heal[1]) if heal else None))
            elif self.screen['event_id'] == 'Golden Shrine' and len(options) == 3 and i < 2:
                gold = re.search(r'\bGain (\d+) Gold\b', option['text'])
                self._choice('EVENT_OPTION', index, id=i, param0=int(gold[1]) if gold else None)
            elif shining:
                self._choice('EVENT_OPTION', index, id=i, lose_hp=shining[i]['lose_hp'] or 0,
                             upgrade_count=shining[i]['upgrade_random_count'] or 0)
            else:
                self._choice('EVENT_OPTION', index, id=i, **_event_values(self.screen['event_id'], option['text']))
        if enabled != len(self.labels):
            raise ValueError('inconsistent event choices')

    def _selection(self):
        s = self.screen
        hand = self.page == 'HAND_SELECT'
        cards = self.hand if hand else s['cards']
        if s.get('confirm_up') and self._preview >= 0:
            cards = [cards[self._preview]]
        # CM numbers only the unselected cards.
        remaining = {c['uuid']: i for i, c in enumerate(s['hand'])} if hand else {}
        for i, card in enumerate(cards):
            uid = card.get('uuid')
            selected = uid in self.selected or (s.get('confirm_up') and self._preview >= 0)
            # Combat copies share a UUID with the master deck; use the displayed combat zone first.
            zones = ('hand', 'discard', 'exhaust', 'draw') if self.g.get('combat_state') else ('deck',)
            entity = next(((t, self.entities[t, uid]) for t in zones
                           if (t, uid) in self.entities), None)
            index, verb = i, 'choose'
            if hand:
                if selected:
                    index = self.selected.index(uid)
                    verb = 'deselect' if 'deselect' in self.available else 'click'
                else:
                    index = remaining[uid]
            self._choice('CARD', index, selected=bool(selected), entity=entity, verb=verb, **self._card(card, True, in_hand=hand))
        if 'choose' in self.available and len(self.labels) != (len(remaining) if hand else len(cards)):
            raise ValueError('inconsistent selection indices')

    def _choices(self):
        s = self.screen
        if self.page == 'EVENT':
            self._event_choices()
        elif self.page == 'MAP':
            if s['boss_available']:
                self._choice('MAP_NODE', 0, id=3 if self.g['act'] == 4 else 0, param0=self._enum('room', 'BOSS'))
            else:
                for i, node in enumerate(s['next_nodes']):
                    if self.labels[i] != f"x={node['x']}":
                        raise ValueError('map choice_list coordinate mismatch')
                    self._choice('MAP_NODE', i, id=node['x'], param0=self._enum('room', ROOMS[node['symbol']]))
        elif self.page == 'SHOP_ROOM':
            self._choice('OPEN_SHOP', 0)
        elif self.page == 'SHOP_SCREEN':
            self._shop()
        elif self.page == 'CHEST' and not s['chest_open']:
            self._choice('OPEN_CHEST', 0)
        elif self.page == 'REST':
            for i, name in enumerate(s['rest_options']):
                self._choice('REST_OPTION', i, id=('rest', 'smith', 'recall', 'lift', 'toke', 'dig', 'skip').index(name))
        elif self.page == 'BOSS_REWARD':
            for i, relic in enumerate(s['relics']):
                self._choice('RELIC', i, id=self._item('relic', relic))
        elif self.page == 'COMBAT_REWARD':
            for i, reward in enumerate(s['rewards']):
                kind = reward['reward_type']
                if kind == 'CARD':
                    self._choice('CARD_REWARD', i)
                elif kind in ('GOLD', 'STOLEN_GOLD'):
                    self._choice('GOLD', i, id=reward['gold'])
                elif kind in ('EMERALD_KEY', 'SAPPHIRE_KEY'):
                    self._choice('KEY', i, id=1 if kind == 'EMERALD_KEY' else 2)
                elif kind in ('RELIC', 'POTION'):
                    enabled = kind == 'RELIC' or self.can_take_potion
                    self._choice(kind, i if enabled else None, id=self._item(kind.lower(), reward[kind.lower()]))
                else:
                    raise ValueError(f'unknown reward {kind}')
        elif self.page == 'CARD_REWARD':
            for i, card in enumerate(s['cards']):
                self._choice('CARD', i, **self._card(card, True))
            if s.get('bowl_available'):
                self._choice('SINGING_BOWL', len(s['cards']))
        elif self.page in ('GRID', 'HAND_SELECT'):
            self._selection()

    def observe(self, reply: dict) -> dict:
        self._commands = []
        if reply.get('ready_for_command') is not True:
            raise ValueError('unstable original reply')
        ext = reply['game_state'].get('observation_extension')
        if ext is not None and (type(ext) is not int or ext not in SUPPORTED_OBSERVATION_EXTENSIONS):
            raise ValueError('unsupported observation extension')
        g = self.g = reply['game_state']
        self.page = page_of(reply)
        self.available = set(reply['available_commands']) if self.page != 'TERMINAL' else set()
        self.labels = g.get('choice_list') or []
        s = self.screen = g.get('screen_state') or {}
        c = g.get('combat_state') or {}
        self.tables = {name: rows.copy() for name, rows in self.empty.items()}
        self.count = dict.fromkeys(self.tables, 0)
        self.missing, self.entities = {}, {}
        self.actions, self.targets, self._match_positions = [], [], []
        self._act = g['act']
        if self.page == 'MAP':
            node = s['current_node']
            self._node = (node['x'], node['y']) if s['first_node_chosen'] else (-1, -1)
        if self.page == 'EVENT':
            self._event = self._enum('event', s['event_name'], s['event_id'])
        elif self.page == 'MAP':
            self._event = None
        keys, elite = g.get('keys') or {}, g.get('emerald_node')
        self.selected = [card['uuid'] for card in s.get('selected', s.get('selected_cards', []))]
        self.hand = c.get('hand', [])
        task = 0
        if self.page == 'HAND_SELECT':
            by_id = {card['uuid']: card for card in s['hand'] + s['selected']}
            if not self._hand_order:
                self._hand_order = list(by_id)
                if self.selected:
                    self.missing['hand.order'] = 'selection started before trace'
            if set(self._hand_order) != set(by_id) or len(by_id) != len(s['hand']) + len(s['selected']):
                raise ValueError('ambiguous hand selection identity')
            self.hand = [by_id[uid] for uid in self._hand_order]
            task = self._task
            self.clicks = selected_click_commands(s) if ext in (4, 5) else None
            if self.selected and 'deselect' not in self.available and ('click' not in self.available or self.clicks is None):
                self.missing['actions.deselect'] = 'missing original deselect command or click location'
        elif self.page == 'GRID':
            if c:
                task = self._task or (23 if s.get('any_number') else None)
            elif self._event == self._enum('event', 'Bonfire Spirits'):
                task = 8
            else:
                task = (1 if s.get('for_transform') else 3 if s.get('for_upgrade') else 4 if s.get('for_purge') else self._task)
        elif self.page == 'CARD_REWARD' and c:
            task = self._task or 3
        chest = ('SmallChest', 'MediumChest', 'LargeChest', 'BossChest').index(s['chest_type']) if 'chest_type' in s else 0
        self._put('run', character=self._enum('character', g['class'].removeprefix('THE_')), ascension=g['ascension_level'],
                  act=g['act'], floor=g['floor'], page=self._enum('page', self.page), room=self._enum('room', ROOMS[g['room_type']]),
                  event=self._event or 0, x=self._node[0], y=self._node[1], red_key=keys.get('ruby'), green_key=keys.get('emerald'),
                  blue_key=keys.get('sapphire'), boss=self._enum('boss', g['act_boss']) if g.get('act_boss') else None,
                  potion_slots=len(g['potions']), deck_size=len(g['deck']), relic_count=len(g['relics']),
                  elite_x=elite.get('x', -1) if elite is not None else None, elite_y=elite.get('y', -1) if elite is not None else None,
                  task=task, pick_count=min(10, s['max_cards']) if self.page == 'HAND_SELECT' else s.get('num_cards', 0), picked=len(self.selected),
                  match_first=self._first, preview=self._preview, chest=chest, outcome={None: 1, 'victory': 2, 'defeat': 0}[terminal_outcome(reply)])
        player = dict(hp=g['current_hp'], max_hp=g['max_hp'], gold=g['gold'])
        if c:
            self._combat(c, player)
        self._put('player', **player)
        self._card_table('deck', g['deck'])
        for relic in g['relics']:
            self._put('relics', relic_id=self._item('relic', relic), counter_known='counter' in relic or None,
                      counter=relic.get('counter'))
        self.can_take_potion = (any(p['id'] == 'Potion Slot' for p in g['potions']) and
                                not any(r['id'] == 'Sozu' for r in g['relics']))
        self._potions()
        self._map()
        self._choices()
        for verb in ('end', 'confirm', 'cancel', 'skip', 'leave', 'proceed'):
            if verb in self.available:
                self._action(verb, verb)
        if not self.actions and self.page != 'TERMINAL':
            raise ValueError(f'no actions on {self.page}')
        commands = []
        for kind, source, row, target, dest, command in sorted(self.actions):
            if command is not None and command in commands:
                raise ValueError(f'ambiguous command: {command}')
            self._put('actions', kind=kind, source_table=source, source_row=row, target_table=target, target_row=dest)
            commands.append(command)
        self._commands = commands
        self._previous = g
        return dict(decision_id=self.decision_id, tables=self.tables, mask=[r[0] for r in self.tables['actions']],
                    missing=self.missing.copy())
