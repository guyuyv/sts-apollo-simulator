
#include "combat/Watcher.h"

#include <algorithm>
#include <cstring>

#include "combat/BattleContext.h"
#include "combat/Actions.h"
#include "constants/MonsterIntents.h"
#include "game/Game.h"
#include "game/GameContext.h"

using namespace sts;

namespace {

    DamageMatrix damageMatrix(const BattleContext &bc, const CardInstance &c, int base) {   // useCard multiDamage
        DamageMatrix m {0};
        for (int i = 0; i < bc.monsters.monsterCount; ++i) {
            if (!bc.monsters.arr[i].isDeadOrEscaped()) {
                m[i] = static_cast<std::uint16_t>(bc.calculateCardDamage(c, i, base));
            }
        }
        return m;
    }

    bool previousCardWas(const BattleContext &bc, CardType t) {
        return bc.watcher.prevType == static_cast<int>(t);
    }

    void modifyCostForCombat(CardInstance &c, int amt) {
        if (c.costForTurn > 0) {
            c.costForTurn = static_cast<std::int8_t>(std::max(0, c.costForTurn + amt));
            c.cost = c.costForTurn;
        } else if (c.cost >= 0) {
            c.cost = static_cast<std::int8_t>(std::max(0, c.cost + amt));
            c.costForTurn = 0;
        }
    }

    // ReduceCostAction(uuid, 1): GetAllInBattleInstances (hand, draw, discard, exhaust)
    Action reduceCostForCombat(std::int16_t uniqueId) {
        return {[=] (BattleContext &bc) {
            auto f = [&](CardInstance &c) { if (c.uniqueId == uniqueId) modifyCostForCombat(c, -1); };
            for (auto &c : bc.cards.drawPile) f(c);
            for (auto &c : bc.cards.discardPile) f(c);
            for (auto &c : bc.cards.exhaustPile) f(c);
            for (int i = 0; i < bc.cards.cardsInHand; ++i) f(bc.cards.hand[i]);
        }};
    }

    Action pressEndTurnButton() {   // PressEndTurnButtonAction: callEndTurnEarlySequence
        return {[] (BattleContext &bc) {
            if (!bc.endTurnQueued) {
                bc.callEndTurnEarlySequence();
            }
        }};
    }

    void upgradeKeepingTurnCost(CardInstance &c) {
        const int oldCost = c.cost, oldTurn = c.costForTurn;
        c.upgrade();
        if (c.cost != oldCost) {
            const int diff = oldTurn - oldCost;
            c.costForTurn = static_cast<std::int8_t>(oldTurn > 0 ? std::max(0, c.cost + diff) : oldTurn);
        } else {
            c.costForTurn = static_cast<std::int8_t>(oldTurn);
        }
    }

    // InstantKillAction: currentHealth = 0, damage(HP_LOSS 0) -> die
    void instantKill(BattleContext &bc, int idx) {
        auto &m = bc.monsters.arr[idx];
        if (m.isDeadOrEscaped()) {
            return;
        }
        m.curHp = 0;
        m.die(bc);
        bc.checkCombat();
    }

    // LessonLearnedAction: a random canUpgrade() master deck card, miscRng.random(0, n - 1)
    void lessonLearnedUpgrade(BattleContext &bc) {
        auto &w = bc.watcher;
        int n = 0;
        for (auto u : w.deckUpgradable) n += u;
        if (n == 0) {
            return;
        }
        int pick = bc.miscRng.random(0, n - 1);
        for (int i = 0; i < static_cast<int>(w.deckUpgradable.size()); ++i) {
            if (!w.deckUpgradable[i]) continue;
            if (pick-- == 0) {
                w.lessonUpgrades.push_back(static_cast<std::int16_t>(i));
                w.deckUpgradable[i] = 2;   // 2: Searing Blow stays upgradable, set below
                break;
            }
        }
        for (auto &u : w.deckUpgradable) {
            if (u == 2) u = 0;
        }
    }

}

// ********************************************************************************************************************
// stances, Mantra, Scry

void watcher::changeStance(BattleContext &bc, Stance s) {
    auto &p = bc.player;
    const Stance old = p.stance;
    if (old == s) {
        return;
    }
    // powers onChangeStance (power list order; Mental Fortress before Rushdown is not modelled from application order)
    if (bc.watcher.mentalFortress > 0) {   // MentalFortressPower: GainBlockAction(amount), no Dexterity
        bc.addToBot(Actions::GainBlock(bc.watcher.mentalFortress));
    }
    if (bc.watcher.rushdown > 0 && s == Stance::WRATH) {   // RushdownPower
        bc.addToBot(Actions::DrawCards(bc.watcher.rushdown));
    }
    // relics onChangeStance: VioletLotus (leaving Calm)
    if (old == Stance::CALM && p.hasRelic<R::VIOLET_LOTUS>()) {
        bc.addToBot(Actions::GainEnergy(1));
    }
    if (old == Stance::CALM) {
        bc.addToBot(Actions::GainEnergy(2));
    }
    p.stance = s;
    if (s == Stance::DIVINITY) {
        bc.addToBot(Actions::GainEnergy(3));
    }
    for (const auto &c : bc.cards.discardPile) {
        if (c.id == CardId::FLURRY_OF_BLOWS) {
            const auto uid = c.uniqueId;
            bc.addToBot({[=] (BattleContext &bc) { watcher::discardToHand(bc, uid); }});
        }
    }
}

