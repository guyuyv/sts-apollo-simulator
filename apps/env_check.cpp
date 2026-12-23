#include <atomic>
#include <chrono>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <string>
#include <thread>
#include <vector>

#include "env/PolicyFrame.h"

using namespace sts;
using namespace sts::env;

namespace {

constexpr int MAX_STEPS = 20000;

std::uint64_t fnv(const void *data, std::size_t n, std::uint64_t h = 1469598103934665603ULL) {
    const auto *p = static_cast<const unsigned char *>(data);
    for (std::size_t i = 0; i < n; ++i) { h ^= p[i]; h *= 1099511628211ULL; }
    return h;
}

bool checkPolicy=false;
struct Frame {
    PolicyFrame policy;
    std::vector<float> legacy=std::vector<float>(LEGACY_OBS_SIZE);
    std::vector<float> &obs=checkPolicy ? policy.values : legacy;
    std::uint8_t *mask=policy.mask.data();
};

bool advance(Env &e,int a) {
    return checkPolicy ? e.stepPolicy(e.decisionId,a) : e.step(a);
}

std::uint64_t frameHash(const Env &e, Frame &f) {
    if (checkPolicy) e.observePolicy(f.policy);
    else { e.observe(f.obs.data()); e.mask(f.mask); }
    return fnv(f.mask, N_ACTIONS, fnv(f.obs.data(), sizeof(float) * f.obs.size()));
}

CharacterClass gChar = CharacterClass::IRONCLAD;   // argv: the character every check / bench run uses
bool gFuzz = false;                                 // deck mode
std::atomic<long> gSelectSeen[64];                  // deck mode: card select tasks reached (CardSelectTask)

// deck mode: replace the start with a fuzzed deck / relics / potions, deterministic in the seed
void fuzzStart(Env &e, std::uint64_t seed) {
    std::mt19937_64 r(seed * 0x9E3779B97F4A7C15ULL + 17);
    const auto color = static_cast<CardColor>(static_cast<int>(gChar));
    std::vector<CardId> pool;
    for (int i = 1; i < static_cast<int>(CardId::ZAP) + 1; ++i) {
        const auto id = static_cast<CardId>(i);
        if (getCardColor(id) == color && getCardRarity(id) != CardRarity::BASIC) pool.push_back(id);
    }
    if (gChar == CharacterClass::WATCHER) {
        for (auto id : {CardId::MIRACLE, CardId::INSIGHT, CardId::SMITE, CardId::SAFETY, CardId::THROUGH_VIOLENCE,
                        CardId::EXPUNGER, CardId::BETA, CardId::OMEGA}) pool.push_back(id);
    }
    auto &g = e.gc;
    g.deck = Deck();
    for (int k = 0; k < 25; ++k) g.deck.obtainRaw(Card(pool[r() % pool.size()], static_cast<int>(r() % 2)));
    g.maxHp = g.curHp = 400;
    if (gChar == CharacterClass::WATCHER) {
        for (auto rel : {RelicId::VIOLET_LOTUS, RelicId::GOLDEN_EYE, RelicId::TEARDROP_LOCKET, RelicId::MELANGE,
                         RelicId::DUALITY, RelicId::HOLY_WATER})
            if (r() % 2) g.obtainRelic(rel);
        for (auto p : {Potion::BOTTLED_MIRACLE, Potion::STANCE_POTION, Potion::AMBROSIA}) g.obtainPotion(p);
    }
}

void resetGame(Env &e, std::uint64_t seed, int asc) {
    e.reset(seed, asc, true, gChar);
    if (gFuzz) fuzzStart(e, seed);
}

int pick(const std::uint8_t *mask, std::mt19937_64 &rng) {
    int valid[N_ACTIONS], n = 0;
    for (int a = 0; a < N_ACTIONS; ++a) if (mask[a]) valid[n++] = a;
    return n ? valid[rng() % n] : -1;
}

struct Trace {
    std::vector<int> actions;
    std::vector<std::uint64_t> frames;
};

std::uint64_t play(Env &e, std::uint64_t seed, int asc, std::uint64_t policySeed, Trace *trace = nullptr) {
    resetGame(e, seed, asc);
    std::mt19937_64 rng(policySeed);
    Frame f;
    std::uint64_t h = 0;
    auto recordFrame = [&] {
        const auto hash = frameHash(e, f);
        if (trace) trace->frames.push_back(hash);
        h = fnv(&h, sizeof h, hash);
    };
    for (int s = 0; s < MAX_STEPS && !e.done(); ++s) {
        recordFrame();
        if (gFuzz && e.inBattle && e.bc.inputState == InputState::CARD_SELECT)
            ++gSelectSeen[static_cast<int>(e.bc.cardSelectInfo.cardSelectTask) & 63];
        const int a = pick(f.mask, rng);
        if (a < 0) { std::fprintf(stderr, "seed %llu: no valid action at step %d\n", (unsigned long long)seed, s); break; }
        if (trace) trace->actions.push_back(a);
        if (std::getenv("STS_ENV_TRACE"))
            std::fprintf(stderr, "seed %llu step %d screen %d battle %d input %d action %d\n", (unsigned long long)seed, s,
                         static_cast<int>(e.gc.screenState), e.inBattle, static_cast<int>(e.bc.inputState), a);
        const auto screenBefore = static_cast<int>(e.gc.screenState);
        const bool ok = advance(e,a);
        if (std::getenv("STS_ENV_TRACE"))
            for (const auto &c : e.gc.deck.cards)
                if (c.id == CardId::INVALID) std::fprintf(stderr, "INVALID card in deck after action %d on screen %d\n", a, screenBefore);
        if (!ok) { std::fprintf(stderr, "seed %llu: step refused a masked action %d\n", (unsigned long long)seed, a); break; }
    }
    recordFrame();
    return h;
}

int failures = 0;
void fail(const std::string &what) { ++failures; std::printf("FAIL %s\n", what.c_str()); }

// Every hidden part of the state changes; what the player sees does not. The observation and mask must not move.
void perturbHidden(Env &e, std::uint64_t salt) {
    auto scramble = [&](Random &r) { r = Random(salt ^ (static_cast<std::uint64_t>(r.counter) * 0x9E3779B97F4A7C15ULL)); };
    auto &g = e.gc;
    for (Random *r : {&g.aiRng, &g.cardRandomRng, &g.cardRng, &g.eventRng, &g.mathUtilRng, &g.merchantRng, &g.miscRng,
                      &g.monsterHpRng, &g.monsterRng, &g.neowRng, &g.potionRng, &g.relicRng, &g.shuffleRng, &g.treasureRng})
        scramble(*r);
    if (g.map) {
        g.map = std::make_shared<Map>(*g.map); // perturb only this clone's hidden map stream
        scramble(g.map->rng);
    }
    std::mt19937_64 rng(salt);
    std::shuffle(g.commonRelicPool.begin(), g.commonRelicPool.end(), rng);
    std::shuffle(g.eventList.begin(), g.eventList.end(), rng);
    std::shuffle(g.monsterList.begin(), g.monsterList.end(), rng);
    if (e.inBattle) {
        auto &b = e.bc;
        for (Random *r : {&b.aiRng, &b.cardRandomRng, &b.cardRng, &b.miscRng, &b.monsterHpRng, &b.potionRng, &b.shuffleRng}) scramble(*r);
        // Secret Weapon / Technique grids show a fixed order once open: keep their grid rng (it is the shown order).
        if (b.inputState != InputState::CARD_SELECT) {
            std::shuffle(b.cards.drawPile.begin(), b.cards.drawPile.end(), rng);
        }
    }
}

bool check(int games, int asc, int control) {
    const std::uint64_t base = 0x5157534D31ULL;   // fixed seed list: base + i (no seed picking)
    // 1. determinism + slot reuse: a reused env and a fresh env give the same stream
    Env reused;
    std::vector<std::uint64_t> ref(games);
    for (int i = 0; i < games; ++i) {
        ref[i] = play(reused, base + i, asc, 7 + i);
        Env fresh;
        if (play(fresh, base + i, asc, 7 + i) != ref[i]) fail("slot reuse / determinism, game " + std::to_string(i));
    }
    std::printf("determinism + slot reuse: %d games\n", games);

    // 2. thread parity: the same games on 8 threads, interleaved
    std::vector<std::uint64_t> par(games);
    std::vector<std::thread> ts;
    for (int t = 0; t < 8; ++t)
        ts.emplace_back([&, t] { Env e; for (int i = t; i < games; i += 8) par[i] = play(e, base + i, asc, 7 + i); });
    for (auto &t : ts) t.join();
    for (int i = 0; i < games; ++i) if (par[i] != ref[i]) fail("thread parity, game " + std::to_string(i));
    std::printf("thread parity: %d games on 8 threads\n", games);

    // 3. clone: copy at every 7th step; the copy and the original continue the same actions identically, and a copy
    //    that diverges leaves the original untouched. 4. hidden-state leak: perturb a copy's hidden state.
    long clones = 0, leaks = 0, leakSteps = 0;
    Frame fa, fb;
    for (int i = 0; i < games; ++i) {
        Trace trace;
        Env tmp;
        tmp.leakControl = control;
        play(tmp, base + i, asc, 7 + i, &trace);
        if (!tmp.done()) fail("incomplete reference game " + std::to_string(i));
        const auto &acts = trace.actions;
        Env e;
        resetGame(e, base + i, asc);
        e.leakControl = control;
        for (std::size_t s = 0; s < acts.size(); ++s) {
            if (s % 7 == 0) {
                Env c = e;   // clone
                Env d = e;   // diverging clone
                std::mt19937_64 r2(s);
                for (int k = 0; k < 50 && !d.done(); ++k) {
                    if (checkPolicy) d.observePolicy(fb.policy); else d.mask(fb.mask);
                    if (!advance(d, pick(fb.mask, r2))) {
                        fail("diverging clone refused a masked action");
                        break;
                    }
                }
                // Two copies can lose exactly the same navigation state. Use the uncopied run.
                for (std::size_t k = s; ; ++k) {
                    if (frameHash(c, fa) != trace.frames[k]) {
                        fail("clone, game " + std::to_string(i) + " copied at " + std::to_string(s) +
                             " diverged at step " + std::to_string(k));
                        break;
                    }
                    if (k == acts.size() || k == s + 200) break;
                    if (!advance(c, acts[k])) {
                        fail("clone rejected recorded action at step " + std::to_string(k));
                        break;
                    }
                }
                ++clones;

                Env h = e;
                perturbHidden(h, 0xABCDEFULL + s);
                const auto ho = frameHash(h, fb), eo = frameHash(e, fa);
                ++leakSteps;
                if (ho != eo) {
                    ++leaks;
                    int firstDiff = -1;
                    for (int k = 0; k < fa.obs.size(); ++k) if (fa.obs[k] != fb.obs[k]) { firstDiff = k; break; }
                    int maskDiff = -1;
                    for (int k = 0; k < N_ACTIONS; ++k) if (fa.mask[k] != fb.mask[k]) { maskDiff = k; break; }
                    if (leaks <= 10)
                        std::printf("LEAK game %d step %zu: obs[%d] %g vs %g, mask[%d]\n", i, s, firstDiff,
                                    firstDiff >= 0 ? fa.obs[firstDiff] : 0.0f, firstDiff >= 0 ? fb.obs[firstDiff] : 0.0f, maskDiff);
                }
            }
            if (!advance(e,acts[s])) fail("recorded action rejected");
        }
    }
    if (leaks) fail("hidden-state leak at " + std::to_string(leaks) + " of " + std::to_string(leakSteps) + " states");
    std::printf("clone: %ld clones; hidden-state perturbation: %ld states\n", clones, leakSteps);
    return leaks>0 && failures==1;
}

struct Stats { std::uint64_t steps = 0, games = 0, floors = 0, wins = 0; };

void bench(int threads, double seconds, int asc) {
    std::atomic<bool> stop{false};
    std::vector<Stats> st(threads);
    std::vector<std::thread> ts;
    const auto t0 = std::chrono::steady_clock::now();
    for (int t = 0; t < threads; ++t) {
        ts.emplace_back([&, t] {
            Env e;
            Frame f;
            std::mt19937_64 rng(1234567ULL + t);
            std::uint64_t seed = 1000000ULL * (t + 1);
            volatile float sink = 0;
            while (!stop.load(std::memory_order_relaxed)) {
                e.reset(seed++, asc, true, gChar);
                for (int s = 0; s < MAX_STEPS && !e.done() && !stop.load(std::memory_order_relaxed); ++s) {
                    e.observePolicy(f.policy);
                    sink += f.obs[0];
                    const int a = pick(f.mask, rng);
                    if (a < 0) break;
                    advance(e, a);
                    ++st[t].steps;
                }
                ++st[t].games;
                st[t].floors += e.gc.floorNum;
                st[t].wins += e.won();
            }
            (void)sink;
        });
    }
    std::this_thread::sleep_for(std::chrono::duration<double>(seconds));
    stop = true;
    for (auto &t : ts) t.join();
    const double dt = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    Stats tot;
    for (const auto &s : st) { tot.steps += s.steps; tot.games += s.games; tot.floors += s.floors; tot.wins += s.wins; }
    std::printf("{\"threads\":%d,\"ascension\":%d,\"seconds\":%.2f,\"steps\":%llu,\"games\":%llu,\"steps_per_s\":%.0f,"
                "\"games_per_s\":%.1f,\"mean_floor\":%.2f,\"obs_floats\":%d,\"actions\":%d}\n",
                threads, asc, dt, (unsigned long long)tot.steps, (unsigned long long)tot.games, tot.steps / dt,
                tot.games / dt, tot.games ? double(tot.floors) / tot.games : 0.0, policySchema().at("size").get<int>(), N_ACTIONS);
}

}  // namespace

