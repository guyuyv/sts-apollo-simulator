// RL environment over the core; see include/env/Env.h and docs/env.md.
#include "env/Env.h"

#include <algorithm>
#include <cstring>
#include <array>
#include <iterator>
#include <random>
#include <stdexcept>

#include "constants/MonsterIntents.h"
#include "sim/search/Action.h"

using namespace sts;
using namespace sts::env;

int sts::env::shownRelicCounter(const RelicInstance &r, bool inBattle, const BattleContext &bc, const GameContext &gc) {
    const auto &p = bc.player;
    switch (r.id) {
        case RelicId::HAPPY_FLOWER: return inBattle ? p.happyFlowerCounter : r.data;
        case RelicId::INCENSE_BURNER: return inBattle ? p.incenseBurnerCounter : r.data;
        case RelicId::INK_BOTTLE: return inBattle ? p.inkBottleCounter : r.data;
        case RelicId::INSERTER: return inBattle ? p.inserterCounter : r.data;
        case RelicId::NUNCHAKU: return inBattle ? p.nunchakuCounter : r.data;
        case RelicId::SUNDIAL: return inBattle ? p.sundialCounter : r.data;
        case RelicId::PEN_NIB: return inBattle ? (p.penNibCounter == -1 ? 9 : p.penNibCounter) : r.data;
        case RelicId::KUNAI:
        case RelicId::SHURIKEN:
        case RelicId::ORNAMENTAL_FAN: return inBattle ? p.attacksPlayedThisTurn % 3 : -1;
        case RelicId::LETTER_OPENER: return inBattle ? p.skillsPlayedThisTurn % 3 : -1;
        case RelicId::VELVET_CHOKER: return inBattle ? std::min<int>(p.cardsPlayedThisTurn, 6) : -1;
        case RelicId::CAPTAINS_WHEEL: return inBattle && bc.turn + 1 < 3 ? bc.turn + 1 : -1;
        case RelicId::HORN_CLEAT: return inBattle && bc.turn + 1 < 2 ? bc.turn + 1 : -1;
        case RelicId::STONE_CALENDAR: return inBattle ? bc.turn + 1 : -1;
        case RelicId::POCKETWATCH: return inBattle ? p.cardsPlayedThisTurn : -1;
        case RelicId::DU_VU_DOLL: {
            int curses = 0;
            for (const auto &c : gc.deck.cards) curses += c.getType() == CardType::CURSE;
            return curses;
        }
        case RelicId::NEOWS_LAMENT: {
            const int left = inBattle ? r.data - 1 : r.data;
            return left > 0 ? left : -1;
        }
        case RelicId::OMAMORI: {
            const bool implant = inBattle && bc.monsters.arr[0].id == MonsterId::WRITHING_MASS && bc.monsters.arr[0].miscInfo;
            return std::max(r.data - (implant ? 1 : 0), 0);
        }
        case RelicId::MAW_BANK: return r.data == 0 ? -2 : -1;
        case RelicId::WING_BOOTS: return r.data;
        case RelicId::MATRYOSHKA:
        case RelicId::NLOTHS_HUNGRY_FACE: return r.data > 0 ? r.data : -1;
        case RelicId::TINY_CHEST:
        case RelicId::GIRYA: return r.data;
        default: return -1;
    }
}

namespace {

using RT = search::GameAction::RewardsActionType;

constexpr int SHOP_REMOVE = 13, SHOP_LEAVE = 14;

float id1(int v) { return static_cast<float>(v + 1); }

bool matchFaceDown(const GameContext &gc, int p) {   // as isValidMatchAndKeepEventAction
    const auto &cards = gc.info.toSelectCards;
    return p >= 0 && p < cards.size() && cards[p].card.id != CardId::INVALID && cards[p].deckIdx != 0;
}

bool confirmsSingleHandPick(const BattleContext &bc) {
    const auto task = bc.cardSelectInfo.cardSelectTask;
    return bc.inputState == InputState::CARD_SELECT && (task == CardSelectTask::DUAL_WIELD ||
            task == CardSelectTask::WARCRY || task == CardSelectTask::NIGHTMARE);
}

bool isMultiTask(CardSelectTask t) {
    return t == CardSelectTask::EXHAUST_MANY || t == CardSelectTask::GAMBLE || t == CardSelectTask::DISCARD ||
           t == CardSelectTask::RETAIN || t == CardSelectTask::SCRY || t == CardSelectTask::MEDITATE ||
           t == CardSelectTask::FORETHOUGHT_MANY;
}

// multi select pick range: Scry = the scried grid (0 = draw pile top), Meditate = the discard pile, else the hand
int multiRange(const BattleContext &bc) {
    switch (bc.cardSelectInfo.cardSelectTask) {
        case CardSelectTask::SCRY: return bc.cardSelectInfo.data0;
        case CardSelectTask::MEDITATE: return static_cast<int>(bc.cards.discardPile.size());
        default: return bc.cards.cardsInHand;
    }
}

void putCard(float *p, CardId id, bool upgraded) {
    p[0] = id1(static_cast<int>(id));
    p[1] = upgraded ? 1.0f : 0.0f;
}

}  // namespace

namespace {
    constexpr std::uint64_t START_SALT = 0x5bd1e9955bd1e995ULL;
    double startDraw(std::mt19937_64 &rng) { return static_cast<double>(rng() >> 11) * 0x1p-53; }
}

bool Env::randomStartThin(std::uint64_t seed, double share, double thinShare) {
    if (thinShare <= 0) return false;
    std::mt19937_64 rng(seed ^ START_SALT);
    const double u = startDraw(rng);
    return u >= share && u < share + thinShare;
}

std::vector<CardId> Env::randomStartCards(std::uint64_t seed, CharacterClass character, double share, int maxCards) {
    if (share <= 0 || maxCards <= 0) return {};
    static const auto pools = [] {   // [class][common, uncommon, rare, any of them]
        std::array<std::array<std::vector<CardId>, 4>, 4> p;
        for (int i = 1; i < static_cast<int>(std::size(cardEnumStrings)); ++i) {
            const auto id = static_cast<CardId>(i);
            const auto color = static_cast<int>(getCardColor(id));
            const auto rarity = getCardRarity(id);
            if (color < 4 && (rarity == CardRarity::COMMON || rarity == CardRarity::UNCOMMON || rarity == CardRarity::RARE)) {
                p[color][static_cast<int>(rarity)].push_back(id);
                p[color][3].push_back(id);
            }
        }
        return p;
    }();
    std::mt19937_64 rng(seed ^ START_SALT);
    if (startDraw(rng) >= share) return {};
    const auto &pool = pools[static_cast<int>(character)];   // CharacterClass and CardColor share their first four values
    const auto pick = [&](CardRarity r) {
        const auto &cards = pool[static_cast<int>(r)];
        return cards[rng() % cards.size()];
    };
    std::vector<CardId> out{pick(CardRarity::RARE), pick(CardRarity::UNCOMMON), pick(CardRarity::UNCOMMON)};
    for (int extra = static_cast<int>(rng() % (std::max(maxCards, 3) - 2)); extra > 0; --extra) {
        out.push_back(pool[3][rng() % pool[3].size()]);
    }
    return out;
}

