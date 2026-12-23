//
// Created by keega on 9/17/2021.
//

#include "sim/search/Action.h"

#include <functional>

using namespace sts;

search::Action::Action(std::uint32_t bits) : bits(bits) {}
search::Action::Action(search::ActionType actionType) : bits(static_cast<int>(actionType) << 29) {}
search::Action::Action(search::ActionType actionType, int idx1) : bits((static_cast<int>(actionType) << 29) | (idx1 & 0xFFFF)) {}
search::Action::Action(search::ActionType actionType, int idx1, int idx2) : bits((static_cast<int>(actionType) << 29) | ((idx2 & 0x1FFF) << 16) | (idx1 & 0xFFFF)) {}
//
//search::Action::Action(search::ActionType actionType) : Action(actionType, 0, 0) {}
//
//search::Action::Action(search::ActionType actionType, int idx1) : Action(actionType, idx1, 0) {}
//
//search::Action::Action(search::ActionType actionType, int idx1, int idx2) : actionType(actionType), idx1(idx1),
//                                                                            idx2(idx2) {}

bool search::Action::operator==(const search::Action &rhs) const {
    return bits == rhs.bits;
//    return actionType == rhs.actionType && idx1 == rhs.idx1 && idx2 == rhs.idx2;
}

bool search::Action::operator!=(const search::Action &rhs) const {
    return !(rhs == *this);
}

search::ActionType search::Action::getActionType() const {
    return static_cast<ActionType>((bits >> 29) & 0xF);
//    return actionType;
}

int search::Action::getSourceIdx() const {
//    return idx1;
    return bits & 0xFFFF;
}

int search::Action::getTargetIdx() const {
//    return idx2;
    return (bits >> 16) & 0x1FFF;
}

int search::Action::getSelectIdx() const {
//    return idx1;
    return bits & 0xFFFF;
}

fixed_list<int, 10> search::Action::getSelectedIdxs() const {
    fixed_list<int,10> ret;
    int i = 0;
    int bitsCopy = bits & 0x3FF;
    while (bitsCopy) {
        if (bitsCopy & 0x1) {
            ret.push_back(i);
        }
        bitsCopy >>= 1;
        ++i;
    }
    return ret;
}

bool isValidPotionAction(const BattleContext &bc, const search::Action &a) {
    if (a.getSourceIdx() < 0 || a.getSourceIdx() >= bc.potionCapacity) return false;
    const auto p = bc.potions[a.getSourceIdx()];
    if (bc.inputState != InputState::PLAYER_NORMAL && bc.inputState != InputState::CARD_SELECT) return false;
    if (p == Potion::INVALID || p == Potion::EMPTY_POTION_SLOT) return false;

    if (a.getTargetIdx() > 5) {
        // discard action
        return true;

    } else {

        if (bc.turnHasEnded || p == sts::Potion::FAIRY_POTION) {
            return false;
        }

        if (p == sts::Potion::SMOKE_BOMB && (isBossEncounter(bc.encounter) || bc.player.hasStatus<PS::SURROUNDED>())) {
            return false;
        }

        if (!potionRequiresTarget(p)) {
            return true;
        }

        if (a.getTargetIdx() < 0 || a.getTargetIdx() >= bc.monsters.monsterCount) return false;
        return bc.monsters.arr[a.getTargetIdx()].isTargetable();
    }


}

bool isValidCardAction(const BattleContext &bc, const search::Action &a) {
    if (bc.inputState != InputState::PLAYER_NORMAL) {
        return false;
    }

    if (!bc.isCardPlayAllowed()) {
        return false;
    }

    if (a.getSourceIdx() < 0 || a.getSourceIdx() >= bc.cards.cardsInHand) {
        return false;
    }

    const auto &c = bc.cards.hand[a.getSourceIdx()];

    if (a.getTargetIdx() < 0 || a.getTargetIdx() >= 5) {
        return false;
    }

    return c.canUse(bc, a.getTargetIdx(), false);
}

