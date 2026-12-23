
#include "combat/BattleContext.h"
#include "combat/Actions.h"

using namespace sts;

namespace {
    constexpr int DARK_BASE_EVOKE = 6;

    int applyLockOn(const Monster &m, int dmg) {
        return m.hasStatus<MS::LOCK_ON>() ? static_cast<int>(static_cast<float>(dmg) * 1.5f) : dmg;
    }
}

int MonsterGroup::getRandomMonsterIdxGameOrder(Random &rng) const {
    if (areMonstersBasicallyDead()) {
        return -1;
    }
    int slots[MAX_GAME_LIST];
    int n = 0;
    for (int i = 0; i < gameCount; ++i) {
        const int slot = gameSlot[i];
        if (slot >= 0 && !arr[slot].isDeadOrEscaped()) {
            slots[n++] = slot;
        }
    }
    if (n == 0) {
        return -1;
    }
    return slots[rng.random(0, n - 1)];
}

void BattleContext::channelOrb(Orb orb, int darkEvoke) {
    auto &p = player;
    if (p.orbSlots <= 0) {
        return;
    }
    for (int i = 0; i < p.orbSlots; ++i) {
        if (p.orbs[i] == Orb::EMPTY) {
            p.orbs[i] = orb;
            p.orbDarkEvoke[i] = static_cast<std::int16_t>(orb == Orb::DARK ? darkEvoke : 0);
            // powers onChannel: none of the vanilla powers implement it
            if (orb == Orb::LIGHTNING) {
                ++p.lightningChanneledThisCombat;
            } else if (orb == Orb::FROST) {
                ++p.frostChanneledThisCombat;
            }
            return;
        }
    }
    addToTop(Actions::ChannelOrb(orb, true, darkEvoke));
    addToTop(Actions::EvokeOrb(1));
}

void BattleContext::orbOnEvoke(int slot) {
    const auto &p = player;
    const int amount = p.orbEvoke(slot);
    switch (p.orbs[slot]) {
        case Orb::LIGHTNING:
            addToTop(Actions::LightningOrbDamage(amount, p.hasStatus<PS::ELECTRO>()));
            break;

        case Orb::FROST:
            addToTop(Actions::GainBlock(amount));
            break;

        case Orb::DARK: {
            int target = -1;
            for (int i = 0; i < monsters.gameCount; ++i) {
                const int slot2 = monsters.gameSlot[i];
                if (slot2 < 0 || monsters.arr[slot2].isDeadOrEscaped()) {
                    continue;
                }
                if (target == -1 || monsters.arr[slot2].curHp < monsters.arr[target].curHp) {
                    target = slot2;
                }
            }
            addToTop(Actions::DarkOrbEvoke(target, amount));
            break;
        }

        case Orb::FUSION:
            addToTop(Actions::GainEnergy(amount));
            break;

        default:
            break;
    }
}

void BattleContext::orbOnStartOfTurn(int slot) {
    if (player.orbs[slot] == Orb::FUSION) {
        addToBot(Actions::GainEnergy(player.orbPassive(slot)));
    }
}

void BattleContext::orbOnEndOfTurn(int slot) {
    auto &p = player;
    const int passive = p.orbPassive(slot);
    switch (p.orbs[slot]) {
        case Orb::LIGHTNING:   // Electro: LightningOrbEvokeAction(passive, true), else LightningOrbPassiveAction
            addToBot(Actions::LightningOrbDamage(passive, p.hasStatus<PS::ELECTRO>()));
            break;

        case Orb::FROST:
            addToBot(Actions::GainBlock(passive));
            break;

        case Orb::DARK:
            p.orbDarkEvoke[slot] = static_cast<std::int16_t>(p.orbDarkEvoke[slot] + passive);
            break;

        default:
            break;
    }
}

void BattleContext::evokeOrb() {
    auto &p = player;
    if (p.orbSlots <= 0 || p.orbs[0] == Orb::EMPTY) {
        return;
    }
    orbOnEvoke(0);
    removeNextOrb();
}

void BattleContext::evokeWithoutLosingOrb() {
    if (player.orbSlots > 0 && player.orbs[0] != Orb::EMPTY) {
        orbOnEvoke(0);
    }
}

