#include <algorithm>
#include <cctype>
#include <cstdint>
#include <iterator>
#include <string>
#include <stdexcept>
#include <vector>

#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "constants/CardFacts.h"
#include "constants/Cards.h"
#include "constants/Events.h"
#include "constants/MonsterEncounters.h"
#include "constants/MonsterIds.h"
#include "constants/MonsterIntents.h"
#include "constants/Potions.h"
#include "constants/RelicPotionFacts.h"
#include "constants/Relics.h"
#include "constants/Rooms.h"
#include "env/Env.h"

namespace py = pybind11;
using namespace sts;
using namespace sts::env;

namespace {

const char *const sourceNames[] = {"other", "neow", "event", "reward", "shop", "rest", "combat", "boss_chest",
                                   "treasure"};

std::string cardName(CardId id, bool upgraded) {
    return std::string(cardNames[static_cast<int>(id)]) + (upgraded ? "+" : "");
}

const char *eventName(Event e) { return e == Event::INVALID ? "" : eventGameNames[static_cast<int>(e)]; }

py::dict deckEvent(const DeckEvent &d) {
    py::dict o;
    o["floor"] = d.floor; o["act"] = d.act; o["card"] = cardName(d.card, false); o["upgraded"] = d.upgraded;
    o["source"] = sourceNames[static_cast<int>(d.source)]; o["event"] = eventName(d.event);
    return o;
}

// The run so far (or the finished run): the episode log plus the state it ended in.
// Character from an int (CharacterClass value) or a name ("silent", "THE_SILENT", ...). Only the four characters.
CharacterClass toCharacter(const py::object &o) {
    if (!py::isinstance<py::str>(o) && py::hasattr(o, "__index__")) {   // int, numpy integers
        const int v = py::int_(o.attr("__index__")()).cast<int>();
        if (v < 0 || v >= static_cast<int>(CharacterClass::INVALID)) throw std::invalid_argument("character out of range");
        return static_cast<CharacterClass>(v);
    }
    std::string s = o.cast<std::string>();
    for (auto &ch : s) ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
    if (s.rfind("THE_", 0) == 0) s = s.substr(4);
    for (int i = 0; i < static_cast<int>(CharacterClass::INVALID); ++i) {
        if (s == characterClassEnumNames[i]) return static_cast<CharacterClass>(i);
    }
    throw std::invalid_argument("unknown character: " + o.cast<std::string>());
}

py::dict episodeDict(const Env &e) {
    const auto &ep = e.episode;
    const auto &gc = e.gc;
    py::dict o;
    o["seed"] = ep.seed;
    o["character"] = characterClassEnumNames[static_cast<int>(ep.character)];
    o["ascension"] = ep.ascension;
    o["final_act"] = ep.finalAct;
    if (!ep.startCards.empty()) {
        py::list start;
        for (const auto id : ep.startCards) start.append(static_cast<int>(id));
        o["start_cards"] = start;
    }
    if (ep.startThin) o["start_thin"] = true;
    o["won"] = e.won();
    o["lost"] = gc.outcome == GameOutcome::PLAYER_LOSS;
    o["truncated"] = ep.truncated;
    o["steps"] = e.steps;
    o["floor"] = gc.floorNum;
    o["act"] = gc.act;
    o["hp"] = gc.curHp;
    o["max_hp"] = gc.maxHp;
    o["gold"] = gc.gold;
    o["potions_used"] = ep.potionsUsed;
    py::dict quality;   // play quality counters (estimates; docs/env.md)
    quality["end_turns"] = ep.endTurns;
    quality["end_turn_with_plays"] = ep.endTurnWithPlays;
    quality["missed_kill"] = ep.missedKill;
    quality["missed_lethal"] = ep.missedLethal;
    quality["vuln_after_attack"] = ep.vulnAfterAttack;
    o["quality"] = quality;
    py::list deck, relics, added, removed, upgraded, offers, relicEvents, floors;
    for (const auto &c : gc.deck.cards) deck.append(cardName(c.id, c.upgraded));
    for (const auto &r : gc.relics.relics) relics.append(relicNames[static_cast<int>(r.id)]);
    for (const auto &d : ep.added) added.append(deckEvent(d));
    for (const auto &d : ep.removed) removed.append(deckEvent(d));
    for (const auto &d : ep.upgraded) upgraded.append(deckEvent(d));
    for (const auto &of : ep.offers) {
        py::dict x;
        py::list cs;
        for (int k = 0; k < of.count; ++k) cs.append(cardName(of.cards[k], of.upgraded[k]));
        x["floor"] = of.floor; x["act"] = of.act; x["cards"] = cs;
        x["picked"] = of.picked >= 0 ? py::object(py::str(cardName(of.cards[of.picked], of.upgraded[of.picked])))
                                     : py::object(py::none());
        offers.append(x);
    }
    for (const auto &r : ep.relics) {
        py::dict x;
        x["floor"] = r.floor; x["relic"] = relicNames[static_cast<int>(r.relic)];
        x["source"] = sourceNames[static_cast<int>(r.source)];
        relicEvents.append(x);
    }
    for (const auto &f : ep.floors) {
        py::dict x;
        x["floor"] = f.floor; x["act"] = f.act; x["room"] = roomStrings[static_cast<int>(f.room)];
        x["event"] = eventName(f.event);
        x["fought"] = f.fought;
        if (f.fought) {
            x["encounter"] = monsterEncounterStrings[static_cast<int>(f.encounter)];
            x["hp_before"] = f.hpBefore; x["hp_after"] = f.hpAfter; x["max_hp"] = f.maxHp; x["turns"] = f.turns;
        }
        floors.append(x);
    }
    o["deck"] = deck; o["relics"] = relics; o["cards_added"] = added; o["cards_removed"] = removed;
    o["upgrades"] = upgraded; o["card_offers"] = offers; o["relics_gained"] = relicEvents; o["path"] = floors;
    if (o["lost"].cast<bool>() && !ep.floors.empty()) {
        const auto &f = ep.floors.back();
        py::dict death;
        death["floor"] = f.floor; death["act"] = f.act; death["room"] = roomStrings[static_cast<int>(f.room)];
        death["encounter"] = f.fought ? monsterEncounterStrings[static_cast<int>(f.encounter)] : "";
        death["event"] = eventName(f.event);
        o["death"] = death;
    } else {
        o["death"] = py::none();
    }
    o["actions"] = ep.actions;
    return o;
}

// 1-D array shape. (py::array_t(n) with a plain int picks the (count, ptr) overload, which gives stride 0: every
// index aliases one element.)
std::vector<py::ssize_t> shape1(int n) { return {n}; }

// A batch of envs stepped together. A slot that ends (game over, or max_steps env steps: truncated) keeps its last
// observation in final_obs, is reset at once with the next seed of its own sequence (seed_i, seed_i + n, ...), and
// its finished run is kept for pop_episodes(). Results do not depend on the thread count (one thread per slot per call).
struct VecEnv {
    int n, asc, threads;
    std::int64_t maxSteps;
    bool finalAct, record;
    double startShare;   // Env::randomStartCards: share of runs with extra cards, and at most how many
    int startMax;
    double thinShare;    // Env::randomStartThin: a further share of runs that start thin
    std::vector<CharacterClass> chars;   // per slot, kept across that slot's resets
    std::vector<Env> envs;
    std::vector<std::uint64_t> nextSeed;
    std::vector<std::vector<Env>> finished;   // per slot, ended runs not yet popped
    py::array_t<float> obs, finalObs;
    py::array_t<std::uint8_t> mask, terminated, truncated, won;
    py::array_t<std::int32_t> floor;
    py::array_t<std::uint64_t> seed;
    py::array_t<std::uint8_t> character;