bool isValidSingleCardSelectAction(const BattleContext &bc, const search::Action &a) {
    if (bc.inputState != InputState::CARD_SELECT) {
        return false;
    }

    switch (bc.cardSelectInfo.cardSelectTask) {
        case CardSelectTask::CODEX:
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < 4;

        case CardSelectTask::DISCOVERY:   // idx 3 = skip (potions only)
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < (bc.cardSelectInfo.discovery_CanSkip() ? 4 : 3);

        case CardSelectTask::HOLOGRAM:
        case CardSelectTask::LIQUID_MEMORIES_POTION:
        case CardSelectTask::HEADBUTT:
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < bc.cards.discardPile.size();

        case CardSelectTask::OMNISCIENCE:   // grid position (seekGridOrder)
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < bc.cards.drawPile.size();

        case CardSelectTask::WISH:          // BecomeAlmighty, FameAndFortune, LiveForever
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < 3;

        case CardSelectTask::STANCE_CHOICE: // Wrath, Calm
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < 2;

        case CardSelectTask::FOREIGN_INFLUENCE:   // idx 3 = skip
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < 4;

        case CardSelectTask::EXHUME:
            if (a.getSelectIdx() < 0 || a.getSelectIdx() >= bc.cards.exhaustPile.size()) {
                return false;
            }
            return bc.cards.exhaustPile[a.getSelectIdx()].id != sts::CardId::EXHUME;

        case CardSelectTask::EXHAUST_ONE:
        case CardSelectTask::FORETHOUGHT:
        case CardSelectTask::NIGHTMARE:
        case CardSelectTask::RECYCLE:
        case CardSelectTask::SETUP:
        case CardSelectTask::WARCRY:
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < bc.cards.cardsInHand;

        case CardSelectTask::ARMAMENTS:
            if (a.getSelectIdx() < 0 || a.getSelectIdx() >= bc.cards.cardsInHand) {
                return false;
            }
            return bc.cards.hand[a.getSelectIdx()].canUpgrade();

        case CardSelectTask::DUAL_WIELD: {
            if (a.getSelectIdx() < 0 || a.getSelectIdx() >= bc.cards.cardsInHand) {
                return false;
            }
            const auto &c = bc.cards.hand[a.getSelectIdx()];
            return c.getType() == sts::CardType::POWER || c.getType() == sts::CardType::ATTACK;
        }



        case CardSelectTask::SECRET_TECHNIQUE:
        case CardSelectTask::SECRET_WEAPON: {   // the select index is the grid position (drawGridOrder)
            int order[CardManager::MAX_GROUP_SIZE];
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < bc.drawGridOrder(order);
        }

        case CardSelectTask::SEEK:
            return a.getSelectIdx() >= 0 && a.getSelectIdx() < bc.cards.drawPile.size();

        case CardSelectTask::EXHAUST_MANY:
        case CardSelectTask::GAMBLE:
        default:
            return false;
    }
}

bool isValidMultiCardSelectAction(const BattleContext &bc, const search::Action &a) { // this can be sped up using compiler intrinsics
    switch (bc.cardSelectInfo.cardSelectTask) {
        case sts::CardSelectTask::EXHAUST_MANY: {
            const auto selected = a.getSelectedIdxs();
            if (selected.size() > bc.cardSelectInfo.pickCount) {
                return false;
            }
            for (auto x : selected) {
                if (x >= bc.cards.cardsInHand) {
                    return false;
                }
            }
            return true;
        }

        case sts::CardSelectTask::GAMBLE: {
            const auto selected = a.getSelectedIdxs();
            for (auto x : selected) {
                if (x >= bc.cards.cardsInHand) {
                    return false;
                }
            }
            return true;
        }

        case sts::CardSelectTask::DISCARD:     // exactly pickCount (the screen opens only when hand > amount)
        case sts::CardSelectTask::FORETHOUGHT_MANY:
        case sts::CardSelectTask::RETAIN: {    // up to pickCount, zero allowed
            const auto selected = a.getSelectedIdxs();
            const int n = static_cast<int>(selected.size());
            if (bc.cardSelectInfo.cardSelectTask == sts::CardSelectTask::DISCARD ?
                n != bc.cardSelectInfo.pickCount : n > bc.cardSelectInfo.pickCount) {
                return false;
            }
            for (auto x : selected) {
                if (x >= bc.cards.cardsInHand) {
                    return false;
                }
            }
            return true;
        }

        case sts::CardSelectTask::SCRY: {      // any number of the top data0 cards (grid 0 = top)
            for (auto x : a.getSelectedIdxs()) {
                if (x >= bc.cardSelectInfo.data0) {
                    return false;
                }
            }
            return true;
        }

        case sts::CardSelectTask::MEDITATE: {  // exactly pickCount discard pile cards
            const auto selected = a.getSelectedIdxs();
            if (static_cast<int>(selected.size()) != bc.cardSelectInfo.pickCount) {
                return false;
            }
            for (auto x : selected) {
                if (x >= bc.cards.discardPile.size()) {
                    return false;
                }
            }
            return true;
        }

        default:
            return false;
    }
}

