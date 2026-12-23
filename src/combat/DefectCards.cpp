
#include <algorithm>
#include <string>

#include "combat/BattleContext.h"
#include "combat/Actions.h"
#include "game/Game.h"

using namespace sts;

namespace {
    int xEffect(const BattleContext &bc, int energyOnUse, bool upgraded) {
        return energyOnUse + (bc.player.hasRelic<R::CHEMICAL_X>() ? 2 : 0) + (upgraded ? 1 : 0);
    }

    template <typename F>
    void forAllInBattleInstances(BattleContext &bc, std::int16_t uniqueId, F f) {
        if (bc.curCardQueueItem.card.uniqueId == uniqueId) f(bc.curCardQueueItem.card);
        auto &q = bc.cardQueue;
        for (int i = 0, idx = q.frontIdx; i < q.size; ++i, ++idx) {
            if (idx >= CardQueue::capacity) idx = 0;
            auto &item = q.arr[idx];
            if (!item.isEndTurn && item.card.uniqueId == uniqueId) f(item.card);
        }
        for (auto &c : bc.cards.drawPile) if (c.uniqueId == uniqueId) f(c);
        for (auto &c : bc.cards.discardPile) if (c.uniqueId == uniqueId) f(c);
        for (auto &c : bc.cards.exhaustPile) if (c.uniqueId == uniqueId) f(c);
        for (int i = 0; i < bc.cards.cardsInHand; ++i) if (bc.cards.hand[i].uniqueId == uniqueId) f(bc.cards.hand[i]);
    }

    int gameRarityOrdinal(CardRarity r) {
        switch (r) {
            case CardRarity::BASIC: return 0;
            case CardRarity::SPECIAL: return 1;
            case CardRarity::COMMON: return 2;
            case CardRarity::UNCOMMON: return 3;
            case CardRarity::RARE: return 4;
            case CardRarity::CURSE: return 5;
            default: return 6;
        }
    }

    std::string displayName(const CardInstance &c) {
        std::string s = cardNames[static_cast<int>(c.id)];
        if (c.upgraded) s += '+';
        return s;
    }
}

Action Actions::BarrageAction(int idx, int damage) {
    return {[=] (BattleContext &bc) {
        for (int i = 0; i < bc.player.orbSlots; ++i) {
            if (bc.player.orbs[i] != Orb::EMPTY) {
                bc.addToTop(Actions::AttackEnemy(idx, damage));
            }
        }
    }};
}

Action Actions::CompileDriverAction(int amount) {
    return {[=] (BattleContext &bc) {
        bool seen[8] {};
        int distinct = 0;
        for (int i = 0; i < bc.player.orbSlots; ++i) {
            const auto o = static_cast<int>(bc.player.orbs[i]);
            if (o != 0 && !seen[o]) {
                seen[o] = true;
                ++distinct;
            }
        }
        if (distinct * amount > 0) {
            bc.addToTop(Actions::DrawCards(distinct * amount));
        }
    }};
}

Action Actions::ForTheEyesAction(int idx, int weak) {
    return {[=] (BattleContext &bc) {
        const auto &m = bc.monsters.arr[idx];
        if (!m.isDeadOrEscaped() && m.isAttacking()) {
            bc.addToTop(Actions::DebuffEnemy<MS::WEAK>(idx, weak, false));
        }
    }};
}

Action Actions::FTLAction(int idx, int damage, int cardPlayCount) {
    return {[=] (BattleContext &bc) {
        bc.addToBot(Actions::AttackEnemy(idx, damage));
        if (bc.player.cardsPlayedThisTurn - 1 < cardPlayCount) {
            bc.addToTop(Actions::DrawCards(1));
        }
    }};
}

Action Actions::RemoveAllEnemyBlock(int idx) {
    return {[=] (BattleContext &bc) {
        auto &m = bc.monsters.arr[idx];
        if (!m.isDeadOrEscaped()) {
            m.block = 0;
        }
    }};
}

Action Actions::AttackRandomEnemyWithCard(CardInstance card, int baseDamage) {
    return {[=] (BattleContext &bc) {
        const int idx = bc.monsters.getRandomMonsterIdxGameOrder(bc.cardRandomRng);
        if (idx < 0) {
            return;
        }
        bc.addToTop(Actions::AttackEnemy(idx, bc.calculateCardDamage(card, idx, baseDamage)));
    }};
}