void watcher::applyMantra(BattleContext &bc, int amount) {
    auto &p = bc.player;
    if (!p.hasStatus<PS::MANTRA>()) {   // a new power: no Divinity check (only stackPower checks)
        p.buff<PS::MANTRA>(amount);
        return;
    }
    const int v = p.getStatus<PS::MANTRA>() + amount;
    p.removeStatus<PS::MANTRA>();
    if (v >= 10) {
        bc.addToTop(Actions::ChangeStance(Stance::DIVINITY));
        if (v - 10 > 0) {
            p.buff<PS::MANTRA>(v - 10);
        }
    } else {
        p.buff<PS::MANTRA>(v);
    }
}

void watcher::addMantra(BattleContext &bc, int amount) {
    bc.watcher.mantraGained = static_cast<std::int16_t>(bc.watcher.mantraGained + amount);   // MantraPower constructor
    bc.addToBot({[=] (BattleContext &bc) { watcher::applyMantra(bc, amount); }});
}

void watcher::addScry(BattleContext &bc, int amount) {
    if (bc.player.hasRelic<R::GOLDEN_EYE>()) {   // ScryAction constructor
        amount += 2;
    }
    bc.addToBot({[=] (BattleContext &bc) { watcher::scry(bc, amount); }});
}

namespace {
    void weaveOnScry(BattleContext &bc) {
        for (const auto &c : bc.cards.discardPile) {
            if (c.id == CardId::WEAVE) {
                const auto uid = c.uniqueId;
                bc.addToBot({[=] (BattleContext &bc) { watcher::discardToHand(bc, uid); }});
            }
        }
    }
}

void watcher::scry(BattleContext &bc, int amount) {
    if (bc.monsters.areMonstersBasicallyDead()) {
        return;
    }
    if (bc.watcher.nirvana > 0) {
        bc.addToBot(Actions::GainBlock(bc.watcher.nirvana));
    }
    if (bc.cards.drawPile.empty()) {
        return;
    }
    const int n = std::min(amount, static_cast<int>(bc.cards.drawPile.size()));
    // gridSelectScreen.open(tmpGroup, amount, anyNumber=true): the top n cards, grid index 0 = the top card
    bc.openSimpleCardSelectScreen(CardSelectTask::SCRY, n);
    bc.cardSelectInfo.canPickAnyNumber = true;
    bc.cardSelectInfo.canPickZero = true;
    bc.cardSelectInfo.data0 = n;
    weaveOnScry(bc);   // the trailing loop of the opening update
}

void watcher::chooseScryCards(BattleContext &bc, const fixed_list<int, 10> &gridIdxs) {
    // selectedCards in click order: drawPile.moveToDiscardPile(c)
    fixed_list<std::int16_t, 10> uids;
    const int size = static_cast<int>(bc.cards.drawPile.size());
    for (auto g : gridIdxs) {
        uids.push_back(bc.cards.drawPile[size - 1 - g].uniqueId);
    }
    for (auto uid : uids) {
        for (int i = 0; i < static_cast<int>(bc.cards.drawPile.size()); ++i) {
            if (bc.cards.drawPile[i].uniqueId == uid) {
                const auto c = bc.cards.drawPile[i];
                bc.cards.removeFromDrawPileAtIdx(i);
                bc.cards.moveToDiscardPile(c);
                break;
            }
        }
    }
    weaveOnScry(bc);
}

void watcher::discardToHand(BattleContext &bc, std::int16_t uniqueId) {
    auto &d = bc.cards.discardPile;
    for (int i = 0; i < static_cast<int>(d.size()); ++i) {
        if (d[i].uniqueId == uniqueId) {
            if (bc.cards.cardsInHand < 10) {
                const auto c = d[i];
                bc.cards.removeFromDiscard(i);
                bc.cards.moveToHand(c);
            }
            return;
        }
    }
}

void watcher::masterReality(const BattleContext &bc, CardInstance &c) {
    const auto t = c.getType();
    if (t != CardType::CURSE && t != CardType::STATUS && bc.player.hasStatus<PS::MASTER_REALITY>() && c.canUpgrade()) {
        upgradeKeepingTurnCost(c);
    }
}

// ********************************************************************************************************************
// select screens

