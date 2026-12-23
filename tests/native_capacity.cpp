#include "env/PolicyFrame.h"
#include "combat/Actions.h"
#include <algorithm>
#include <string_view>

// Keep test assertions active in Release builds.
#undef NDEBUG
#include <cassert>

using namespace sts;
using namespace sts::env;
using P = Potion;
constexpr auto emptySlot = P::EMPTY_POTION_SLOT;

static void checkRng(const Random &rng, int count, std::uint64_t s0, std::uint64_t s1) {
    assert(rng.counter == count && rng.seed0 == s0 && rng.seed1 == s1);
}

static void choiceOverflow() {
    Env e;
    e.reset(1, 0, true, CharacterClass::IRONCLAD);
    e.gc.screenState = ScreenState::CARD_SELECT;
    e.gc.info.toSelectCards.resize(N_CHOICES);
    assert(e.choiceCount() == N_CHOICES);
    e.gc.info.toSelectCards.resize(N_CHOICES + 1);
    bool threw = false;
    try { (void)e.choiceCount(); }
    catch (const std::length_error &err) {
        threw = std::string_view(err.what()) == "choice table exceeds action capacity (64)";
    }
    assert(threw);
}

static void neowPotions(Env &e) {
    e.reset(47, 20, true, CharacterClass::SILENT); // silent-1c-brew-held / free-second
    for (int a : {82, 81, 81, 82}) assert(e.step(a));
    assert(e.gc.screenState == ScreenState::MAP_SCREEN && e.gc.potionCapacity == 2);
    assert(e.gc.potions[0] == P::GHOST_IN_A_JAR && e.gc.potions[1] == P::ENTROPIC_BREW);
}

static void drinkDuringSurvivor(Env &e, int action) {
    for (int a : {81, 30, 81}) assert(e.step(a)); // enter, play Survivor, pick Defend
    auto &b = e.bc;
    checkRng(b.potionRng, 3, -2172737564651815847LL, 5783784889670798934LL);
    const auto id = b.cards.hand[0].uniqueId;
    std::uint8_t mask[N_ACTIONS];
    e.mask(mask);
    assert(mask[action]);
    assert(e.step(action));
    assert(e.multiSel.size() == 1 && e.multiSel[0] == 0 && b.cards.hand[0].uniqueId == id);
    assert(e.isValid(ACT_CONFIRM));
}

static void sozu() {
    Env map;
    neowPotions(map);
    map.gc.obtainRelic(RelicId::SOZU);
    const auto before = map.gc.potionRng;
    assert(map.step(55));
    assert(map.gc.potionCount == 1 && map.gc.potions[0] == P::GHOST_IN_A_JAR && map.gc.potions[1] == emptySlot);
    checkRng(map.gc.potionRng, before.counter, before.seed0, before.seed1);

    for (bool blocked : {false, true}) {
        Env e;
        neowPotions(e);
        if (blocked) e.gc.obtainRelic(RelicId::SOZU);
        drinkDuringSurvivor(e, 55);
        const auto &b = e.bc;
        const auto rolled = b.potionRng;
        checkRng(rolled, 24, 5636644996139719724LL, -3786120636492476016LL);
        assert(b.potionCount == 1 && b.potions[0] == P::GHOST_IN_A_JAR && b.potions[1] == emptySlot);
        assert(e.step(ACT_CONFIRM));
        checkRng(b.potionRng, rolled.counter, rolled.seed0, rolled.seed1);
        assert(b.potions[0] == P::GHOST_IN_A_JAR && b.potions[1] == (blocked ? emptySlot : P::REGEN_POTION));
        assert(b.potionCount == (blocked ? 1 : 2));
    }
}

static void belt() {
    Env e;
    neowPotions(e);
    auto &g = e.gc;
    g.obtainRelic(RelicId::POTION_BELT);
    assert(g.potionCapacity == 4 && g.potionCount == 2);
    assert(g.potions[0] == P::GHOST_IN_A_JAR && g.potions[1] == P::ENTROPIC_BREW);
    assert(g.potions[2] == emptySlot && g.potions[3] == emptySlot);
    g.obtainPotion(P::ENTROPIC_BREW);
    g.obtainPotion(P::BLOCK_POTION);
    assert(e.step(76)); // [Ghost in a Jar, empty, Entropic Brew, Block Potion]
    drinkDuringSurvivor(e, 60);
    const auto &b = e.bc;
    assert(b.potionCapacity == 4 && b.potionCount == 2);
    assert(b.potions[0] == P::GHOST_IN_A_JAR && b.potions[1] == emptySlot);
    assert(b.potions[2] == emptySlot && b.potions[3] == P::BLOCK_POTION);
    std::uint8_t mask[N_ACTIONS];
    e.mask(mask);
    assert(!mask[60] && mask[65] && mask[78] && !mask[70] && !mask[79]);
    assert(!e.step(70) && !e.step(79));
    // Extend the two recorded 1C rolls: common 23 → index 16, common 45 → index 17.
    const auto rolled = b.potionRng;
    checkRng(rolled, 30, 8169805945577847669ULL, 14933526406138495481ULL);
    for (int freed : {0, 1, 2}) {
        Env branch = e;
        if (freed >= 1) assert(branch.step(78));
        if (freed == 2) assert(branch.step(75)); // expose the otherwise unused fourth roll
        assert(branch.step(ACT_CONFIRM));
        const auto &p = branch.bc.potions;
        assert(branch.bc.potionCount == 4);
        checkRng(branch.bc.potionRng, rolled.counter, rolled.seed0, rolled.seed1);
        if (freed == 2) {
            assert(p[0] == P::REGEN_POTION && p[1] == P::FLEX_POTION && p[2] == P::FLEX_POTION && p[3] == P::SPEED_POTION);
        } else {
            assert(p[0] == P::GHOST_IN_A_JAR && p[1] == P::REGEN_POTION && p[2] == P::FLEX_POTION);
            assert(p[3] == (freed ? P::FLEX_POTION : P::BLOCK_POTION));
        }
    }
}

