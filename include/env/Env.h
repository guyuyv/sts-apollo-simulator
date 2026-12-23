#ifndef STS_ENV_ENV_H
#define STS_ENV_ENV_H

#include <array>
#include <cstdint>
#include <optional>
#include <string_view>
#include <vector>

#include "combat/BattleContext.h"
#include "data_structure/fixed_list.h"
#include "game/GameContext.h"
#include "sim/search/GameAction.h"

namespace sts::env {

    // Action index ranges.
    constexpr int ACT_PLAY = 0;              // combat: hand card h on monster slot t: ACT_PLAY + 5*h + t (t = 0 if untargeted)
    constexpr int ACT_POTION = 50;           // drink potion slot s on monster slot t: ACT_POTION + 5*s + t (out of combat t = 0)
    constexpr int ACT_DISCARD = 75;          // discard potion slot s
    constexpr int ACT_END_TURN = 80;
    constexpr int ACT_CHOOSE = 81;           // choice i of the current screen / card select: ACT_CHOOSE + i
    constexpr int N_CHOICES = 64;
    constexpr int ACT_CONFIRM = ACT_CHOOSE + N_CHOICES;   // confirm a selection or proceed between A20 bosses
    constexpr int ACT_EXIT_GRID = ACT_END_TURN;           // non-combat: exit a cancellable grid before picking
    constexpr int ACT_CANCEL_PREVIEW = ACT_CHOOSE;        // return from a card preview to its candidate list
    constexpr int N_ACTIONS = ACT_CONFIRM + 1;

    // Choice kinds (observation, choice block).
    enum class ChoiceKind : std::uint8_t {
        NONE = 0, CARD, RELIC, POTION, GOLD, KEY, SKIP, MAP_NODE, EVENT_OPTION, NEOW_OPTION, REST_OPTION, CARD_REMOVE,
        OPEN_CHEST, MATCH_CARD, SINGING_BOWL, CANCEL, CARD_REWARD, OPEN_SHOP,
    };

    struct EventChoice {
        std::string_view option;
        bool enabled;
        int action;
        std::optional<int> lose_hp, upgrade_random_count;
    };

    struct GeneticPreview {
        int hand_index, base_block, card_block;
    };

    struct ClawPreview {
        int hand_index;
        int base_damage = 0;
        int card_damage = 0;
        std::array<int, 5> damage_by_target{};
        std::array<bool, 5> target_present{};
    };

    struct RitualDaggerPreview {
        int hand_index, base_damage, card_damage;
    };

    struct GlassKnifePreview {
        int hand_index, base_damage, card_damage;
    };

    // Observation layout (offsets in floats).
    constexpr int OBS_GLOBAL = 0, N_GLOBAL = 32;
    constexpr int OBS_RELICS = OBS_GLOBAL + N_GLOBAL, MAX_RELICS = 40, RELIC_W = 2;
    constexpr int OBS_MAP = OBS_RELICS + MAX_RELICS * RELIC_W, MAP_W = 2, N_MAP = 15 * 7 * MAP_W;
    constexpr int OBS_CHOICES = OBS_MAP + N_MAP, CHOICE_W = 6;
    constexpr int OBS_DECK = OBS_CHOICES + N_CHOICES * CHOICE_W, MAX_DECK = 96, CARD_W = 2;
    constexpr int OBS_PLAYER = OBS_DECK + MAX_DECK * CARD_W, N_PLAYER_BASE = 8;
    constexpr int N_PLAYER_STATUS = static_cast<int>(PlayerStatus::THE_BOMB) + 1;
    constexpr int OBS_MONSTERS = OBS_PLAYER + N_PLAYER_BASE + N_PLAYER_STATUS;
    constexpr int N_MONSTER_STATUS = static_cast<int>(MonsterStatus::INVALID);
    constexpr int MONSTER_BASE = 10, MONSTER_W = MONSTER_BASE + N_MONSTER_STATUS;
    constexpr int OBS_HAND = OBS_MONSTERS + 5 * MONSTER_W, HAND_W = 6;
    constexpr int MAX_PILE = CardManager::MAX_GROUP_SIZE;
    constexpr int OBS_DRAW = OBS_HAND + 10 * HAND_W;          // sorted by (id, upgraded): the game's draw pile view
    constexpr int OBS_DISCARD = OBS_DRAW + MAX_PILE * CARD_W;  // pile order
    constexpr int OBS_EXHAUST = OBS_DISCARD + MAX_PILE * CARD_W;
    constexpr int OBS_CLASS = OBS_EXHAUST + MAX_PILE * CARD_W, N_CLASS = 66, MAX_ORBS = 10, ORB_W = 3;
    constexpr int CLASS_ORBS = 3, CLASS_RETAIN = CLASS_ORBS + MAX_ORBS * ORB_W, CLASS_SILENT = CLASS_RETAIN + 10;
    constexpr int CLASS_DEFECT = CLASS_SILENT + 13;   // 56..61: Defect powers without a PlayerStatus entry
    constexpr int CLASS_WATCHER = CLASS_DEFECT + 6;   // 62..65: Mental Fortress, Rushdown, Nirvana, Study
    constexpr int LEGACY_OBS_SIZE = OBS_CLASS + N_CLASS;