namespace {
    Action meditateAction(int n) {
        return {[=] (BattleContext &bc) {
            auto &d = bc.cards.discardPile;
            if (d.empty() || n <= 0) {
                return;
            }
            if (static_cast<int>(d.size()) <= n) {
                for (auto &c : d) c.retain = true;
                const auto all = d;
                for (const auto &c : all) {
                    if (bc.cards.cardsInHand < 10) {
                        watcher::discardToHand(bc, c.uniqueId);
                    }
                }
                return;
            }
            bc.openSimpleCardSelectScreen(CardSelectTask::MEDITATE, n);   // exactly n picks
        }};
    }

    void foreignInfluenceChoices(BattleContext &bc, std::array<CardId, 3> &out) {
        int count = 0;
        while (count != 3) {
            const int roll = bc.cardRandomRng.random(99);
            const CardRarity r = roll < 55 ? CardRarity::COMMON : (roll < 85 ? CardRarity::UNCOMMON : CardRarity::RARE);
            fixed_list<CardId, 128> list;
            for (int i = 1; i <= static_cast<int>(CardId::ZAP); ++i) {
                const auto id = static_cast<CardId>(i);
                if (getCardType(id) != CardType::ATTACK || getCardRarity(id) != r) continue;
                if (id == CardId::LESSON_LEARNED || id == CardId::FEED || id == CardId::REAPER) continue;   // HEALING
                list.push_back(id);
            }
            bc.cardRandomRng.randomLong();
            std::sort(list.begin(), list.end(), [](CardId a, CardId b) {
                return std::strcmp(getCardStringId(a), getCardStringId(b)) < 0;
            });
            const CardId pick = list[bc.cardRng.random(static_cast<int>(list.size()) - 1)];
            bool dupe = false;
            for (int k = 0; k < count; ++k) dupe |= out[k] == pick;
            if (dupe) continue;
            out[count++] = pick;
        }
    }
}

void watcher::chooseMeditateCards(BattleContext &bc, const fixed_list<int, 10> &discardIdxs) {
    fixed_list<std::int16_t, 10> uids;
    for (auto i : discardIdxs) uids.push_back(bc.cards.discardPile[i].uniqueId);
    for (auto uid : uids) {
        if (bc.cards.cardsInHand >= 10) continue;
        auto &d = bc.cards.discardPile;
        for (int i = 0; i < static_cast<int>(d.size()); ++i) {
            if (d[i].uniqueId == uid) {
                auto c = d[i];
                c.retain = true;
                bc.cards.removeFromDiscard(i);
                bc.cards.moveToHand(c);
                break;
            }
        }
    }
}

void watcher::chooseOmniscienceCard(BattleContext &bc, int gridIdx) {
    int order[CardManager::MAX_GROUP_SIZE];
    bc.seekGridOrder(order);   // the same sorts: sortAlphabetically(true), sortByRarityPlusStatusCardType(false)
    const int drawIdx = order[gridIdx];
    const auto c = bc.cards.drawPile[drawIdx];
    bc.cards.removeFromDrawPileAtIdx(drawIdx);
    const int playAmt = bc.cardSelectInfo.data0;
    // NewQueueCardAction(c, randomTarget, immediate=false, autoplay): the item is appended when the action runs,
    // with energyOnUse = the energy at that time; c.exhaust = true; the other plays are purgeOnUse copies
    for (int i = 0; i < playAmt; ++i) {
        const bool purge = i > 0;
        bc.addToBot({[=] (BattleContext &bc) {
            CardQueueItem item;
            item.card = c;
            item.randomTarget = true;
            item.autoplay = true;
            item.energyOnUse = bc.player.energy;
            item.exhaustOnUse = true;
            item.purgeOnUse = purge;
            bc.addToBotCard(item);
        }});
    }
}

void watcher::chooseOption(BattleContext &bc, int idx) {
    const bool up = bc.cardSelectInfo.data0 != 0;
    if (bc.cardSelectInfo.cardSelectTask == CardSelectTask::STANCE_CHOICE) {
        bc.addToBot(Actions::ChangeStance(idx == 0 ? Stance::WRATH : Stance::CALM));   // ChooseWrath, ChooseCalm
        return;
    }
    switch (idx) {   // Wish: BecomeAlmighty, FameAndFortune, LiveForever (onChoseThisOption)
        case 0:
            bc.addToBot(Actions::BuffPlayer<PS::STRENGTH>(up ? 4 : 3));
            break;
        case 1: {
            const int gold = up ? 30 : 25;
            bc.addToBot({[=] (BattleContext &bc) { bc.player.gainGold(bc, gold); }});
            break;
        }
        default:
            bc.addToBot(Actions::BuffPlayer<PS::PLATED_ARMOR>(up ? 8 : 6));
            break;
    }
}

void watcher::chooseForeignInfluenceCard(BattleContext &bc, int idx) {
    if (idx < 0 || idx > 2) {
        return;   // skipped
    }
    CardInstance c(bc.cardSelectInfo.cards[idx]);
    if (bc.cardSelectInfo.data0) {
        c.setCostForTurn(0);
    }
    masterReality(bc, c);   // ShowCardAndAddToHandEffect / ShowCardAndAddToDiscardEffect
    if (bc.cards.cardsInHand < 10) {
        bc.cards.createTempCardInHand(c);
    } else {
        bc.cards.createTempCardInDiscard(c);
    }
}