void Env::reset(std::uint64_t seed, int ascension, bool finalActAvailable, CharacterClass character,
                const std::vector<CardId> &startCards, bool startThin) {
    gc = GameContext(character, seed, ascension);
    gc.setFinalActAvailable(finalActAvailable);
    gc.interactiveDecisions = true;
    for (const auto id : startCards) gc.deck.obtainRaw(Card(id));
    if (startThin) {
        int strikes = 2, defends = 2;
        for (int i = static_cast<int>(gc.deck.cards.size()) - 1; i >= 0; --i) {
            const auto id = gc.deck.cards[i].getId();
            if ((id == CardId::STRIKE_RED || id == CardId::STRIKE_GREEN || id == CardId::STRIKE_BLUE || id == CardId::STRIKE_PURPLE) && strikes > 0) {
                --strikes;
                gc.deck.remove(gc, i);
            } else if ((id == CardId::DEFEND_RED || id == CardId::DEFEND_GREEN || id == CardId::DEFEND_BLUE || id == CardId::DEFEND_PURPLE) && defends > 0) {
                --defends;
                gc.deck.remove(gc, i);
            }
        }
    }
    bc = BattleContext();
    inBattle = false;
    steps = 0;
    ++decisionId;
    rewardIndex = -1;
    shopOpen = bossOpen = directReward = false;
    roomPrompts = 0;
    multiSel.clear();
    matchFirst = -1;
    matchSeen.fill(CardId::INVALID);
    episode = Episode();
    episode.seed = seed;
    episode.ascension = ascension;
    episode.finalAct = finalActAvailable;
    episode.character = character;
    episode.startCards = startCards;
    episode.startThin = startThin;
    lastDeck = gc.deck.cards;
    lastRelics.clear();
    for (const auto &r : gc.relics.relics) lastRelics.push_back(r.id);
    pendingSource = Source::OTHER;
    pendingEvent = Event::INVALID;
    lastFloor = gc.floorNum;
    afterGameStep();
}

void Env::afterGameStep() {
    if (!(gc.screenState == ScreenState::EVENT_SCREEN && gc.curEvent == Event::MATCH_AND_KEEP)) {
        matchFirst = -1;
        matchSeen.fill(CardId::INVALID);
    }
    if (record && gc.floorNum != lastFloor) {
        lastFloor = gc.floorNum;
        FloorEvent f{};
        f.floor = static_cast<std::int16_t>(gc.floorNum);
        f.act = static_cast<std::int8_t>(gc.act);
        f.room = gc.curRoom;
        f.event = gc.curRoom == Room::EVENT ? gc.curEvent : Event::INVALID;
        episode.floors.push_back(f);
    }
    if (!inBattle && gc.screenState == ScreenState::BATTLE && gc.outcome == GameOutcome::UNDECIDED) {
        bc = BattleContext();
        bc.init(gc);
        inBattle = true;
        if (record && !episode.floors.empty()) {
            if (episode.floors.back().fought) {   // a second fight on the same floor (Colosseum): its own row
                FloorEvent again = episode.floors.back();
                again.hpAfter = again.turns = 0;
                episode.floors.push_back(again);
            }
            auto &f = episode.floors.back();
            f.fought = true;
            f.encounter = bc.encounter;
            f.hpBefore = static_cast<std::int16_t>(gc.curHp);
            f.maxHp = static_cast<std::int16_t>(gc.maxHp);
        }
        if (bc.outcome != Outcome::UNDECIDED) {
            afterBattleStep();   // the fight ended during its start (Neow's Lament + Mercury Hourglass): no input
        }
    }
}

void Env::afterBattleStep() {
    if (bc.inputState != InputState::CARD_SELECT) {
        multiSel.clear();
    }
    const bool over = bc.outcome != Outcome::UNDECIDED;
    if (record && over && !episode.floors.empty()) {
        auto &f = episode.floors.back();
        f.hpAfter = static_cast<std::int16_t>(bc.outcome == Outcome::PLAYER_LOSS ? 0 : bc.player.curHp);
        f.turns = static_cast<std::int16_t>(bc.turn);
    }
    if (bc.outcome == Outcome::PLAYER_LOSS) {
        gc.outcome = GameOutcome::PLAYER_LOSS;   // the battle state stays for the final observation
        gc.curHp = 0;
        return;
    }
    if (over) {
        bc.exitBattle(gc);
        inBattle = false;
        afterGameStep();
    }
}

// What a step is about to do, for the episode log: where deck / relic changes come from, and card reward picks.
void Env::logBefore(int a, Source &src, Event &ev) {
    episode.actions.push_back(static_cast<std::uint8_t>(a));
    ev = Event::INVALID;
    if (inBattle) {
        src = Source::COMBAT;
        if (a >= ACT_POTION && a < ACT_DISCARD) ++episode.potionsUsed;
        return;
    }
    if (a >= ACT_POTION && a < ACT_DISCARD) ++episode.potionsUsed;
    switch (gc.screenState) {
        case ScreenState::REWARDS: src = Source::REWARD; break;
        case ScreenState::SHOP_ROOM: src = Source::SHOP; break;
        case ScreenState::REST_ROOM: src = Source::REST; break;
        case ScreenState::BOSS_RELIC_REWARDS: src = Source::BOSS_CHEST; break;
        case ScreenState::TREASURE_ROOM: src = Source::TREASURE; break;
        case ScreenState::EVENT_SCREEN:
            src = gc.curEvent == Event::NEOW ? Source::NEOW : Source::EVENT;
            ev = gc.curEvent;
            break;
        case ScreenState::CALLING_BELL_CONFIRM:
        case ScreenState::CARD_SELECT: src = pendingSource; ev = pendingEvent; break;
        default: src = Source::OTHER; break;
    }
    if (gc.floorNum == 0) {   // before the first room everything comes from Neow (its card reward, grids, relics)
        src = Source::NEOW;
        ev = Event::NEOW;
    }
    if (gc.screenState != ScreenState::REWARDS || a < ACT_CHOOSE || a >= ACT_CONFIRM) {
        return;
    }
    const auto &r = gc.info.rewardsContainer;
    auto offer = [&](int g, int picked) {
        CardOffer o{};
        o.floor = static_cast<std::int16_t>(gc.floorNum);
        o.act = static_cast<std::int8_t>(gc.act);
        o.picked = static_cast<std::int8_t>(picked);
        o.count = static_cast<std::int8_t>(std::min<int>(r.cardRewards[g].size(), 4));
        for (int k = 0; k < o.count; ++k) {
            o.cards[k] = r.cardRewards[g][k].id;
            o.upgraded[k] = r.cardRewards[g][k].upgraded;
        }
        episode.offers.push_back(o);
    };
    const auto ga = choiceAction(a - ACT_CHOOSE);
    if (ga.getRewardsActionType() == search::GameAction::RewardsActionType::CARD) {
        offer(ga.getIdx1(), ga.getIdx2() == 5 ? -1 : ga.getIdx2());   // 5: Singing Bowl, no card taken
    } else if (ga.getRewardsActionType() == search::GameAction::RewardsActionType::SKIP) {
        for (int g = 0; g < r.cardRewardCount; ++g) offer(g, -1);   // leaving with card rewards untaken
    }
}

