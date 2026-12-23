//
// Created by gamerpuppy on 8/24/2021.
//

#ifndef STS_LIGHTSPEED_CARDSELECTINFO_H
#define STS_LIGHTSPEED_CARDSELECTINFO_H

#include <array>

#include "constants/Cards.h"
#include "game/Random.h"

namespace sts {

    enum class CardSelectTask {
        INVALID=0,
        ARMAMENTS,
        CODEX,
        DISCOVERY,
        DUAL_WIELD,
        EXHAUST_ONE,
        EXHAUST_MANY,
        EXHUME,
        FORETHOUGHT,
        GAMBLE,
        HEADBUTT,
        HOLOGRAM,
        LIQUID_MEMORIES_POTION,
        MEDITATE,
        NIGHTMARE,
        RECYCLE,
        SECRET_TECHNIQUE,
        SECRET_WEAPON,
        SEEK,
        SETUP,
        WARCRY,
        DISCARD,
        RETAIN,
        SCRY,
        OMNISCIENCE,
        WISH,
        STANCE_CHOICE,
        FOREIGN_INFLUENCE,
        FORETHOUGHT_MANY,
    };

    static constexpr const char* cardSelectTaskStrings[] = {
            "INVALID",
            "ARMAMENTS",
            "CODEX",
            "DISCOVERY",
            "DUAL_WIELD",
            "EXHAUST_ONE",
            "EXHAUST_MANY",
            "EXHUME",
            "FORETHOUGHT",
            "GAMBLE",
            "HEADBUTT",
            "HOLOGRAM",
            "LIQUID_MEMORIES_POTION",
            "MEDITATE",
            "NIGHTMARE",
            "RECYCLE",
            "SECRET_TECHNIQUE",
            "SECRET_WEAPON",
            "SEEK",
            "SETUP",
            "WARCRY",
            "DISCARD",
            "RETAIN",
            "SCRY",
            "OMNISCIENCE",
            "WISH",
            "STANCE_CHOICE",
            "FOREIGN_INFLUENCE",
            "FORETHOUGHT_MANY",
    };

    struct CardSelectInfo {
        std::array<CardId, 3> cards;
        bool canPickZero = false;
        bool canPickAnyNumber = false;
        int pickCount = 0;
        int data0 = 0;
        int data1 = 0;
        bool toolbox = false;

        CardSelectTask cardSelectTask;
        Random gridRng;

        std::array<CardId, 3>& discovery_Cards() { return cards; }
        int& discovery_CopyCount() { return data0; }
        int& discovery_Type() { return data1; }   // CardType as passed to generateDiscoveryCards
        [[nodiscard]] bool discovery_CanSkip() const {
            const auto t = static_cast<CardType>(data1);
            return t == CardType::ATTACK || t == CardType::SKILL || t == CardType::POWER;
        }
        int& dualWield_CopyCount() { return data0; }
        std::array<CardId, 3>& codexCards() { return cards; }
    };

}

#endif //STS_LIGHTSPEED_CARDSELECTINFO_H
