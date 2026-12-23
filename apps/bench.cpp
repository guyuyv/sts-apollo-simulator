#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <thread>
#include <vector>

#include "combat/BattleContext.h"
#include "game/GameContext.h"
#include "sim/search/Action.h"
#include "sim/search/GameAction.h"

using namespace sts;

namespace {

constexpr int N_CARDS = 371;   // CardId enum size (upper bound)
constexpr int N_RELICS = 200;
constexpr int OBS = 8 + 2 * N_CARDS + N_RELICS + 5 + 10 + 5 * 8 + 10 * 3 + 3 * N_CARDS + 100;

struct Obs {
    float v[OBS];
};

void encodeGame(const GameContext &gc, Obs &o) {
    std::fill(o.v, o.v + OBS, 0.0f);
    float *p = o.v;
    p[0] = gc.curHp; p[1] = gc.maxHp; p[2] = gc.gold; p[3] = gc.floorNum; p[4] = gc.act;
    p[5] = static_cast<float>(gc.screenState); p[6] = gc.curMapNodeX; p[7] = gc.curMapNodeY;
    p += 8;
    for (const auto &c : gc.deck.cards) p[(static_cast<int>(c.id) % N_CARDS) + (c.upgraded ? N_CARDS : 0)] += 1;
    p += 2 * N_CARDS;
    for (const auto &r : gc.relics.relics) p[static_cast<int>(r.id) % N_RELICS] = 1;
    p += N_RELICS;
    for (int i = 0; i < 5; ++i) p[i] = static_cast<float>(gc.potions[i]);
}

void encodeBattle(const BattleContext &bc, Obs &o) {
    float *p = o.v + 8 + 2 * N_CARDS + N_RELICS + 5;
    const auto &pl = bc.player;
    p[0] = pl.curHp; p[1] = pl.maxHp; p[2] = pl.block; p[3] = pl.energy; p[4] = pl.strength; p[5] = pl.dexterity;
    p[6] = bc.turn; p[7] = static_cast<float>(bc.inputState); p[8] = static_cast<float>(bc.cardSelectInfo.cardSelectTask);
    p[9] = bc.cards.cardsInHand;
    p += 10;
    for (int i = 0; i < bc.monsters.monsterCount; ++i) {
        const auto &m = bc.monsters.arr[i];
        float *q = p + 8 * i;
        q[0] = static_cast<float>(m.id); q[1] = m.curHp; q[2] = m.maxHp; q[3] = m.block;
        q[4] = static_cast<float>(m.moveHistory[0]); q[5] = m.isDeadOrEscaped(); q[6] = m.strength; q[7] = m.vulnerable;
    }
    p += 5 * 8;
    for (int i = 0; i < bc.cards.cardsInHand; ++i) {
        const auto &c = bc.cards.hand[i];
        p[3 * i] = static_cast<float>(c.id); p[3 * i + 1] = c.upgraded; p[3 * i + 2] = c.costForTurn;
    }
    p += 30;
    for (const auto &c : bc.cards.drawPile) p[static_cast<int>(c.id) % N_CARDS] += 1;
    for (const auto &c : bc.cards.discardPile) p[N_CARDS + static_cast<int>(c.id) % N_CARDS] += 1;
    for (const auto &c : bc.cards.exhaustPile) p[2 * N_CARDS + static_cast<int>(c.id) % N_CARDS] += 1;
}

void battleMask(const BattleContext &bc, std::vector<search::Action> &out) {
    out.clear();
    if (bc.inputState == InputState::CARD_SELECT) {
        for (const auto &a : search::Action::enumerateCardSelectActions(bc)) if (a.isValidAction(bc)) out.push_back(a);
        return;
    }
    for (int h = 0; h < bc.cards.cardsInHand; ++h)
        for (int t = 0; t < std::max(1, static_cast<int>(bc.monsters.monsterCount)); ++t) {
            search::Action a(search::ActionType::CARD, h, t);
            if (a.isValidAction(bc)) out.push_back(a);
        }
    for (int s = 0; s < bc.potionCapacity; ++s)
        for (int t = 0; t < std::max(1, static_cast<int>(bc.monsters.monsterCount)); ++t) {
            search::Action a(search::ActionType::POTION, s, t);
            if (a.isValidAction(bc)) out.push_back(a);
        }
    search::Action e(search::ActionType::END_TURN);
    if (e.isValidAction(bc)) out.push_back(e);
}

struct Stats {
    std::uint64_t steps = 0, games = 0, floors = 0;
};

void worker(int tid, int asc, std::atomic<bool> *stop, Stats *st) {
    std::mt19937_64 rng(1234567ULL + tid);
    std::uint64_t seed = 1000000ULL * (tid + 1);
    Obs obs;
    std::vector<search::Action> bmask;
    volatile float sink = 0;
    while (!stop->load(std::memory_order_relaxed)) {
        GameContext gc(CharacterClass::IRONCLAD, seed++, asc);
        BattleContext bc;
        bool inBattle = false;
        int guard = 0;
        while (gc.outcome == GameOutcome::UNDECIDED && ++guard < 20000) {
            if (!inBattle && gc.screenState == ScreenState::BATTLE) {
                bc = BattleContext();
                bc.init(gc);
                inBattle = true;
            }
            encodeGame(gc, obs);
            if (inBattle) {
                encodeBattle(bc, obs);
                battleMask(bc, bmask);
                if (bmask.empty()) break;
                sink += obs.v[0];
                bmask[rng() % bmask.size()].execute(bc);
                ++st->steps;
                if (bc.outcome != Outcome::UNDECIDED) {
                    bc.exitBattle(gc);
                    inBattle = false;
                }
            } else {
                auto acts = search::GameAction::getAllActionsInState(gc);
                if (acts.empty()) break;
                sink += obs.v[0];
                acts[rng() % acts.size()].execute(gc);
                ++st->steps;
            }
        }
        ++st->games;
        st->floors += gc.floorNum;
    }
    (void)sink;
}

}  // namespace

int main(int argc, char **argv) {
    int threads = argc > 1 ? std::atoi(argv[1]) : 1;
    double seconds = argc > 2 ? std::atof(argv[2]) : 5.0;
    int asc = argc > 3 ? std::atoi(argv[3]) : 0;
    std::atomic<bool> stop{false};
    std::vector<Stats> stats(threads);
    std::vector<std::thread> ts;
    auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < threads; ++i) ts.emplace_back(worker, i, asc, &stop, &stats[i]);
    std::this_thread::sleep_for(std::chrono::duration<double>(seconds));
    stop = true;
    for (auto &t : ts) t.join();
    double dt = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    Stats tot;
    for (const auto &s : stats) { tot.steps += s.steps; tot.games += s.games; tot.floors += s.floors; }
    std::printf("{\"threads\":%d,\"ascension\":%d,\"seconds\":%.2f,\"steps\":%llu,\"games\":%llu,\"steps_per_s\":%.0f,"
                "\"games_per_s\":%.1f,\"mean_floor\":%.2f,\"obs_floats\":%d}\n",
                threads, asc, dt, (unsigned long long)tot.steps, (unsigned long long)tot.games, tot.steps / dt,
                tot.games / dt, tot.games ? double(tot.floors) / tot.games : 0.0, OBS);
    return 0;
}