static void skill(int handSize) {
    Env e;
    e.reset(497, 20, true, CharacterClass::SILENT);
    assert(e.step(84) && e.gc.hasRelic(RelicId::SACRED_BARK));
    e.gc.obtainPotion(P::SKILL_POTION);
    assert(e.step(81));
    e.bc.cardRandomRng = Random(497 + 2); // silent-e7-bark-skillpotion, floor 2, counter 0
    assert(e.step(50));
    assert(e.bc.cardSelectInfo.discovery_Cards()[0] == CardId::DODGE_AND_ROLL);
    auto &cards = e.bc.cards;
    for (int i = cards.cardsInHand; i < handSize; ++i) cards.createTempCardInHand(CardId::DEFEND_GREEN);
    cards.createTempCardInDiscard(CardId::STRIKE_GREEN);
    assert(cards.cardsInHand == handSize && cards.discardPile.size() == 1);
    const auto before = cards;
    assert(e.step(ACT_CHOOSE));
    assert(cards.cardsInHand == 10 && cards.discardPile.size() == (handSize == 9 ? 2 : 3));
    for (int i = 0; i < handSize; ++i) assert(cards.hand[i].uniqueId == before.hand[i].uniqueId);
    assert(cards.discardPile[0].uniqueId == before.discardPile[0].uniqueId);
    const auto &first = handSize == 9 ? cards.hand[9] : cards.discardPile[1];
    const auto &second = cards.discardPile.back();
    assert(first.uniqueId != second.uniqueId);
    for (auto c : {first, second}) {
        assert(c.uniqueId >= before.nextUniqueCardId && c.getId() == CardId::DODGE_AND_ROLL);
        assert(!c.upgraded && c.cost == 1 && c.costForTurn == 0);
    }
}

static void clawPreview() {
    Env e;
    e.reset(32, 20, true, CharacterClass::DEFECT);
    e.bc.init(e.gc, MonsterEncounter::TWO_FUNGI_BEASTS);
    e.inBattle = true;
    e.bc.player.setStatusValueNoChecks<PS::STRENGTH>(2);
    e.bc.monsters.arr[0].addDebuff<MS::VULNERABLE>(1, false);

    CardInstance first(CardId::CLAW), second(CardId::CLAW), other(CardId::STRIKE_BLUE);
    first.specialData = 0;
    second.specialData = 4;
    const int firstIndex = e.bc.cards.cardsInHand;
    e.bc.cards.createTempCardInHand(first);
    e.bc.cards.createTempCardInHand(other);
    e.bc.cards.createTempCardInHand(second);

    std::array<std::uint8_t, N_ACTIONS> maskBefore, maskAfter;
    std::array<float, LEGACY_OBS_SIZE> obsBefore, obsAfter;
    e.mask(maskBefore.data());
    e.observe(obsBefore.data());
    const auto cardRandom = e.bc.cardRandomRng;
    const auto misc = e.bc.miscRng;
    const auto stepCount = e.steps;
    const auto previews = e.clawPreviews();
    assert(previews.size() == 2);
    assert(previews[0].hand_index == firstIndex && previews[1].hand_index == firstIndex + 2);
    assert(previews[0].base_damage == 3 && previews[1].base_damage == 7);
    assert(previews[0].card_damage == 5 && previews[1].card_damage == 9);
    assert(previews[0].target_present[0] && previews[1].target_present[0]);
    assert(previews[0].damage_by_target[0] == 7);
    assert(previews[1].damage_by_target[0] == 13);
    assert(previews[0].target_present[1] && previews[1].target_present[1]);
    assert(previews[0].damage_by_target[1] == 5 && previews[1].damage_by_target[1] == 9);
    for (int i = 2; i < 5; ++i) {
        assert(!previews[0].target_present[i] && previews[0].damage_by_target[i] == 0);
        assert(!previews[1].target_present[i] && previews[1].damage_by_target[i] == 0);
    }
    const auto repeated = e.clawPreviews();
    assert(repeated.size() == previews.size());
    assert(repeated[0].base_damage == previews[0].base_damage && repeated[0].card_damage == previews[0].card_damage);
    assert(repeated[1].base_damage == previews[1].base_damage && repeated[1].card_damage == previews[1].card_damage);
    assert(repeated[0].damage_by_target == previews[0].damage_by_target);
    assert(repeated[1].damage_by_target == previews[1].damage_by_target);
    const auto inputState = e.bc.inputState;
    e.bc.inputState = InputState::EXECUTING_ACTIONS;
    assert(e.clawPreviews().empty());
    e.bc.inputState = inputState;
    checkRng(e.bc.cardRandomRng, cardRandom.counter, cardRandom.seed0, cardRandom.seed1);
    checkRng(e.bc.miscRng, misc.counter, misc.seed0, misc.seed1);
    assert(e.steps == stepCount);
    e.mask(maskAfter.data());
    e.observe(obsAfter.data());
    assert(maskBefore == maskAfter && obsBefore == obsAfter);

    const int hp0 = e.bc.monsters.arr[0].curHp;
    const int hp1 = e.bc.monsters.arr[1].curHp;
    assert(e.step(ACT_PLAY + 5 * previews[1].hand_index + 1));
    assert(e.bc.monsters.arr[0].curHp == hp0 && e.bc.monsters.arr[1].curHp == hp1 - 9);
    const auto remaining = e.clawPreviews();
    assert(remaining.size() == 1 && remaining[0].hand_index == firstIndex);
    assert(remaining[0].base_damage == 5 && remaining[0].card_damage == 7);
}