    // characters: None (all Ironclad), one character for every slot, or a list of n (any mix).
    VecEnv(int n, int asc, int threads, std::int64_t maxSteps, bool finalAct, bool record, const py::object &characters,
           double startShare, int startMax, double thinShare)
        : n(n), asc(asc), threads(threads), maxSteps(maxSteps), finalAct(finalAct), record(record),
          startShare(startShare), startMax(startMax), thinShare(thinShare),
          chars(n, CharacterClass::IRONCLAD), envs(n), nextSeed(n), finished(n), obs({n, OBS_SIZE}),
          finalObs({n, OBS_SIZE}), mask({n, N_ACTIONS}), terminated(shape1(n)), truncated(shape1(n)), won(shape1(n)),
          floor(shape1(n)), seed(shape1(n)), character(shape1(n)) {
        if (py::isinstance<py::list>(characters) || py::isinstance<py::tuple>(characters)) {
            const auto seq = characters.cast<py::sequence>();
            if (static_cast<int>(seq.size()) != n) throw std::invalid_argument("need one character per env");
            for (int i = 0; i < n; ++i) chars[i] = toCharacter(seq[i]);
        } else if (!characters.is_none()) {
            std::fill(chars.begin(), chars.end(), toCharacter(characters));
        }
        for (int i = 0; i < n; ++i) character.mutable_data()[i] = static_cast<std::uint8_t>(chars[i]);
        for (auto &e : envs) e.record = record;
    }