// ********************************************************************************************************************
// hooks

void watcher::recordCardPlayed(BattleContext &bc, CardType type) {
    bc.watcher.prevType = bc.watcher.lastType;
    bc.watcher.lastType = static_cast<std::int8_t>(type);
}

void watcher::onRetained(BattleContext &bc, CardInstance &c) {
    switch (c.id) {
        case CardId::PERSEVERANCE:     // upgradeBlock(magicNumber)
            c.specialData = static_cast<std::int16_t>(c.specialData + (c.upgraded ? 3 : 2));
            break;
        case CardId::WINDMILL_STRIKE:  // upgradeDamage(magicNumber)
            c.specialData = static_cast<std::int16_t>(c.specialData + (c.upgraded ? 5 : 4));
            break;
        case CardId::SANDS_OF_TIME:
            bc.addToBot(reduceCostForCombat(c.uniqueId));
            break;
        default:
            break;
    }
}

void watcher::onCardDrawn(BattleContext &bc, const CardInstance &c) {
    if (c.id == CardId::DEUS_EX_MACHINA) {
        bc.addToTop(Actions::MakeTempCardInHand(CardId::MIRACLE, false, c.upgraded ? 3 : 2));
        const auto uid = c.uniqueId;
        bc.addToTop({[=] (BattleContext &bc) { bc.exhaustSpecificCardInHand(0, uid); }});
    }
}

void watcher::onGainedBlock(BattleContext &bc, int amount) {
    if (amount > 0 && bc.player.hasStatus<PS::WAVE_OF_THE_HAND>()) {
        const int n = bc.player.getStatus<PS::WAVE_OF_THE_HAND>();
        for (int i = 0; i < bc.monsters.monsterCount; ++i) {
            bc.addToBot(Actions::DebuffEnemy<MS::WEAK>(i, n, false));
        }
    }
}

void watcher::foresight(BattleContext &bc, int amount) {
    if (bc.cards.drawPile.empty()) {
        bc.addToTop(Actions::EmptyDeckShuffle());
    }
    addScry(bc, amount);
}

void watcher::atEndOfTurnPowers(BattleContext &bc) {
    if (bc.watcher.study > 0) {   // StudyPower: MakeTempCardInDrawPileAction(Insight, amount, randomSpot)
        bc.addToBot(Actions::MakeTempCardInDrawPile(CardInstance(CardId::INSIGHT), bc.watcher.study, true));
    }
}

void watcher::establishment(BattleContext &bc, int amount) {
    bc.addToBot({[=] (BattleContext &bc) {   // EstablishmentPowerAction
        for (int i = 0; i < bc.cards.cardsInHand; ++i) {
            auto &c = bc.cards.hand[i];
            if (c.hasSelfRetain() || c.retain) {
                modifyCostForCombat(c, -amount);
            }
        }
    }});
}

void watcher::initBattle(BattleContext &bc, const GameContext &gc) {
    auto &w = bc.watcher;
    w = WatcherState();
    for (const auto &c : gc.deck.cards) {
        if (c.id == CardId::LESSON_LEARNED) w.lessonLearnedInDeck = true;
    }
    if (w.lessonLearnedInDeck) {
        for (const auto &c : gc.deck.cards) {
            w.deckUpgradable.push_back(c.canUpgrade() ? 1 : 0);
        }
    }
}

void watcher::exitBattle(const BattleContext &bc, Deck &deck) {
    for (auto i : bc.watcher.lessonUpgrades) {
        if (i < 0 || i >= static_cast<int>(deck.cards.size())) continue;
        if (deck.cards[i].id == CardId::SEARING_BLOW) {
            deck.cards[i].upgrade();
        } else {
            deck.upgrade(i);
        }
    }
}

// ********************************************************************************************************************
// cards

bool watcher::canUse(const BattleContext &bc, const CardInstance &c, bool &result) {
    switch (c.id) {
        case CardId::DEUS_EX_MACHINA:   // canUse: false
            result = false;
            return true;
        case CardId::SIGNATURE_MOVE:    // canUse: no other attack in hand
            for (int i = 0; i < bc.cards.cardsInHand; ++i) {
                const auto &h = bc.cards.hand[i];
                if (h.getType() == CardType::ATTACK && h.uniqueId != c.uniqueId) {
                    result = false;
                    return true;
                }
            }
            return false;
        default:
            return false;
    }
}

