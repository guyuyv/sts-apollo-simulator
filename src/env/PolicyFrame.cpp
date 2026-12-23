#include "env/PolicyFrame.h"
#include "constants/MonsterIntents.h"
#include <sstream>

namespace sts::env {
using json = nlohmann::json;
namespace {
const auto tables = [] {
    std::vector<TableLayout> result;
    int offset = 0;
    auto add = [&](const char *name, int rows, const char *fields) {
        TableLayout t{name, rows, offset, {}};
        std::istringstream in(fields);
        for (std::string s; in >> s;) t.columns.push_back(s);
        offset += rows * t.width();
        result.push_back(std::move(t));
    };
    add("run", 1, "present character ascension act floor page room event x y red_key green_key blue_key boss potion_slots deck_size relic_count elite_x elite_y task pick_count picked match_first preview chest outcome");
    add("player", 1, "present hp max_hp gold block energy turn hand_size draw_size stance orb_slots retain_amount storm heatsinks machine_learning self_repair lightning frost mental_fortress rushdown nirvana study");
    const char *card = "present card_id upgrades cost_known cost playable targeted selected retain damage_known base_damage damage block_known base_block block";
    add("deck", Deck::MAX_SIZE, card);
    add("hand", CardManager::MAX_HAND_SIZE, card);
    for (auto name : {"draw", "discard", "exhaust"}) add(name, 2 * CardManager::MAX_GROUP_SIZE, card);
    add("monsters", MonsterGroup::MAX_GAME_LIST, "present monster_id hp max_hp block dead half_dead targetable intent damage hits");
    add("powers", N_PLAYER_STATUS + 5*N_MONSTER_STATUS + 10, "present owner_table owner_row power_id amount card_id upgrades");
    add("orbs", MAX_ORBS, "present orb_id passive evoke");
    add("relics", std::size(relicNames), "present relic_id counter_known counter");
    add("potions", 5, "present potion_id usable discardable targeted potency_known potency");
    add("map", 105, "present x y room edges current");
    add("choices", Deck::MAX_SIZE, "present kind position entity_table entity_row enabled selected id upgrades price param0 param1 lose_hp upgrade_count cost_known cost damage_known base_damage damage block_known base_block block");
    add("actions", N_ACTIONS, "legal kind source_table source_row target_table target_row");
    return result;
}();
int size() { return tables.back().offset + tables.back().rows * tables.back().width(); }
}
const TableLayout &layout(Table id) { return tables.at(id - 1); }
const json &policySchema() {
    static const auto schema = [] {
        json list = json::array();
        int id = 0;
        for (auto &t : tables) {
            json cols = json::array();
            for (auto &c : t.columns) {
                std::string applies = "present";
                if (c == "damage" || c == "base_damage") applies = id+1 == MONSTERS ? "attack_intent" : "damage_known";
                if ((c == "block" || c == "base_block") && id+1 != PLAYER && id+1 != MONSTERS) applies = "block_known";
                if (c == "cost" || c == "potency" || c == "counter") applies = c + "_known";
                if (id+1 == ACTIONS) applies = "legal";
                if (c == "present" || c == "legal") applies = "always";
                const char *unit = c == "gold" || c == "price" ? "gold" : c == "cost" || c == "energy" ? "energy" :
                    c == "hp" || c == "max_hp" || c == "lose_hp" ? "hp" : c.find("_row") != std::string::npos ? "row" : "integer";
                cols.push_back({{"name",c},{"type","float32"},{"unit",unit},{"applicability",applies}});
            }
            list.push_back({{"id",++id},{"name",t.name},{"offset",t.offset},{"rows",t.rows},{"columns",cols}});
        }
        json enums;
        enums["action"] = {"play","use","discard","end","select","deselect","confirm","cancel","skip","leave","proceed"};
        enums["page"] = {"TERMINAL","EVENT","MAP","COMBAT_REWARD","CARD_REWARD","GRID","HAND_SELECT","REST","CHEST","SHOP_ROOM","SHOP_SCREEN","BOSS_REWARD","COMBAT","BOSS_INTERMISSION","COMPLETE"};
        enums["choice"] = {"NONE","CARD","RELIC","POTION","GOLD","KEY","SKIP","MAP_NODE","EVENT_OPTION","NEOW_OPTION","REST_OPTION","CARD_REMOVE","OPEN_CHEST","MATCH_CARD","SINGING_BOWL","CANCEL","CARD_REWARD","OPEN_SHOP"};
        auto names = [&](const char *key, const auto &values) { enums[key] = std::vector<std::string>(std::begin(values), std::end(values)); };
        names("card",cardStringIds); names("character",characterClassEnumNames); names("monster",monsterIdStrings);
        names("relic",relicNames); names("potion",potionNames); names("intent",intentStrings); names("room",roomStrings);
        names("event",eventGameNames); names("boss",monsterEncounterStrings); names("player_power",playerStatusEnumStrings);
        enums["orb"] = {"EMPTY", "DARK", "FROST", "PLASMA", "LIGHTNING"};
        enums["event"].push_back("Spire Heart");
        enums["player_power"].push_back("NIGHTMARE");
        names("monster_power",monsterStatusEnumStrings); names("stance",stanceStrings);
        return json{{"version",OBS_VERSION},{"size",size()},{"tables",list},{"enums",enums}};
    }();
    return schema;
}
PolicyFrame::PolicyFrame() : values(size()) { clear(); }
float *PolicyFrame::row(Table id, int index) {
    const auto &t = layout(id);
    if (index < 0 || index >= t.rows) throw std::length_error(std::string(t.name) + " needs " + std::to_string(index+1) + " rows, limit " + std::to_string(t.rows));
    return values.data() + t.offset + index * t.width();
}
void PolicyFrame::clear() {
    std::fill(values.begin(),values.end(),0);
    mask.fill(0); execution.fill(-1);
    for (int i=0;i<N_ACTIONS;++i) { auto a=row(ACTIONS,i); a[3]=a[5]=-1; }
    for (int i=0;i<layout(POWERS).rows;++i) row(POWERS,i)[2]=-1;
    for (int i=0;i<layout(CHOICES).rows;++i) row(CHOICES,i)[4]=-1;
}
}