static void geneticPreview() {
    Env e;
    e.reset(78, 20, true, CharacterClass::DEFECT);
    assert(e.geneticPreviews().empty());
    e.bc.init(e.gc, MonsterEncounter::JAW_WORM);
    e.inBattle = true;
    auto &cards = e.bc.cards;
    const int first = cards.cardsInHand;
    CardInstance card(CardId::GENETIC_ALGORITHM, true);
    cards.createTempCardInHand(card);
    cards.createTempCardInHand(CardId::STRIKE_BLUE);
    card.specialData = 7;
    cards.createTempCardInHand(card);
    e.bc.player.buff<PS::DEXTERITY>(2);
    e.bc.player.debuff<PS::FRAIL>(1);
    std::array<float, LEGACY_OBS_SIZE> obs0, obs1;
    std::array<std::uint8_t, N_ACTIONS> mask0, mask1;
    e.observe(obs0.data());
    e.mask(mask0.data());
    const auto cardRng = e.bc.cardRandomRng, miscRng = e.bc.miscRng;
    const auto steps = e.steps;
    const auto rows = e.geneticPreviews();
    assert(rows.size() == 2 && rows[0].hand_index == first && rows[1].hand_index == first + 2);
    assert(rows[0].base_block == 1 && rows[0].card_block == 2);
    assert(rows[1].base_block == 7 && rows[1].card_block == 6);
    const auto again = e.geneticPreviews();
    assert(again.size() == rows.size());
    for (size_t i = 0; i < rows.size(); ++i) {
        assert(again[i].hand_index == rows[i].hand_index && again[i].base_block == rows[i].base_block
               && again[i].card_block == rows[i].card_block);
    }
    e.observe(obs1.data());
    e.mask(mask1.data());
    assert(obs0 == obs1 && mask0 == mask1 && e.steps == steps);
    checkRng(e.bc.cardRandomRng, cardRng.counter, cardRng.seed0, cardRng.seed1);
    checkRng(e.bc.miscRng, miscRng.counter, miscRng.seed0, miscRng.seed1);
    const int before = e.bc.player.block;
    assert(e.step(ACT_PLAY + 5 * rows[1].hand_index));
    assert(e.bc.player.block == before + 6);
    assert(cards.exhaustPile.back().id == CardId::GENETIC_ALGORITHM && cards.exhaustPile.back().specialData == 10);
    const auto remaining = e.geneticPreviews();
    assert(remaining.size() == 1 && remaining[0].hand_index == first && remaining[0].base_block == 1);

    // A real deck copy (unlike the temporary copies above) keeps its growth next combat.
    e.gc.deck = Deck{};
    e.gc.deck.obtainRaw(CardId::GENETIC_ALGORITHM);
    e.gc.deck.obtainRaw(CardId::STRIKE_BLUE);
    e.bc = BattleContext();
    e.bc.init(e.gc, MonsterEncounter::JAW_WORM);
    const auto fresh = e.geneticPreviews().at(0);
    assert(fresh.base_block == 1);
    assert(e.step(ACT_PLAY + 5 * fresh.hand_index));
    assert(e.bc.player.block == 1);
    assert(e.bc.cards.exhaustPile.size() == 1 && e.bc.cards.exhaustPile.back().specialData == 3);
    PolicyFrame grown;
    e.observePolicy(grown);
    assert(grown.row(DECK)[13]==3 && e.gc.deck.cards[0].misc==1);
    e.bc.updateCardsOnExit(e.gc.deck);
    assert(e.gc.deck.cards[0].misc == 3);
    e.bc = BattleContext();
    e.bc.init(e.gc, MonsterEncounter::JAW_WORM);
    const auto next = e.geneticPreviews();
    assert(next.size() == 1 && next[0].base_block == 3 && next[0].card_block == 3);
}

static void ritualDaggerPreview() {
    Env e;
    e.reset(32, 20, true, CharacterClass::IRONCLAD);
    e.bc.init(e.gc, MonsterEncounter::TWO_LOUSE);
    e.inBattle = true;
    e.bc.player.setStatusValueNoChecks<PS::STRENGTH>(2);
    e.bc.player.debuff<PS::FRAIL>(1);

    CardInstance first(CardId::RITUAL_DAGGER), other(CardId::STRIKE_RED), second(CardId::RITUAL_DAGGER, true);
    const int firstIndex = e.bc.cards.cardsInHand;
    e.bc.cards.createTempCardInHand(first);
    e.bc.cards.createTempCardInHand(other);
    e.bc.cards.createTempCardInHand(second);

    std::array<std::uint8_t, N_ACTIONS> maskBefore, maskAfter;
    std::array<float, LEGACY_OBS_SIZE> obsBefore, obsAfter;
    e.mask(maskBefore.data());
    e.observe(obsBefore.data());
    const auto ai = e.bc.aiRng, cardRandom = e.bc.cardRandomRng, misc = e.bc.miscRng;
    const auto monsterHp = e.bc.monsterHpRng, potion = e.bc.potionRng, shuffle = e.bc.shuffleRng;
    const auto stepCount = e.steps;
    const auto previews = e.ritualDaggerPreviews();
    assert(previews.size() == 2);
    assert(previews[0].hand_index == firstIndex && previews[1].hand_index == firstIndex + 2);
    assert(previews[0].base_damage == 15 && previews[0].card_damage == 17);
    assert(previews[1].base_damage == 15 && previews[1].card_damage == 17);
    const auto repeated = e.ritualDaggerPreviews();
    assert(repeated.size() == 2);
    for (int i = 0; i < 2; ++i) {
        assert(repeated[i].hand_index == previews[i].hand_index);
        assert(repeated[i].base_damage == previews[i].base_damage);
        assert(repeated[i].card_damage == previews[i].card_damage);
    }
    const auto inputState = e.bc.inputState;
    e.bc.inputState = InputState::EXECUTING_ACTIONS;
    assert(e.ritualDaggerPreviews().empty());
    e.bc.inputState = inputState;
    checkRng(e.bc.aiRng, ai.counter, ai.seed0, ai.seed1);
    checkRng(e.bc.cardRandomRng, cardRandom.counter, cardRandom.seed0, cardRandom.seed1);
    checkRng(e.bc.miscRng, misc.counter, misc.seed0, misc.seed1);
    checkRng(e.bc.monsterHpRng, monsterHp.counter, monsterHp.seed0, monsterHp.seed1);
    checkRng(e.bc.potionRng, potion.counter, potion.seed0, potion.seed1);
    checkRng(e.bc.shuffleRng, shuffle.counter, shuffle.seed0, shuffle.seed1);
    assert(e.steps == stepCount);
    e.mask(maskAfter.data());
    e.observe(obsAfter.data());
    assert(maskBefore == maskAfter && obsBefore == obsAfter);

    for (bool upgraded : {false, true}) {
        Env p;
        p.reset(32, 20, true, CharacterClass::IRONCLAD);
        p.bc.init(p.gc, MonsterEncounter::TWO_LOUSE);
        p.inBattle = true;
        CardInstance dagger(CardId::RITUAL_DAGGER, upgraded);
        const int handIndex = p.bc.cards.cardsInHand;
        const auto uniqueId = static_cast<int>(p.bc.cards.nextUniqueCardId);
        const int before = dagger.specialData;
        p.bc.cards.createTempCardInHand(dagger);
        auto &target = p.bc.monsters.arr[0];
        target.curHp = 10;
        assert(!target.hasStatus<MS::MINION>());
        assert(p.step(ACT_PLAY + 5 * handIndex));
        assert(!target.isAlive());
        const CardInstance *played = nullptr;
        for (const auto &c : p.bc.cards.discardPile) if (c.uniqueId == uniqueId) played = &c;
        for (const auto &c : p.bc.cards.exhaustPile) if (c.uniqueId == uniqueId) played = &c;
        for (int i = 0; i < p.bc.cards.cardsInHand; ++i) {
            if (p.bc.cards.hand[i].uniqueId == uniqueId) played = &p.bc.cards.hand[i];
        }
        assert(played != nullptr && played->id == CardId::RITUAL_DAGGER);
        assert(played->specialData == before + (upgraded ? 5 : 3));
    }
}