Action Actions::ScrapeDraw(int amount, bool clearDrawHistory, bool followUp) {
    return {[=] (BattleContext &bc) {
        if (clearDrawHistory) {
            bc.drawnCardCount = 0;
        }
        const auto endWithFollowUp = [&]() {
            if (followUp) {
                bc.addToTop(Actions::ScrapeFollowUp());
            }
        };
        auto &cards = bc.cards;
        if (bc.player.hasStatus<PS::NO_DRAW>() || amount <= 0 ||
            cards.drawPile.size() + cards.discardPile.size() == 0 || cards.cardsInHand == 10) {
            endWithFollowUp();
            return;
        }
        int n = std::min(amount, 10 - cards.cardsInHand);
        const int deckSize = static_cast<int>(cards.drawPile.size());
        if (n > deckSize) {
            bc.addToTop(Actions::ScrapeDraw(n - deckSize, false, followUp));
            bc.onShuffle();
            bc.addToTop(Actions::EmptyDeckShuffle());
            if (deckSize != 0) {
                bc.addToTop(Actions::ScrapeDraw(deckSize, false, false));
            }
            return;
        }
        for (int i = 0; i < n; ++i) {   // drawPile.back() is the top
            if (bc.drawnCardCount < BattleContext::MAX_DRAWN_CARDS) {
                bc.drawnCards[bc.drawnCardCount++] = cards.drawPile[cards.drawPile.size() - 1 - i].uniqueId;
            }
        }
        bc.cardsDrawn += n;
        cards.draw(bc, n);
        endWithFollowUp();
    }};
}

Action Actions::ScrapeFollowUp() {
    return {[=] (BattleContext &bc) {
        for (int k = 0; k < bc.drawnCardCount; ++k) {
            const auto uid = bc.drawnCards[k];
            for (int i = 0; i < bc.cards.cardsInHand; ++i) {
                const auto c = bc.cards.hand[i];
                if (c.uniqueId != uid) {
                    continue;
                }
                if (c.costForTurn == 0 || c.freeToPlayOnce) {
                    break;
                }
                bc.cards.removeFromHandAtIdx(i);
                bc.manualDiscard(c, true);
                break;
            }
        }
    }};
}

Action Actions::SunderAction(int idx, int damage, int energy) {
    return {[=] (BattleContext &bc) {
        auto &m = bc.monsters.arr[idx];
        if (!m.isDeadOrEscaped()) {
            m.attacked(bc, damage);
        }
        if (m.isDying() || m.curHp <= 0) {
            bc.addToBot(Actions::GainEnergy(energy));
        }
        bc.checkCombat();
    }};
}

Action Actions::AllCostToHandAction(int costTarget) {
    return {[=] (BattleContext &bc) {
        for (const auto &c : bc.cards.discardPile) {
            if (c.cost != costTarget && !c.freeToPlayOnce) {
                continue;
            }
            const auto uid = c.uniqueId;
            bc.addToBot({[=] (BattleContext &bc) {   // DiscardToHandAction: if still in the discard pile and hand < 10
                auto &d = bc.cards.discardPile;
                for (int i = 0; i < d.size(); ++i) {
                    if (d[i].uniqueId == uid) {
                        if (bc.cards.cardsInHand < 10) {
                            const auto card = d[i];
                            bc.cards.removeFromDiscard(i);
                            bc.cards.moveToHand(card);
                        }
                        return;
                    }
                }
            }});
        }
    }};
}

Action Actions::ClawGash(int amount) {
    return {[=] (BattleContext &bc) {
        auto add = [=](CardInstance &c) {
            if (c.id == CardId::CLAW) c.specialData = static_cast<std::int16_t>(c.specialData + amount);
        };
        add(bc.curCardQueueItem.card);
        for (auto &c : bc.cards.discardPile) add(c);
        for (auto &c : bc.cards.drawPile) add(c);
        for (int i = 0; i < bc.cards.cardsInHand; ++i) add(bc.cards.hand[i]);
    }};
}