// Master deck and relic changes since the last out-of-combat point. An upgrade shows as card X gone and X+ added.
void Env::logAfter(Source src, Event ev) {
    if (inBattle) {
        return;   // the deck is compared again when the fight ends
    }
    if ((gc.screenState == ScreenState::CARD_SELECT || gc.screenState == ScreenState::CALLING_BELL_CONFIRM) && src != Source::OTHER) {
        pendingSource = src;   // a deck grid opened by this step (or still open): its picks belong to this source
        pendingEvent = ev;
    }
    const auto &now = gc.deck.cards;
    auto key = [](const Card &c) { return static_cast<int>(c.id) * 2 + (c.upgraded ? 1 : 0); };
    std::vector<int> before, after;
    for (const auto &c : lastDeck) before.push_back(key(c));
    for (const auto &c : now) after.push_back(key(c));
    std::sort(before.begin(), before.end());
    std::sort(after.begin(), after.end());
    std::vector<int> gone, added;
    std::set_difference(before.begin(), before.end(), after.begin(), after.end(), std::back_inserter(gone));
    std::set_difference(after.begin(), after.end(), before.begin(), before.end(), std::back_inserter(added));
    if (!gone.empty() || !added.empty()) {
        auto ev0 = [&](int k) {
            DeckEvent d{};
            d.floor = static_cast<std::int16_t>(gc.floorNum);
            d.act = static_cast<std::int8_t>(gc.act);
            d.source = src;
            d.event = ev;
            d.card = static_cast<CardId>(k / 2);
            d.upgraded = k % 2;
            return d;
        };
        for (auto it = added.begin(); it != added.end();) {
            const auto base = std::find(gone.begin(), gone.end(), *it - 1);
            if (*it % 2 == 1 && base != gone.end()) {   // X -> X+
                episode.upgraded.push_back(ev0(*it));
                gone.erase(base);
                it = added.erase(it);
            } else {
                ++it;
            }
        }
        for (int k : added) episode.added.push_back(ev0(k));
        for (int k : gone) episode.removed.push_back(ev0(k));
        lastDeck = now;
    }
    bool relicsChanged = gc.relics.size() != static_cast<int>(lastRelics.size());
    for (int i = 0; !relicsChanged && i < gc.relics.size(); ++i) relicsChanged = gc.relics.relics[i].id != lastRelics[i];
    if (relicsChanged) {   // compared in full: a swap (lose one, gain one) keeps the count
        for (const auto &r : gc.relics.relics) {
            if (std::find(lastRelics.begin(), lastRelics.end(), r.id) == lastRelics.end()) {
                episode.relics.push_back({static_cast<std::int16_t>(gc.floorNum), r.id, src});
            }
        }
        lastRelics.clear();
        for (const auto &r : gc.relics.relics) lastRelics.push_back(r.id);
    }
}

bool Env::isMultiSelect() const {
    return inBattle && bc.inputState == InputState::CARD_SELECT && isMultiTask(bc.cardSelectInfo.cardSelectTask);
}

search::GameAction Env::choiceAction(int i) const {
    if (inBattle || i < 0 || i >= N_CHOICES) {
        return {};
    }
    switch (gc.screenState) {
        case ScreenState::EVENT_SCREEN:
            return gc.curEvent == Event::MATCH_AND_KEEP ? search::GameAction() : search::GameAction(i);
        case ScreenState::REWARDS: {
            const auto all = search::GameAction::getAllActionsInState(gc);
            return i < static_cast<int>(all.size()) ? all[i] : search::GameAction();
        }
        case ScreenState::SHOP_ROOM:
            if (i < 7) return {RT::CARD, i};
            if (i < 10) return {RT::RELIC, i - 7};
            if (i < 13) return {RT::POTION, i - 10};
            if (i == SHOP_REMOVE) return search::GameAction(RT::CARD_REMOVE);
            if (i == SHOP_LEAVE) return search::GameAction(RT::SKIP);
            return {};
        case ScreenState::BOSS_RELIC_REWARDS:
        case ScreenState::CARD_SELECT:
        case ScreenState::MAP_SCREEN:
        case ScreenState::TREASURE_ROOM:
        case ScreenState::REST_ROOM:
            return search::GameAction(i);
        default:
            return {};
    }
}

std::array<EventChoice, 2> Env::shiningLightChoices() const {
    if (inBattle || done() || gc.screenState != ScreenState::EVENT_SCREEN || gc.curEvent != Event::SHINING_LIGHT) {
        throw std::logic_error("not at a Shining Light decision");
    }
    EventChoice enter{"enter", false, -1, std::nullopt, std::nullopt};
    if (isValid(ACT_CHOOSE)) {
        // The label says two even when only one card can actually upgrade.
        enter = {"enter", true, ACT_CHOOSE, gc.info.hpAmount0, 2};
    }
    return {enter, EventChoice{"leave", true, ACT_CHOOSE + 1, std::nullopt, std::nullopt}};
}

std::vector<GeneticPreview> Env::geneticPreviews() const {
    std::vector<GeneticPreview> previews;
    if (!inBattle || done() || bc.outcome != Outcome::UNDECIDED || bc.inputState != InputState::PLAYER_NORMAL) return previews;
    for (int h = 0; h < bc.cards.cardsInHand; ++h) {
        const auto &card = bc.cards.hand[h];
        if (card.id == CardId::GENETIC_ALGORITHM) {
            previews.push_back({h, card.specialData, bc.calculateCardBlock(card.specialData)});
        }
    }
    return previews;
}

std::vector<ClawPreview> Env::clawPreviews() const {
    std::vector<ClawPreview> previews;
    if (!inBattle || done() || bc.outcome != Outcome::UNDECIDED || bc.inputState != InputState::PLAYER_NORMAL) return previews;
    for (int h = 0; h < bc.cards.cardsInHand; ++h) {
        const auto &card = bc.cards.hand[h];
        if (card.id != CardId::CLAW) continue;
        ClawPreview row{};
        row.hand_index = h;
        row.base_damage = (card.upgraded ? 5 : 3) + card.specialData;
        row.card_damage = std::max(0, static_cast<int>(bc.calculateCardDamageToPlayer(card, row.base_damage)));
        for (int t = 0; t < bc.monsters.monsterCount; ++t) {
            const auto &monster = bc.monsters.arr[t];
            if (!monster.isTargetable()) continue;
            row.target_present[t] = true;
            row.damage_by_target[t] = bc.calculateCardDamage(card, t, row.base_damage);
        }
        previews.push_back(row);
    }
    return previews;
}

std::vector<RitualDaggerPreview> Env::ritualDaggerPreviews() const {
    std::vector<RitualDaggerPreview> previews;
    if (!inBattle || done() || bc.outcome != Outcome::UNDECIDED || bc.inputState != InputState::PLAYER_NORMAL) return previews;
    for (int h = 0; h < bc.cards.cardsInHand; ++h) {
        const auto &card = bc.cards.hand[h];
        if (card.id != CardId::RITUAL_DAGGER) continue;
        RitualDaggerPreview row{};
        row.hand_index = h;
        row.base_damage = card.specialData;
        row.card_damage = std::max(0, static_cast<int>(bc.calculateCardDamageToPlayer(card, row.base_damage)));
        previews.push_back(row);
    }
    return previews;
}

std::vector<GlassKnifePreview> Env::glassKnifePreviews() const {
    std::vector<GlassKnifePreview> previews;
    if (!inBattle || done() || bc.outcome != Outcome::UNDECIDED || bc.inputState != InputState::PLAYER_NORMAL) return previews;
    for (int h = 0; h < bc.cards.cardsInHand; ++h) {
        const auto &card = bc.cards.hand[h];
        if (card.id != CardId::GLASS_KNIFE) continue;
        GlassKnifePreview row{};
        row.hand_index = h;
        row.base_damage = std::max(0, (card.upgraded ? 12 : 8) - card.specialData);
        row.card_damage = std::max(0, static_cast<int>(bc.calculateCardDamageToPlayer(card, row.base_damage)));
        previews.push_back(row);
    }
    return previews;
}

int Env::choiceCount() const {
    int count = 0;
    if (inBattle) {
        if (bc.inputState != InputState::CARD_SELECT) return 0;
        count = isMultiTask(bc.cardSelectInfo.cardSelectTask) ? multiRange(bc) : N_CHOICES;
    } else {
        switch (gc.screenState) {
            case ScreenState::EVENT_SCREEN: count = gc.curEvent == Event::MATCH_AND_KEEP ? 12 : 16; break;
            case ScreenState::REWARDS: count = static_cast<int>(search::GameAction::getAllActionsInState(gc).size()); break;
            case ScreenState::SHOP_ROOM: count = SHOP_LEAVE + 1; break;
            case ScreenState::BOSS_RELIC_REWARDS: count = 4; break;
            case ScreenState::CARD_SELECT: count = static_cast<int>(gc.info.toSelectCards.size()); break;
            case ScreenState::MAP_SCREEN: count = 7; break;
            case ScreenState::TREASURE_ROOM: count = 2; break;
            case ScreenState::REST_ROOM: count = 7; break;
            default: break;
        }
    }
    if (count > N_CHOICES) throw std::length_error("choice table exceeds action capacity (64)");
    return count;
}