static void glassKnifePreview() {
    Env e;
    e.reset(32, 20, true, CharacterClass::SILENT);
    e.bc.init(e.gc, MonsterEncounter::JAW_WORM);
    e.inBattle = true;
    e.bc.player.setStatusValueNoChecks<PS::STRENGTH>(2);
    e.bc.player.debuff<PS::FRAIL>(1);

    CardInstance first(CardId::GLASS_KNIFE), other(CardId::STRIKE_GREEN);
    CardInstance third(CardId::GLASS_KNIFE, true);
    first.specialData = 0;
    third.specialData = 8;
    const int firstIndex = e.bc.cards.cardsInHand;
    e.bc.cards.createTempCardInHand(first);
    e.bc.cards.createTempCardInHand(other);
    e.bc.cards.createTempCardInHand(third);

    std::array<std::uint8_t, N_ACTIONS> maskBefore, maskAfter;
    std::array<float, LEGACY_OBS_SIZE> obsBefore, obsAfter;
    e.mask(maskBefore.data());
    e.observe(obsBefore.data());
    const auto ai = e.bc.aiRng, cardRandom = e.bc.cardRandomRng, misc = e.bc.miscRng;
    const auto monsterHp = e.bc.monsterHpRng, potion = e.bc.potionRng, shuffle = e.bc.shuffleRng;
    const auto stepCount = e.steps;
    const auto previews = e.glassKnifePreviews();
    assert(previews.size() == 2);
    assert(previews[0].hand_index == firstIndex && previews[1].hand_index == firstIndex + 2);
    assert(previews[0].base_damage == 8 && previews[0].card_damage == 10);
    assert(previews[1].base_damage == 4 && previews[1].card_damage == 6);
    const auto repeated = e.glassKnifePreviews();
    assert(repeated.size() == 2);
    for (int i = 0; i < 2; ++i) {
        assert(repeated[i].hand_index == previews[i].hand_index);
        assert(repeated[i].base_damage == previews[i].base_damage);
        assert(repeated[i].card_damage == previews[i].card_damage);
    }
    const auto inputState = e.bc.inputState;
    e.bc.inputState = InputState::EXECUTING_ACTIONS;
    assert(e.glassKnifePreviews().empty());
    e.bc.inputState = inputState;
    checkRng(e.bc.aiRng, ai.counter, ai.seed0, ai.seed1);
    checkRng(e.bc.cardRandomRng, cardRandom.counter, cardRandom.seed0, cardRandom.seed1);
    checkRng(e.bc.miscRng, misc.counter, misc.seed0, misc.seed1);
    checkRng(e.bc.monsterHpRng, monsterHp.counter, monsterHp.seed0, monsterHp.seed1);
    checkRng(e.bc.potionRng, potion.counter, potion.seed0, potion.seed1);
    checkRng(e.bc.shuffleRng, shuffle.counter, shuffle.seed0, shuffle.seed1);
    assert(e.steps == stepCount);
    e.mask(maskAfter.data());
    e.observe(obsAfter.data());
    assert(maskBefore == maskAfter && obsBefore == obsAfter);

    Env p;
    p.reset(32, 20, true, CharacterClass::SILENT);
    p.bc.init(p.gc, MonsterEncounter::JAW_WORM);
    p.inBattle = true;
    p.bc.player.setStatusValueNoChecks<PS::STRENGTH>(2);
    CardInstance knife(CardId::GLASS_KNIFE);
    knife.specialData = 0;
    const int handIndex = p.bc.cards.cardsInHand;
    const auto uniqueId = static_cast<int>(p.bc.cards.nextUniqueCardId);
    p.bc.cards.createTempCardInHand(knife);
    auto &target = p.bc.monsters.arr[0];
    target.curHp = 100;
    const int hpBefore = target.curHp;
    assert(p.step(ACT_PLAY + 5 * handIndex));
    const int damage = 10;
    assert(target.curHp == hpBefore - 2 * damage);
    int discardIdx = -1;
    for (int i = 0; i < static_cast<int>(p.bc.cards.discardPile.size()); ++i) {
        if (p.bc.cards.discardPile[i].uniqueId == uniqueId) discardIdx = i;
    }
    assert(discardIdx >= 0);
    const CardInstance played = p.bc.cards.discardPile[discardIdx];
    assert(played.id == CardId::GLASS_KNIFE && played.specialData == 2);
    p.bc.cards.removeFromDiscard(discardIdx);
    p.bc.cards.moveToHand(played);
    const auto afterRows = p.glassKnifePreviews();
    assert(afterRows.size() == 1 && afterRows[0].hand_index == p.bc.cards.cardsInHand - 1);
    assert(afterRows[0].base_damage == 6 && afterRows[0].card_damage == 8);
}