    // ---- Episode log (observability): what happened in the run, kept as the env steps. Not part of the observation.

    enum class Source : std::uint8_t { OTHER = 0, NEOW, EVENT, REWARD, SHOP, REST, COMBAT, BOSS_CHEST, TREASURE };

    struct DeckEvent {            // a card added / removed / upgraded in the master deck
        std::int16_t floor;
        std::int8_t act;
        Source source;
        Event event;              // the event, for Source::EVENT / NEOW
        CardId card;
        bool upgraded;            // the card's state after (added / upgraded) or before (removed)
    };

    struct CardOffer {            // one card reward: the cards shown and the one taken (-1 = skipped)
        std::int16_t floor;
        std::int8_t act;
        std::int8_t picked;
        std::int8_t count;
        std::array<CardId, 4> cards;
        std::array<bool, 4> upgraded;
    };

    struct RelicEvent { std::int16_t floor; RelicId relic; Source source; };

    struct FloorEvent {           // a room entered: the room it resolved to and its fight, if any
        std::int16_t floor;
        std::int8_t act;
        Room room;
        Event event = Event::INVALID;
        MonsterEncounter encounter = MonsterEncounter::INVALID;
        std::int16_t hpBefore = 0, hpAfter = 0, maxHp = 0, turns = 0;
        bool fought = false;
    };

    struct Episode {
        std::uint64_t seed = 0;
        int ascension = 0;
        bool finalAct = true;
        CharacterClass character = CharacterClass::IRONCLAD;
        std::vector<std::uint8_t> actions;   // env action indices, in order: (seed, ascension, final act, actions) is the run
        std::vector<DeckEvent> added, removed, upgraded;
        std::vector<CardOffer> offers;
        std::vector<RelicEvent> relics;
        std::vector<FloorEvent> floors;
        int potionsUsed = 0;
        bool truncated = false;              // set by the caller (VecEnv max_steps)
        std::vector<CardId> startCards;      // training option: cards added to the deck at reset (empty: the real game)
        bool startThin = false;              // training option: two Strikes and two Defends removed at reset

        // Play quality counters (diagnostics only, never observed; estimates, see docs/env.md)
        int endTurns = 0;            // END_TURN actions
        int endTurnWithPlays = 0;    // ... while a card was still playable
        int missedKill = 0;          // ... while one playable attack could kill some monster (one hit, no other cards)
        int missedLethal = 0;        // ... while the playable attacks (one hit each, within energy) kill every monster
        int vulnAfterAttack = 0;     // a monster hit by an attack this turn while not Vulnerable got Vulnerable later
    };

    int shownRelicCounter(const RelicInstance &r, bool inBattle, const BattleContext &bc, const GameContext &gc);