bool search::Action::isValidAction(const BattleContext &bc) const {
    if (bc.outcome != Outcome::UNDECIDED) {
        return false;
    }

    switch (getActionType()) {
        case ActionType::CARD:
            return isValidCardAction(bc, *this);

        case ActionType::POTION:
            return isValidPotionAction(bc, *this);

        case ActionType::SINGLE_CARD_SELECT:
            return isValidSingleCardSelectAction(bc, *this);

        case ActionType::MULTI_CARD_SELECT:
            return isValidMultiCardSelectAction(bc, *this);

        case ActionType::END_TURN:
            return bc.inputState == InputState::PLAYER_NORMAL;

        default:
            return false;
    }
}

std::ostream& printSingleCardSelectDescHelper(std::ostream &os, const BattleContext &bc, const search::Action &a) {
    // action is known to be valid here
    os << "{ " << cardSelectTaskStrings[static_cast<int>(bc.cardSelectInfo.cardSelectTask)];
    os << " (" << a.getSelectIdx() << ") ";
    // TODO we don't know if it's selecting from hand or discard
    // const auto &c = bc.cards.hand[a.getSelectIdx()];
    // c.printSimpleDesc(os);
    return os << " }";
}

std::ostream& printMultiCardSelectDescHelper(std::ostream &os, const BattleContext &bc, const search::Action &a) {
    // action is known to be valid here
    os << "{ " << cardSelectTaskStrings[static_cast<int>(bc.cardSelectInfo.cardSelectTask)];

    const auto selected = a.getSelectedIdxs();
    if (selected.empty()) {
        return os << " none";
    }

    for (int i = 0; i < selected.size(); ++i) {
        os << " (" << a.getSelectIdx() << ") ";
        const auto &c = bc.cards.hand[selected[i]];
        c.printSimpleDesc(os);
        if (i+1 < selected.size()) {
            os << ',';
        }
    }

    return os << " }";
}

std::ostream& search::Action::printDesc(std::ostream &os, const BattleContext &bc) const {
    if (!isValidAction(bc)) {
        return os << "{ INVALID ACTION }";
    }

    switch (getActionType()) {
        case ActionType::CARD: {
            const auto &c = bc.cards.hand[getSourceIdx()];
            os << "{ use card (" << getSourceIdx() << ") " << c;
            if (c.requiresTarget()) {
                const auto &m = bc.monsters.arr[getTargetIdx()];
                os << " -> (" << getTargetIdx() << ") " << m.getName();
            }
            return os << " }";
        }

        case ActionType::POTION: {
            const auto &p = bc.potions[getSourceIdx()];
            os << "{ ";
            if (getTargetIdx() == -1) {
                os << "discard potion ";
            } else {
                os << "drink potion ";
            }

            os << "(" << getSourceIdx() << ") " << getPotionName(p);

            if (potionRequiresTarget(p)) {
                const auto &m = bc.monsters.arr[getTargetIdx()];
                os << " -> (" << getTargetIdx() << ") " << m.getName();
            }
            return os << " }";
        }

        case ActionType::SINGLE_CARD_SELECT:
            return printSingleCardSelectDescHelper(os, bc, *this);

        case ActionType::MULTI_CARD_SELECT:
            return printMultiCardSelectDescHelper(os, bc, *this);

        case ActionType::END_TURN:
            return os << "{ end turn }";

        default:
            return os;
    }
}