static void shiningLight() {
    Env e;
    e.reset(32, 20, true, CharacterClass::DEFECT);
    auto &g = e.gc;
    g.curEvent = Event::SHINING_LIGHT;
    g.curRoom = Room::EVENT;
    auto check = [&](int hp, bool enabled) {
        const auto rng = g.miscRng;
        const auto cards = g.deck.cards;
        std::array<std::uint8_t, N_ACTIONS> before, after;
        e.mask(before.data());
        const auto [enter, leave] = e.shiningLightChoices();
        assert(enter.option == std::string_view("enter") && enter.enabled == enabled);
        assert(enter.action == (enabled ? 81 : -1));
        if (enabled) assert(enter.lose_hp == hp && enter.upgrade_random_count == 2);
        else assert(!enter.lose_hp && !enter.upgrade_random_count);
        assert(leave.option == std::string_view("leave") && leave.enabled && leave.action == 82);
        assert(!leave.lose_hp && !leave.upgrade_random_count);
        e.mask(after.data());
        assert(before == after && after[81] == enabled && after[82]);
        checkRng(g.miscRng, rng.counter, rng.seed0, rng.seed1);
        assert(std::equal(cards.begin(), cards.end(), g.deck.cards.begin(), g.deck.cards.end()));
    };
    for (auto [maxHp, cost] : {std::pair{71, 21}, {74, 22}, {75, 23}}) {
        g.maxHp = maxHp;
        g.setupEvent();
        check(cost, true);
        check(cost, true);
        g.miscRng.randomLong();
        check(cost, true);
    }
    auto leave=e;
    leave.gc.regainControlAction=[](GameContext &g){g.screenState=ScreenState::MAP_SCREEN;};
    leave.gc.obtainPotion(P::BLOCK_POTION);
    assert(leave.stepPolicy(leave.decisionId,1)); // discard precedes the two event choices
    PolicyFrame f;
    leave.observePolicy(f);
    assert(policyPage(leave)==Page::EVENT && f.row(ACTIONS,0)[1]==int(Verb::DISCARD));
    assert(f.row(ACTIONS,1)[1]==int(Verb::SELECT) && !f.mask[2]);
    assert(leave.stepPolicy(leave.decisionId,0) && policyPage(leave)==Page::EVENT);
    assert(leave.stepPolicy(leave.decisionId,0) && policyPage(leave)==Page::MAP);
    for (int idx : g.deck.getUpgradeableCardIdxs()) {
        if (g.deck.getUpgradeableCount() == 1) check(23, true); // Text still promises two upgrades.
        g.deck.upgrade(idx);
    }
    g.setupEvent();
    check(0, false);
}

