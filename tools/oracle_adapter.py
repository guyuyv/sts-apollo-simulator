"""Route stable original-game decisions that the compact replay adapter would skip."""
import json

from verify.lightspeed_adapter import CARD_SELECT, EVENT, MAP, MULTI_TASKS, SHOP, TARGET_POTIONS, LightspeedAdapter, _eligible
from verify.replay import SimStop

from .oracle_smoke import selected_click_commands

BOSS_INTERMISSION = 10  # ScreenState::BOSS_INTERMISSION
CALLING_BELL_CONFIRM = 11  # ScreenState::CALLING_BELL_CONFIRM
CONFIRM_SINGLE_HAND = ('DUAL_WIELD', 'WARCRY', 'NIGHTMARE')
ACT_POTION, ACT_DISCARD, ACT_CHOOSE, ACT_CONFIRM = 50, 75, 81, 145


def console_setup(command):
    # Only replay single-card setup. Never derive the injected card from the resulting hand.
    if not command.startswith('console hand add '):
        raise SimStop(f'unsupported console setup: {command!r}')
    card = command.removeprefix('console hand add ')
    return dict(op='hand_add', card=card.removesuffix(' 1 1'), upgraded=card.endswith(' 1 1'))


class A20Adapter(LightspeedAdapter):
    def _call(self, request):
        if request["op"] == "reset":
            request = {**request, "interactive_boss_transition": True}
        return super()._call(request)

    def _preview_observation(self, flag, label):
        if self.proc is None or self.proc.poll() is not None:
            raise SimStop(f"adapter: no live simulator for {label} observation")
        request = {"op": "env", "a": -1, "obs": True, flag: True}
        self.proc.stdin.write(json.dumps(request) + "\n")
        self.proc.stdin.flush()
        response = json.loads(self.proc.stdout.readline())
        if not response.get("ok"):
            raise SimStop(f"lightspeed: {response.get('error')} on {label} observation")
        self.st = response["state"]
        return response

    def claw_preview_observation(self):
        return self._preview_observation("claw_previews", "Claw")

    def genetic_preview_observation(self):
        return self._preview_observation("genetic_previews", "Genetic Algorithm")

    def ritual_dagger_preview_observation(self):
        return self._preview_observation("ritual_dagger_previews", "Ritual Dagger")

    def glass_knife_preview_observation(self):
        return self._preview_observation("glass_knife_previews", "Glass Knife")

    def step_recorded(self, rows, row):
        if row['command'].startswith('console '):
            self._call(console_setup(row['command']))
            return self._snapshot()
        # The click belongs to the preceding decision, not to the reply after the card moved.
        prior = rows[row['step'] - 2]['original'] if row['step'] > 1 else None
        return self.step(row['command'], prior=prior)

    def step(self, command, *, prior=None):
        if self.in_game and self.st is not None:
            args = command.split()
            screen = self.st["screen"]
            battle = self.st.get("battle") or {}
            selecting = battle.get("input_state") == 2
            if args[:1] in (['click'], ['deselect']):
                game = (prior or {}).get('game_state') or {}
                state = game.get('screen_state') or {}
                if (not selecting or battle['select_task'] not in (*MULTI_TASKS, *CONFIRM_SINGLE_HAND) or
                        game.get('screen_type') != 'HAND_SELECT' or prior.get('ready_for_command') is not True or
                        args[0] not in prior['available_commands'] or not self.hand_sel or
                        len(state.get('selected', ())) != len(self.hand_sel)):
                    raise SimStop('adapter: hand deselection requires a matching stable pick')
                if args[0] == 'deselect':
                    commands = [f'deselect {i}' for i in range(len(self.hand_sel))]
                elif game.get('observation_extension') in (4, 5):
                    try:
                        commands = selected_click_commands(state)
                    except ValueError as exc:
                        raise SimStop(f'adapter: {exc}') from exc
                else:
                    commands = []
                if command not in commands:
                    raise SimStop('adapter: unknown hand deselection target')
                index = commands.index(command)
                slot = self.hand_sel[index]
                self._call({'op': 'env', 'a': ACT_CHOOSE + slot, 'multi_sel': self.hand_sel})
                self.hand_sel = [i - (i > slot) for i in self.hand_sel if i != slot]
                return self._snapshot()
            if (selecting or screen in (CARD_SELECT, BOSS_INTERMISSION, CALLING_BELL_CONFIRM)) and args[:1] == ["potion"]:
                if len(args) not in (3, 4) or args[1] not in ("use", "discard") or not args[2].isdecimal():
                    raise SimStop(f"adapter: unsupported selection potion command {command!r}")
                slot = int(args[2])
                if slot >= len((battle if selecting else self.st)["potions"]):
                    raise SimStop(f"adapter: invalid potion slot {slot}")
                targeted = selecting and args[1] == "use" and battle["potions"][slot] in TARGET_POTIONS
                if (len(args) == 4) != targeted or (targeted and not args[3].isdecimal()):
                    raise SimStop(f"adapter: wrong selection potion target in {command!r}")
                target = self._target(battle, int(args[3])) if targeted else 0
                action = ACT_DISCARD + slot if args[1] == "discard" else ACT_POTION + 5 * slot + target
                self._call({"op": "env", "a": action, "multi_sel": (self.hand_sel or self.pile_sel) if selecting else []})
                return self._snapshot()
            if selecting and battle["select_task"] in CONFIRM_SINGLE_HAND and args[:1] in (["choose"], ["confirm"]):
                if args == ["confirm"]:
                    self._call({"op": "env", "a": ACT_CONFIRM, "multi_sel": self.hand_sel})
                    self.hand_sel = []
                else:
                    slots = _eligible(battle)
                    if self.hand_sel or len(args) != 2 or not args[1].isdecimal() or int(args[1]) >= len(slots):
                        raise SimStop(f"adapter: invalid {battle['select_task']} choice {command!r}")
                    slot = slots[int(args[1])]
                    self._call({"op": "env", "a": ACT_CHOOSE + slot})
                    self.hand_sel = [slot]
                return self._snapshot()
            if screen in (BOSS_INTERMISSION, CALLING_BELL_CONFIRM):
                if args != (["proceed"] if screen == BOSS_INTERMISSION else ["confirm"]):
                    raise SimStop(f"adapter: {command!r} on confirmation screen {screen}")
                self._call({"op": "env", "a": ACT_CONFIRM})
                return self._snapshot()
            if screen == EVENT and self.st["cur_event"] in ("Transmorgrifier", "Bonfire Elementals", "Duplicator", "The Library") and args[:1] == ["choose"]:
                # These events now expose the intro/result pages natively; don't skip a click in the legacy adapter.
                options = [i for i in range(32) if self.st["info"]["valid_bits"] & (1 << i)]
                if len(args) != 2 or not args[1].isdecimal() or int(args[1]) >= len(options):
                    raise SimStop(f"adapter: {command!r} on {self.st['cur_event']} page")
                self._call({"op": "env", "a": ACT_CHOOSE + options[int(args[1])]})
                return self._snapshot()
            if (screen == CARD_SELECT and self.st["cur_event"] in ("Duplicator", "The Library") and
                    len(args) == 2 and args[0] == "choose"):
                if not args[1].isdecimal() or int(args[1]) >= min(64, len(self.st["info"]["cards"])):
                    raise SimStop(f"adapter: invalid card choice {command!r}")
                self._call({"op": "env", "a": ACT_CHOOSE + int(args[1])})
                return self._snapshot()
            if self.skip_clicks and args == ['choose', '0']:
                return super().step(command)  # Consume event acknowledgement before a native grid pick.
            if screen == CARD_SELECT and self.st["info"].get("confirmable"):
                info = self.st["info"]
                preview = info["preview_idx"]
                origin = info.get("grid_return", 0)
                if args == ["confirm"] and preview >= 0:
                    action = ACT_CONFIRM
                elif args == ["cancel"] and preview >= 0:
                    action = ACT_CHOOSE
                elif args == ["cancel"] and origin:
                    action = 80  # ACT_EXIT_GRID, only before a pick
                elif len(args) == 2 and args[0] == "choose" and preview < 0:
                    slot = int(args[1])
                    if not 0 <= slot < min(ACT_CONFIRM - ACT_CHOOSE, len(self.st["info"]["cards"])):
                        raise SimStop(f"adapter: invalid deck grid slot {slot}")
                    action = ACT_CHOOSE + slot
                else:
                    raise SimStop(f"adapter: {command!r} in the deck grid")
                self._call({"op": "env", "a": action})
                if action == ACT_CONFIRM and not origin and self.st["screen"] == MAP:
                    self.pending_leave = True
                return self._snapshot()
            if screen == SHOP and self.shop_open and args == ["choose", "0"]:
                price = self.st["info"]["remove_cost"]
                if 0 <= price <= self.st["gold"]:
                    self._call({"op": "env", "a": ACT_CHOOSE + 13})
                    return self._snapshot()
        return super().step(command)