void BattleContext::removeNextOrb() {
    auto &p = player;
    if (p.orbSlots <= 0 || p.orbs[0] == Orb::EMPTY) {
        return;
    }
    for (int i = 1; i < p.orbSlots; ++i) {
        p.orbs[i - 1] = p.orbs[i];
        p.orbDarkEvoke[i - 1] = p.orbDarkEvoke[i];
    }
    p.orbs[p.orbSlots - 1] = Orb::EMPTY;
    p.orbDarkEvoke[p.orbSlots - 1] = 0;
}

void BattleContext::increaseMaxOrbSlots(int amount) {
    auto &p = player;
    if (p.orbSlots == Player::MAX_ORBS) {
        return;
    }
    const int n = std::min<int>(Player::MAX_ORBS, p.orbSlots + amount);   // callers pass 1 (or 3 at battle start)
    for (int i = p.orbSlots; i < n; ++i) {
        p.orbs[i] = Orb::EMPTY;
        p.orbDarkEvoke[i] = 0;
    }
    p.orbSlots = static_cast<std::int8_t>(n);
}

void BattleContext::decreaseMaxOrbSlots(int amount) {
    auto &p = player;
    if (p.orbSlots <= 0) {
        return;
    }
    // maxOrbs -= amount (min 0); the LAST list entry is removed, filled or not (one entry per call)
    p.orbSlots = static_cast<std::int8_t>(std::max(0, p.orbSlots - amount));
    // the list had orbSlots + amount entries; it loses one. Callers always pass 1, so list size == orbSlots again.
    p.orbs[p.orbSlots] = Orb::EMPTY;
    p.orbDarkEvoke[p.orbSlots] = 0;
}

void BattleContext::applyStartOfTurnOrbs() {
    const auto &p = player;
    for (int i = 0; i < p.orbSlots; ++i) {
        orbOnStartOfTurn(i);
    }
    if (p.orbSlots > 0 && p.hasRelic<R::GOLD_PLATED_CABLES>() && p.orbs[0] != Orb::EMPTY) {
        orbOnStartOfTurn(0);
    }
}

// ---------------------------------------------------------------- actions

Action Actions::ChannelOrb(Orb orb, bool autoEvoke, int darkEvoke) {
    return {[=] (BattleContext &bc) {
        // ChannelAction: autoEvoke false (Recursion) channels only when a slot is empty
        if (autoEvoke || bc.player.hasEmptyOrb()) {
            bc.channelOrb(orb, darkEvoke);
        }
    }};
}

Action Actions::EvokeOrb(int count) {
    return {[=] (BattleContext &bc) {
        for (int i = 0; i < count; ++i) {
            bc.evokeOrb();
        }
    }};
}

Action Actions::EvokeWithoutRemovingOrb(int count) {
    return {[=] (BattleContext &bc) {
        for (int i = 0; i < count; ++i) {
            bc.evokeWithoutLosingOrb();
        }
    }};
}

Action Actions::EvokeAllOrbs() {
    return {[=] (BattleContext &bc) {
        for (int i = 0; i < bc.player.orbSlots; ++i) {
            bc.addToTop(Actions::EvokeOrb(1));
        }
    }};
}

Action Actions::RemoveAllOrbs() {   // RemoveAllOrbsAction
    return {[=] (BattleContext &bc) {
        while (bc.player.filledOrbCount() > 0) {
            bc.removeNextOrb();
        }
    }};
}

Action Actions::IncreaseOrbSlots(int count) {   // IncreaseMaxOrbAction: count x increaseMaxOrbSlots(1)
    return {[=] (BattleContext &bc) {
        for (int i = 0; i < count; ++i) {
            bc.increaseMaxOrbSlots(1);
        }
    }};
}

Action Actions::DecreaseOrbSlots(int count) {   // DecreaseMaxOrbAction: count x decreaseMaxOrbSlots(1)
    return {[=] (BattleContext &bc) {
        for (int i = 0; i < count; ++i) {
            bc.decreaseMaxOrbSlots(1);
        }
    }};
}

