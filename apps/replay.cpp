#include <cstdint>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

#include "combat/BattleContext.h"
#include "constants/CardPools.h"
#include "constants/MonsterIds.h"
#include "constants/MonsterIntents.h"
#include "constants/MonsterMoves.h"
#include "env/PolicyFrame.h"
#include "game/GameContext.h"
#include "sim/search/Action.h"
#include "sim/search/GameAction.h"

using nlohmann::json;
using namespace sts;

namespace {

GameContext *gc = nullptr;
BattleContext bc;
bool inBattle = false;

// push / pop: a stack of saved (game, battle) states, so a caller can try a command and undo it.
env::Env policy;
std::uint64_t generation=0;
struct Saved {
    GameContext gc;
    BattleContext bc;
    bool inBattle;
    env::Env policy;
};
std::vector<Saved> saved;

json extra;   // reply fields beside "state" (op env)

json rng(const Random &r) {
    return {{"counter", r.counter}, {"s0", std::to_string(static_cast<std::int64_t>(r.seed0))},
            {"s1", std::to_string(static_cast<std::int64_t>(r.seed1))}};
}

json card(const Card &c) {
    return {{"id", getCardStringId(c.id)}, {"upgrades", c.upgraded ? 1 : 0}, {"misc", c.misc}};
}

json cardInst(const CardInstance &c) {
    return {{"id", getCardStringId(c.id)}, {"upgrades", c.upgraded ? 1 : 0}, {"cost", c.cost},
            {"cost_for_turn", c.costForTurn}, {"unique_id", c.uniqueId}, {"special", c.specialData},
            {"target", c.requiresTarget()}};
}

json potions(const Potion *p, int n) {
    json a = json::array();
    for (int i = 0; i < n; ++i) a.push_back(potionIds[static_cast<int>(p[i])]);
    return a;
}

json gameState() {
    json s;
    s["seed"] = std::to_string(static_cast<std::int64_t>(gc->seed));
    s["hp"] = gc->curHp;
    s["max_hp"] = gc->maxHp;
    s["hp_before_act_heal"] = gc->hpBeforeActHeal;
    s["gold"] = gc->gold;
    s["floor"] = gc->floorNum;
    s["tip_draws"] = gc->tipDraws;
    s["act"] = gc->act;
    s["ascension"] = gc->ascension;
    s["outcome"] = static_cast<int>(gc->outcome);
    s["screen"] = static_cast<int>(gc->screenState);
    s["cur_room"] = roomStrings[static_cast<int>(gc->curRoom)];
    s["cur_event"] = eventIdStrings[static_cast<int>(gc->curEvent)];
    s["map_x"] = gc->curMapNodeX;
    s["map_y"] = gc->curMapNodeY;
    s["keys"] = {gc->redKey, gc->greenKey, gc->blueKey};
    s["burning_elite"] = gc->map && gc->map->burningEliteX >= 0
                             ? json{gc->map->burningEliteX, gc->map->burningEliteY} : json(nullptr);
    json deck = json::array();
    if (inBattle && !bc.watcher.lessonUpgrades.empty()) {
        Deck d = gc->deck;
        watcher::exitBattle(bc, d);
        for (const auto &c : d.cards) deck.push_back(card(c));
    } else {
        for (const auto &c : gc->deck.cards) deck.push_back(card(c));
    }
    if (inBattle && bc.monsters.arr[0].id == MonsterId::WRITHING_MASS && bc.monsters.arr[0].miscInfo
            && !bc.player.hasRelic<RelicId::OMAMORI>()) {
        deck.push_back(card(Card(CardId::PARASITE)));
    }
    s["deck"] = deck;
    s["bottles"] = {gc->deck.bottleIdxs[0], gc->deck.bottleIdxs[1], gc->deck.bottleIdxs[2]};   // which card a Bottled relic holds
    json relics = json::array();
    for (const auto &r : gc->relics.relics) relics.push_back({{"id", relicIds[static_cast<int>(r.id)]}, {"data", r.data},
                                                                  {"counter", env::shownRelicCounter(r, inBattle, bc, *gc)}});
    s["relics"] = relics;
    s["potions"] = potions(gc->potions.data(), gc->potionCapacity);
    s["rng"] = {{"aiRng", rng(gc->aiRng)}, {"cardRandomRng", rng(gc->cardRandomRng)}, {"cardRng", rng(gc->cardRng)},
                {"eventRng", rng(gc->eventRng)}, {"mathUtilRng", rng(gc->mathUtilRng)},
                {"merchantRng", rng(gc->merchantRng)}, {"mapRng", rng(gc->map->rng)}, {"miscRng", rng(gc->miscRng)},
                {"monsterHpRng", rng(gc->monsterHpRng)}, {"monsterRng", rng(gc->monsterRng)},
                {"NeowEvent.rng", rng(gc->neowRng)}, {"potionRng", rng(gc->potionRng)}, {"relicRng", rng(gc->relicRng)},
                {"shuffleRng", rng(gc->shuffleRng)}, {"treasureRng", rng(gc->treasureRng)}};

    // Screen details, enough to translate CommunicationMod choices.
    const auto &in = gc->info;
    json info;
    switch (gc->screenState) {
        case ScreenState::EVENT_SCREEN: {
            info["valid_bits"] = search::GameAction::getValidEventSelectBits(*gc);
            if (gc->curEvent == Event::MATCH_AND_KEEP) {
                json down = json::array();   // face-down grid positions (unmatched)
                for (int i = 0; i < in.toSelectCards.size(); ++i)
                    if (in.toSelectCards[i].card.id != CardId::INVALID && in.toSelectCards[i].deckIdx != 0) down.push_back(i);
                info["match_down"] = down;
            }
            if (gc->curEvent == Event::NEOW) {
                json o = json::array();
                for (const auto &op : in.neowRewards)
                    o.push_back({Neow::bonusStrings[static_cast<int>(op.r)], Neow::drawbackStrings[static_cast<int>(op.d)]});
                info["neow"] = o;
            }
            info["phase"] = in.phase;
            info["event_data"] = in.eventData;
            break;
        }
        case ScreenState::REWARDS: {
            const auto &r = in.rewardsContainer;
            json gold = json::array(), cards = json::array(), rel = json::array(), pots = json::array();
            for (int i = 0; i < r.goldRewardCount; ++i) gold.push_back(r.gold[i]);
            for (int i = 0; i < r.cardRewardCount; ++i) {
                json cr = json::array();
                for (const auto &c : r.cardRewards[i]) cr.push_back(card(c));
                cards.push_back(cr);
            }
            for (int i = 0; i < r.relicCount; ++i) rel.push_back(relicIds[static_cast<int>(r.relics[i])]);
            for (int i = 0; i < r.potionCount; ++i) pots.push_back(potionIds[static_cast<int>(r.potions[i])]);
            info = {{"gold", gold}, {"cards", cards}, {"relics", rel}, {"potions", pots},
                    {"emerald_key", r.emeraldKey}, {"sapphire_key", r.sapphireKey}};
            break;
        }
        case ScreenState::BOSS_RELIC_REWARDS:
            info["boss_relics"] = {relicIds[static_cast<int>(in.bossRelics[0])], relicIds[static_cast<int>(in.bossRelics[1])],
                                   relicIds[static_cast<int>(in.bossRelics[2])]};
            info["boss_relic_taken"] = in.bossRelicTaken;
            break;
        case ScreenState::CARD_SELECT: {
            json c = json::array();
            for (const auto &x : in.toSelectCards) c.push_back({{"card", card(x.card)}, {"deck_idx", x.deckIdx}});
            info = {{"type", static_cast<int>(in.selectScreenType)}, {"count", in.toSelectCount}, {"cards", c},
                    {"confirmable", gc->hasCardPreview()}, {"grid_return", static_cast<int>(in.gridReturn)},
                    {"preview_idx", in.previewCardIdx}};
            break;
        }
        case ScreenState::MAP_SCREEN: {
            json next = json::array();
            if (gc->curMapNodeY == -1) {
                for (int x = 0; x < 7; ++x) if (gc->map->getNode(x, 0).edgeCount > 0) next.push_back(x);
            } else if (gc->curMapNodeY < 14) {
                for (int x = 0; x < 7; ++x)
                    if (gc->isNormalMapEdge(x) || gc->wingBootsCanFlyTo(x)) next.push_back(x);
            }
            info["next_x"] = next;
            json nodes = json::array();
            for (const auto &row : gc->map->nodes) {
                for (const auto &node : row) {
                    if (!node.edgeCount && !node.parentCount) continue;
                    json edges = json::array();
                    if (node.y < 14) {
                        for (int i = 0; i < node.edgeCount; ++i) edges.push_back(node.edges[i]);
                    }
                    nodes.push_back({node.x, node.y, std::string(1, node.getRoomSymbol()), edges});
                }
            }
            info["map_nodes"] = nodes;
            break;
        }
        case ScreenState::TREASURE_ROOM:
            info = {{"chest", static_cast<int>(in.chestSize)}, {"have_gold", in.haveGold}};
            break;
        case ScreenState::SHOP_ROOM: {
            const auto &sh = in.shop;
            json c = json::array(), r = json::array(), p = json::array();
            for (int i = 0; i < 7; ++i) c.push_back({{"card", card(sh.cards[i])}, {"price", sh.cardPrice(i)}});
            for (int i = 0; i < 3; ++i) r.push_back({{"id", relicIds[static_cast<int>(sh.relics[i])]}, {"price", sh.relicPrice(i)}});
            for (int i = 0; i < 3; ++i) p.push_back({{"id", potionIds[static_cast<int>(sh.potions[i])]}, {"price", sh.potionPrice(i)}});
            info = {{"cards", c}, {"relics", r}, {"potions", p}, {"remove_cost", sh.removeCost}};
            break;
        }
        default:
            break;
    }
    s["info"] = info;
    json acts = json::array();
    if (!inBattle && gc->outcome == GameOutcome::UNDECIDED) {
        for (const auto &a : search::GameAction::getAllActionsInState(*gc)) {
            std::ostringstream os;
            a.printDesc(os, *gc);
            acts.push_back({{"bits", a.bits}, {"desc", os.str()}});
        }
    }
    s["actions"] = acts;
    return s;
}

json battleState() {
    json b;
    const auto &p = bc.player;
    json powers = json::array();
    for (int i = 1; i <= static_cast<int>(PlayerStatus::THE_BOMB); ++i) {
        auto st = static_cast<PlayerStatus>(i);
        if (!p.hasStatusRuntime(st)) continue;
        // Flag-only statuses (Barricade, Corruption, Confused, ...) have no amount in statusMap: -1, as CM reports
        // amountless powers (getStatusRuntime would throw std::map::at).
        const bool flagOnly = st != PlayerStatus::ARTIFACT && st != PlayerStatus::DEXTERITY &&
                              st != PlayerStatus::FOCUS && st != PlayerStatus::STRENGTH && !p.statusMap.count(st);
        int shown = flagOnly ? -1 : p.getStatusRuntime(st);
        if (st == PlayerStatus::WRAITH_FORM) shown = -shown; // internal amount is Dexterity lost, CM exposes the signed change
        if (st == PlayerStatus::ELECTRO || st == PlayerStatus::MASTER_REALITY) shown = -1;
        if (flagOnly && (st == PlayerStatus::HEX || st == PlayerStatus::PEN_NIB || st == PlayerStatus::DRAW_REDUCTION)) shown = 1;
        powers.push_back({playerStatusEnumStrings[i], shown});
    }
    auto power = [&](const char *name, int count) { if (count) powers.push_back({name, count}); };
    power("RETAIN_CARDS", p.retainCardsAmount);
    power("STORM", p.stormAmount);
    power("HEATSINKS", p.heatsinkAmount);
    power("MACHINE_LEARNING", p.machineLearningAmount);
    power("SELF_REPAIR", p.selfRepairAmount);
    power("MENTAL_FORTRESS", bc.watcher.mentalFortress);
    power("RUSHDOWN", bc.watcher.rushdown);
    power("NIRVANA", bc.watcher.nirvana);
    power("STUDY", bc.watcher.study);
    b["player"] = {{"hp", p.curHp}, {"max_hp", p.maxHp}, {"block", p.block}, {"energy", p.energy}, {"gold", p.gold},
                   {"powers", powers}};
    json orbs = json::array();   // slot order: [game orb ID ("Empty" for an empty slot), evoke amount, passive amount]
    static const char *const orbIds[] = {"Empty", "Dark", "Frost", "Plasma", "Lightning"};
    for (int o = 0; o < p.orbSlots; ++o) {
        orbs.push_back({orbIds[static_cast<int>(p.orbs[o])], p.orbEvoke(o), p.orbPassive(o)});
    }
    b["cards_discarded_this_turn"] = p.cardsDiscardedThisTurn;
    b["times_damaged"] = p.timesDamagedThisCombat;
    b["orbs"] = orbs;
    json ms = json::array();
    for (int i = 0; i < bc.monsters.monsterCount; ++i) {
        const auto &m = bc.monsters.arr[i];
        json mp = json::array();
        for (int k = static_cast<int>(MonsterStatus::ARTIFACT); k < static_cast<int>(MonsterStatus::INVALID); ++k) {
            if (auto shown = m.shownPower(static_cast<MonsterStatus>(k), bc)) mp.push_back({monsterStatusEnumStrings[k], *shown});
        }
        ms.push_back({{"id", monsterIdStrings[static_cast<int>(m.id)]}, {"hp", m.curHp}, {"max_hp", m.maxHp},
                      {"block", m.block}, {"gone", m.isDeadOrEscaped()}, {"half_dead", m.halfDead},
                      {"move", monsterMoveStrings[static_cast<int>(m.moveHistory[0])]}, {"powers", mp}});
        if (!m.isDeadOrEscaped() && !m.halfDead) {
            auto &view = ms.back();
            const auto intent = getVisibleIntent(m, bc);
            view["intent"] = intentStrings[static_cast<int>(intent)];
            if (intent <= Intent::ATTACK_DEFEND) {
                const auto damage = m.getMoveBaseDamage(bc);
                view["intent_damage"] = m.calculateDamageToPlayer(bc, damage.damage);
                view["intent_hits"] = damage.attackCount;
            }
        }
    }
    b["monsters"] = ms;
    json order = json::array();   // the game's monster list: slot per entry, -1 = dead monster without a slot
    for (int i = 0; i < bc.monsters.gameCount; ++i) order.push_back(bc.monsters.gameSlot[i]);
    b["order"] = order;
    json hand = json::array(), draw = json::array(), disc = json::array(), exh = json::array();
    for (int i = 0; i < bc.cards.cardsInHand; ++i) hand.push_back(cardInst(bc.cards.hand[i]));
    for (const auto &c : bc.cards.drawPile) draw.push_back(cardInst(c));
    for (const auto &c : bc.cards.discardPile) disc.push_back(cardInst(c));
    for (const auto &c : bc.cards.exhaustPile) exh.push_back(cardInst(c));
    b["hand"] = hand;
    b["draw_pile"] = draw;   // vendor order: top of the draw pile is the LAST element
    b["discard_pile"] = disc;
    b["exhaust_pile"] = exh;
    b["turn"] = bc.turn;
    b["input_state"] = static_cast<int>(bc.inputState);
    b["select_task"] = cardSelectTaskStrings[static_cast<int>(bc.cardSelectInfo.cardSelectTask)];
    b["stance"] = static_cast<int>(bc.player.stance);   // env_replay tells the Stance Potion picks apart by state
    b["select_pick_count"] = bc.cardSelectInfo.pickCount;
    json va = json::array();
    if (bc.outcome == Outcome::UNDECIDED) {
        std::vector<search::Action> cand;
        if (bc.inputState == InputState::CARD_SELECT) {
            cand = search::Action::enumerateCardSelectActions(bc);
            const auto task = bc.cardSelectInfo.cardSelectTask;
            if (task == CardSelectTask::DISCOVERY || task == CardSelectTask::CODEX ||
                task == CardSelectTask::FOREIGN_INFLUENCE) {
                json offer = json::array();
                for (auto id : bc.cardSelectInfo.cards) {
                    offer.push_back({{"id", getCardStringId(id)}, {"upgrades", 0}});
                }
                b["card_offer"] = std::move(offer);
            }
        } else {
            int nt = std::max(1, static_cast<int>(bc.monsters.monsterCount));
            for (int h = 0; h < bc.cards.cardsInHand; ++h)
                for (int t = 0; t < nt; ++t) cand.emplace_back(search::ActionType::CARD, h, t);
            for (int k = 0; k < bc.potionCapacity; ++k)
                for (int t = 0; t < nt; ++t) cand.emplace_back(search::ActionType::POTION, k, t);
            cand.emplace_back(search::ActionType::END_TURN);
        }
        for (const auto &a : cand)
            if (a.isValidAction(bc))
                va.push_back(a.getActionType() == search::ActionType::SINGLE_CARD_SELECT
                                 ? json{2, a.getSelectIdx(), 0}
                                 : json{static_cast<int>(a.getActionType()), a.getSourceIdx(), a.getTargetIdx()});
    }
    b["valid"] = va;
    b["potions"] = potions(bc.potions.data(), bc.potionCapacity);
    b["outcome"] = static_cast<int>(bc.outcome);
    b["rng"] = {{"aiRng", rng(bc.aiRng)}, {"cardRandomRng", rng(bc.cardRandomRng)}, {"miscRng", rng(bc.miscRng)},
                {"cardRng", rng(bc.cardRng)}, {"monsterHpRng", rng(bc.monsterHpRng)}, {"potionRng", rng(bc.potionRng)}, {"shuffleRng", rng(bc.shuffleRng)}};
    return b;
}

json state() {
    json s = gameState();
    s["in_battle"] = inBattle;
    if (inBattle) s["battle"] = battleState();
    return s;
}

void afterBattleStep();

void afterGameStep() {
    if (!inBattle && gc->screenState == ScreenState::BATTLE && gc->outcome == GameOutcome::UNDECIDED) {
        bc = BattleContext();
        bc.init(*gc);
        inBattle = true;
        afterBattleStep();   // a fight can end during its start (Neow's Lament + Mercury Hourglass): no input
    }
}

void afterBattleStep() {
    if (inBattle && bc.outcome == Outcome::PLAYER_LOSS) {
        // Keep the final battle state for the dump (the game's death screen still shows the combat).
        gc->outcome = GameOutcome::PLAYER_LOSS;
        gc->curHp = 0;
        return;
    }
    if (inBattle && bc.outcome != Outcome::UNDECIDED) {
        bc.exitBattle(*gc);
        inBattle = false;
        afterGameStep();
    }
}

std::string handle(const json &req) {
    const std::string op = req.at("op");
    if (op == "policy_schema") { extra["schema"] = env::policySchema(); return ""; }
    if (op == "reset") {
        std::int64_t seed = std::stoll(req.at("seed").get<std::string>());
        std::string ch = req.value("character", std::string("IRONCLAD"));
        if (ch.rfind("THE_", 0) == 0) ch = ch.substr(4);
        CharacterClass cc = CharacterClass::INVALID;
        for (int i = 0; i < static_cast<int>(CharacterClass::INVALID); ++i)
            if (ch == characterClassEnumNames[i]) cc = static_cast<CharacterClass>(i);
        if (cc == CharacterClass::INVALID) return "unknown character " + ch;
        auto *next = new GameContext(cc, static_cast<std::uint64_t>(seed), req.at("asc").get<int>());
        delete gc;
        gc = next;
        policy = env::Env{};
        policy.record = false;
        policy.decisionId = ++generation;
        gc->setFinalActAvailable(req.value("final_act", true));
        gc->interactiveDecisions = req.value("interactive_boss_transition", false);
        gc->modelGameTips = req.value("game_tips", false);   // traces recorded with the run-start tip reset
        gc->speedrunPace = req.value("speedrun_pace", false);
        inBattle = false;
        afterGameStep();
        return "";
    }
    if (op == "cardinfo") {
        json cs = json::array();
        for (int i = 1; i <= static_cast<int>(CardId::ZAP); ++i) {
            auto id = static_cast<CardId>(i);
            json c = {{"id", cardStringIds[i]}, {"enum", cardEnumStrings[i]}, {"type", cardTypeStrings[static_cast<int>(cardTypes[i])]},
                      {"rarity", cardRarityStrings[static_cast<int>(cardRarities[i])]},
                      {"color", cardColorStrings[static_cast<int>(cardColors[i])]}, {"x", isXCost(id)}};
            for (int u = 0; u < 2; ++u) {
                c["cost"].push_back(getEnergyCost(id, u));
                c["target"].push_back(cardTargetsEnemy(id, u));
                c["exhaust"].push_back(doesCardExhaust(id, u));
                c["retain"].push_back(doesCardSelfRetain(id, u));
                c["ethereal"].push_back(isCardEthereal(id, u));
                c["innate"].push_back(isCardInnate(id, u));
                c["damage"].push_back(cardBaseDamage[u][i]);
            }
            cs.push_back(c);
        }
        extra["cards"] = cs;
        return "";
    }
    if (gc == nullptr) return "no game";
    if (op == "state" || op == "actions") return "";
    if (op == "push") {
        saved.push_back({*gc, bc, inBattle, policy});
        return "";
    }
    if (op == "pop") {   // restore the last pushed state; "keep": leave it on the stack
        if (saved.empty()) return "nothing pushed";
        *gc = saved.back().gc;
        bc = saved.back().bc;
        inBattle = saved.back().inBattle;
        policy = saved.back().policy;
        policy.decisionId = ++generation;
        if (!req.value("keep", false)) saved.pop_back();
        return "";
    }
    if (op == "drop") {
        if (saved.empty()) return "nothing pushed";
        saved.pop_back();
        return "";
    }
    if (op == "policy_observe" || op == "policy_step") {
        auto e=policy;
        e.gc=*gc; e.bc=bc; e.inBattle=inBattle;
        if (op=="policy_step") {
            if (!req.at("decision_id").is_number_unsigned() || !req.at("action_id").is_number_unsigned() ||
                req.at("action_id").get<std::uint64_t>()>=env::N_ACTIONS ||
                !e.stepPolicy(req.at("decision_id"),req.at("action_id"))) return "invalid or stale policy action";
        } else {
            if (req.contains("multi_sel")) {
                e.multiSel.clear();
                for (const auto &x:req.at("multi_sel")) {
                    if (e.multiSel.size()>=10 || !x.is_number_unsigned() || x>=env::N_CHOICES) return "invalid multi_sel";
                    e.multiSel.push_back(x.get<int>());
                }
            }
            e.matchFirst=req.value("match_first",e.matchFirst);
            e.rewardIndex=req.value("reward_index",e.rewardIndex);
            e.shopOpen=req.value("shop_open",e.shopOpen);
        }
        env::PolicyFrame frame;
        e.observePolicy(frame);
        json tables;
        for (int id=env::RUN;id<=env::ACTIONS;++id) {
            const auto &t=env::layout(env::Table(id));
            auto &rows=tables[t.name];
            for (int i=0;i<t.rows;++i) {
                auto r=frame.row(env::Table(id),i);
                rows.push_back(std::vector<float>(r,r+t.width()));
            }
        }
        if (op=="policy_step") {
            policy=e; generation=e.decisionId;
            *gc=e.gc; bc=e.bc; inBattle=e.inBattle;
        }
        extra["frame"]={{"decision_id",e.decisionId},{"mask",frame.mask},{"tables",std::move(tables)}};
        return "";
    }
    if (op == "env") {
        env::Env e;
        e.gc = *gc;
        e.bc = bc;
        e.inBattle = inBattle;
        for (const auto &x : req.value("multi_sel", json::array())) e.multiSel.push_back(x.get<int>());
        e.matchFirst = req.value("match_first", -1);
        const int a = req.at("a").get<int>();
        const bool eventChoices = req.value("event_choices", false);
        const bool clawPreviews = req.value("claw_previews", false);
        const bool geneticPreviews = req.value("genetic_previews", false);
        const bool ritualDaggerPreviews = req.value("ritual_dagger_previews", false);
        const bool glassKnifePreviews = req.value("glass_knife_previews", false);
        if (geneticPreviews && (a != -1 || !req.value("obs", false))) {
            return "genetic_previews requires a read-only observation (a=-1, obs=true)";
        }
        if (eventChoices && (a != -1 || !req.value("obs", false))) {
            return "event_choices requires a read-only observation (a=-1, obs=true)";
        }
        if (clawPreviews && (a != -1 || !req.value("obs", false))) {
            return "claw_previews requires a read-only observation (a=-1, obs=true)";
        }
        if (ritualDaggerPreviews && (a != -1 || !req.value("obs", false))) {
            return "ritual_dagger_previews requires a read-only observation (a=-1, obs=true)";
        }
        if (glassKnifePreviews && (a != -1 || !req.value("obs", false))) {
            return "glass_knife_previews requires a read-only observation (a=-1, obs=true)";
        }
        if (a >= 0) {
            e.gc.interactiveDecisions = true;
            if (!e.step(a)) return "invalid env action " + std::to_string(a);
            *gc = e.gc;
            bc = e.bc;
            inBattle = e.inBattle;
        }
        json ms = json::array();
        for (auto x : e.multiSel) ms.push_back(x);
        extra["env"] = {{"multi_sel", ms}, {"match_first", e.matchFirst}, {"done", e.done()}, {"won", e.won()}};
        if (req.value("obs", false)) {
            std::vector<float> o(env::LEGACY_OBS_SIZE);
            e.observe(o.data());
            std::vector<int> m(env::N_ACTIONS);
            std::vector<std::uint8_t> mb(env::N_ACTIONS);
            e.mask(mb.data());
            for (int i = 0; i < env::N_ACTIONS; ++i) m[i] = mb[i];
            extra["obs"] = o;
            extra["mask"] = m;
            if (eventChoices) {
                for (const auto &row : e.shiningLightChoices()) {
                    extra["event_choices"].push_back({
                        {"option", row.option}, {"enabled", row.enabled}, {"action", row.action},
                        {"lose_hp", row.lose_hp ? json(*row.lose_hp) : json(nullptr)},
                        {"upgrade_random_count", row.upgrade_random_count ? json(*row.upgrade_random_count) : json(nullptr)}
                    });
                }
            }
            if (geneticPreviews) {
                extra["genetic_previews"] = json::array();
                for (const auto &row : e.geneticPreviews()) {
                    extra["genetic_previews"].push_back({{"hand_index", row.hand_index}, {"base_block", row.base_block},
                                                         {"card_block", row.card_block}});
                }
            }
            if (clawPreviews) {
                extra["claw_previews"] = json::array();
                for (const auto &row : e.clawPreviews()) {
                    json damage = json::array();
                    for (int t = 0; t < static_cast<int>(row.damage_by_target.size()); ++t) {
                        damage.push_back(row.target_present[t] ? json(row.damage_by_target[t]) : json(nullptr));
                    }
                    extra["claw_previews"].push_back({{"hand_index", row.hand_index}, {"base_damage", row.base_damage},
                                                          {"card_damage", row.card_damage}, {"damage_by_target", damage}});
                }
            }
            if (ritualDaggerPreviews) {
                extra["ritual_dagger_previews"] = json::array();
                for (const auto &row : e.ritualDaggerPreviews()) {
                    extra["ritual_dagger_previews"].push_back({{"hand_index", row.hand_index}, {"base_damage", row.base_damage},
                                                               {"card_damage", row.card_damage}});
                }
            }
            if (glassKnifePreviews) {
                extra["glass_knife_previews"] = json::array();
                for (const auto &row : e.glassKnifePreviews()) {
                    extra["glass_knife_previews"].push_back({{"hand_index", row.hand_index}, {"base_damage", row.base_damage},
                                                             {"card_damage", row.card_damage}});
                }
            }
        }
        return "";
    }
    if (op == "heal") {
        gc->curHp = gc->maxHp;
        if (inBattle) bc.player.curHp = bc.player.maxHp;
        return "";
    }
    if (op == "hand_add") {
        if (!inBattle || bc.inputState != InputState::PLAYER_NORMAL) return "not a combat decision";
        if (bc.cards.cardsInHand >= CardManager::MAX_HAND_SIZE) return "hand full";
        const auto id = req.at("card").get<std::string>();
        for (int i = 1; i <= static_cast<int>(CardId::ZAP); ++i) {
            if (id != cardStringIds[i]) continue;
            bc.cards.createTempCardInHand(CardInstance(static_cast<CardId>(i), req.at("upgraded").get<bool>()));
            return "";
        }
        return "unknown card";
    }
    if (op == "strength") {
        if (!inBattle) return "not in battle";
        bc.player.buff<PS::STRENGTH>(req.at("amount").get<int>());
        return "";
    }
    if (op == "game") {
        if (inBattle) return "in battle";
        search::GameAction a(req.at("bits").get<std::uint32_t>());
        if (!a.isValidAction(*gc)) return "invalid game action";
        a.execute(*gc);
        afterGameStep();
        return "";
    }
    if (op == "potion") {
        if (inBattle) return "in battle";
        int slot = req.at("slot");
        if (slot < 0 || slot >= gc->potionCapacity || gc->potions[slot] == Potion::EMPTY_POTION_SLOT) return "no potion";
        const bool discard = req.value("discard", false);
        search::GameAction action(0x80000000U | (discard ? 0x40000000U : 0U) | static_cast<std::uint32_t>(slot));
        if (!action.isValidAction(*gc)) return "invalid out-of-combat potion action";
        action.execute(*gc);
        afterGameStep();
        return "";
    }
    if (!inBattle) return "not in battle";
    if (gc->outcome != GameOutcome::UNDECIDED) return "game over";
    search::Action a;
    if (op == "card") a = search::Action(search::ActionType::CARD, req.at("hand"), req.value("target", 0));
    else if (op == "bpotion") a = search::Action(search::ActionType::POTION, req.at("slot"), req.value("target", 0));
    else if (op == "select") a = search::Action(search::ActionType::SINGLE_CARD_SELECT, req.at("idx"));
    else if (op == "multiselect") a = search::Action(search::ActionType::MULTI_CARD_SELECT, req.at("mask"));
    else if (op == "end") a = search::Action(search::ActionType::END_TURN);
    else return "unknown op " + op;
    // Meditate picks index the discard pile, past the 10 bits of the search encoding: checked here, mask = the picks < 10
    const bool meditate = op == "multiselect" && req.contains("order") && bc.inputState == InputState::CARD_SELECT &&
                          bc.cardSelectInfo.cardSelectTask == CardSelectTask::MEDITATE;
    if (meditate) {
        const auto &o = req.at("order");
        if (static_cast<int>(o.size()) != bc.cardSelectInfo.pickCount) return "invalid battle action";
        for (const auto &x : o) if (x.get<int>() < 0 || x.get<int>() >= bc.cards.discardPile.size()) return "invalid battle action";
    } else if (!a.isValidAction(bc)) {
        return "invalid battle action";
    }
    if (op == "multiselect" && req.contains("order")) {
        fixed_list<int,10> order;
        int mask = 0;
        for (const auto &x : req.at("order")) { order.push_back(x.get<int>()); if (x.get<int>() < 10) mask |= 1 << x.get<int>(); }
        if (mask != req.at("mask").get<int>()) return "order does not match mask";
        a.executeOrdered(bc, order);
        afterBattleStep();
        return "";
    }
    a.execute(bc);
    afterBattleStep();
    return "";
}

}  // namespace

int main() {
    std::ios::sync_with_stdio(false);
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        json out;
        extra = json::object();
        try {
            const auto request=json::parse(line);
            std::string err = handle(request);
            const std::string op=request.at("op");
            if (err.empty() && (op=="game" || op=="potion" || op=="heal" || op=="strength" || op=="card" ||
                op=="hand_add" || op=="bpotion" || op=="select" || op=="multiselect" || op=="end" ||
                (op=="env" && request.value("a",-1)>=0))) policy.decisionId=++generation;
            if (err.empty()) {
                out = {{"ok", true}, {"state", gc ? state() : json()}};
                for (auto it = extra.begin(); it != extra.end(); ++it) out[it.key()] = it.value();
            }
            else out = {{"ok", false}, {"error", err}};
        } catch (const std::exception &e) {
            out = {{"ok", false}, {"error", std::string("exception: ") + e.what()}};
        }
        std::cout << out.dump() << '\n' << std::flush;
    }
    delete gc;
    return 0;
}
