#include "env/PolicyFrame.h"
#include <numeric>
#include <tuple>

namespace sts::env {
namespace {
using Task=CardSelectTask;
using Kind=ChoiceKind;
using Screen=ScreenState;
// Host-only navigation must not consume engine RNG or be sent to Env::step.
constexpr int OPEN_BOSS=-6, CLOSE_BOSS=-7, FINISH_ROOM=-5, CLOSE_REWARD=-2, OPEN_SHOP=-3, CLOSE_SHOP=-4, OPEN_REWARD=N_ACTIONS;
}
Page policyPage(const Env &e) {
    if (e.done()) return Page::TERMINAL;
    if (e.roomPrompts) return e.gc.curRoom==Room::REST ? Page::REST : Page::EVENT;
    if (e.inBattle) {
        if (e.bc.inputState!=InputState::CARD_SELECT) return Page::COMBAT;
        switch (e.bc.cardSelectInfo.cardSelectTask) {
            case Task::DISCOVERY: case Task::CODEX: case Task::FOREIGN_INFLUENCE:
            case Task::WISH: case Task::STANCE_CHOICE: return Page::CARD_REWARD;
            case Task::SCRY: case Task::SEEK: case Task::OMNISCIENCE: case Task::EXHUME:
            case Task::HEADBUTT: case Task::HOLOGRAM: case Task::MEDITATE: case Task::LIQUID_MEMORIES_POTION:
            case Task::SECRET_TECHNIQUE: case Task::SECRET_WEAPON: return Page::GRID;
            default: return Page::HAND_SELECT;
        }
    }
    switch (e.gc.screenState) {
        case Screen::EVENT_SCREEN: return Page::EVENT;
        case Screen::MAP_SCREEN: return Page::MAP;
        case Screen::REWARDS: return e.rewardIndex<0 ? Page::COMBAT_REWARD : Page::CARD_REWARD;
        case Screen::BOSS_RELIC_REWARDS: return e.bossOpen && !e.gc.info.bossRelicTaken ? Page::BOSS_REWARD : Page::CHEST;
        case Screen::CARD_SELECT: case Screen::CALLING_BELL_CONFIRM: return Page::GRID;
        case Screen::SHOP_ROOM: return e.shopOpen ? Page::SHOP_SCREEN : Page::SHOP_ROOM;
        case Screen::TREASURE_ROOM: return Page::CHEST;
        case Screen::REST_ROOM: return Page::REST;
        case Screen::BOSS_INTERMISSION: return e.gc.info.encounter==e.gc.boss ? Page::BOSS_INTERMISSION : Page::COMPLETE;
        case Screen::VICTORY_ROOM: return Page::EVENT;
        default: throw std::logic_error("unmapped policy page");
    }
}

void policyActions(const Env &e,PolicyFrame &f,const float *legacy,const std::vector<int> &drawRows) {
    const auto &gc=e.gc; const auto &bc=e.bc;
    const auto page=policyPage(e);
    std::array<std::uint8_t,N_ACTIONS> valid;
    e.mask(valid.data());
    using Key=std::tuple<Verb,Table,int,Table,int>;
    std::vector<std::pair<Key,int>> actions;
    auto add=[&](Verb kind,int code,Table source=NONE,int row=-1,int target=-1) {
        if (source!=NONE && !f.row(source,row)[0]) throw std::logic_error("absent action source");
        int dest=-1;
        if (target>=0) {
            for (int j=0;j<bc.monsters.gameCount;++j) if (bc.monsters.gameSlot[j]==target) dest=j;
            if (dest<0 || !f.row(MONSTERS,dest)[7]) throw std::logic_error("absent action target");
        }
        actions.push_back({{kind,source,row,dest<0 ? NONE : MONSTERS,dest},code});
    };
    for (int a=0;a<ACT_END_TURN;++a) if (valid[a]) {
        if (a<ACT_POTION) add(Verb::PLAY,a,HAND,a/5,f.row(HAND,a/5)[6] ? a%5 : -1);
        else if (a<ACT_DISCARD) {
            int i=(a-ACT_POTION)/5; auto p=f.row(POTIONS,i); p[2]=1;
            add(Verb::USE,a,POTIONS,i,p[4] ? a%5 : -1);
        } else {
            int i=a-ACT_DISCARD; f.row(POTIONS,i)[3]=1; add(Verb::DISCARD,a,POTIONS,i);
        }
    }
    if (valid[ACT_END_TURN]) add(e.inBattle ? Verb::END : Verb::CANCEL,ACT_END_TURN);
    if (valid[ACT_CONFIRM]) add(gc.screenState==Screen::BOSS_INTERMISSION && !e.inBattle ? Verb::PROCEED : Verb::CONFIRM,ACT_CONFIRM);
    int count=0;
    auto choice=[&](Kind kind,int code,bool enabled,bool selected=false) {
        auto r=f.row(CHOICES,count); r[0]=1; r[1]=int(kind); r[2]=count; r[5]=enabled; r[6]=selected;
        if (enabled) add(selected ? Verb::DESELECT : Verb::SELECT,code,CHOICES,count);
        ++count; return r;
    };
    const bool shop=page==Page::SHOP_SCREEN;
    auto eventValues=[&](float *r,int i) {
        const auto v=gc.eventValues(i);
        r[9]=v.price; r[10]=v.param0; r[11]=v.param1; r[12]=v.loseHp;
    };
    const bool rewards=!e.inBattle && gc.screenState==Screen::REWARDS;
    if (page==Page::SHOP_ROOM) choice(Kind::OPEN_SHOP,OPEN_SHOP,true);
    if (shop) add(Verb::LEAVE,CLOSE_SHOP);
    if (rewards && e.rewardIndex>=0) {
        if (e.rewardIndex>=gc.info.rewardsContainer.cardRewardCount) throw std::out_of_range("absent card reward");
        add(Verb::SKIP,CLOSE_REWARD);
    }
    std::array<int,N_CHOICES> order;
    std::iota(order.begin(),order.end(),0);
    if (rewards && e.rewardIndex<0) {
        auto rank=[&](int i) {
            switch (Kind(int(legacy[OBS_CHOICES+i*CHOICE_W]))) {
                case Kind::GOLD: return 1;
                case Kind::RELIC: return gc.curRoom==Room::EVENT && gc.curEvent==Event::COLOSSEUM ? 0 : 2;
                case Kind::KEY: return 3;
                case Kind::POTION: return 4;
                default: return 5;
            }
        };
        std::stable_sort(order.begin(),order.end(),[&](int a,int b){return rank(a)<rank(b);});
    }
    if (page==Page::CHEST && gc.screenState==Screen::BOSS_RELIC_REWARDS) {
        if (!gc.info.bossRelicTaken) choice(Kind::OPEN_CHEST,OPEN_BOSS,true);
        add(Verb::PROCEED,ACT_CHOOSE+3);
    } else if (e.roomPrompts) {
        if (page==Page::REST) add(Verb::PROCEED,FINISH_ROOM);
        else if (gc.screenState==Screen::EVENT_SCREEN &&
                 (gc.curEvent==Event::THE_SSSSSERPENT || gc.curEvent==Event::MYSTERIOUS_SPHERE))
            choice(Kind::EVENT_OPTION,ACT_CHOOSE,true);
        else choice(Kind::EVENT_OPTION,FINISH_ROOM,true);
    } else if (page==Page::EVENT && gc.curEvent==Event::SHINING_LIGHT) {
        for (const auto &option:e.shiningLightChoices()) {
            auto r=choice(Kind::EVENT_OPTION,option.action,option.enabled);
            r[7]=count-1; r[12]=option.lose_hp.value_or(0); r[13]=option.upgrade_random_count.value_or(0);
        }
    } else if (!e.inBattle && gc.screenState==Screen::VICTORY_ROOM) {
        choice(Kind::EVENT_OPTION,ACT_CHOOSE,true);
    } else if (page==Page::EVENT && (gc.curEvent==Event::WING_STATUE ||
                                     (gc.curEvent==Event::TOMB_OF_LORD_RED_MASK && !valid[ACT_CHOOSE]) ||
                                     (gc.curEvent==Event::FALLING && !valid[ACT_CHOOSE+3]) ||
                                     gc.curEvent==Event::THE_CLERIC || gc.curEvent==Event::FORGOTTEN_ALTAR ||
                                     gc.curEvent==Event::WE_MEET_AGAIN)) {
        const int slots=gc.curEvent==Event::WE_MEET_AGAIN ? 4 : 3;
        for (int i=0;i<slots;++i) {
            auto r=choice(Kind::EVENT_OPTION,ACT_CHOOSE+i,valid[ACT_CHOOSE+i]);
            r[7]=i;
            eventValues(r,i);
        }
    } else for (int index:order) {
        // CM lists purge first, but native shop slot 13 is always purge.
        int i=shop && index<=13 ? (index==0 ? 13 : index-1) : index;
        const auto q=legacy+OBS_CHOICES+i*CHOICE_W;
        auto kind=Kind(int(q[0])); int code=ACT_CHOOSE+i;
        bool enabled=valid[code];
        if (kind==Kind::NONE) {
            if (enabled) throw std::logic_error("legal action without candidate");
            continue;
        }
        if (page==Page::SHOP_ROOM && kind!=Kind::SKIP) continue;
        if (rewards) {
            if (kind==Kind::CARD || kind==Kind::SINGING_BOWL) {
                int group=int(q[3]);
                if (e.rewardIndex<0) {
                    if (kind==Kind::CARD && e.choiceAction(i).getIdx2()==0) choice(Kind::CARD_REWARD,OPEN_REWARD+group,true);
                    continue;
                }
                if (group!=e.rewardIndex) continue;
            } else if (e.rewardIndex>=0) continue;
        }
        if (kind==Kind::CANCEL) { if (enabled) add(Verb::CANCEL,code); continue; }
        if (kind==Kind::SKIP) {
            if (page==Page::BOSS_REWARD) code=CLOSE_BOSS;
            if (enabled && !shop) add(rewards || page==Page::SHOP_ROOM || page==Page::CHEST ? Verb::PROCEED : Verb::SKIP,code);
            continue;
        }
        const bool preview=!e.inBattle && gc.screenState==Screen::CARD_SELECT && gc.info.previewCardIdx>=0;
        const bool picked=preview || (kind==Kind::MATCH_CARD && i==e.matchFirst) ||
            (e.inBattle && std::find(e.multiSel.begin(),e.multiSel.end(),i)!=e.multiSel.end());
        auto r=choice(kind,code,enabled,picked);
        if (shop) r[9]=q[3];
        switch (kind) {
            case Kind::EVENT_OPTION:
                r[7]=count-1; // visible index, not a multi-stage event's internal branch
                if (page==Page::EVENT) eventValues(r,i);
                break;
            case Kind::NEOW_OPTION: r[7]=q[1]-1; r[10]=q[2]-1; break;
            case Kind::MAP_NODE: r[7]=q[1]; r[10]=q[2]-1; break;
            case Kind::MATCH_CARD: r[7]=std::max(0.f,q[1]-1); r[10]=enabled; break;
            case Kind::RELIC: case Kind::POTION: r[7]=q[1]-1; break;
            case Kind::CARD: {
                Table table=NONE; int row=-1;
                if (page==Page::HAND_SELECT) { table=HAND; row=i; }
                else if (page==Page::GRID && e.inBattle) {
                    auto task=bc.cardSelectInfo.cardSelectTask;
                    if (task==Task::SCRY) { table=DRAW; row=drawRows.at(drawRows.size()-1-i); }
                    else if (task==Task::SEEK || task==Task::OMNISCIENCE || task==Task::SECRET_TECHNIQUE || task==Task::SECRET_WEAPON) {
                        int order[CardManager::MAX_GROUP_SIZE];
                        int n=task==Task::SEEK || task==Task::OMNISCIENCE ? bc.seekGridOrder(order) : bc.drawGridOrder(order);
                        if (i>=n) throw std::logic_error("absent draw choice");
                        table=DRAW; row=drawRows.at(order[i]);
                    } else { table=task==Task::EXHUME ? EXHAUST : DISCARD; row=i; }
                } else if (!e.inBattle && gc.screenState==Screen::CARD_SELECT) {
                    row=gc.info.toSelectCards[preview ? gc.info.previewCardIdx : i].deckIdx;
                    if (row>=0) table=DECK;
                }
                float card[15]{};
                if (table!=NONE) {
                    auto src=f.row(table,row);
                    if (!src[0] || src[1]!=q[1]-1) throw std::logic_error("candidate reference mismatch");
                    r[3]=table; r[4]=row; std::copy_n(src,15,card);
                } else encodePolicyCard(card,CardInstance(CardId(int(q[1])-1),q[2]!=0));
                r[7]=card[1]; r[8]=card[2]; r[14]=card[3]; r[15]=card[4]; std::copy_n(card+9,6,r+16);
                break;
            }
            default: r[7]=q[1]; break;
        }
    }
    if (actions.empty()) throw std::logic_error("nonterminal frame without actions");
    std::sort(actions.begin(),actions.end());
    for (int i=0;i<actions.size();++i) {
        auto &[key,code]=actions[i];
        if (i && key==actions[i-1].first) throw std::logic_error("duplicate policy action");
        auto [kind,src,s,dst,d]=key; auto a=f.row(ACTIONS,i);
        a[0]=1; a[1]=int(kind); a[2]=src; a[3]=s; a[4]=dst; a[5]=d;
        f.mask[i]=1; f.execution[i]=code;
    }
}

bool Env::stepPolicy(std::uint64_t generation,int action) {
    if (generation!=decisionId || action<0 || action>=N_ACTIONS || done()) return false;
    PolicyFrame f; observePolicy(f);
    if (!f.mask[action]) return false;
    gc.victoryDecisions=true;
    int code=f.execution[action];
    if (code==CLOSE_REWARD && directReward) {
        for (int i=0;i<choiceCount();++i) if (choiceAction(i).getRewardsActionType()==search::GameAction::RewardsActionType::SKIP) {
            code=ACT_CHOOSE+i; break;
        }
        if (code==CLOSE_REWARD) throw std::logic_error("missing direct reward skip");
    }
    // Agree and Open Sphere each defer the outcome until the following Continue/Fight.
    if (code==ACT_CHOOSE && gc.screenState==Screen::EVENT_SCREEN && !roomPrompts &&
        (gc.curEvent==Event::THE_SSSSSERPENT || gc.curEvent==Event::MYSTERIOUS_SPHERE))
        roomPrompts=1;
    else if (code==OPEN_BOSS || code==CLOSE_BOSS) bossOpen=code==OPEN_BOSS;
    else if (code==FINISH_ROOM) --roomPrompts;
    else if (code>=OPEN_REWARD) rewardIndex=code-OPEN_REWARD;
    else if (code==CLOSE_REWARD) rewardIndex=-1;
    else if (code==OPEN_SHOP || code==CLOSE_SHOP) shopOpen=code==OPEN_SHOP;
    else {
        const auto previous=policyPage(*this);
        const bool takeDirect=directReward && code>=ACT_CHOOSE;
        if (!step(code)) throw std::logic_error("unexecutable policy action");
        if (previous==Page::EVENT && code==ACT_CHOOSE) roomPrompts=0;
        // The event's direct card offer has no empty reward tray to click through.
        if (takeDirect && gc.screenState==Screen::REWARDS && gc.info.rewardsContainer.getTotalCount()==0) {
            if (!step(ACT_CHOOSE)) throw std::logic_error("empty reward tray cannot proceed");
            --steps; --decisionId;
        }
        if (code>=ACT_CHOOSE || gc.screenState!=Screen::REWARDS) { rewardIndex=-1; directReward=false; }
        if ((previous==Page::EVENT || previous==Page::REST) && gc.screenState==Screen::REWARDS &&
            gc.curEvent!=Event::SENSORY_STONE) {
            const auto &r=gc.info.rewardsContainer;
            if (r.cardRewardCount && !r.goldRewardCount && !r.potionCount && !r.relicCount) {
                rewardIndex=0; directReward=previous==Page::EVENT;
            }
        }
        if (gc.screenState!=Screen::BOSS_RELIC_REWARDS) bossOpen=false;
        // The engine has already returned control, but the original still allows potions before leaving.
        if (code>=ACT_CHOOSE && !done() && !inBattle) {
            if (gc.curRoom==Room::REST && gc.screenState==Screen::MAP_SCREEN) {
                for (int a=ACT_POTION; a<ACT_END_TURN; ++a) if (isValid(a)) roomPrompts=1;
            } else if (gc.curRoom==Room::EVENT) {
                if (previous==Page::MAP && gc.screenState==Screen::EVENT_SCREEN) {
                    switch (gc.curEvent) {
                        case Event::FACE_TRADER: case Event::FALLING: case Event::THE_NEST: roomPrompts=1; break;
                        case Event::MATCH_AND_KEEP: roomPrompts=2; break; // Continue, then Play before the first flip.
                        default: break;
                    }
                } else if (gc.screenState==Screen::MAP_SCREEN) {
                    switch (gc.curEvent) {
                        case Event::MASKED_BANDITS: roomPrompts=previous==Page::EVENT && code==ACT_CHOOSE ? 3 : 0; break;
                        case Event::CURSED_TOME: roomPrompts=previous==Page::COMBAT_REWARD; break;
                        case Event::FALLING: case Event::THE_NEST:
                        case Event::FACE_TRADER:
                        case Event::WE_MEET_AGAIN:
                        case Event::FORGOTTEN_ALTAR:
                        case Event::MATCH_AND_KEEP: roomPrompts=1; break;
                        case Event::AUGMENTER:
                        case Event::VAMPIRES:
                        case Event::THE_SSSSSERPENT: roomPrompts=1; break;
                        case Event::TOMB_OF_LORD_RED_MASK: roomPrompts=code!=ACT_CHOOSE+2; break;
                        case Event::GOLDEN_IDOL: roomPrompts=code>=ACT_CHOOSE+2; break;
                        case Event::UPGRADE_SHRINE:
                        case Event::SHINING_LIGHT: case Event::THE_CLERIC: case Event::SCRAP_OOZE:
                        case Event::WORLD_OF_GOOP: case Event::THE_WOMAN_IN_BLUE:
                        case Event::GOLDEN_SHRINE: case Event::WING_STATUE: case Event::BONFIRE_SPIRITS:
                        case Event::TRANSMORGRIFIER: case Event::DUPLICATOR:
                            roomPrompts=previous==Page::GRID || code==ACT_CHOOSE; break;
                        default: break;
                    }
                } else if (previous==Page::EVENT && gc.screenState==Screen::CARD_SELECT && gc.curEvent==Event::WING_STATUE)
                    roomPrompts=1;
            }
        }
        if (gc.screenState!=Screen::SHOP_ROOM && gc.screenState!=Screen::CARD_SELECT) shopOpen=false;
        return true;
    }
    ++decisionId; ++steps;
    return true;
}
}