bool watcher::useCard(BattleContext &bc) {
    auto &item = bc.curCardQueueItem;
    const auto &c = item.card;
    const int t = item.target;
    const bool up = c.upgraded;
    auto &p = bc.player;
    auto &w = bc.watcher;

    auto attack = [&](int base) { bc.addToBot(Actions::AttackEnemy(t, bc.calculateCardDamage(c, t, base))); };
    auto block = [&](int base) { bc.addToBot(Actions::GainBlock(bc.calculateCardBlock(base))); };
    auto stance = [&](Stance s) { bc.addToBot(Actions::ChangeStance(s)); };
    auto toDrawPile = [&](CardId id, int n) { bc.addToBot(Actions::MakeTempCardInDrawPile(CardInstance(id), n, true)); };
    const bool freeToPlay = item.freeToPlay || c.freeToPlayOnce;

    switch (c.id) {
        case CardId::DEUS_EX_MACHINA:   // use(): empty (it is played only by autoplay, e.g. Havoc / Mayhem)
            break;

        // ---------------- attacks
        case CardId::BOWLING_BASH: {   // one hit on the target per living monster
            const int dmg = bc.calculateCardDamage(c, t, up ? 10 : 7);
            for (int i = 0; i < bc.monsters.monsterCount; ++i) {
                if (!bc.monsters.arr[i].isDeadOrEscaped()) bc.addToBot(Actions::AttackEnemy(t, dmg));
            }
            break;
        }
        case CardId::BRILLIANCE:      // damage + mantraGained (calculateCardDamage on baseDamage + magicNumber)
            attack((up ? 16 : 12) + w.mantraGained);
            break;
        case CardId::CARVE_REALITY:
            attack(up ? 10 : 6);
            bc.addToBot(Actions::MakeTempCardInHand(CardId::SMITE, false, 1));
            break;
        case CardId::CONCLUDE:
            bc.addToBot(Actions::AttackAllEnemy(damageMatrix(bc, c, up ? 16 : 12)));
            bc.addToBot(pressEndTurnButton());
            break;
        case CardId::CONSECRATE:
            bc.addToBot(Actions::AttackAllEnemy(damageMatrix(bc, c, up ? 8 : 5)));
            break;
        case CardId::CRUSH_JOINTS: {
            attack(up ? 10 : 8);
            const int n = up ? 2 : 1;
            bc.addToBot({[=] (BattleContext &bc) {   // CrushJointsAction
                if (previousCardWas(bc, CardType::SKILL)) bc.addToTop(Actions::DebuffEnemy<MS::VULNERABLE>(t, n, false));
            }});
            break;
        }
        case CardId::CUT_THROUGH_FATE:
            attack(up ? 9 : 7);
            addScry(bc, up ? 3 : 2);
            bc.addToBot(Actions::DrawCards(1));
            break;
        case CardId::EMPTY_FIST:
            attack(up ? 14 : 9);
            stance(Stance::NEUTRAL);
            break;
        case CardId::ERUPTION:
            attack(9);
            stance(Stance::WRATH);
            break;
        case CardId::FEAR_NO_EVIL: {
            const int dmg = bc.calculateCardDamage(c, t, up ? 11 : 8);
            bc.addToBot({[=] (BattleContext &bc) {
                const auto &m = bc.monsters.arr[t];
                if (!m.isDeadOrEscaped() && getMoveIntent(m, bc) <= Intent::ATTACK_DEFEND) {
                    bc.addToTop(Actions::ChangeStance(Stance::CALM));
                }
                bc.addToTop(Actions::AttackEnemy(t, dmg));
            }});
            break;
        }
        case CardId::FLURRY_OF_BLOWS:
            attack(up ? 6 : 4);
            break;
        case CardId::FLYING_SLEEVES: {
            const int dmg = bc.calculateCardDamage(c, t, up ? 6 : 4);
            bc.addToBot(Actions::AttackEnemy(t, dmg));
            bc.addToBot(Actions::AttackEnemy(t, dmg));
            break;
        }
        case CardId::FOLLOW_UP:
            attack(up ? 11 : 7);
            bc.addToBot({[] (BattleContext &bc) {   // FollowUpAction
                if (previousCardWas(bc, CardType::ATTACK)) bc.addToTop(Actions::GainEnergy(1));
            }});
            break;
        case CardId::JUST_LUCKY:
            addScry(bc, up ? 2 : 1);
            block(up ? 3 : 2);
            attack(up ? 4 : 3);
            break;
        case CardId::LESSON_LEARNED: {
            const int dmg = bc.calculateCardDamage(c, t, up ? 13 : 10);
            bc.addToBot({[=] (BattleContext &bc) {   // LessonLearnedAction
                auto &m = bc.monsters.arr[t];
                if (!m.isDeadOrEscaped()) {
                    m.attacked(bc, dmg);
                }
                if (m.curHp <= 0 && !m.halfDead && !m.hasStatus<MS::MINION>()) {
                    lessonLearnedUpgrade(bc);
                }
                bc.checkCombat();
            }});
            break;
        }
        case CardId::RAGNAROK: {   // AttackDamageRandomEnemyAction x magic: target (cardRandomRng) and damage at run time
            const int base = up ? 6 : 5;   // Vigor: calculateCardDamage (VigorPower removes it after these actions)
            const CardInstance card = c;
            for (int i = 0; i < (up ? 6 : 5); ++i) {
                bc.addToBot({[=] (BattleContext &bc) {
                    const int idx = bc.monsters.getRandomMonsterIdx(bc.cardRandomRng, true);
                    if (idx >= 0) {
                        bc.addToTop(Actions::AttackEnemy(idx, bc.calculateCardDamage(card, idx, base)));
                    }
                }});
            }
            break;
        }
        case CardId::REACH_HEAVEN:
            attack(up ? 15 : 10);
            toDrawPile(CardId::THROUGH_VIOLENCE, 1);
            break;
        case CardId::SANDS_OF_TIME:
            attack(up ? 26 : 20);
            break;
        case CardId::SASH_WHIP: {
            attack(up ? 10 : 8);
            const int n = up ? 2 : 1;
            bc.addToBot({[=] (BattleContext &bc) {   // HeadStompAction
                if (previousCardWas(bc, CardType::ATTACK)) bc.addToTop(Actions::DebuffEnemy<MS::WEAK>(t, n, false));
            }});
            break;
        }
        case CardId::SIGNATURE_MOVE:
            attack(up ? 40 : 30);
            break;
        case CardId::TALK_TO_THE_HAND:
            attack(up ? 7 : 5);
            bc.addToBot(Actions::DebuffEnemy<MS::BLOCK_RETURN>(t, up ? 3 : 2, false));
            break;
        case CardId::TANTRUM: {
            const int dmg = bc.calculateCardDamage(c, t, 3);
            for (int i = 0; i < (up ? 4 : 3); ++i) bc.addToBot(Actions::AttackEnemy(t, dmg));
            stance(Stance::WRATH);
            break;
        }
        case CardId::WALLOP: {
            const int dmg = bc.calculateCardDamage(c, t, up ? 12 : 9);
            bc.addToBot({[=] (BattleContext &bc) {   // WallopAction: block = lastDamageTaken
                auto &m = bc.monsters.arr[t];
                if (m.isDeadOrEscaped()) return;
                const int hp = m.curHp;
                m.attacked(bc, dmg);
                const int lost = hp - std::max(0, m.curHp);
                if (lost > 0) bc.addToTop(Actions::GainBlock(lost));
                bc.checkCombat();
            }});
            break;
        }
        case CardId::WEAVE:
            attack(up ? 6 : 4);
            break;
        case CardId::WHEEL_KICK:
            attack(up ? 20 : 15);
            bc.addToBot(Actions::DrawCards(2));
            break;
        case CardId::WINDMILL_STRIKE:
            attack((up ? 10 : 7) + c.specialData);
            break;
        case CardId::SMITE:
            attack(up ? 16 : 12);
            break;
        case CardId::THROUGH_VIOLENCE:
            attack(up ? 30 : 20);
            break;
        case CardId::EXPUNGER: {   // magicNumber = X from Conjure Blade (setX on a fresh card: no upgrade bonus)
            const int dmg = bc.calculateCardDamage(c, t, up ? 15 : 9);
            for (int i = 0; i < c.specialData; ++i) bc.addToBot(Actions::AttackEnemy(t, dmg));
            break;
        }

        // ---------------- skills
        case CardId::ALPHA:
            toDrawPile(CardId::BETA, 1);
            break;
        case CardId::BETA:
            toDrawPile(CardId::OMEGA, 1);
            break;
        case CardId::BLASPHEMY:
            stance(Stance::DIVINITY);
            bc.addToBot(Actions::BuffPlayer<PS::BLASPHEMER>(1));
            break;
        case CardId::COLLECT: {
            const int energyOnUse = item.energyOnUse;
            bc.addToBot({[=] (BattleContext &bc) {   // CollectAction
                int effect = energyOnUse + (bc.player.hasRelic<R::CHEMICAL_X>() ? 2 : 0) + (up ? 1 : 0);
                if (effect > 0) {
                    bc.addToBot(Actions::BuffPlayer<PS::COLLECT>(effect));
                    if (!freeToPlay) bc.player.energy = 0;
                }
            }});
            break;
        }
        case CardId::CONJURE_BLADE: {
            const int energyOnUse = item.energyOnUse + (up ? 1 : 0);
            bc.addToBot({[=] (BattleContext &bc) {   // ConjureBladeAction
                const int effect = energyOnUse + (bc.player.hasRelic<R::CHEMICAL_X>() ? 2 : 0);
                CardInstance e(CardId::EXPUNGER);
                e.specialData = static_cast<std::int16_t>(effect);
                bc.addToBot(Actions::MakeTempCardInDrawPile(e, 1, true));
                if (!freeToPlay) bc.player.energy = 0;
            }});
            break;
        }
        case CardId::CRESCENDO:
            stance(Stance::WRATH);
            break;
        case CardId::DECEIVE_REALITY:
            block(up ? 7 : 4);
            bc.addToBot(Actions::MakeTempCardInHand(CardId::SAFETY, false, 1));
            break;
        case CardId::EMPTY_BODY:
            block(up ? 10 : 7);
            stance(Stance::NEUTRAL);
            break;
        case CardId::EMPTY_MIND:
            bc.addToBot(Actions::DrawCards(up ? 3 : 2));
            stance(Stance::NEUTRAL);
            break;
        case CardId::EVALUATE:
            block(up ? 10 : 6);
            toDrawPile(CardId::INSIGHT, 1);
            break;
        case CardId::FOREIGN_INFLUENCE:
            bc.addToBot({[=] (BattleContext &bc) {   // ForeignInfluenceAction: customCombatOpen(choices, skippable)
                foreignInfluenceChoices(bc, bc.cardSelectInfo.cards);
                bc.openSimpleCardSelectScreen(CardSelectTask::FOREIGN_INFLUENCE, 1);
                bc.cardSelectInfo.data0 = up ? 1 : 0;
            }});
            break;
        case CardId::HALT: {
            const int b = bc.calculateCardBlock(up ? 4 : 3);
            const int extra = bc.calculateCardBlock(up ? 14 : 9);   // applyPowers on baseBlock + 6 + 4 * timesUpgraded
            bc.addToBot({[=] (BattleContext &bc) {   // HaltAction
                bc.addToTop(Actions::GainBlock(bc.player.stance == Stance::WRATH ? b + extra : b));
            }});
            break;
        }
        case CardId::INDIGNATION: {
            const int n = up ? 5 : 3;
            bc.addToBot({[=] (BattleContext &bc) {   // IndignationAction
                if (bc.player.stance == Stance::WRATH) {
                    for (int i = 0; i < bc.monsters.monsterCount; ++i) {
                        bc.addToBot(Actions::DebuffEnemy<MS::VULNERABLE>(i, n, false));
                    }
                } else {
                    bc.addToBot(Actions::ChangeStance(Stance::WRATH));
                }
            }});
            break;
        }
        case CardId::INNER_PEACE: {
            const int n = up ? 4 : 3;
            bc.addToBot({[=] (BattleContext &bc) {   // InnerPeaceAction
                if (bc.player.stance == Stance::CALM) {
                    bc.addToTop(Actions::DrawCards(n));
                } else {
                    bc.addToTop(Actions::ChangeStance(Stance::CALM));
                }
            }});
            break;
        }
        case CardId::JUDGMENT: {
            const int cutoff = up ? 40 : 30;
            bc.addToBot({[=] (BattleContext &bc) {
                if (bc.monsters.arr[t].curHp <= cutoff) {
                    bc.addToTop({[=] (BattleContext &bc) { instantKill(bc, t); }});
                }
            }});
            break;
        }
        case CardId::MEDITATE:
            bc.addToBot(meditateAction(up ? 2 : 1));
            stance(Stance::CALM);
            bc.addToBot(pressEndTurnButton());
            break;
        case CardId::OMNISCIENCE:
            bc.addToBot({[] (BattleContext &bc) {   // OmniscienceAction(2)
                if (bc.cards.drawPile.empty()) return;
                bc.openSimpleCardSelectScreen(CardSelectTask::OMNISCIENCE, 1);
                bc.cardSelectInfo.data0 = 2;
            }});
            break;
        case CardId::PERSEVERANCE:
            block((up ? 7 : 5) + c.specialData);
            break;
        case CardId::PRAY:
            addMantra(bc, up ? 4 : 3);
            toDrawPile(CardId::INSIGHT, 1);
            break;
        case CardId::PRESSURE_POINTS: {
            bc.addToBot(Actions::DebuffEnemy<MS::MARK>(t, up ? 11 : 8, false));
            bc.addToBot({[] (BattleContext &bc) {
                for (int i = 0; i < bc.monsters.monsterCount; ++i) {
                    const auto &m = bc.monsters.arr[i];
                    if (m.hasStatus<MS::MARK>()) bc.addToBot(Actions::MonsterLoseHp(i, m.getStatus<MS::MARK>()));
                }
            }});
            break;
        }
        case CardId::PROSTRATE:
            addMantra(bc, up ? 3 : 2);
            block(4);
            break;
        case CardId::PROTECT:
            block(up ? 16 : 12);
            break;
        case CardId::SANCTITY:
            block(up ? 9 : 6);
            bc.addToBot({[] (BattleContext &bc) {   // SanctityAction
                if (previousCardWas(bc, CardType::SKILL)) bc.addToTop(Actions::DrawCards(2));
            }});
            break;
        case CardId::SCRAWL:
            bc.addToBot(Actions::ExpertiseAction(10));
            break;
        case CardId::SIMMERING_FURY:
            bc.addToBot(Actions::BuffPlayer<PS::WRATH_NEXT_TURN>(1));
            bc.addToBot(Actions::BuffPlayer<PS::DRAW_CARD_NEXT_TURN>(up ? 3 : 2));
            break;
        case CardId::SPIRIT_SHIELD: {   // applyPowers: baseBlock = magic * the other hand cards
            int others = 0;
            for (int i = 0; i < bc.cards.cardsInHand; ++i) others += bc.cards.hand[i].uniqueId != c.uniqueId;
            block((up ? 4 : 3) * others);
            break;
        }
        case CardId::SWIVEL:
            block(up ? 11 : 8);
            bc.addToBot(Actions::BuffPlayer<PS::FREE_ATTACK_POWER>(1));
            break;
        case CardId::THIRD_EYE:
            block(up ? 9 : 7);
            addScry(bc, up ? 5 : 3);
            break;
        case CardId::TRANQUILITY:
            stance(Stance::CALM);
            break;
        case CardId::VAULT:
            bc.addToBot({[] (BattleContext &bc) { bc.skipMonsterTurn = true; }});   // SkipEnemiesTurnAction
            bc.addToBot(pressEndTurnButton());
            break;
        case CardId::VIGILANCE:
            block(up ? 12 : 8);
            stance(Stance::CALM);
            break;
        case CardId::WAVE_OF_THE_HAND:
            bc.addToBot(Actions::BuffPlayer<PS::WAVE_OF_THE_HAND>(up ? 2 : 1));
            break;
        case CardId::WISH:
            bc.addToBot({[=] (BattleContext &bc) {   // ChooseOneAction(BecomeAlmighty, FameAndFortune, LiveForever)
                bc.openSimpleCardSelectScreen(CardSelectTask::WISH, 1);
                bc.cardSelectInfo.data0 = up ? 1 : 0;
            }});
            break;
        case CardId::WORSHIP:
            addMantra(bc, 5);
            break;
        case CardId::WREATH_OF_FLAME:
            bc.addToBot(Actions::BuffPlayer<PS::VIGOR>(up ? 8 : 5));
            break;
        case CardId::MIRACLE:
            bc.addToBot(Actions::GainEnergy(up ? 2 : 1));
            break;
        case CardId::INSIGHT:
            bc.addToBot(Actions::DrawCards(up ? 3 : 2));
            break;
        case CardId::SAFETY:
            block(up ? 16 : 12);
            break;

        // ---------------- powers
        case CardId::BATTLE_HYMN:
            bc.addToBot(Actions::BuffPlayer<PS::BATTLE_HYMN>(1));
            break;
        case CardId::DEVA_FORM:
            bc.addToBot({[] (BattleContext &bc) {   // DevaPower: energyGainAmount 1, ++ per stack
                auto &pl = bc.player;
                pl.devaFormEnergyPerTurn = static_cast<std::int16_t>(pl.hasStatus<PS::DEVA>() ? pl.devaFormEnergyPerTurn + 1 : 1);
                pl.buff<PS::DEVA>(1);
            }});
            break;
        case CardId::DEVOTION:
            bc.addToBot(Actions::BuffPlayer<PS::DEVOTION>(up ? 3 : 2));
            break;
        case CardId::ESTABLISHMENT:
            bc.addToBot(Actions::BuffPlayer<PS::ESTABLISHMENT>(1));
            break;
        case CardId::FASTING: {
            const int n = up ? 4 : 3;
            bc.addToBot(Actions::BuffPlayer<PS::STRENGTH>(n));
            bc.addToBot(Actions::BuffPlayer<PS::DEXTERITY>(n));
            bc.addToBot(Actions::DebuffPlayer<PS::FASTING>(1, false));   // EnergyDownPower(1), a debuff
            break;
        }
        case CardId::FORESIGHT:
            bc.addToBot(Actions::BuffPlayer<PS::FORESIGHT>(up ? 4 : 3));
            break;
        case CardId::LIKE_WATER:
            bc.addToBot(Actions::BuffPlayer<PS::LIKE_WATER>(up ? 7 : 5));
            break;
        case CardId::MASTER_REALITY:
            bc.addToBot(Actions::BuffPlayer<PS::MASTER_REALITY>(1));
            break;
        case CardId::MENTAL_FORTRESS: {
            const int n = up ? 6 : 4;
            bc.addToBot({[=] (BattleContext &bc) { bc.watcher.mentalFortress = static_cast<std::int16_t>(bc.watcher.mentalFortress + n); }});
            break;
        }
        case CardId::NIRVANA: {
            const int n = up ? 4 : 3;
            bc.addToBot({[=] (BattleContext &bc) { bc.watcher.nirvana = static_cast<std::int16_t>(bc.watcher.nirvana + n); }});
            break;
        }
        case CardId::RUSHDOWN:
            bc.addToBot({[] (BattleContext &bc) { bc.watcher.rushdown = static_cast<std::int16_t>(bc.watcher.rushdown + 2); }});
            break;
        case CardId::STUDY:
            bc.addToBot({[] (BattleContext &bc) { bc.watcher.study = static_cast<std::int16_t>(bc.watcher.study + 1); }});
            break;
        case CardId::OMEGA:
            bc.addToBot(Actions::BuffPlayer<PS::OMEGA>(up ? 60 : 50));
            break;

        default:
            return false;
    }
    return true;
}