bool Env::combatChoiceValid(int i) const {
    if (bc.inputState != InputState::CARD_SELECT) {
        return false;
    }
    if (isMultiTask(bc.cardSelectInfo.cardSelectTask)) {
        if (i < 0 || i >= multiRange(bc) || i >= N_CHOICES) return false;
        const bool picked = std::find(multiSel.begin(), multiSel.end(), i) != multiSel.end();
        const int limit = bc.cardSelectInfo.cardSelectTask == CardSelectTask::SCRY ? bc.cardSelectInfo.data0 :
                          bc.cardSelectInfo.pickCount;
        return picked || multiSel.size() < std::min(limit, 10);   // picking again un-picks
    }
    if (confirmsSingleHandPick(bc) && !multiSel.empty()) return i == multiSel[0] && i < bc.cards.cardsInHand;
    return search::Action(search::ActionType::SINGLE_CARD_SELECT, i).isValidAction(bc);
}

bool Env::isValid(int a) const {
    if (done() || a < 0 || a >= N_ACTIONS) {
        return false;
    }
    if (inBattle) {
        if (bc.outcome != Outcome::UNDECIDED) return false;
        if (a < ACT_POTION) {
            const int h = (a - ACT_PLAY) / 5, t = (a - ACT_PLAY) % 5;
            if (bc.inputState != InputState::PLAYER_NORMAL || h >= bc.cards.cardsInHand) return false;
            if (!bc.cards.hand[h].requiresTarget() && t != 0) return false;   // one action per untargeted card
            return search::Action(search::ActionType::CARD, h, t).isValidAction(bc);
        }
        if (a < ACT_DISCARD) {
            const int s = (a - ACT_POTION) / 5, t = (a - ACT_POTION) % 5;
            if (s >= bc.potionCapacity) return false;
            if (!potionRequiresTarget(bc.potions[s]) && t != 0) return false;
            return search::Action(search::ActionType::POTION, s, t).isValidAction(bc);
        }
        if (a < ACT_END_TURN) {
            const int s = a - ACT_DISCARD;
            return s < bc.potionCapacity && search::Action(search::ActionType::POTION, s, -1).isValidAction(bc);
        }
        if (a == ACT_END_TURN) return search::Action(search::ActionType::END_TURN).isValidAction(bc);
        if (a < ACT_CONFIRM) return combatChoiceValid(a - ACT_CHOOSE);
        if (confirmsSingleHandPick(bc)) return multiSel.size() == 1;
        if (!isMultiSelect()) return false;
        // DiscardAction: exactly pickCount cards (the screen opens only when the hand holds more); Meditate: exactly
        // pickCount (the screen opens only when the discard pile holds more)
        return (bc.cardSelectInfo.cardSelectTask != CardSelectTask::DISCARD &&
                bc.cardSelectInfo.cardSelectTask != CardSelectTask::MEDITATE) ||
               static_cast<int>(multiSel.size()) == bc.cardSelectInfo.pickCount;
    }
    if (a >= ACT_POTION && a < ACT_END_TURN) {
        const bool discard = a >= ACT_DISCARD;
        const int s = discard ? a - ACT_DISCARD : (a - ACT_POTION) / 5;
        if (!discard && (a - ACT_POTION) % 5 != 0) return false;
        const auto bits = 0x80000000U | (discard ? 0x40000000U : 0U) | static_cast<std::uint32_t>(s);
        return search::GameAction(bits).isValidAction(gc);
    }
    if (gc.screenState == ScreenState::VICTORY_ROOM) return a == ACT_CHOOSE;
    if (gc.screenState == ScreenState::BOSS_INTERMISSION || gc.screenState == ScreenState::CALLING_BELL_CONFIRM) return a == ACT_CONFIRM;
    if (gc.hasCardPreview() && gc.info.previewCardIdx >= 0) {
        return a == ACT_CANCEL_PREVIEW || a == ACT_CONFIRM;
    }
    if (a == ACT_EXIT_GRID) return gc.screenState == ScreenState::CARD_SELECT && gc.info.gridReturn != ScreenState::INVALID;
    if (a < ACT_CHOOSE || a >= ACT_CONFIRM) {
        return false;
    }
    const int i = a - ACT_CHOOSE;
    if (gc.screenState == ScreenState::EVENT_SCREEN && gc.curEvent == Event::MATCH_AND_KEEP) {
        return i < 12 && i != matchFirst && matchFaceDown(gc, i);
    }
    if (i >= choiceCount()) return false;
    const auto ga = choiceAction(i);
    return ga.bits != static_cast<std::uint32_t>(-1) && ga.isValidAction(gc);
}

void Env::mask(std::uint8_t *out) const {
    std::memset(out, 0, N_ACTIONS);
    if (done()) {
        return;
    }
    if (inBattle) {
        if (bc.inputState == InputState::CARD_SELECT) {
            for (int a = ACT_POTION; a < ACT_END_TURN; ++a) out[a] = isValid(a);
            for (int i = 0; i < N_CHOICES; ++i) out[ACT_CHOOSE + i] = combatChoiceValid(i);
            out[ACT_CONFIRM] = isValid(ACT_CONFIRM);
            return;
        }
        for (int a = ACT_PLAY; a <= ACT_END_TURN; ++a) out[a] = isValid(a);
        return;
    }
    for (int a = ACT_POTION; a < ACT_END_TURN; ++a) out[a] = isValid(a);
    out[ACT_EXIT_GRID] = isValid(ACT_EXIT_GRID);
    out[ACT_CONFIRM] = isValid(ACT_CONFIRM);
    const int n = std::min(choiceCount(), N_CHOICES);
    for (int i = 0; i < n; ++i) out[ACT_CHOOSE + i] = isValid(ACT_CHOOSE + i);
}

bool Env::step(int a) {
    if (!isValid(a)) {
        return false;
    }
    ++steps;
    ++decisionId;
    Source src = Source::OTHER;
    Event ev = Event::INVALID;
    if (record) logBefore(a, src, ev);
    std::array<int, 5> hpBlock{};
    std::array<bool, 5> vuln{};
    const bool quality = record && inBattle;
    if (quality) qualityBefore(a, hpBlock, vuln);
    stepValid(a);
    if (quality && inBattle) qualityAfter(a, hpBlock, vuln);
    if (record) logAfter(src, ev);
    return true;
}

