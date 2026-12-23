import copy
import gzip
import importlib.util
import json
from pathlib import Path
import unittest

from tools.original_policy import OriginalPolicy, _event_values


@unittest.skipUnless(importlib.util.find_spec('sts_env'), 'requires PYTHONPATH=build')
@unittest.skipUnless(Path('tests/fixtures').is_dir(), 'requires local replay archive')
class OriginalPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import sts_env
        cls.schema = sts_env.policy_schema()
        with gzip.open('tests/fixtures/a20-diagnostic/defect-10x-claw-hover.jsonl.gz') as f:
            next(f)
            cls.frames = [json.loads(line)['original'] for line in f]

    def setUp(self):
        self.policy = OriginalPolicy(self.schema)
        self.reply = copy.deepcopy(self.frames[4])
        self.game = self.reply['game_state']

    def rows(self, frame, name):
        table = next(t for t in self.schema['tables'] if t['name'] == name)
        return [dict(zip((c['name'] for c in table['columns']), row))
                for row in frame['tables'][name] if row[0]]

    def test_nightmare_keeps_the_displayed_card(self):
        card = self.game['combat_state']['hand'][0]
        self.game['combat_state']['player']['powers'] = [dict(id='Nightmare', card=card, amount=3)]
        row = self.rows(self.policy.observe(self.reply), 'powers')[0]
        self.assertEqual(self.schema['enums']['player_power'][row['power_id']], 'NIGHTMARE')
        self.assertEqual((row['card_id'], row['upgrades']), (self.policy.cards[card['id']], card['upgrades']))

    def test_victory_room_keeps_potion_actions(self):
        with gzip.open('tests/fixtures/a20-diagnostic/silent-gp023644l-spire-smoke.jsonl.gz') as f:
            rows = list(map(json.loads, f))
        for i in range(650, 655):
            self.policy.advance(rows[i]['command'], rows[i]['original'])
            frame = self.policy.observe(rows[i]['original'])
            self.assertEqual(self.policy.page, 'COMPLETE' if i == 650 else 'EVENT')
            with self.assertRaisesRegex(ValueError, 'missing original fields'):
                self.policy.command(frame['decision_id'], 0)
            self.assertEqual(self.policy.recorded_action('potion discard 0'), 0)
            self.assertEqual(self.policy.recorded_action(rows[i+1]['command']), 1)

    def test_sparse_choices(self):
        reply = copy.deepcopy(self.frames[3])
        g = reply['game_state']
        g['choice_list'] = ['x=0', 'x=3', 'x=5']
        nodes = g['screen_state']['next_nodes']
        nodes[1]['x'] = 3
        del nodes[2]
        g['map'][1]['x'] = 3
        frame = self.policy.observe(reply)
        self.assertEqual([r['id'] for r in self.rows(frame, 'choices')], [0, 3, 5])
        self.assertEqual(self.policy.command(frame['decision_id'], 1), 'choose 1')
        self.policy.advance('choose 1', self.reply)
        with self.assertRaises(ValueError):
            self.policy.command(frame['decision_id'], 1)

    def test_attack_needs_a_live_target_during_rebirth(self):
        with gzip.open('tests/fixtures/a20-late/WATCHER-3-shop-egg.jsonl.gz') as f:
            reply = json.loads(list(f)[565])['original']
        frame = self.policy.observe(reply)
        hand = self.rows(frame, 'hand')
        self.assertTrue(hand[3]['targeted'])
        self.assertFalse(hand[3]['playable'])
        self.assertTrue(hand[2]['playable'])

    def test_end_without_play(self):
        self.reply['available_commands'] = ['end', 'state']
        combat = self.game['combat_state']
        combat['monsters'][0]['intent'] = 'BUFF'
        combat['player'].update(lightning=1, frost=0)
        for card in combat['hand']:
            card['retain'] = False
        frame = self.policy.observe(self.reply)
        self.assertEqual(sum(frame['mask']), 1)
        self.assertEqual(self.policy.command(frame['decision_id'], 0), 'end')
        self.policy.advance('state', self.reply)
        self.assertEqual(self.policy.observe(self.reply), frame)

    def test_selected_card_history(self):
        cards = self.game['combat_state']['hand']
        first = cards[0]
        second = dict(first, uuid='different')
        cards[:] = [first, second]
        self.game.update(screen_type='HAND_SELECT', choice_list=['defend', 'defend'],
                         screen_state=dict(hand=cards, selected=[], max_cards=2, can_pick_zero=True))
        self.reply['available_commands'] = ['choose', 'confirm']
        self.policy.observe(self.reply)
        cards.pop()
        self.game['choice_list'].pop()
        self.game['screen_state']['selected'] = [second]
        self.policy.advance('choose 1', self.reply)
        frame = self.policy.observe(self.reply)
        self.assertEqual([r['selected'] for r in self.rows(frame, 'choices')], [0, 1])
        self.assertEqual(self.rows(frame, 'actions')[0]['source_row'], 0)
        self.assertNotIn('different', json.dumps(frame))
        cards[:] = [second]
        self.game['screen_state']['selected'] = [first]
        self.policy.advance('choose 0', self.reply)
        frame = self.policy.observe(self.reply)
        self.assertEqual([r['selected'] for r in self.rows(frame, 'choices')], [1, 0])
        self.assertEqual(self.rows(frame, 'actions')[0]['source_row'], 1)
        # The original UI appends the returned copy. The other copy now occupies row zero.
        cards.append(first)
        self.game['screen_state']['selected'] = []
        self.game['choice_list'].append('defend')
        self.policy.advance('deselect 0', self.reply)
        frame = self.policy.observe(self.reply)
        action = self.policy.recorded_action('choose 0')
        self.assertEqual(self.rows(frame, 'actions')[action]['source_row'], 0)
        self.assertEqual(self.policy.entities['hand', 'different'], 0)

    def test_selected_click_is_private_and_requires_coordinates(self):
        cards = self.game['combat_state']['hand']
        self.game.update(screen_type='HAND_SELECT', choice_list=['card'] * len(cards),
                         screen_state=dict(hand=cards, selected=[], max_cards=1, can_pick_zero=False))
        self.reply['available_commands'] = ['choose', 'click']
        self.policy.observe(self.reply)
        self.game['screen_state']['selected'] = [cards.pop(1)]
        self.game.pop('choice_list')
        self.reply['available_commands'] = ['confirm', 'click']
        self.policy.advance('choose 1', self.reply)
        old = self.policy.observe(self.reply)
        self.assertIn('actions.deselect', old['missing'])
        with self.assertRaises(ValueError):
            self.policy.command(old['decision_id'], 0)
        self.game['observation_extension'] = 4
        self.game['screen_state']['selected_clicks'] = [[960, 180]]
        new = self.policy.observe(self.reply)
        self.assertNotIn('actions.deselect', new['missing'])
        self.assertEqual(new['tables'], old['tables'])
        self.assertEqual(self.policy.recorded_action('click left 960 180'), 0)
        self.assertEqual(self.rows(new, 'actions')[0]['source_row'], 1)
        self.game['screen_state']['selected_clicks'] = [[-1, 180]]
        with self.assertRaisesRegex(ValueError, 'click'):
            self.policy.observe(self.reply)

    def test_hidden_order_and_visible_damage(self):
        frame = self.policy.observe(self.reply)
        self.game['seed'] = 0
        combat = self.game['combat_state']
        combat['draw_pile'].reverse()
        combat['hand'][0]['uuid'] = 'unrelated'
        self.assertEqual(self.policy.observe(self.reply), frame)
        combat['hand'][1]['damage'] += 1
        self.assertNotEqual(self.policy.observe(self.reply)['tables']['hand'], frame['tables']['hand'])

    def test_ritual_dagger_does_not_show_block(self):
        with gzip.open('tests/fixtures/a20-diagnostic/watcher-3-ritual-dagger-growth.jsonl.gz') as f:
            reply = json.loads(list(f)[232])['original']
        card = reply['game_state']['combat_state']['hand'][4]
        self.assertEqual((card['id'], card['base_block'], card['block']), ('RitualDagger', 15, 11))
        hand = self.rows(self.policy.observe(reply), 'hand')[4]
        self.assertEqual((hand['block_known'], hand['base_block'], hand['block']), (0, 0, 0))
        self.assertEqual((hand['damage_known'], hand['base_damage'], hand['damage']), (1, 15, 115))

    def test_only_explicit_ready_allows_commands(self):
        del self.reply['ready_for_command']
        with self.assertRaisesRegex(ValueError, 'unstable'):
            self.policy.observe(self.reply)

    def test_dynamic_cards_at_recorded_rows(self):
        for filename, row, field, values in [
            ('a20-observation/defect-1a-claw-growth', 17, 'damage', (3, 5, 5)),
            ('a20-observation/defect-78-genetic-schema3', 35, 'block', (0, 3, 3)),
            ('a20-observation/silent-2n-glass-knife', 18, 'damage', (1, 6, 4)),
            ('a20-diagnostic/watcher-3-ritual-dagger-growth', 260, 'damage', (4, 18, 88)),
        ]:
            with self.subTest(filename=filename), gzip.open('tests/fixtures/' + filename + '.jsonl.gz') as f:
                reply = json.loads(next(line for i, line in enumerate(f) if i == row))['original']
                frame = OriginalPolicy(self.schema).observe(reply)
                card = self.rows(frame, 'hand')[values[0]]
                self.assertEqual((card['base_' + field], card[field]), values[1:])

    def test_match_face_is_visible_before_the_second_choice_only(self):
        with gzip.open('tests/fixtures/a20-fixed-frame/ironclad-yycureqgd.jsonl.gz') as f:
            next(f)
            for _ in range(56):
                next(f)
            board, first, second = [json.loads(next(f))['original'] for _ in range(3)]
        initial = self.policy.observe(board)
        self.assertEqual([c['id'] for c in self.rows(initial, 'choices')], [0] * 12)
        self.policy.advance('choose 0', first)
        self.assertIn('choices.0.id', self.policy.observe(first)['missing'])
        game = first['game_state']
        game['observation_extension'] = 5
        screen = game['screen_state']
        with self.assertRaisesRegex(ValueError, 'face-up'):
            self.policy.observe(first)
        screen['match_face_up'] = [dict(position=1, id='Clumsy')]
        with self.assertRaisesRegex(ValueError, 'face-up'):
            self.policy.observe(first)
        screen['match_face_up'][0]['position'] = 0
        frame = self.policy.observe(first)
        self.assertNotIn('choices.0.id', frame['missing'])
        choices = self.rows(frame, 'choices')
        self.assertEqual([c['id'] for c in choices], [self.policy.cards['Clumsy']] + [0] * 11)
        self.assertEqual((choices[0]['enabled'], choices[0]['selected']), (0, 1))
        self.policy.advance('choose 0', second)
        remembered = self.rows(self.policy.observe(second), 'choices')
        self.assertEqual([c['id'] for c in remembered[:2]], [self.policy.cards['Clumsy'], self.policy.cards['Burning Pact']])

    def test_match_pairs_leave_holes_in_the_original_board(self):
        with gzip.open('tests/fixtures/a20-fixed-frame/ironclad-yycureqgd-match.jsonl.gz') as f:
            rows = list(map(json.loads, f))
        for row in rows[57:68]:
            reply = row['original']
            if row['step'] > 57:
                self.policy.advance(row['command'], reply)
            frame = self.policy.observe(reply)
            self.assertFalse(frame['missing'])
            choices = self.rows(frame, 'choices')
            if row['step'] == 61:
                self.assertEqual([i for i, c in enumerate(choices) if not c['enabled']], [0, 2])
                self.assertEqual([choices[i]['id'] for i in (0, 2)], [self.policy.cards['Clumsy']] * 2)
                action = self.policy.recorded_action('choose 1')
                self.assertEqual(self.rows(frame, 'actions')[action]['source_row'], 3)
                self.assertEqual(self.policy.command(frame['decision_id'], action), 'choose 1')
            if row['step'] == 62:
                self.assertEqual(choices[3]['id'], self.policy.cards['Bash'])
                self.assertTrue(choices[3]['selected'])
        self.assertEqual([c['id'] for c in reply['game_state']['deck'][13:]], ['Clumsy', 'Reaper', 'Burning Pact'])

    def test_task_from_visible_history(self):
        for route, step, task in [('the_silent-42102', 99, 22), ('silent-gp023644l-boss2-discard', 439, 5),
                                  ('watcher-3-selection-speed-explosive', 282, 6), ('ironclad-22222-act3-entry', 334, 0)]:
            folder = 'a20-terminal' if route == 'the_silent-42102' else 'a20-diagnostic'
            with self.subTest(route=route), gzip.open(f'tests/fixtures/{folder}/{route}.jsonl.gz') as f:
                rows = list(map(json.loads, f))
                policy = OriginalPolicy(self.schema)
                policy.observe(rows[step-1]['original'])
                for row in rows[step:step+(2 if task == 22 else 1)]:
                    policy.advance(row['command'], row['original'])
                    frame = policy.observe(row['original'])
                    self.assertNotIn('run.0.task', frame['missing'])
                    self.assertEqual(self.rows(frame, 'run')[0]['task'], task)
                self.assertIn('run.0.task', OriginalPolicy(self.schema).observe(rows[step]['original'])['missing'])

    def test_confirm_does_not_carry_retain_into_an_unknown_selection(self):
        with gzip.open('tests/fixtures/a20-terminal/the_silent-42102.jsonl.gz') as f:
            rows = list(map(json.loads, f))
        self.policy.observe(rows[98]['original'])
        retain = rows[99]['original']
        self.policy.advance('end', retain)
        self.assertEqual(self.rows(self.policy.observe(retain), 'run')[0]['task'], 22)
        next_pick = copy.deepcopy(retain)
        next_pick['game_state']['screen_state']['can_pick_zero'] = False
        self.policy.advance('confirm', next_pick)
        self.assertIn('run.0.task', self.policy.observe(next_pick)['missing'])

    def test_alternate_event_offers_use_visible_values(self):
        for event, text, expected in [
            ('WeMeetAgain', '[Give Gold] Lose 63 Gold. Obtain a Relic.', {'price': 63}),
            ('Golden Wing', '[Destroy] Gain 50 - 80 Gold.', {'param0': 50, 'param1': 80}),
            ('MindBloom', '[I am Rich] Gain 999 Gold. Cursed - 2 Normality.', {'param0': 999, 'param1': 2}),
            ('Tomb of Lord Red Mask', '[Don the Red Mask] Gain 222 Gold.', {'param0': 222}),
            ('Vampires', '[Lose Blood Vial] Remove all Strikes. Receive 5 Bites.', {'param0': 5}),
        ]:
            with self.subTest(event=event):
                self.assertEqual(_event_values(event, text), expected)

    def test_event_effects_track_each_displayed_number(self):
        with gzip.open('tests/fixtures/a20-fixed-frame/ironclad-42101-prefix.jsonl.gz') as f:
            rows = list(map(json.loads, f))
        for step, loss, chance in [(53, 5, 25), (54, 6, 35), (56, 8, 55)]:
            frame = self.policy.observe(rows[step]['original'])
            option = self.rows(frame, 'choices')[0]
            self.assertEqual((option['lose_hp'], option['param0']), (loss, chance))
        reply = rows[53]['original']
        option = reply['game_state']['screen_state']['options'][0]
        option['text'] = '[Reach Inside] Lose 3 HP. 18%: Find a Relic.'
        choice = self.rows(self.policy.observe(reply), 'choices')[0]
        self.assertEqual((choice['lose_hp'], choice['param0']), (3, 18))
        option['text'] = '[Reach Inside] Lose ? HP. 18%: Find a Relic.'
        self.assertIn('choices.0.lose_hp', self.policy.observe(reply)['missing'])
        with gzip.open('tests/fixtures/a20-diagnostic/watcher-3-selection-speed-explosive.jsonl.gz') as f:
            rows = list(map(json.loads, f))
        options = self.rows(self.policy.observe(rows[330]['original']), 'choices')
        self.assertEqual([(c['price'], c['param0'], c['lose_hp']) for c in options],
                         [(20, 1, 0), (30, 2, 0), (40, 3, 0), (0, 0, 4)])
        self.assertEqual(self.rows(self.policy.observe(rows[281]['original']), 'choices')[0]['param1'], 20)

    def test_shining_light_uses_displayed_cost(self):
        with gzip.open('tests/fixtures/a20-diagnostic/defect-32-boss2-fruit.jsonl.gz') as f:
            reply = json.loads(next(line for i, line in enumerate(f) if i == 19))['original']
        for amount in (21, 20):
            option = reply['game_state']['screen_state']['options'][0]
            option['text'] = option['text'].replace('21 HP', f'{amount} HP')
            choices = self.rows(self.policy.observe(reply), 'choices')
            self.assertEqual([(c['lose_hp'], c['upgrade_count']) for c in choices], [(amount, 2), (0, 0)])

    def test_golden_shrine_reads_the_displayed_gold(self):
        with gzip.open('tests/fixtures/a20-fixed-frame/defect-42103-first-diff.jsonl.gz') as f:
            reply = json.loads(next(line for i, line in enumerate(f) if i == 48))['original']
        option = reply['game_state']['screen_state']['options'][0]
        for amount in (50, 100):
            option['text'] = f'[Pray] Gain {amount} Gold.'
            frame = self.policy.observe(reply)
            self.assertNotIn('choices.0.param0', frame['missing'])
            self.assertEqual([c['param0'] for c in self.rows(frame, 'choices')], [amount, 275, 0])
        option['text'] = '[Pray] Gain ? Gold.'
        self.assertIn('choices.0.param0', self.policy.observe(reply)['missing'])

    def test_cleric_reads_prices_and_heal_from_the_offer(self):
        with gzip.open('tests/fixtures/a20-diagnostic/ironclad-22222-singing-bowl.jsonl.gz') as f:
            reply = json.loads(next(line for i, line in enumerate(f) if i == 15))['original']
        options = reply['game_state']['screen_state']['options']
        for heal, cost in [(18, 75), (17, 50)]:
            options[0]['text'] = f'[Heal] 35 Gold: Heal {heal} HP.'
            options[1]['text'] = f'[Purify] {cost} Gold: Remove a card from your deck.'
            frame = self.policy.observe(reply)
            self.assertFalse(frame['missing'])
            self.assertEqual([(c['price'], c['param0']) for c in self.rows(frame, 'choices')],
                             [(35, heal), (cost, 0), (0, 0)])
        options[0]['text'] = '[Heal] 35 Gold: Heal ? HP.'
        self.assertIn('choices.0.param0', self.policy.observe(reply)['missing'])

    def test_missing_blocks_online_command(self):
        del self.game['combat_state']['hand'][0]['damage']
        frame = self.policy.observe(self.reply)
        self.assertIn('hand.0.damage', frame['missing'])
        with self.assertRaisesRegex(ValueError, 'missing'):
            self.policy.command(frame['decision_id'], 0)

    def test_shop_keeps_disabled_rows_and_command_indices(self):
        g = self.game
        g.pop('combat_state')
        g['relics'].append(dict(id='Sozu', name='Sozu', counter=-1))
        g.update(screen_type='SHOP_SCREEN', gold=40, choice_list=['claw', 'fire potion'], screen_state=dict(
            cards=[dict(g['deck'][1], price=90), dict(g['deck'][1], id='Gash', name='Claw', price=20)],
            potions=[dict(id='Fire Potion', name='Fire Potion', price=30)], relics=[], purge_available=False))
        self.reply['available_commands'] = ['choose', 'leave']
        frame = self.policy.observe(self.reply)
        self.assertEqual([r['enabled'] for r in self.rows(frame, 'choices')], [0, 1, 0])
        self.assertEqual(self.rows(frame, 'actions')[0]['source_row'], 1)
        self.assertEqual(self.policy.command(frame['decision_id'], 0), 'choose 0')

    def test_unopened_reward_is_opaque(self):
        self.game.pop('combat_state')
        reward = {'reward_type': 'CARD'}
        self.game.update(screen_type='COMBAT_REWARD', choice_list=['card'], screen_state={'rewards': [reward]})
        self.reply['available_commands'] = ['choose', 'proceed']
        before = self.policy.observe(self.reply)
        reward['cards'] = self.game['deck']
        self.assertEqual(before, self.policy.observe(self.reply))
        self.assertEqual(sum(before['mask']), 2)