static void policyBoundary() {
    PolicyFrame a, b;
    for (int t = RUN; t <= ACTIONS; ++t) {
        auto id = static_cast<Table>(t);
        int n = layout(id).rows;
        assert(a.row(id,n-1));
        try { a.row(id,n); assert(false); } catch (const std::length_error &) {}
    }
    Env e;
    e.reset(1,20);
    auto bell=e;
    bell.gc.screenState=ScreenState::CALLING_BELL_CONFIRM;
    bell.observePolicy(a);
    assert(a.row(RUN)[20]==1 && !a.row(CHOICES)[5]);
    auto victory=e;
    auto &v=victory.gc;
    v.act=3; v.floorNum=51; v.curRoom=Room::BOSS;
    v.redKey=v.blueKey=v.greenKey=true;
    v.boss=MonsterEncounter::DONU_AND_DECA;
    v.info.encounter=MonsterEncounter::AWAKENED_ONE;
    v.screenState=ScreenState::BOSS_INTERMISSION;
    v.regainControlAction=[](GameContext &gc){ gc.enterAct3VictoryRoom(); };
    assert(victory.stepPolicy(victory.decisionId,0));
    for (int i=0;i<4;++i) {
        assert(v.act==3 && v.floorNum==52 && policyPage(victory)==Page::EVENT);
        assert(victory.stepPolicy(victory.decisionId,0));
    }
    assert(v.act==4 && policyPage(victory)==Page::MAP);
    victory.observePolicy(a);
    assert(a.row(MAP,2)[4]==8 && !a.row(MAP,3)[0]);
    e.gc.act=2;
    e.gc.curRoom=Room::BOSS_TREASURE;
    e.gc.screenState=ScreenState::MAP_SCREEN;
    e.observePolicy(a);
    assert(a.row(RUN)[6]==int(Room::NONE));
    e.gc.act=3;
    e.observePolicy(a);
    assert(a.row(RUN)[6]==int(Room::BOSS_TREASURE));
    e.gc.obtainKey(Key::EMERALD_KEY);
    e.observePolicy(a);
    assert(a.row(RUN)[17]==-1 && a.row(RUN)[18]==-1);
    e.gc.curMapNodeY=2;
    e.gc.curRoom=Room::EVENT;
    e.gc.curEvent=Event::UPGRADE_SHRINE;
    e.gc.openCardSelectScreen(CardSelectScreenType::UPGRADE,1);
    assert(e.gc.hasCardPreview());
    for (auto event:{Event::THE_SSSSSERPENT,Event::AUGMENTER,Event::VAMPIRES,Event::MATCH_AND_KEEP,Event::MASKED_BANDITS,
                     Event::FALLING,Event::THE_NEST}) {
        e.reset(1,20);
        auto &g=e.gc;
        g.curEvent=event; g.curRoom=Room::EVENT;
        g.regainControlAction=[](GameContext &g){g.screenState=ScreenState::MAP_SCREEN;};
        g.setupEvent();
        if (event==Event::FALLING) {
            e.observePolicy(a);
            assert(!a.row(CHOICES,1)[5] && a.row(CHOICES,2)[5]);
        }
        int gold=g.gold;
        assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::EVENT);
        if (event==Event::MATCH_AND_KEEP) {
            e.observePolicy(a);
            assert(a.row(CHOICES)[6] && !a.row(CHOICES)[10]);
            auto &cards=g.info.toSelectCards;
            assert(a.row(CHOICES)[7]==int(cards[0].card.id) && !a.row(CHOICES,1)[7]);
            cards[1].card=Card(cards[1].card.id==CardId::CLUMSY ? CardId::BASH : CardId::CLUMSY);
            e.observePolicy(b);
            assert(a.values==b.values && a.mask==b.mask);
            continue;
        }
        if (event==Event::MASKED_BANDITS) {
            assert(!g.gold);
            for (int i=0;i<2;++i) assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::EVENT);
        }
        if (event==Event::THE_SSSSSERPENT) {
            assert(g.gold==gold && e.stepPolicy(e.decisionId,0) && g.gold>gold);
        }
        assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::MAP);
    }
    for (auto event:{Event::FACE_TRADER,Event::MYSTERIOUS_SPHERE}) {
        e.reset(1,20);
        auto &g=e.gc;
        g.curEvent=event; g.curRoom=Room::EVENT;
        g.regainControlAction=[](GameContext &g){g.screenState=ScreenState::MAP_SCREEN;};
        g.setupEvent();
        if (event==Event::FACE_TRADER) {
            assert(e.stepPolicy(e.decisionId,2) && policyPage(e)==Page::EVENT);
            assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::MAP);
        } else {
            assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::EVENT && !e.inBattle);
            e.observePolicy(a);
            assert(a.row(CHOICES)[5] && !a.row(CHOICES,1)[0]);
            assert(e.stepPolicy(e.decisionId,0) && e.inBattle);
        }
    }
    e.reset(1,20);
    e.gc.screenState=ScreenState::BOSS_RELIC_REWARDS;
    e.gc.info.bossRelicTaken=false;
    e.gc.regainControlAction=[](GameContext &g){g.screenState=ScreenState::MAP_SCREEN;};
    e.gc.info.bossRelics[0]=RelicId::BLACK_STAR;
    e.observePolicy(a);
    e.gc.info.bossRelics[0]=RelicId::SACRED_BARK;
    e.observePolicy(b);
    assert(a.values==b.values && a.mask==b.mask && policyPage(e)==Page::CHEST);
    assert(a.row(CHOICES)[1]==int(ChoiceKind::OPEN_CHEST));
    assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::BOSS_REWARD);
    e.observePolicy(a);
    assert(a.row(CHOICES)[7]==int(RelicId::SACRED_BARK));
    assert(a.row(ACTIONS,3)[1]==int(Verb::SKIP));
    const auto beforeSkip=e.decisionId;
    assert(e.stepPolicy(beforeSkip,3) && e.decisionId==beforeSkip+1 && policyPage(e)==Page::CHEST);
    e.observePolicy(b);
    assert(b.row(CHOICES)[1]==int(ChoiceKind::OPEN_CHEST) && b.row(ACTIONS,1)[1]==int(Verb::PROCEED));
    assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::BOSS_REWARD);
    e.observePolicy(b);
    assert(a.values==b.values && a.mask==b.mask);
    assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::CHEST);
    e.observePolicy(a);
    assert(!a.row(CHOICES)[0] && a.row(ACTIONS)[1]==int(Verb::PROCEED));
    assert(e.stepPolicy(e.decisionId,0) && policyPage(e)==Page::MAP);
    e.reset(1,20);
    e.gc.curEvent=Event::NEOW;
    e.gc.openCardSelectScreen(CardSelectScreenType::REMOVE,1);
    const int size=e.gc.deck.size();
    assert(e.stepPolicy(e.decisionId,0) && e.gc.info.previewCardIdx==0 && e.gc.deck.size()==size);
    assert(e.stepPolicy(e.decisionId,1) && e.gc.info.previewCardIdx==-1 && e.gc.deck.size()==size);
    e.reset(1,20);
    e.gc.screenState=ScreenState::EVENT_SCREEN;
    e.gc.curEvent=Event::THE_CLERIC;
    e.gc.info.hpAmount0=18;
    e.gc.gold=74;
    e.observePolicy(a);
    assert(a.row(CHOICES)[9]==35 && a.row(CHOICES)[10]==18);
    assert(a.row(CHOICES,1)[9]==75 && !a.row(CHOICES,1)[5] && a.row(ACTIONS,1)[3]==2);
    e.gc.gold=75;
    e.observePolicy(a);
    assert(a.row(CHOICES,1)[5] && a.row(ACTIONS,1)[3]==1);
    e.gc.curEvent=Event::GOLDEN_SHRINE;
    e.observePolicy(a);
    assert(a.row(CHOICES)[10]==50 && a.row(CHOICES,1)[10]==275 && a.row(CHOICES,2)[10]==0);
    e.gc.curEvent=Event::SCRAP_OOZE;
    e.gc.info.eventData=2;
    e.observePolicy(a);
    assert(a.row(CHOICES)[12]==7 && a.row(CHOICES)[10]==45);
    e.gc.curEvent=Event::CURSED_TOME;
    e.gc.info.eventData=4;
    e.observePolicy(a);
    assert(a.row(CHOICES)[12]==15 && a.row(CHOICES,1)[12]==3 && a.row(CHOICES)[7]==0);
    e.gc.curEvent=Event::THE_WOMAN_IN_BLUE;
    e.gc.info.hpAmount0=4;
    e.observePolicy(a);
    assert(a.row(CHOICES,2)[9]==40 && a.row(CHOICES,2)[10]==3 && a.row(CHOICES,3)[12]==4);
    e.gc.curEvent=Event::WING_STATUE;
    e.observePolicy(a);
    assert(a.row(CHOICES)[12]==7 && a.row(CHOICES,1)[10]==10);
    assert(a.row(CHOICES,1)[0] && !a.row(CHOICES,1)[5]);
    assert(a.row(CHOICES,2)[7]==2 && a.row(ACTIONS,1)[3]==2);
    e.gc.deck.obtainRaw(CardId::BLUDGEON);
    e.observePolicy(a);
    assert(a.row(CHOICES,1)[5] && a.row(CHOICES,1)[10]==50 && a.row(CHOICES,1)[11]==80);
    e.gc.curEvent=Event::MINDBLOOM;
    e.gc.floorNum=40;
    e.observePolicy(a);
    assert(a.row(CHOICES,2)[10]==999 && a.row(CHOICES,2)[11]==2);
    e.gc.floorNum=41;
    e.observePolicy(a);
    assert(!a.row(CHOICES,2)[10] && !a.row(CHOICES,2)[11] && a.execution[2]==ACT_CHOOSE+3);
    e.gc.curEvent=Event::VAMPIRES;
    e.gc.obtainRelic(RelicId::BLOOD_VIAL);
    e.observePolicy(a);
    assert(a.row(CHOICES,1)[10]==5 && !a.row(CHOICES,1)[11]);
    e.gc.curEvent=Event::FORGOTTEN_ALTAR;
    e.observePolicy(a);
    assert(!a.row(CHOICES)[5] && a.row(CHOICES,2)[5] && a.execution[0]==ACT_CHOOSE+1);
    e.gc.curEvent=Event::WE_MEET_AGAIN;
    e.gc.info.potionIdx=0; e.gc.info.gold=-1; e.gc.info.cardIdx=1;
    e.observePolicy(a);
    assert(!a.row(CHOICES,1)[5] && a.row(CHOICES,3)[5] && a.execution[1]==ACT_CHOOSE+2);
    e.gc.info.gold=63;
    e.observePolicy(a);
    assert(a.row(CHOICES,1)[5] && a.row(CHOICES,1)[9]==63 && !a.row(CHOICES,1)[10]);
    e.gc.curEvent=Event::TOMB_OF_LORD_RED_MASK;
    e.gc.curRoom=Room::EVENT;
    e.gc.regainControlAction=[](GameContext &g){g.screenState=ScreenState::MAP_SCREEN;};
    e.observePolicy(a);
    assert(!a.row(CHOICES)[5] && a.row(CHOICES,1)[5] && a.execution[0]==ACT_CHOOSE+1);
    assert(e.stepPolicy(e.decisionId,0) && !e.gc.gold && policyPage(e)==Page::EVENT);
    e.roomPrompts=0;
    e.gc.screenState=ScreenState::EVENT_SCREEN;
    e.gc.gold=70;
    e.observePolicy(a);
    assert(a.row(CHOICES)[10]==222 && !a.row(CHOICES,1)[9] && !a.row(CHOICES,2)[0]);
    assert(a.row(CHOICES,1)[7]==1 && a.execution[1]==ACT_CHOOSE+2);
    e.reset(1,20);
    e.gc.screenState=ScreenState::EVENT_SCREEN;
    e.gc.curEvent=Event::BONFIRE_SPIRITS;
    e.gc.info.phase=1;
    e.observePolicy(a);
    assert(a.row(CHOICES,0)[7]==0 && a.execution[0]==ACT_CHOOSE+1);
    e.gc.screenState = ScreenState::REWARDS;
    e.gc.info.rewardsContainer = Rewards(CardReward{Card(CardId::CLAW)});
    e.observePolicy(a);
    auto other = e;
    other.gc.info.rewardsContainer.cardRewards[0].push_back(Card(CardId::ZAP));
    other.observePolicy(b);
    assert(a.values == b.values && a.mask == b.mask);
    auto before = a.values;
    assert(e.stepPolicy(e.decisionId,0) && other.stepPolicy(other.decisionId,0));
    e.observePolicy(a); other.observePolicy(b);
    assert(a.values != b.values);
    assert(e.stepPolicy(e.decisionId,1));
    e.observePolicy(a);
    assert(a.values == before);
    assert(e.stepPolicy(e.decisionId,0));
    assert(e.stepPolicy(e.decisionId,0));
    e.gc.info.rewardsContainer=Rewards(CardReward{Card(CardId::CLAW)});
    e.gc.info.rewardsContainer.addGold(12);
    e.gc.info.rewardsContainer.addGold(23);
    e.gc.info.rewardsContainer.addRelic(RelicId::BAG_OF_PREPARATION);
    e.observePolicy(a);
    assert(a.row(CHOICES,2)[1]==int(ChoiceKind::RELIC));
    const int gold=e.gc.gold;
    assert(e.stepPolicy(e.decisionId,1) && e.gc.gold==gold+23);
}