    struct PolicyFrame;
    struct Env {
        std::uint64_t decisionId = 0;
        int rewardIndex = -1;
        bool shopOpen = false, bossOpen = false, directReward = false;
        int roomPrompts = 0;
        void observePolicy(PolicyFrame &out) const;
        bool stepPolicy(std::uint64_t generation, int action);
        GameContext gc;
        BattleContext bc;
        bool inBattle = false;
        std::int64_t steps = 0;

        // Partial selections a player makes over several clicks before the sim applies them.
        fixed_list<int, 10> multiSel;         // combat many-card hand select: hand indices in pick order
        int matchFirst = -1;                  // Match and Keep: grid position of the face-up first pick
        std::array<CardId, 12> matchSeen{};   // Match and Keep: card seen at each grid position (INVALID = never)

        // Negative controls for the hidden-state check (tools/env_check.cpp): 1 = draw pile in pile order,
        // 2 = cardRng counter in the observation. Always 0 outside that check.
        int leakControl = 0;

        bool record = true;                   // keep the episode log (false: nothing is logged, actions included)
        Episode episode;

        void reset(std::uint64_t seed, int ascension, bool finalActAvailable = true,
                   CharacterClass character = CharacterClass::IRONCLAD, const std::vector<CardId> &startCards = {},
                   bool startThin = false);
        // Training option, not game behaviour: for a share of runs, one rare and two uncommons of the class, then up to
        // maxCards in all with cards of any of the three rarities, each card equally likely. A function of the seed alone; it
        // uses none of the game's RNG streams.
        // A further thinShare of runs start thin: true from randomStartThin, with no extra cards.
        static std::vector<CardId> randomStartCards(std::uint64_t seed, CharacterClass character, double share, int maxCards);
        static bool randomStartThin(std::uint64_t seed, double share, double thinShare);
        [[nodiscard]] bool done() const { return gc.outcome != GameOutcome::UNDECIDED; }
        [[nodiscard]] bool won() const { return gc.outcome == GameOutcome::PLAYER_VICTORY; }

        void mask(std::uint8_t *out) const;               // N_ACTIONS bytes, 1 = valid
        [[nodiscard]] bool isValid(int action) const;
        bool step(int action);                            // false (state unchanged) if the action is not valid
        void observe(float *out) const;                   // LEGACY_OBS_SIZE floats; internal and replay only

        // The sim action a choice index stands for on the current out-of-combat screen (bits = -1: none).
        [[nodiscard]] search::GameAction choiceAction(int i) const;
        [[nodiscard]] int choiceCount() const;
        [[nodiscard]] std::array<EventChoice, 2> shiningLightChoices() const;
        [[nodiscard]] std::vector<ClawPreview> clawPreviews() const;
        [[nodiscard]] std::vector<GeneticPreview> geneticPreviews() const;
        [[nodiscard]] std::vector<RitualDaggerPreview> ritualDaggerPreviews() const;
        [[nodiscard]] std::vector<GlassKnifePreview> glassKnifePreviews() const;

    private:
        // deck / relic state at the last out-of-combat point, for the episode log's diffs
        fixed_list<Card, Deck::MAX_SIZE> lastDeck;
        std::vector<RelicId> lastRelics;
        Source pendingSource = Source::OTHER;   // what opened the current deck grid (card select screen)
        Event pendingEvent = Event::INVALID;
        int lastFloor = 0;
        std::array<bool, 5> hitNoVuln{};   // play quality: monster hit by an attack this turn while not Vulnerable
        int qualityTurn = -1;
        bool lastPlayWasAttack = false;
        void qualityBefore(int action, std::array<int, 5> &hpBlock, std::array<bool, 5> &vuln);
        void qualityAfter(int action, const std::array<int, 5> &hpBlock, const std::array<bool, 5> &vuln);

        void stepValid(int action);
        void logBefore(int action, Source &src, Event &ev);
        void logAfter(Source src, Event ev);
        void afterGameStep();
        void afterBattleStep();
        [[nodiscard]] bool combatChoiceValid(int i) const;
        [[nodiscard]] bool isMultiSelect() const;
    };

}

#endif