Action Actions::ReduceCostForCombat(std::int16_t uniqueId, int amount) {
    return {[=] (BattleContext &bc) {
        forAllInBattleInstances(bc, uniqueId, [=](CardInstance &c) {
            if (c.costForTurn > 0) {
                c.costForTurn = static_cast<std::int8_t>(std::max(0, c.costForTurn - amount));
                c.cost = c.costForTurn;
            } else if (c.cost >= 0) {
                c.cost = static_cast<std::int8_t>(std::max(0, c.cost - amount));
                c.costForTurn = 0;
            }
        });
    }};
}

Action Actions::SteamBarrierReduce(std::int16_t uniqueId) {
    return {[=] (BattleContext &bc) {
        forAllInBattleInstances(bc, uniqueId, [](CardInstance &c) {
            if (c.id == CardId::STEAM_BARRIER) c.specialData = static_cast<std::int16_t>(c.specialData + 1);
        });
    }};
}

Action Actions::IncreaseMisc(std::int16_t uniqueId, int amount) {
    return {[=] (BattleContext &bc) {
        forAllInBattleInstances(bc, uniqueId, [=](CardInstance &c) {
            if (c.id == CardId::GENETIC_ALGORITHM) c.specialData = static_cast<std::int16_t>(c.specialData + amount);
        });
    }};
}

Action Actions::AggregateAction(int divideAmount) {
    return {[=] (BattleContext &bc) {
        bc.player.gainEnergy(static_cast<int>(bc.cards.drawPile.size()) / divideAmount);
    }};
}

Action Actions::DoubleEnergyAction() {
    return {[=] (BattleContext &bc) {
        bc.player.gainEnergy(bc.player.energy);
    }};
}

Action Actions::FissionAction(bool upgraded) {
    return {[=] (BattleContext &bc) {
        const int n = bc.player.filledOrbCount();
        bc.addToTop(Actions::DrawCards(n));
        bc.addToTop(Actions::GainEnergy(n));
        bc.addToTop(upgraded ? Actions::EvokeAllOrbs() : Actions::RemoveAllOrbs());
    }};
}

Action Actions::RedoAction() {
    return {[=] (BattleContext &bc) {
        const auto &p = bc.player;
        if (p.orbSlots <= 0 || p.orbs[0] == Orb::EMPTY) {
            return;
        }
        bc.addToTop(Actions::ChannelOrb(p.orbs[0], false, p.orbDarkEvoke[0]));
        bc.addToTop(Actions::EvokeOrb(1));
    }};
}

Action Actions::RecycleAction() {
    return {[=] (BattleContext &bc) {
        if (bc.cards.cardsInHand == 0) {
            return;
        }
        if (bc.cards.cardsInHand == 1) {
            bc.chooseRecycleCard(0);
            return;
        }
        bc.openSimpleCardSelectScreen(CardSelectTask::RECYCLE, 1);
    }};
}

void BattleContext::chooseRecycleCard(int handIdx) {
    const auto c = cards.hand[handIdx];
    if (c.costForTurn == -1) {
        addToTop(Actions::GainEnergy(player.energy));
    } else if (c.costForTurn > 0) {
        addToTop(Actions::GainEnergy(c.costForTurn));
    }
    cards.removeFromHandAtIdx(handIdx);
    triggerAndMoveToExhaustPile(c);
}

Action Actions::SeekAction(int amount) {
    return {[=] (BattleContext &bc) {
        auto &cards = bc.cards;
        if (cards.drawPile.empty() || amount <= 0) {
            return;
        }
        if (static_cast<int>(cards.drawPile.size()) <= amount) {
            while (!cards.drawPile.empty()) {
                const auto c = cards.drawPile[0];
                cards.removeFromDrawPileAtIdx(0);
                if (cards.cardsInHand == 10) {
                    cards.moveToDiscardPile(c);
                } else {
                    cards.moveToHand(c);
                }
            }
            return;
        }
        bc.openSimpleCardSelectScreen(CardSelectTask::SEEK, amount);
    }};
}