static void policyCombat() {
    Env e;
    neowPotions(e);
    assert(e.step(81));
    PolicyFrame a,b;
    e.observePolicy(a);
    auto dynamic=e;
    dynamic.bc.player.frostChanneledThisCombat=4;
    dynamic.bc.player.block=7;
    auto preview=[&](CardId id, int base) {
        CardInstance card(id,true);
        float offered[15]{}, held[15]{};
        encodePolicyCard(offered,card);
        encodePolicyCard(held,card,&dynamic.bc);
        assert(offered[9] && offered[10]==0 && offered[11]==0);
        assert(held[9] && held[10]==base && held[11]==base);
    };
    preview(CardId::BLIZZARD,12);
    preview(CardId::BODY_SLAM,7);
    preview(CardId::MIND_BLAST,dynamic.bc.cards.drawPile.size());
    dynamic.bc.cards.discardPile.push_back(CardInstance(CardId::DEFEND_BLUE,false));
    for (bool upgraded : {false,true}) {
        float stack[15]{}, held[15]{};
        CardInstance card(CardId::STACK,upgraded);
        encodePolicyCard(stack,card);
        encodePolicyCard(held,card,&dynamic.bc);
        assert(stack[12] && stack[13]==(upgraded ? 3 : 0) && stack[14]==stack[13]);
        assert(held[12] && held[13]==stack[13]+dynamic.bc.cards.discardPile.size());
        float escape[15]{};
        encodePolicyCard(escape,CardInstance(CardId::ESCAPE_PLAN,upgraded));
        assert(escape[12] && escape[13]==(upgraded ? 5 : 3) && escape[14]==escape[13]);
    }
    auto discounted=e;
    auto &pile=discounted.bc.cards.discardPile;
    pile.push_back(CardInstance(CardId::BULLSEYE,false));
    pile.back().costForTurn=0;
    discounted.observePolicy(b);
    assert(b.row(DISCARD)[4]==0 && b.execution[0]<ACT_POTION);
    assert(discounted.stepPolicy(discounted.decisionId,0));
    discounted.observePolicy(b);
    assert(b.row(DISCARD)[4]==1);
    auto summons=e;
    auto &group=summons.bc.monsters;
    for (int i=0;i<6;++i) {
        group.arr[0].id=MonsterId::TORCH_HEAD;
        group.arr[0].maxHp=40+i;
        group.arr[0].curHp=0;
        group.gameListSpawn(0,-470);
    }
    group.arr[0].curHp=group.arr[0].maxHp=46;
    summons.observePolicy(b);
    assert(b.row(MONSTERS)[3]==46 && b.row(MONSTERS,1)[1]==int(MonsterId::TORCH_HEAD));
    assert(b.row(MONSTERS,1)[3]==45 && b.row(MONSTERS,1)[5] && !b.row(MONSTERS,1)[7]);
    assert(b.row(MONSTERS,6)[3]==40);
    for (int i=0;i<b.mask.size() && b.mask[i];++i) {
        auto row=b.row(ACTIONS,i);
        if (row[4]==MONSTERS) assert(b.row(MONSTERS,int(row[5]))[7]);
    }
    while (group.gameCount<MonsterGroup::MAX_GAME_LIST) group.gameListSpawn(0,-470);
    summons.observePolicy(b);
    try { group.gameListSpawn(0,-470); assert(false); } catch (const std::length_error &) {}
    summons.observePolicy(a);
    assert(a.values==b.values && a.mask==b.mask);
    e.observePolicy(a);
    auto boss=e;
    boss.gc.curRoom=Room::BOSS;
    boss.gc.boss=MonsterEncounter::DONU_AND_DECA;
    boss.gc.info.encounter=MonsterEncounter::AWAKENED_ONE;
    boss.observePolicy(b);
    assert(b.row(RUN)[13]==int(MonsterEncounter::AWAKENED_ONE));
    auto implant=e;
    implant.bc.monsters.arr[0].id=MonsterId::WRITHING_MASS;
    implant.bc.monsters.arr[0].miscInfo=true;
    implant.observePolicy(b);
    assert(b.row(RUN)[15]==e.gc.deck.size()+1 && b.row(DECK,e.gc.deck.size())[1]==int(CardId::PARASITE));
    assert(implant.gc.deck.size()==e.gc.deck.size());
    auto pick=e;
    pick.bc.inputState=InputState::CARD_SELECT;
    pick.bc.cardSelectInfo.cardSelectTask=CardSelectTask::WARCRY;
    pick.bc.cardSelectInfo.pickCount=99;
    pick.observePolicy(b);
    assert(b.row(RUN)[20]==10);
    pick.bc.cardSelectInfo.pickCount=1;
    assert(pick.step(ACT_CHOOSE) && pick.isValid(ACT_CHOOSE) && !pick.isValid(ACT_CHOOSE+1));
    const auto returned = pick.bc.cards.hand[0].uniqueId;
    assert(pick.step(ACT_CHOOSE) && pick.multiSel.empty() && !pick.isValid(ACT_CONFIRM));
    assert(pick.bc.cards.hand[pick.bc.cards.cardsInHand-1].uniqueId == returned);
    pick.bc.cardSelectInfo.cardSelectTask=CardSelectTask::DISCARD;
    pick.bc.cardSelectInfo.pickCount=2;
    const auto kept = pick.bc.cards.hand[2].uniqueId;
    assert(pick.step(ACT_CHOOSE) && pick.step(ACT_CHOOSE+2) && pick.step(ACT_CHOOSE));
    assert(pick.multiSel.size()==1 && pick.multiSel[0]==1 && pick.bc.cards.hand[1].uniqueId==kept);
    auto &cards = e.bc.cards;
    std::reverse(cards.drawPile.begin(),cards.drawPile.end());
    e.observePolicy(b);
    assert(a.values == b.values && a.mask == b.mask);
    ++cards.hand[0].costForTurn;
    e.observePolicy(b);
    assert(a.values != b.values);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const std::string_view name = argv[1];
    if (name == "policy") policyBoundary();
    else if (name == "policy_combat") policyCombat();
    else if (name == "sozu") sozu();
    else if (name == "belt") belt();
    else if (name == "nine") skill(9);
    else if (name == "ten") skill(10);
    else if (name == "shining_light") shiningLight();
    else if (name == "choice_overflow") choiceOverflow();
    else if (name == "claw") clawPreview();
    else if (name == "genetic") geneticPreview();
    else if (name == "ritual_dagger") ritualDaggerPreview();
    else if (name == "glass_knife") glassKnifePreview();
    else return 2;
}