int main(int argc, char **argv) {
    std::string mode = argc > 1 ? argv[1] : "check";
    if (mode == "policy") mode = "check";
    if (mode == "policy-control") mode = "control";
    checkPolicy = mode != "legacy-check" && mode != "legacy-control";
    if (!checkPolicy) mode = mode.substr(7);
    const int charArg = mode == "check" || mode == "deck" ? 4 : mode == "bench" ? 5 : mode == "control" ? 3 : 0;
    if (charArg && argc > charArg) {
        std::string c = argv[charArg];
        for (auto &ch : c) ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
        gChar = CharacterClass::INVALID;
        for (int i = 0; i < static_cast<int>(CharacterClass::INVALID); ++i)
            if (c == characterClassEnumNames[i]) gChar = static_cast<CharacterClass>(i);
        if (gChar == CharacterClass::INVALID) { std::fprintf(stderr, "unknown character %s\n", argv[charArg]); return 2; }
    }
    if (mode == "check") {
        check(argc > 2 ? std::atoi(argv[2]) : 100, argc > 3 ? std::atoi(argv[3]) : 0, 0);
        std::printf(failures ? "FAILED: %d\n" : "OK\n", failures);
        return failures ? 1 : 0;
    }
    if (mode == "deck") {
        gFuzz = true;
        check(argc > 2 ? std::atoi(argv[2]) : 100, argc > 3 ? std::atoi(argv[3]) : 0, 0);
        std::printf("card selects reached:");
        for (int t = 0; t < 64; ++t)
            if (gSelectSeen[t]) std::printf(" %s=%ld", cardSelectTaskStrings[t], gSelectSeen[t].load());
        std::printf("\n");
        std::printf(failures ? "FAILED: %d\n" : "OK\n", failures);
        return failures ? 1 : 0;
    }
    if (mode == "control") {   // negative controls: a planted leak must be caught
        for (int control = 1; control <= 2; ++control) {
            failures = 0;
            const bool caught=check(argc > 2 ? std::atoi(argv[2]) : 20, 0, control);
            std::printf("control %d: %s\n", control, caught ? "caught" : "MISSED");
            if (!caught) return 1;
        }
        return 0;
    }
    if (mode == "bench") {
        bench(argc > 2 ? std::atoi(argv[2]) : 1, argc > 3 ? std::atof(argv[3]) : 5.0, argc > 4 ? std::atoi(argv[4]) : 0);
        return 0;
    }
    std::fprintf(stderr, "usage: sts_env_check check|legacy-check <games> [asc] [character] | control|legacy-control <games> [character] | "
                         "bench <threads> <seconds> [asc] [character]\n");
    return 2;
}