    void refresh(int i) {
        envs[i].observe(obs.mutable_data(i, 0));
        envs[i].mask(mask.mutable_data(i, 0));
        floor.mutable_data()[i] = envs[i].gc.floorNum;
        seed.mutable_data()[i] = envs[i].episode.seed;
    }

    void reset(const std::vector<std::uint64_t> &seeds) {
        if (static_cast<int>(seeds.size()) != n) throw std::invalid_argument("need one seed per env");
        for (int i = 0; i < n; ++i) {
            envs[i].reset(seeds[i], asc, finalAct, chars[i], Env::randomStartCards(seeds[i], chars[i], startShare, startMax),
                          Env::randomStartThin(seeds[i], startShare, thinShare));
            envs[i].episode.seed = seeds[i];
            nextSeed[i] = seeds[i] + n;
            finished[i].clear();
            terminated.mutable_data()[i] = truncated.mutable_data()[i] = won.mutable_data()[i] = 0;
            refresh(i);
        }
    }

    // Returns the number of actions that were not valid (those slots are left unchanged).
    int step(py::array_t<std::int32_t, py::array::c_style | py::array::forcecast> actions) {
        if (actions.size() != n) throw std::invalid_argument("need one action per env");
        const auto *a = actions.data();
        auto *term = terminated.mutable_data(), *trunc = truncated.mutable_data(), *w = won.mutable_data();
        int invalid = 0;
        {
            py::gil_scoped_release nogil;
#pragma omp parallel for num_threads(threads) schedule(static) reduction(+:invalid)
            for (int i = 0; i < n; ++i) {
                auto &e = envs[i];
                term[i] = trunc[i] = w[i] = 0;
                if (!e.step(a[i])) { ++invalid; continue; }
                const bool over = e.done();
                const bool cut = !over && maxSteps > 0 && e.steps >= maxSteps;
                if (over || cut) {
                    term[i] = over; trunc[i] = cut; w[i] = e.won();
                    e.observe(finalObs.mutable_data(i, 0));
                    e.episode.truncated = cut;
                    if (record) finished[i].push_back(e);   // nothing to report without the log
                    e.reset(nextSeed[i], asc, finalAct, chars[i], Env::randomStartCards(nextSeed[i], chars[i], startShare, startMax),
                            Env::randomStartThin(nextSeed[i], startShare, thinShare));
                    nextSeed[i] += n;
                }
                refresh(i);
            }
        }
        return invalid;
    }

    // Finished runs since the last call, as dicts, each with "slot" (none when record is off).
    py::list popEpisodes() {
        py::list out;
        for (int i = 0; i < n; ++i) {
            for (const auto &e : finished[i]) {
                auto d = episodeDict(e);
                d["slot"] = i;
                out.append(d);
            }
            finished[i].clear();
        }
        return out;
    }
};

template <typename T, std::size_t N>
py::list names(const T (&arr)[N]) {
    py::list l;
    for (const auto &s : arr) l.append(std::string(s));
    return l;
}

}  // namespace