void executeSingleCardSelectActionHelper(BattleContext &bc, search::Action a) {
    // assumed to be valid action here

    const auto idx = a.getSelectIdx();

    switch (bc.cardSelectInfo.cardSelectTask) {

        case CardSelectTask::ARMAMENTS:
            bc.chooseArmamentsCard(idx);
            break;

        case CardSelectTask::CODEX:
            if (idx != 3) { // idx 3 means skip
                bc.chooseCodexCard(bc.cardSelectInfo.codexCards()[idx]);
            }
            break;

        case CardSelectTask::DISCOVERY:
            if (idx == 3) {
                bc.skipDiscovery();
            } else {
                bc.chooseDiscoveryCard(bc.cardSelectInfo.discovery_Cards()[idx]);
            }
            break;

        case CardSelectTask::DUAL_WIELD:
            bc.chooseDualWieldCard(idx);
            break;

        case CardSelectTask::EXHAUST_ONE:
            bc.chooseExhaustOneCard(idx);
            break;

        case CardSelectTask::EXHUME:
            bc.chooseExhumeCard(idx);
            break;

        case CardSelectTask::FORETHOUGHT:
            bc.chooseForethoughtCard(idx);
            break;

        case CardSelectTask::HEADBUTT:
            bc.chooseHeadbuttCard(idx);
            break;

        case CardSelectTask::HOLOGRAM:
            bc.chooseDiscardToHandCard(idx, false);
            break;

        case CardSelectTask::LIQUID_MEMORIES_POTION: {
            bc.chooseDiscardToHandCard(idx, true);
            const int left = bc.cardSelectInfo.pickCount - 1;
            if (left > 0 && !bc.cards.discardPile.empty()) {
                bc.addToTop({[=] (BattleContext &b) { b.openSimpleCardSelectScreen(CardSelectTask::LIQUID_MEMORIES_POTION, left); }});
            }
            break;
        }

        case CardSelectTask::SECRET_TECHNIQUE:
        case CardSelectTask::SECRET_WEAPON: {
            int order[CardManager::MAX_GROUP_SIZE];
            bc.drawGridOrder(order);
            bc.chooseDrawToHandCards(&order[idx], 1);
            break;
        }

        case CardSelectTask::WARCRY:
            bc.chooseWarcryCard(idx);
            break;

        case CardSelectTask::NIGHTMARE:
            bc.chooseNightmareCard(idx);
            break;

        case CardSelectTask::SETUP:
            bc.chooseSetupCard(idx);
            break;

        case CardSelectTask::RECYCLE:
            bc.chooseRecycleCard(idx);
            break;

        case CardSelectTask::SEEK:   // the select index is the grid position (seekGridOrder)
            bc.chooseSeekCard(idx);
            break;

        case CardSelectTask::OMNISCIENCE:
            watcher::chooseOmniscienceCard(bc, idx);
            break;

        case CardSelectTask::WISH:
        case CardSelectTask::STANCE_CHOICE:
            watcher::chooseOption(bc, idx);
            break;

        case CardSelectTask::FOREIGN_INFLUENCE:
            watcher::chooseForeignInfluenceCard(bc, idx);
            break;

        case CardSelectTask::INVALID:
        default:
            break;
    }
}

void executeMultiCardSelectActionHelper(BattleContext &bc, const fixed_list<int,10> &order) {
    // assumed to be valid action here
    switch (bc.cardSelectInfo.cardSelectTask) {

        case sts::CardSelectTask::EXHAUST_MANY:
            bc.chooseExhaustCards(order);
            break;

        case sts::CardSelectTask::GAMBLE:
            bc.chooseGambleCards(order);
            break;

        case sts::CardSelectTask::DISCARD:
            bc.chooseDiscardCards(order);
            break;

        case sts::CardSelectTask::RETAIN:
            bc.chooseRetainCards(order);
            break;

        case sts::CardSelectTask::FORETHOUGHT_MANY:
            bc.chooseForethoughtCards(order);
            break;

        case sts::CardSelectTask::SCRY:
            watcher::chooseScryCards(bc, order);
            break;

        case sts::CardSelectTask::MEDITATE:
            watcher::chooseMeditateCards(bc, order);
            break;

        default:
            break;
    }
}