int BattleContext::seekGridOrder(int *outDrawIdx) const {
    const int n = static_cast<int>(cards.drawPile.size());
    for (int i = 0; i < n; ++i) outDrawIdx[i] = i;
    std::stable_sort(outDrawIdx, outDrawIdx + n, [&](int a, int b) {
        const auto &ca = cards.drawPile[a];
        const auto &cb = cards.drawPile[b];
        const bool sa = ca.getType() == CardType::STATUS, sb = cb.getType() == CardType::STATUS;
        if (sa != sb) return sb;
        const int ra = gameRarityOrdinal(getCardRarity(ca.id)), rb = gameRarityOrdinal(getCardRarity(cb.id));
        if (ra != rb) return ra > rb;
        return displayName(ca) < displayName(cb);
    });
    return n;
}

void BattleContext::chooseSeekCard(int gridIdx) {
    int order[CardManager::MAX_GROUP_SIZE];
    seekGridOrder(order);
    const int drawIdx = order[gridIdx];
    const auto c = cards.drawPile[drawIdx];
    cards.removeFromDrawPileAtIdx(drawIdx);
    if (cards.cardsInHand == 10) {
        cards.moveToDiscardPile(c);
    } else {
        cards.moveToHand(c);
    }
    // a grid select of n > 1 resolves its picks in selection order: reopen the grid for the next pick
    const int left = cardSelectInfo.pickCount - 1;
    if (left > 0 && !cards.drawPile.empty()) {
        addToTop({[=] (BattleContext &bc) { bc.openSimpleCardSelectScreen(CardSelectTask::SEEK, left); }});
    }
}

Action Actions::ShuffleAllAction() {
    return {[=] (BattleContext &bc) {
        auto &cards = bc.cards;
        java::Collections::shuffle(cards.discardPile.begin(), cards.discardPile.end(),
                                   java::Random(bc.shuffleRng.randomLong()));
        cards.moveDiscardPileIntoToDrawPile();
        while (cards.cardsInHand > 0) {
            const int i = bc.cardRandomRng.random(cards.cardsInHand - 1);
            const auto c = cards.hand[i];
            cards.removeFromHandAtIdx(i);
            cards.moveToDrawPileTop(c);
        }
    }};
}

Action Actions::TempestAction(bool upgraded, bool freeToPlay, int energyOnUse) {
    return {[=] (BattleContext &bc) {
        const int effect = xEffect(bc, energyOnUse, upgraded);
        if (effect > 0) {
            for (int i = 0; i < effect; ++i) {
                bc.addToBot(Actions::ChannelOrb(Orb::LIGHTNING));
            }
            if (!freeToPlay) {
                bc.player.useEnergy(bc.player.energy);
            }
        }
    }};
}

Action Actions::MulticastAction(bool upgraded, bool freeToPlay, int energyOnUse) {
    return {[=] (BattleContext &bc) {
        if (bc.player.orbSlots <= 0 || bc.player.orbs[0] == Orb::EMPTY) {
            return;
        }
        const int effect = xEffect(bc, energyOnUse, upgraded);
        if (effect > 0) {
            for (int i = 0; i < effect - 1; ++i) {
                bc.addToBot(Actions::EvokeWithoutRemovingOrb(1));
            }
            bc.addToBot(Actions::EvokeOrb(1));
            if (!freeToPlay) {
                bc.player.useEnergy(bc.player.energy);
            }
        }
    }};
}

Action Actions::ReinforcedBodyAction(int block, bool freeToPlay, int energyOnUse) {
    return {[=] (BattleContext &bc) {
        const int effect = xEffect(bc, energyOnUse, false);
        if (effect > 0) {
            for (int i = 0; i < effect; ++i) {
                bc.addToBot(Actions::GainBlock(block));
            }
            if (!freeToPlay) {
                bc.player.useEnergy(bc.player.energy);
            }
        }
    }};
}

Action Actions::ApplyRebound() {
    return {[=] (BattleContext &bc) {
        auto &p = bc.player;
        if (p.hasStatus<PS::REBOUND>()) {
            p.setStatusValueNoChecks<PS::REBOUND>(p.getStatus<PS::REBOUND>() + 1);
        } else {
            p.buff<PS::REBOUND>(1);
            p.reboundJustEvoked = true;
        }
    }};
}