PYBIND11_MODULE(sts_env, m) {
    m.doc() = "sts-sim RL environment (Ironclad, Silent, Defect, Watcher; A0 to A20); see docs/env.md";
    m.attr("OBS_SIZE") = OBS_SIZE;
    m.attr("OBS_VERSION") = OBS_VERSION;
    m.attr("N_ACTIONS") = N_ACTIONS;
    m.attr("N_CHOICES") = N_CHOICES;
    m.attr("ACT_PLAY") = ACT_PLAY;
    m.attr("ACT_POTION") = ACT_POTION;
    m.attr("ACT_DISCARD") = ACT_DISCARD;
    m.attr("ACT_END_TURN") = ACT_END_TURN;
    m.attr("ACT_CHOOSE") = ACT_CHOOSE;
    m.attr("ACT_CONFIRM") = ACT_CONFIRM;

    py::dict layout;   // observation blocks: name -> (offset, rows, row width)
    layout["global"] = py::make_tuple(OBS_GLOBAL, 1, N_GLOBAL);
    layout["relics"] = py::make_tuple(OBS_RELICS, MAX_RELICS, RELIC_W);
    layout["map"] = py::make_tuple(OBS_MAP, 15 * 7, MAP_W);
    layout["choices"] = py::make_tuple(OBS_CHOICES, N_CHOICES, CHOICE_W);
    layout["deck"] = py::make_tuple(OBS_DECK, MAX_DECK, CARD_W);
    layout["player"] = py::make_tuple(OBS_PLAYER, 1, N_PLAYER_BASE + N_PLAYER_STATUS);
    layout["monsters"] = py::make_tuple(OBS_MONSTERS, 5, MONSTER_W);
    layout["hand"] = py::make_tuple(OBS_HAND, 10, HAND_W);
    layout["draw"] = py::make_tuple(OBS_DRAW, MAX_PILE, CARD_W);
    layout["discard"] = py::make_tuple(OBS_DISCARD, MAX_PILE, CARD_W);
    layout["exhaust"] = py::make_tuple(OBS_EXHAUST, MAX_PILE, CARD_W);
    layout["class"] = py::make_tuple(OBS_CLASS, 1, N_CLASS);   // v2: character, stance, orbs, retains
    m.attr("OBS_LAYOUT") = layout;
    m.attr("MONSTER_BASE") = MONSTER_BASE;
    m.attr("N_PLAYER_BASE") = N_PLAYER_BASE;
    m.attr("CLASS_ORBS") = CLASS_ORBS;
    m.attr("CLASS_RETAIN") = CLASS_RETAIN;
    m.attr("CLASS_DEFECT") = CLASS_DEFECT;
    m.attr("MAX_ORBS") = MAX_ORBS;
    m.attr("ORB_W") = ORB_W;
    m.attr("CHARACTERS") = py::make_tuple("IRONCLAD", "SILENT", "DEFECT", "WATCHER");   // CharacterClass order
    m.attr("STANCE_NAMES") = py::make_tuple("NEUTRAL", "CALM", "WRATH", "DIVINITY");    // Stance enum order
    m.attr("ORB_NAMES") = py::make_tuple("EMPTY", "DARK", "FROST", "PLASMA", "LIGHTNING");  // Orb enum (FUSION = Plasma)

    // Name tables, indexed by the raw enum value (the observation stores value + 1).
    m.attr("CARD_NAMES") = names(cardNames);
    m.attr("CARD_IDS") = names(cardStringIds);   // the game's card ids
    {
        // What a card's text says, for an agent to read instead of learning it by playing the card: [upgraded][raw id]
        static constexpr const char* own[] = {"damage", "cost", "x_cost", "attack", "skill", "power", "curse", "status",
                                              "common", "uncommon", "rare", "basic", "targets_enemy", "exhaust",
                                              "ethereal", "innate", "retain"};
        const py::ssize_t nOwn = std::size(own), nCards = std::size(cardNames), w = nOwn + CARD_FACT_COUNT;
        py::array_t<float> facts({py::ssize_t{2}, nCards, w});
        auto f = facts.mutable_unchecked<3>();
        py::list factNames;
        for (auto n : own) factNames.append(n);
        for (auto n : cardFactNames) factNames.append(n);
        for (int u = 0; u < 2; ++u) {
            for (py::ssize_t k = 0; k < nCards; ++k) {
                const auto id = static_cast<CardId>(k);
                const auto type = getCardType(id);
                const auto rarity = getCardRarity(id);
                const int damage = std::max(getBaseDamage(id, u), 0);
                const float row[] = {
                    static_cast<float>(damage), static_cast<float>(std::max(getEnergyCost(id, u), 0)), float(isXCost(id)),
                    float(type == CardType::ATTACK), float(type == CardType::SKILL), float(type == CardType::POWER),
                    float(type == CardType::CURSE), float(type == CardType::STATUS),
                    float(rarity == CardRarity::COMMON), float(rarity == CardRarity::UNCOMMON),
                    float(rarity == CardRarity::RARE), float(rarity == CardRarity::BASIC),
                    float(cardTargetsEnemy(id, u)), float(doesCardExhaust(id, u)), float(isCardEthereal(id, u)),
                    float(isCardInnate(id, u)), float(doesCardSelfRetain(id, u))};
                for (py::ssize_t i = 0; i < nOwn; ++i) f(u, k, i) = row[i];
                for (int i = 0; i < CARD_FACT_COUNT; ++i) f(u, k, nOwn + i) = cardFacts[u][k][i];
                if (damage > 0 && f(u, k, nOwn) == 0) f(u, k, nOwn) = 1;   // hits: Shiv's damage is not in its class
            }
        }
        m.attr("CARD_FACTS") = facts;
        m.attr("CARD_FACT_NAMES") = py::tuple(factNames);
    }
    {
        // The same for relics and potions: [raw id, fact]. Tier and rarity come first, from the core's tables
        static constexpr const char* tiers[] = {"common", "uncommon", "rare", "boss", "shop", "starter", "special_tier"};
        static constexpr const char* rarities[] = {"common", "uncommon", "rare"};
        const py::ssize_t nTiers = std::size(tiers), nRarities = std::size(rarities);
        const py::ssize_t nRelics = std::size(relicFacts), nPotions = std::size(potionFacts);
        py::array_t<float> rf({nRelics, nTiers + RELIC_FACT_COUNT}), pf({nPotions, nRarities + POTION_FACT_COUNT});
        auto r = rf.mutable_unchecked<2>();
        auto q = pf.mutable_unchecked<2>();
        py::list relicNames_, potionNames_;
        for (auto n : tiers) relicNames_.append(n);
        for (auto n : relicFactNames) relicNames_.append(n);
        for (auto n : rarities) potionNames_.append(n);
        for (auto n : potionFactNames) potionNames_.append(n);
        for (py::ssize_t k = 0; k < nRelics; ++k) {
            const int tier = static_cast<int>(getRelicTier(static_cast<RelicId>(k)));
            for (py::ssize_t i = 0; i < nTiers; ++i) r(k, i) = float(i == tier);
            for (int i = 0; i < RELIC_FACT_COUNT; ++i) r(k, nTiers + i) = relicFacts[k][i];
        }
        for (py::ssize_t k = 0; k < nPotions; ++k) {
            const int rarity = static_cast<int>(getPotionRarity(static_cast<Potion>(k)));
            for (py::ssize_t i = 0; i < nRarities; ++i) q(k, i) = float(i == rarity);
            for (int i = 0; i < POTION_FACT_COUNT; ++i) q(k, nRarities + i) = potionFacts[k][i];
        }
        m.attr("RELIC_FACTS") = rf;
        m.attr("RELIC_FACT_NAMES") = py::tuple(relicNames_);
        m.attr("POTION_FACTS") = pf;
        m.attr("POTION_FACT_NAMES") = py::tuple(potionNames_);
    }
    m.attr("RELIC_NAMES") = names(relicNames);
    m.attr("POTION_NAMES") = names(potionNames);
    m.attr("MONSTER_NAMES") = names(monsterIdStrings);
    m.attr("ENCOUNTER_NAMES") = names(monsterEncounterStrings);
    m.attr("EVENT_NAMES") = names(eventGameNames);
    m.attr("ROOM_NAMES") = names(roomStrings);
    m.attr("INTENT_NAMES") = names(intentStrings);
    m.attr("PLAYER_STATUS_NAMES") = names(playerStatusEnumStrings);
    m.attr("MONSTER_STATUS_NAMES") = names(monsterStatusEnumStrings);
    m.attr("SCREEN_NAMES") = py::make_tuple("INVALID", "EVENT", "REWARDS", "BOSS_RELIC", "CARD_SELECT", "MAP",
                                            "TREASURE", "REST", "SHOP", "BATTLE");
    m.attr("CHOICE_KINDS") = py::make_tuple("NONE", "CARD", "RELIC", "POTION", "GOLD", "KEY", "SKIP", "MAP_NODE",
                                            "EVENT_OPTION", "NEOW_OPTION", "REST_OPTION", "CARD_REMOVE", "OPEN_CHEST",
                                            "MATCH_CARD", "SINGING_BOWL");

    py::class_<Env>(m, "Env")
        .def(py::init<>())
        .def("reset", [](Env &e, std::uint64_t seed, int asc, bool finalAct, const py::object &character,
                         const std::vector<int> &startCards, bool startThin) {
                 std::vector<CardId> start;
                 for (const int id : startCards) start.push_back(static_cast<CardId>(id));
                 e.reset(seed, asc, finalAct, toCharacter(character), start, startThin);
             }, py::arg("seed"), py::arg("ascension"), py::arg("final_act") = true, py::arg("character") = 0,
             py::arg("start_cards") = std::vector<int>{}, py::arg("start_thin") = false)
        .def("step", &Env::step)
        .def("is_valid", &Env::isValid)
        .def("observe", [](const Env &e) { py::array_t<float> o(std::vector<py::ssize_t>{OBS_SIZE}); e.observe(o.mutable_data()); return o; })
        .def("mask", [](const Env &e) { py::array_t<std::uint8_t> o(std::vector<py::ssize_t>{N_ACTIONS}); e.mask(o.mutable_data()); return o; })
        .def("clone", [](const Env &e) { return Env(e); })
        .def("episode", &episodeDict, "the run so far: episode log + current state")
        .def_readwrite("record", &Env::record)
        .def_property_readonly("done", &Env::done)
        .def_property_readonly("won", &Env::won)
        .def_property_readonly("lost", [](const Env &e) { return e.gc.outcome == GameOutcome::PLAYER_LOSS; })
        .def_property_readonly("floor", [](const Env &e) { return e.gc.floorNum; })
        .def_property_readonly("seed", [](const Env &e) { return e.episode.seed; })
        .def_property_readonly("character", [](const Env &e) { return characterClassEnumNames[static_cast<int>(e.gc.cc)]; })
        .def_property_readonly("steps", [](const Env &e) { return e.steps; });

    py::class_<VecEnv>(m, "VecEnv")
        .def(py::init<int, int, int, std::int64_t, bool, bool, const py::object &, double, int, double>(), py::arg("n"), py::arg("ascension"),
             py::arg("threads") = 1, py::arg("max_steps") = 0, py::arg("final_act") = true, py::arg("record") = true,
             py::arg("characters") = py::none(), py::arg("start_share") = 0.0, py::arg("start_max") = 0, py::arg("thin_share") = 0.0)
        .def("reset", &VecEnv::reset)
        .def("step", &VecEnv::step)
        .def("pop_episodes", &VecEnv::popEpisodes)
        .def_readonly("obs", &VecEnv::obs)
        .def_readonly("final_obs", &VecEnv::finalObs)
        .def_readonly("mask", &VecEnv::mask)
        .def_readonly("terminated", &VecEnv::terminated)
        .def_readonly("truncated", &VecEnv::truncated)
        .def_readonly("won", &VecEnv::won)
        .def_readonly("floor", &VecEnv::floor)
        .def_readonly("seed", &VecEnv::seed)
        .def_readonly("character", &VecEnv::character)
        .def_readonly("n", &VecEnv::n)
        .def("env", [](const VecEnv &v, int i) { return Env(v.envs.at(i)); }, "a copy of slot i")
        .def("episode", [](const VecEnv &v, int i) { return episodeDict(v.envs.at(i)); }, "slot i's run so far");
}