void search::Action::executeOrdered(BattleContext &bc, const fixed_list<int,10> &order) const {
    executeMultiCardSelectActionHelper(bc, order);
    bc.inputState = InputState::EXECUTING_ACTIONS;
    bc.executeActions();
}

void search::Action::execute(BattleContext &bc) const {
#ifdef sts_asserts
    if (!isValidAction(bc)) {
        std::cerr << bc.seed << " " << static_cast<int>(getActionType()) << " " << getSourceIdx() << " " << getTargetIdx() << std::endl;
        std::cerr <<  cardSelectTaskStrings[static_cast<int>(bc.cardSelectInfo.cardSelectTask)] << std::endl;
        std::cerr << bc << std::endl;
        assert(false);
    }
#endif

    switch (getActionType()) {
        case ActionType::CARD: {
            // shortcut: model Soul.discard -> clearPowers at the next play, revisit if animation timing affects redraws.
            for (auto &card : bc.cards.discardPile) card.costForTurn = card.cost;
            if (bc.cards.hand[getSourceIdx()].requiresTarget() && bc.player.hasStatus<PS::SURROUNDED>()) {
                bc.player.lastTargetedMonster = static_cast<std::int8_t>(getTargetIdx());
            }
            const CardQueueItem item(bc.cards.hand[getSourceIdx()], getTargetIdx(), bc.player.energy);
            bc.addToBotCard(item);
            break;
        }

        case ActionType::POTION: {
            if (getTargetIdx() > 5) {
                bc.discardPotion(getSourceIdx());
            } else {
                if (potionRequiresTarget(bc.potions[getSourceIdx()]) && bc.player.hasStatus<PS::SURROUNDED>()) {
                    bc.player.lastTargetedMonster = static_cast<std::int8_t>(getTargetIdx());
                }
                bc.drinkPotion(getSourceIdx(), getTargetIdx());
            }
            if (bc.inputState == InputState::CARD_SELECT) return; // queued effects wait for the current selection
            break;
        }

        case ActionType::SINGLE_CARD_SELECT:
            executeSingleCardSelectActionHelper(bc, *this);
            break;

        case ActionType::MULTI_CARD_SELECT:
            executeMultiCardSelectActionHelper(bc, getSelectedIdxs());
            break;

        case ActionType::END_TURN:
            bc.endTurn();
            break;

        default:
            break;
    }

    bc.inputState = InputState::EXECUTING_ACTIONS;
    bc.executeActions();
}

template <typename ForwardIt>
void setupCardOptionsHelper(std::vector<search::Action> &actions, const ForwardIt begin, const ForwardIt end, const std::function<bool(const CardInstance &)> &p= nullptr) {
    for (int i = 0; begin+i != end; ++i) {
        const auto &c = begin[i];
        if (!p || (p(c))) {
            actions.emplace_back(search::ActionType::SINGLE_CARD_SELECT, i);
        }
    }
}