// Play quality counters. Damage estimates use calculateCardDamage on the card's base damage (one hit, the card's
// other effects ignored), so the missed counts are lower bounds for multi-hit cards and upper bounds when a kill
// needs something the estimate ignores (Artifact, Intangible, damage caps).
void Env::qualityBefore(int a, std::array<int, 5> &hpBlock, std::array<bool, 5> &vuln) {
    if (bc.turn != qualityTurn) {
        qualityTurn = bc.turn;
        hitNoVuln.fill(false);
    }
    for (int i = 0; i < bc.monsters.monsterCount; ++i) {
        const auto &m = bc.monsters.arr[i];
        hpBlock[i] = m.curHp + m.block;
        vuln[i] = m.hasStatus<MS::VULNERABLE>();
    }
    lastPlayWasAttack = a >= ACT_PLAY && a < ACT_POTION && bc.inputState == InputState::PLAYER_NORMAL &&
                        bc.cards.hand[(a - ACT_PLAY) / 5].getType() == CardType::ATTACK;
    if (a != ACT_END_TURN || bc.inputState != InputState::PLAYER_NORMAL) {
        return;
    }
    ++episode.endTurns;
    bool anyPlay = false;
    for (int h = 0; h < bc.cards.cardsInHand && !anyPlay; ++h) {
        for (int t = 0; t < 5 && !anyPlay; ++t) anyPlay = isValid(ACT_PLAY + 5 * h + t);
    }
    if (!anyPlay) {
        return;
    }
    ++episode.endTurnWithPlays;

    // per playable attack: damage to each monster (one hit)
    std::array<int, 5> need{};
    int alive = 0;
    for (int i = 0; i < bc.monsters.monsterCount; ++i) {
        const auto &m = bc.monsters.arr[i];
        need[i] = m.isTargetable() ? m.curHp + m.block : 0;
        alive += m.isTargetable();
    }
    bool kill = false;
    struct Hit { int cost; std::array<int, 5> dmg; };
    fixed_list<Hit, 10> hits;
    for (int h = 0; h < bc.cards.cardsInHand; ++h) {
        const auto &c = bc.cards.hand[h];
        if (c.getType() != CardType::ATTACK) continue;
        const int base = getBaseDamage(c.getId(), c.upgraded);
        if (base <= 0) continue;
        Hit hit{c.costForTurn < 0 ? bc.player.energy : c.costForTurn, {}};
        bool playable = false;
        for (int t = 0; t < bc.monsters.monsterCount; ++t) {
            const bool can = isValid(ACT_PLAY + 5 * h + (c.requiresTarget() ? t : 0));
            if (!can || !bc.monsters.arr[t].isTargetable()) continue;
            playable = true;
            hit.dmg[t] = bc.calculateCardDamage(c, t, base);
            kill |= hit.dmg[t] >= need[t];
        }
        if (playable) hits.push_back(hit);
    }
    if (kill) ++episode.missedKill;
    if (alive == 1) {   // greedy by damage per energy, within the energy left
        int target = 0;
        while (!bc.monsters.arr[target].isTargetable()) ++target;
        std::sort(hits.begin(), hits.end(), [&](const Hit &x, const Hit &y) {
            return x.dmg[target] * std::max(y.cost, 1) > y.dmg[target] * std::max(x.cost, 1);
        });
        int energy = bc.player.energy, total = 0;
        for (const auto &hit : hits) {
            if (hit.cost <= energy) { energy -= hit.cost; total += hit.dmg[target]; }
        }
        if (total >= need[target]) ++episode.missedLethal;
    }
}

void Env::qualityAfter(int a, const std::array<int, 5> &hpBlock, const std::array<bool, 5> &vuln) {
    if (bc.turn != qualityTurn) {
        return;   // the turn ended
    }
    for (int i = 0; i < bc.monsters.monsterCount; ++i) {
        const auto &m = bc.monsters.arr[i];
        const bool nowVuln = m.hasStatus<MS::VULNERABLE>();
        if (!vuln[i] && nowVuln && hitNoVuln[i]) {
            ++episode.vulnAfterAttack;
            hitNoVuln[i] = false;
        }
        if (lastPlayWasAttack && !vuln[i] && m.curHp + m.block < hpBlock[i]) {
            hitNoVuln[i] = true;
        }
    }
}

void Env::stepValid(int a) {
    if (inBattle) {
        if (a >= ACT_CHOOSE && a < ACT_CONFIRM && (confirmsSingleHandPick(bc) || isMultiSelect())) {
            const int i = a - ACT_CHOOSE;
            auto it = std::find(multiSel.begin(), multiSel.end(), i);
            if (it != multiSel.end()) {
                // HandCardSelectScreen appends the returned card; grid cards stay in place.
                const auto task = bc.cardSelectInfo.cardSelectTask;
                const bool hand = task != CardSelectTask::SCRY && task != CardSelectTask::MEDITATE;
                if (hand) {
                    auto first = bc.cards.hand.begin();
                    std::rotate(first+i, first+i+1, first+bc.cards.cardsInHand);
                }
                fixed_list<int, 10> rest;
                for (auto x : multiSel) if (x != i) rest.push_back(hand && x > i ? x-1 : x);
                multiSel = rest;
            } else {
                multiSel.push_back(i);
            }
            return;
        }
        if (a == ACT_CONFIRM && confirmsSingleHandPick(bc)) {
            const int selected = multiSel[0];
            multiSel.clear();
            search::Action(search::ActionType::SINGLE_CARD_SELECT, selected).execute(bc);
        } else if (a == ACT_CONFIRM) {
            int bits = 0;
            for (auto x : multiSel) if (x < 10) bits |= 1 << x;   // the search encoding holds 10; order is used
            const auto order = multiSel;
            multiSel.clear();
            search::Action(search::ActionType::MULTI_CARD_SELECT, bits).executeOrdered(bc, order);
        } else if (a < ACT_POTION) {
            search::Action(search::ActionType::CARD, (a - ACT_PLAY) / 5, (a - ACT_PLAY) % 5).execute(bc);
        } else if (a < ACT_DISCARD) {
            search::Action(search::ActionType::POTION, (a - ACT_POTION) / 5, (a - ACT_POTION) % 5).execute(bc);
        } else if (a < ACT_END_TURN) {
            search::Action(search::ActionType::POTION, a - ACT_DISCARD, -1).execute(bc);
        } else if (a == ACT_END_TURN) {
            search::Action(search::ActionType::END_TURN).execute(bc);
        } else {
            search::Action(search::ActionType::SINGLE_CARD_SELECT, a - ACT_CHOOSE).execute(bc);
        }
        afterBattleStep();
        return;
    }
    if (a < ACT_END_TURN) {
        const bool discard = a >= ACT_DISCARD;
        const int s = discard ? a - ACT_DISCARD : (a - ACT_POTION) / 5;
        search::GameAction(0x80000000U | (discard ? 0x40000000U : 0U) | static_cast<std::uint32_t>(s)).execute(gc);
        afterGameStep();
        return;
    }
    if (gc.screenState == ScreenState::CALLING_BELL_CONFIRM) {
        gc.resolveCallingBell();
        afterGameStep();
        return;
    }
    if (gc.screenState == ScreenState::VICTORY_ROOM) {
        if (++gc.info.phase == 4) gc.transitionToAct(4);
        afterGameStep();
        return;
    }
    if (gc.screenState == ScreenState::BOSS_INTERMISSION) {
        gc.regainControl();
        afterGameStep();
        return;
    }
    if (a == ACT_EXIT_GRID) {
        gc.screenState = gc.info.gridReturn;
        gc.info.gridReturn = ScreenState::INVALID;
        return;
    }
    const int i = a - ACT_CHOOSE;
    if (gc.hasCardPreview()) {
        if (gc.info.previewCardIdx < 0) {
            gc.info.previewCardIdx = i;
        } else {
            const int picked = gc.info.previewCardIdx;
            gc.info.previewCardIdx = -1;
            if (a == ACT_CONFIRM) {
                gc.chooseSelectCardScreenOption(picked);
                afterGameStep();
            }
        }
        return;
    }
    if (gc.screenState == ScreenState::EVENT_SCREEN && gc.curEvent == Event::MATCH_AND_KEEP) {
        matchSeen[i] = gc.info.toSelectCards[i].card.id;   // the player sees the card it flips
        if (matchFirst < 0) {
            matchFirst = i;
            return;
        }
        const int first = matchFirst;
        matchFirst = -1;
        search::GameAction(first, i).execute(gc);
        afterGameStep();
        return;
    }
    choiceAction(i).execute(gc);
    afterGameStep();
    return;
}

