#pragma once
#include "env/Env.h"
#include <nlohmann/json.hpp>

namespace sts::env {
constexpr int OBS_VERSION = 10;
enum Table { NONE, RUN, PLAYER, DECK, HAND, DRAW, DISCARD, EXHAUST, MONSTERS, POWERS, ORBS, RELICS, POTIONS, MAP, CHOICES, ACTIONS };
enum class Verb { PLAY, USE, DISCARD, END, SELECT, DESELECT, CONFIRM, CANCEL, SKIP, LEAVE, PROCEED };
enum class Page { TERMINAL, EVENT, MAP, COMBAT_REWARD, CARD_REWARD, GRID, HAND_SELECT, REST, CHEST,
                  SHOP_ROOM, SHOP_SCREEN, BOSS_REWARD, COMBAT, BOSS_INTERMISSION, COMPLETE };
struct TableLayout {
    const char *name;
    int rows, offset;
    std::vector<std::string> columns;
    int width() const { return static_cast<int>(columns.size()); }
};
const TableLayout &layout(Table id);
const nlohmann::json &policySchema();
Page policyPage(const Env &e);
void policyActions(const Env &e, PolicyFrame &frame, const float *legacy, const std::vector<int> &drawRows);
void encodePolicyCard(float *r, const CardInstance &c, const BattleContext *battle = nullptr);
struct PolicyFrame {
    std::vector<float> values;
    std::array<std::uint8_t, N_ACTIONS> mask{};
    std::array<int, N_ACTIONS> execution{}; // private to the host, never serialized
    PolicyFrame();
    float *row(Table id, int index = 0);
    void clear();
};
}