Action Actions::EssenceOfDarkness(int darkOrbsPerSlot) {   // EssenceOfDarknessAction
    return {[=] (BattleContext &bc) {
        const int slots = bc.player.orbSlots;
        for (int i = 0; i < slots; ++i) {
            for (int j = 0; j < darkOrbsPerSlot; ++j) {
                bc.channelOrb(Orb::DARK);
            }
        }
    }};
}

Action Actions::TriggerEndOfTurnOrbsAction() {   // TriggerEndOfTurnOrbsAction
    return {[] (BattleContext &bc) {
        const auto &p = bc.player;
        for (int i = 0; i < p.orbSlots; ++i) {
            bc.orbOnEndOfTurn(i);
        }
        if (p.orbSlots > 0 && p.hasRelic<R::GOLD_PLATED_CABLES>() && p.orbs[0] != Orb::EMPTY) {
            bc.orbOnEndOfTurn(0);
        }
    }};
}

Action Actions::ImpulseAction() {   // ImpulseAction (Emotion Chip): every orb start + end of turn, Cables orb 0 again
    return {[] (BattleContext &bc) {
        const auto &p = bc.player;
        for (int i = 0; i < p.orbSlots; ++i) {
            bc.orbOnStartOfTurn(i);
            bc.orbOnEndOfTurn(i);
        }
        if (p.orbSlots > 0 && p.hasRelic<R::GOLD_PLATED_CABLES>() && p.orbs[0] != Orb::EMPTY) {
            bc.orbOnStartOfTurn(0);
            bc.orbOnEndOfTurn(0);
        }
    }};
}

Action Actions::DarkImpulseAction() {   // DarkImpulseAction (Darkness+): every Dark orb start + end of turn
    return {[] (BattleContext &bc) {
        const auto &p = bc.player;
        for (int i = 0; i < p.orbSlots; ++i) {
            if (p.orbs[i] == Orb::DARK) {
                bc.orbOnStartOfTurn(i);
                bc.orbOnEndOfTurn(i);
            }
        }
        if (p.orbSlots > 0 && p.hasRelic<R::GOLD_PLATED_CABLES>() && p.orbs[0] == Orb::DARK) {
            bc.orbOnStartOfTurn(0);
            bc.orbOnEndOfTurn(0);
        }
    }};
}

// LightningOrbEvokeAction / LightningOrbPassiveAction: one random monster (cardRandomRng, picked when the action
// runs) takes applyLockOn(amount) THORNS damage; with Electrodynamics every monster takes it (DamageAllEnemiesAction,
// the matrix applies Lock-On per monster). The DamageAction / DamageAllEnemiesAction they add to the top runs next.
Action Actions::LightningOrbDamage(int amount, bool hitAll) {
    return {[=] (BattleContext &bc) {
        auto &ms = bc.monsters;
        if (!hitAll) {
            const int idx = ms.getRandomMonsterIdxGameOrder(bc.cardRandomRng);
            if (idx < 0) {
                return;
            }
            ms.arr[idx].damage(bc, applyLockOn(ms.arr[idx], amount));
            bc.checkCombat();
            return;
        }
        int matrix[MonsterGroup::MAX_GAME_LIST];
        for (int i = 0; i < ms.gameCount; ++i) {
            const int slot = ms.gameSlot[i];
            matrix[i] = slot >= 0 ? applyLockOn(ms.arr[slot], amount) : amount;
        }
        for (int i = 0; i < ms.gameCount; ++i) {
            const int slot = ms.gameSlot[i];
            if (slot >= 0 && !ms.arr[slot].isDeadOrEscaped()) {
                ms.arr[slot].damage(bc, matrix[i]);
            }
        }
        bc.checkCombat();
    }};
}

// DarkOrbEvokeAction: THORNS damage, applyLockOn when it runs; no target (all dead) -> nothing
Action Actions::DarkOrbEvoke(int targetIdx, int amount) {
    return {[=] (BattleContext &bc) {
        if (targetIdx < 0) {
            return;
        }
        auto &m = bc.monsters.arr[targetIdx];
        if (m.isDeadOrEscaped()) {
            return;
        }
        m.damage(bc, applyLockOn(m, amount));
        bc.checkCombat();
    }};
}