void Env::observe(float *out) const {
    std::memset(out, 0, sizeof(float) * LEGACY_OBS_SIZE);

    // ---- global
    float *g = out + OBS_GLOBAL;
    const bool battle = inBattle;
    g[0] = static_cast<float>(battle ? bc.player.curHp : gc.curHp);
    g[1] = static_cast<float>(battle ? bc.player.maxHp : gc.maxHp);
    g[2] = static_cast<float>(battle ? bc.player.gold : gc.gold);
    g[3] = static_cast<float>(gc.floorNum);
    g[4] = static_cast<float>(gc.act);
    g[5] = static_cast<float>(gc.ascension);
    g[6] = static_cast<float>(battle ? static_cast<int>(ScreenState::BATTLE) : static_cast<int>(gc.screenState));
    g[7] = battle ? 1.0f : 0.0f;
    g[8] = id1(static_cast<int>(gc.curRoom));
    g[9] = gc.screenState == ScreenState::EVENT_SCREEN ? id1(static_cast<int>(gc.curEvent)) : 0.0f;
    g[10] = static_cast<float>(gc.curMapNodeX);
    g[11] = static_cast<float>(gc.curMapNodeY);
    g[12] = gc.redKey; g[13] = gc.greenKey; g[14] = gc.blueKey;
    g[15] = id1(static_cast<int>(gc.boss));   // the act's boss icon on the map (the A20 second boss stays hidden)
    const int potCap = battle ? bc.potionCapacity : gc.potionCapacity;
    g[16] = static_cast<float>(potCap);
    for (int s = 0; s < potCap && s < 5; ++s) {
        const auto p = battle ? bc.potions[s] : gc.potions[s];
        g[17 + s] = p == Potion::EMPTY_POTION_SLOT || p == Potion::INVALID ? 0.0f : id1(static_cast<int>(p));
    }
    g[22] = static_cast<float>(gc.deck.size());
    g[23] = static_cast<float>(gc.relics.size());
    g[24] = static_cast<float>(gc.map ? gc.map->burningEliteX : -1);   // the flaming elite (emerald key)
    g[25] = static_cast<float>(gc.map ? gc.map->burningEliteY : -1);
    if (battle) {
        g[26] = static_cast<float>(bc.cardSelectInfo.cardSelectTask);
        g[27] = static_cast<float>(bc.cardSelectInfo.pickCount);
        g[28] = static_cast<float>(multiSel.size());
    } else if (gc.screenState == ScreenState::CARD_SELECT) {
        g[26] = static_cast<float>(gc.info.selectScreenType);
        g[27] = static_cast<float>(gc.info.toSelectCount);
        g[28] = static_cast<float>(gc.info.haveSelectedCards.size() + (gc.info.previewCardIdx >= 0));
        g[30] = static_cast<float>(gc.info.previewCardIdx + 1);
    }
    g[29] = static_cast<float>(matchFirst);
    if (!battle && gc.screenState == ScreenState::TREASURE_ROOM) {
        g[30] = id1(static_cast<int>(gc.info.chestSize));   // the chest sprite; its gold stays hidden until opened
    }
    g[31] = static_cast<float>(gc.outcome);
    if (leakControl == 2) {
        g[30] = static_cast<float>(gc.cardRng.counter);
    }

    // ---- relics (ids in pickup order; the number shown on the relic + 1, 0 when none)
    for (int i = 0; i < gc.relics.size() && i < MAX_RELICS; ++i) {
        const auto &r = gc.relics.relics[i];
        out[OBS_RELICS + RELIC_W * i] = id1(static_cast<int>(r.id));
        out[OBS_RELICS + RELIC_W * i + 1] = id1(shownRelicCounter(r, battle, bc, gc));
    }

    // ---- map: room symbol + edges (bit 0: x-1, bit 1: x, bit 2: x+1)
    if (gc.map) {
        for (int y = 0; y < 15; ++y) {
            for (int x = 0; x < 7; ++x) {
                const auto &n = gc.map->getNode(x, y);
                if (n.edgeCount == 0 && n.parentCount == 0) continue;
                float *m = out + OBS_MAP + MAP_W * (7 * y + x);
                m[0] = id1(static_cast<int>(n.room));
                int bits = 0;
                for (int e = 0; e < n.edgeCount; ++e) bits |= 1 << (n.edges[e] - x + 1);
                m[1] = static_cast<float>(bits);
            }
        }
    }

    // ---- choices
    std::uint8_t valid[N_ACTIONS];
    mask(valid);
    float *c = out + OBS_CHOICES;
    auto choice = [&](int i, ChoiceKind k, float a0 = 0, float a1 = 0, float a2 = 0, float a3 = 0) {
        float *q = c + CHOICE_W * i;
        q[0] = static_cast<float>(k); q[1] = a0; q[2] = a1; q[3] = a2; q[4] = a3;
        q[5] = valid[ACT_CHOOSE + i];
    };
    auto cardChoice = [&](int i, CardId id, bool up, float extra = 0, float extra2 = 0) {
        choice(i, ChoiceKind::CARD, id1(static_cast<int>(id)), up ? 1.0f : 0.0f, extra, extra2);
    };
    if (battle && bc.inputState == InputState::CARD_SELECT) {
        const auto task = bc.cardSelectInfo.cardSelectTask;
        switch (task) {
            case CardSelectTask::CODEX:
            case CardSelectTask::DISCOVERY:
                for (int i = 0; i < 3; ++i) cardChoice(i, bc.cardSelectInfo.cards[i], false);
                if (task == CardSelectTask::CODEX || bc.cardSelectInfo.discovery_CanSkip()) {
                    choice(3, ChoiceKind::SKIP);
                }
                break;
            case CardSelectTask::EXHUME:
                for (int i = 0; i < bc.cards.exhaustPile.size() && i < N_CHOICES; ++i)
                    cardChoice(i, bc.cards.exhaustPile[i].id, bc.cards.exhaustPile[i].upgraded);
                break;
            case CardSelectTask::HEADBUTT:
            case CardSelectTask::HOLOGRAM:
            case CardSelectTask::LIQUID_MEMORIES_POTION:
                for (int i = 0; i < bc.cards.discardPile.size() && i < N_CHOICES; ++i)
                    cardChoice(i, bc.cards.discardPile[i].id, bc.cards.discardPile[i].upgraded);
                break;
            case CardSelectTask::SEEK:
            case CardSelectTask::SECRET_TECHNIQUE:
            case CardSelectTask::SECRET_WEAPON: {
                int order[CardManager::MAX_GROUP_SIZE];
                const int n = task == CardSelectTask::SEEK ? bc.seekGridOrder(order) : bc.drawGridOrder(order);
                for (int i = 0; i < n && i < N_CHOICES; ++i)
                    cardChoice(i, bc.cards.drawPile[order[i]].id, bc.cards.drawPile[order[i]].upgraded);
                break;
            }
            case CardSelectTask::OMNISCIENCE: {
                int order[CardManager::MAX_GROUP_SIZE];
                const int n = bc.seekGridOrder(order);
                for (int i = 0; i < n && i < N_CHOICES; ++i)
                    cardChoice(i, bc.cards.drawPile[order[i]].id, bc.cards.drawPile[order[i]].upgraded);
                break;
            }
            case CardSelectTask::SCRY: {   // grid 0 = draw pile top; a1 = picked
                const int size = static_cast<int>(bc.cards.drawPile.size());
                for (int i = 0; i < bc.cardSelectInfo.data0 && i < N_CHOICES; ++i) {
                    const bool picked = std::find(multiSel.begin(), multiSel.end(), i) != multiSel.end();
                    const auto &c = bc.cards.drawPile[size - 1 - i];
                    cardChoice(i, c.id, c.upgraded, picked ? 1.0f : 0.0f);
                }
                break;
            }
            case CardSelectTask::MEDITATE:   // discard pile order; a1 = picked
                for (int i = 0; i < bc.cards.discardPile.size() && i < N_CHOICES; ++i) {
                    const bool picked = std::find(multiSel.begin(), multiSel.end(), i) != multiSel.end();
                    cardChoice(i, bc.cards.discardPile[i].id, bc.cards.discardPile[i].upgraded, picked ? 1.0f : 0.0f);
                }
                break;
            case CardSelectTask::WISH: {   // the option cards (upgraded with Wish+)
                const CardId opts[3] = {CardId::BECOME_ALMIGHTY, CardId::FAME_AND_FORTUNE, CardId::LIVE_FOREVER};
                for (int i = 0; i < 3; ++i) cardChoice(i, opts[i], bc.cardSelectInfo.data0 != 0);
                break;
            }
            case CardSelectTask::STANCE_CHOICE:   // a0 = Stance + 1: Wrath, Calm
                choice(0, ChoiceKind::EVENT_OPTION, static_cast<float>(static_cast<int>(Stance::WRATH) + 1));
                choice(1, ChoiceKind::EVENT_OPTION, static_cast<float>(static_cast<int>(Stance::CALM) + 1));
                break;
            case CardSelectTask::FOREIGN_INFLUENCE:
                for (int i = 0; i < 3; ++i) cardChoice(i, bc.cardSelectInfo.cards[i], false);
                choice(3, ChoiceKind::SKIP);
                break;
            default:   // hand selects
                for (int i = 0; i < bc.cards.cardsInHand; ++i) {
                    const bool picked = std::find(multiSel.begin(), multiSel.end(), i) != multiSel.end();
                    cardChoice(i, bc.cards.hand[i].id, bc.cards.hand[i].upgraded, picked ? 1.0f : 0.0f);
                }
                break;
        }
    } else if (!battle) {
        const auto &in = gc.info;
        switch (gc.screenState) {
            case ScreenState::EVENT_SCREEN:
                if (gc.curEvent == Event::MATCH_AND_KEEP) {
                    for (int i = 0; i < 12; ++i) {
                        choice(i, ChoiceKind::MATCH_CARD, id1(static_cast<int>(matchSeen[i])) - (matchSeen[i] == CardId::INVALID),
                               matchFaceDown(gc, i) ? 1.0f : 0.0f, i == matchFirst ? 1.0f : 0.0f);
                    }
                } else if (gc.curEvent == Event::NEOW) {
                    for (int i = 0; i < 4; ++i) {
                        choice(i, ChoiceKind::NEOW_OPTION, id1(static_cast<int>(in.neowRewards[i].r)),
                               id1(static_cast<int>(in.neowRewards[i].d)));
                    }
                } else {
                    for (int i = 0; i < 16; ++i) if (valid[ACT_CHOOSE + i]) choice(i, ChoiceKind::EVENT_OPTION, static_cast<float>(i));
                }
                break;
            case ScreenState::REWARDS: {
                const auto &r = in.rewardsContainer;
                const auto all = search::GameAction::getAllActionsInState(gc);
                int goldSeen = 0;
                for (int i = 0; i < static_cast<int>(all.size()) && i < N_CHOICES; ++i) {
                    const auto &ga = all[i];
                    switch (ga.getRewardsActionType()) {
                        case RT::GOLD: choice(i, ChoiceKind::GOLD, static_cast<float>(r.gold[goldSeen++])); break;
                        case RT::CARD: {
                            if (ga.getIdx2() == 5) {   // +2 max hp in place of this reward's card
                                choice(i, ChoiceKind::SINGING_BOWL, 0, 0, static_cast<float>(ga.getIdx1()));
                                break;
                            }
                            const auto &cd = r.cardRewards[ga.getIdx1()][ga.getIdx2()];
                            cardChoice(i, cd.id, cd.upgraded, static_cast<float>(ga.getIdx1()));
                            break;
                        }
                        case RT::RELIC: choice(i, ChoiceKind::RELIC, id1(static_cast<int>(r.relics[ga.getIdx1()]))); break;
                        case RT::POTION: choice(i, ChoiceKind::POTION, id1(static_cast<int>(r.potions[ga.getIdx1()]))); break;
                        case RT::KEY: choice(i, ChoiceKind::KEY, r.emeraldKey ? 1.0f : 2.0f); break;
                        default: choice(i, ChoiceKind::SKIP); break;
                    }
                }
                break;
            }
            case ScreenState::SHOP_ROOM: {
                const auto &sh = in.shop;
                for (int i = 0; i < 7; ++i)
                    if (sh.cardPrice(i) != -1) cardChoice(i, sh.cards[i].id, sh.cards[i].upgraded, static_cast<float>(sh.cardPrice(i)));
                for (int i = 0; i < 3; ++i)
                    if (sh.relicPrice(i) != -1)
                        choice(7 + i, ChoiceKind::RELIC, id1(static_cast<int>(sh.relics[i])), 0, static_cast<float>(sh.relicPrice(i)));
                for (int i = 0; i < 3; ++i)
                    if (sh.potionPrice(i) != -1)
                        choice(10 + i, ChoiceKind::POTION, id1(static_cast<int>(sh.potions[i])), 0, static_cast<float>(sh.potionPrice(i)));
                if (sh.removeCost != -1) choice(SHOP_REMOVE, ChoiceKind::CARD_REMOVE, 0, 0, static_cast<float>(sh.removeCost));
                choice(SHOP_LEAVE, ChoiceKind::SKIP);
                break;
            }
            case ScreenState::BOSS_RELIC_REWARDS:
                for (int i = 0; i < 3; ++i) choice(i, ChoiceKind::RELIC, id1(static_cast<int>(in.bossRelics[i])));
                choice(3, ChoiceKind::SKIP);
                break;
            case ScreenState::CALLING_BELL_CONFIRM:
                cardChoice(0, CardId::CURSE_OF_THE_BELL, false);
                break;
            case ScreenState::CARD_SELECT:
                if (in.previewCardIdx >= 0) {
                    choice(0, ChoiceKind::CANCEL);
                    const auto &preview = in.toSelectCards[in.previewCardIdx].card;
                    cardChoice(1, preview.id, preview.upgraded);   // shown in the confirmation, not selectable
                } else {
                    for (int i = 0; i < in.toSelectCards.size() && i < N_CHOICES; ++i)
                        cardChoice(i, in.toSelectCards[i].card.id, in.toSelectCards[i].card.upgraded);
                }
                break;
            case ScreenState::MAP_SCREEN:
                if (gc.curMapNodeY == 14) {
                    choice(0, ChoiceKind::MAP_NODE, 0, id1(static_cast<int>(Room::BOSS)));
                } else {
                    const int y = gc.curMapNodeY + 1;
                    for (int x = 0; x < 7; ++x)
                        if (valid[ACT_CHOOSE + x])
                            choice(x, ChoiceKind::MAP_NODE, static_cast<float>(x), id1(static_cast<int>(gc.map->getNode(x, y).room)));
                }
                break;
            case ScreenState::TREASURE_ROOM:
                choice(0, ChoiceKind::OPEN_CHEST);
                choice(1, ChoiceKind::SKIP);
                break;
            case ScreenState::REST_ROOM:
                for (int i = 0; i < 7; ++i) if (valid[ACT_CHOOSE + i]) choice(i, ChoiceKind::REST_OPTION, static_cast<float>(i));
                break;
            default:
                break;
        }
    }

    // ---- master deck (deck order, as the deck view shows it)
    for (int i = 0; i < gc.deck.size() && i < MAX_DECK; ++i) {
        putCard(out + OBS_DECK + CARD_W * i, gc.deck.cards[i].id, gc.deck.cards[i].upgraded);
    }
    if (inBattle) {   // Lesson Learned upgrades the master deck at once in the game; the sim applies it on exit
        for (auto i : bc.watcher.lessonUpgrades) {
            if (i >= 0 && i < gc.deck.size() && i < MAX_DECK) {
                const auto &c = gc.deck.cards[i];
                putCard(out + OBS_DECK + CARD_W * i, c.id, true);
            }
        }
    }

    // ---- character block (v2): the character is on screen everywhere; stance / orbs / retains only in combat
    float *cl = out + OBS_CLASS;
    cl[0] = id1(static_cast<int>(gc.cc));

    if (!battle) {
        return;
    }

    cl[1] = static_cast<float>(bc.player.stance);
    cl[2] = static_cast<float>(bc.player.orbSlots);
    for (int o = 0; o < bc.player.orbSlots && o < MAX_ORBS; ++o) {   // orb type + 1 (0 = empty slot), passive, evoke
        cl[CLASS_ORBS + ORB_W * o] = static_cast<float>(bc.player.orbs[o]) + 1.0f;
        cl[CLASS_ORBS + ORB_W * o + 1] = static_cast<float>(bc.player.orbPassive(o));
        cl[CLASS_ORBS + ORB_W * o + 2] = static_cast<float>(bc.player.orbEvoke(o));
    }
    // Defect: Storm, Heatsinks, Machine Learning, Self Repair amounts; Lightning / Frost channeled this combat
    cl[CLASS_DEFECT] = static_cast<float>(bc.player.stormAmount);
    cl[CLASS_DEFECT + 1] = static_cast<float>(bc.player.heatsinkAmount);
    cl[CLASS_DEFECT + 2] = static_cast<float>(bc.player.machineLearningAmount);
    cl[CLASS_DEFECT + 3] = static_cast<float>(bc.player.selfRepairAmount);
    cl[CLASS_DEFECT + 4] = static_cast<float>(bc.player.lightningChanneledThisCombat);
    cl[CLASS_DEFECT + 5] = static_cast<float>(bc.player.frostChanneledThisCombat);
    // Watcher: Mental Fortress, Rushdown amounts (powers without a PlayerStatus entry; stance is cl[1])
    cl[CLASS_WATCHER] = static_cast<float>(bc.watcher.mentalFortress);
    cl[CLASS_WATCHER + 1] = static_cast<float>(bc.watcher.rushdown);
    cl[CLASS_WATCHER + 2] = static_cast<float>(bc.watcher.nirvana);
    cl[CLASS_WATCHER + 3] = static_cast<float>(bc.watcher.study);
    for (int h = 0; h < bc.cards.cardsInHand && h < 10; ++h) {
        const auto &ci = bc.cards.hand[h];
        cl[CLASS_RETAIN + h] = ci.retain || ci.hasSelfRetain() ? 1.0f : 0.0f;
    }
    // Silent: Well-Laid Plans retain amount, the first 4 Nightmare copies due next turn (card id + 1, upgraded, count)
    cl[CLASS_SILENT] = static_cast<float>(bc.player.retainCardsAmount);
    for (int k = 0; k < static_cast<int>(bc.nightmares.size()) && k < 4; ++k) {
        cl[CLASS_SILENT + 1 + 3 * k] = id1(static_cast<int>(bc.nightmares[k].first.id));
        cl[CLASS_SILENT + 2 + 3 * k] = bc.nightmares[k].first.upgraded ? 1.0f : 0.0f;
        cl[CLASS_SILENT + 3 + 3 * k] = static_cast<float>(bc.nightmares[k].second);
    }

    // ---- player
    const auto &p = bc.player;
    float *pl = out + OBS_PLAYER;
    pl[0] = static_cast<float>(p.curHp); pl[1] = static_cast<float>(p.maxHp); pl[2] = static_cast<float>(p.block);
    pl[3] = static_cast<float>(p.energy); pl[4] = static_cast<float>(bc.turn);
    pl[5] = static_cast<float>(bc.cards.cardsInHand); pl[6] = static_cast<float>(bc.cards.drawPile.size());
    pl[7] = static_cast<float>(bc.inputState);
    for (int i = 1; i < N_PLAYER_STATUS; ++i) {
        const auto st = static_cast<PlayerStatus>(i);
        if (!p.hasStatusRuntime(st)) continue;
        const bool flagOnly = st != PlayerStatus::ARTIFACT && st != PlayerStatus::DEXTERITY &&
                              st != PlayerStatus::FOCUS && st != PlayerStatus::STRENGTH && !p.statusMap.count(st);
        pl[N_PLAYER_BASE + i] = flagOnly ? 1.0f : static_cast<float>(p.getStatusRuntime(st));
    }

    // ---- monsters (sim slots = target indices)
    for (int i = 0; i < bc.monsters.monsterCount && i < 5; ++i) {
        const auto &m = bc.monsters.arr[i];
        float *q = out + OBS_MONSTERS + MONSTER_W * i;
        q[0] = id1(static_cast<int>(m.id));
        q[1] = static_cast<float>(m.curHp); q[2] = static_cast<float>(m.maxHp); q[3] = static_cast<float>(m.block);
        q[4] = m.isDeadOrEscaped() ? 1.0f : 0.0f; q[5] = m.halfDead ? 1.0f : 0.0f;
        q[6] = m.isTargetable() ? 1.0f : 0.0f;
        // intent as drawn (none under Runic Dome), and the damage number and hit count an attack intent shows
        if (!m.isDeadOrEscaped()) {
            const auto intent = getVisibleIntent(m, bc);
            q[7] = id1(static_cast<int>(intent));
            if (intent <= Intent::ATTACK_DEFEND) {
                const auto dmg = m.getMoveBaseDamage(bc);
                q[8] = static_cast<float>(m.calculateDamageToPlayer(bc, dmg.damage));
                q[9] = static_cast<float>(dmg.attackCount);
            }
        }
        for (int k = static_cast<int>(MonsterStatus::ARTIFACT); k < N_MONSTER_STATUS; ++k) {
            const auto st = static_cast<MonsterStatus>(k);
            if (auto shown = m.shownPower(st, bc)) {
                q[MONSTER_BASE + k] = *shown == -1 && st != MS::STRENGTH ? 1.0f : static_cast<float>(*shown);
            }
        }
    }

    // ---- hand
    for (int h = 0; h < bc.cards.cardsInHand; ++h) {
        const auto &ci = bc.cards.hand[h];
        float *q = out + OBS_HAND + HAND_W * h;
        putCard(q, ci.id, ci.upgraded);
        q[2] = static_cast<float>(ci.costForTurn);
        bool playable = false;
        for (int t = 0; t < 5 && !playable; ++t) playable = valid[ACT_PLAY + 5 * h + t];
        q[3] = playable ? 1.0f : 0.0f;
        q[4] = ci.requiresTarget() ? 1.0f : 0.0f;
        q[5] = std::find(multiSel.begin(), multiSel.end(), h) != multiSel.end() ? 1.0f : 0.0f;
    }

    // ---- piles: the draw pile sorted (its order is hidden), discard and exhaust in pile order
    // a pile can hold more than MAX_PILE cards: sort the whole pile first, else the cut depends on the hidden order
    thread_local std::vector<std::uint32_t> keys;
    keys.clear();
    for (const auto &ci : bc.cards.drawPile) {
        keys.push_back(static_cast<std::uint32_t>(ci.id) << 1 | (ci.upgraded ? 1U : 0U));
    }
    if (leakControl != 1) {
        std::sort(keys.begin(), keys.end());
    }
    const int nd = std::min<int>(static_cast<int>(keys.size()), MAX_PILE);
    for (int i = 0; i < nd; ++i) putCard(out + OBS_DRAW + CARD_W * i, static_cast<CardId>(keys[i] >> 1), keys[i] & 1U);
    for (int i = 0; i < bc.cards.discardPile.size() && i < MAX_PILE; ++i)
        putCard(out + OBS_DISCARD + CARD_W * i, bc.cards.discardPile[i].id, bc.cards.discardPile[i].upgraded);
    for (int i = 0; i < bc.cards.exhaustPile.size() && i < MAX_PILE; ++i)
        putCard(out + OBS_EXHAUST + CARD_W * i, bc.cards.exhaustPile[i].id, bc.cards.exhaustPile[i].upgraded);
}