std::vector<search::Action> search::Action::enumerateCardSelectActions(const BattleContext &bc) {
    std::vector<search::Action> actions;

    switch (bc.cardSelectInfo.cardSelectTask) {
        case CardSelectTask::ARMAMENTS:
            setupCardOptionsHelper( actions, bc.cards.hand.begin(), bc.cards.hand.begin() + bc.cards.cardsInHand,
                                    [] (const CardInstance &c) { return c.canUpgrade(); });
            break;

        case CardSelectTask::CODEX:
            for (int i = 0; i < 4; ++i) { // i -> 3 action means skip
                actions.push_back({Action(search::ActionType::SINGLE_CARD_SELECT, i)});
            }
            break;

        case CardSelectTask::DISCOVERY:
            for (int i = 0; i < (bc.cardSelectInfo.discovery_CanSkip() ? 4 : 3); ++i) {
                actions.push_back({Action(search::ActionType::SINGLE_CARD_SELECT, i)});
            }
            break;

        case CardSelectTask::DUAL_WIELD:
            setupCardOptionsHelper( actions, bc.cards.hand.begin(), bc.cards.hand.begin() + bc.cards.cardsInHand,
                                    [] (const CardInstance &c) {
                                        return c.getType() == CardType::POWER || c.getType() == CardType::ATTACK;
                                    });
            break;

        case CardSelectTask::EXHUME:
            setupCardOptionsHelper(actions, bc.cards.exhaustPile.begin(), bc.cards.exhaustPile.end(),
                                   [](const auto &c) { return c.getId() != CardId::EXHUME; });
            break;

        case CardSelectTask::EXHAUST_ONE:
            setupCardOptionsHelper(actions, bc.cards.hand.begin(), bc.cards.hand.begin() + bc.cards.cardsInHand);
            break;

        case CardSelectTask::FORETHOUGHT:
        case CardSelectTask::NIGHTMARE:
        case CardSelectTask::RECYCLE:
        case CardSelectTask::SETUP:
        case CardSelectTask::WARCRY:
            setupCardOptionsHelper(actions, bc.cards.hand.begin(), bc.cards.hand.begin() + bc.cards.cardsInHand);
            break;

        case CardSelectTask::SEEK:
        case CardSelectTask::OMNISCIENCE:
            for (int i = 0; i < bc.cards.drawPile.size(); ++i) {
                actions.emplace_back(search::ActionType::SINGLE_CARD_SELECT, i);
            }
            break;

        case CardSelectTask::WISH:
        case CardSelectTask::STANCE_CHOICE:
        case CardSelectTask::FOREIGN_INFLUENCE: {
            const int n = bc.cardSelectInfo.cardSelectTask == CardSelectTask::WISH ? 3 :
                          bc.cardSelectInfo.cardSelectTask == CardSelectTask::STANCE_CHOICE ? 2 : 4;
            for (int i = 0; i < n; ++i) {
                actions.emplace_back(search::ActionType::SINGLE_CARD_SELECT, i);
            }
            break;
        }

        case CardSelectTask::SCRY:       // every subset of the scried cards (the search encoding holds 10)
        case CardSelectTask::MEDITATE: { // every discard subset of exactly pickCount cards
            const bool scry = bc.cardSelectInfo.cardSelectTask == CardSelectTask::SCRY;
            const int range = std::min(10, scry ? static_cast<int>(bc.cardSelectInfo.data0)
                                                : static_cast<int>(bc.cards.discardPile.size()));
            for (int bits = 0; bits < (1 << range); ++bits) {
                int n = 0;
                for (int x = bits; x; x &= x - 1) ++n;
                if (scry || n == bc.cardSelectInfo.pickCount) {
                    actions.emplace_back(search::ActionType::MULTI_CARD_SELECT, bits);
                }
            }
            break;
        }

        case CardSelectTask::DISCARD:     // every hand subset of exactly pickCount cards
        case CardSelectTask::FORETHOUGHT_MANY:
        case CardSelectTask::RETAIN: {    // every hand subset of at most pickCount cards
            const bool exact = bc.cardSelectInfo.cardSelectTask == CardSelectTask::DISCARD;
            for (int bits = 0; bits < (1 << bc.cards.cardsInHand); ++bits) {
                int n = 0;
                for (int x = bits; x; x &= x - 1) ++n;
                if (exact ? n == bc.cardSelectInfo.pickCount : n <= bc.cardSelectInfo.pickCount) {
                    actions.emplace_back(search::ActionType::MULTI_CARD_SELECT, bits);
                }
            }
            break;
        }

        case CardSelectTask::HEADBUTT:
        case CardSelectTask::HOLOGRAM:
        case CardSelectTask::LIQUID_MEMORIES_POTION:
            setupCardOptionsHelper(actions, bc.cards.discardPile.begin(), bc.cards.discardPile.end());
            break;

        case CardSelectTask::SECRET_TECHNIQUE:
        case CardSelectTask::SECRET_WEAPON: {
            int order[CardManager::MAX_GROUP_SIZE];
            const int n = bc.drawGridOrder(order);
            for (int i = 0; i < n; ++i) {
                actions.emplace_back(search::ActionType::SINGLE_CARD_SELECT, i);
            }
            break;
        }

        case CardSelectTask::EXHAUST_MANY:
        case CardSelectTask::GAMBLE:
            // just dont deal with this right now
            actions.push_back({search::Action(search::ActionType::MULTI_CARD_SELECT, 0)});
            break;

        default:
#ifdef sts_asserts
            assert(false);
#endif
            break;
    }
    return actions;
}







