#include "env/PolicyFrame.h"
#include "constants/CardFacts.h"
#include "constants/MonsterIntents.h"
#include "constants/RelicPotionFacts.h"
#include <numeric>

namespace sts::env {
void encodePolicyCard(float *r, const CardInstance &c, const BattleContext *battle) {
    r[0]=1; r[1]=int(c.id); r[2]=c.getUpgradeCount(); r[3]=1; r[4]=c.isXCost() ? -1 : std::max(-2,int(c.costForTurn)); r[6]=c.requiresTarget();
    int damage=getBaseDamage(c.id,c.upgraded);
    int block=cardFacts[c.upgraded ? 1 : 0][int(c.id)][3];
    if (block<=0) block=-1;
    switch (c.id) {
        case CardId::STACK: block=(battle ? int(battle->cards.discardPile.size()) : 0)+(c.upgraded ? 3 : 0); break;
        case CardId::ESCAPE_PLAN: block=c.upgraded ? 5 : 3; break;
        case CardId::HALT: block=c.upgraded ? 4 : 3; break;
        case CardId::WISH: damage=c.upgraded ? 4 : 3; block=c.upgraded ? 8 : 6; break;
        case CardId::BLIZZARD: if (battle) damage=battle->player.frostChanneledThisCombat*(c.upgraded ? 3 : 2); break;
        case CardId::BODY_SLAM: if (battle) damage=battle->player.block; break;
        case CardId::MIND_BLAST: if (battle) damage=battle->cards.drawPile.size(); break;
        case CardId::CLAW: damage=(c.upgraded ? 5 : 3)+c.specialData; break;
        case CardId::GLASS_KNIFE: damage=std::max(0,(c.upgraded ? 12 : 8)-c.specialData); break;
        case CardId::RITUAL_DAGGER: damage=c.specialData; break;
        case CardId::GENETIC_ALGORITHM: block=c.specialData; break;
        default: break;
    }
    if (damage>=0) {
        r[9]=1; r[10]=damage;
        r[11]=battle ? std::max(0,int(battle->calculateCardDamageToPlayer(c,damage))) : damage;
    }
    if (block>=0) { r[12]=1; r[13]=block; r[14]=battle ? battle->calculateCardBlock(block) : block; }
}

void Env::observePolicy(PolicyFrame &f) const {
    f.clear();
    const Page page=policyPage(*this);
    // Reuse existing rule projections for status flags, class counters, intents and sparse choices.
    std::array<float,LEGACY_OBS_SIZE> old;
    observe(old.data());
    auto run=f.row(RUN);
    run[0]=1; run[1]=int(gc.cc); run[2]=gc.ascension; run[3]=gc.act; run[4]=gc.floorNum;
    run[5]=int(page);
    const bool emptyEntry=page==Page::MAP && gc.curMapNodeY<0 && (gc.act==2 || gc.act==4);
    run[6]=int(emptyEntry || gc.curRoom==Room::INVALID ? Room::NONE : gc.curRoom);
    if (page!=Page::MAP && (gc.curRoom==Room::EVENT || gc.floorNum==0)) run[7]=int(gc.curEvent);
    std::copy_n(old.data()+10,5,run+8);
    const bool victory=gc.screenState==ScreenState::VICTORY_ROOM;
    if (victory) run[7]=std::size(eventGameNames);
    run[13]=int((inBattle && gc.curRoom==Room::BOSS) || page==Page::COMPLETE || victory ? gc.info.encounter : gc.boss);
    run[14]=old[16]; std::copy_n(old.data()+22,4,run+15);
    if (gc.greenKey) run[17]=run[18]=-1;
    const bool selecting=inBattle && bc.inputState==InputState::CARD_SELECT;
    const bool grid=page==Page::GRID && !inBattle && gc.screenState==ScreenState::CARD_SELECT;
    if (selecting || grid) std::copy_n(old.data()+26,3,run+19);
    if (page==Page::HAND_SELECT) run[20]=std::clamp(run[20],1.f,10.f);
    if (gc.screenState==ScreenState::CALLING_BELL_CONFIRM) run[20]=1;
    if (page==Page::CARD_REWARD) run[20]=0;
    run[22]=matchFirst; run[23]=grid ? gc.info.previewCardIdx : -1;
    if (grid && gc.info.previewCardIdx>=0) --run[21];
    if (page==Page::CHEST) run[24]=gc.screenState==ScreenState::BOSS_RELIC_REWARDS ? 3 : int(gc.info.chestSize);
    run[25]=int(gc.outcome);
    if (leakControl==2) run[24]=gc.cardRng.counter;
    auto player=f.row(PLAYER);
    player[0]=1; std::copy_n(old.data(),3,player+1);
    // Combat growth is already visible in the master deck before combat ends.
    auto deck=gc.deck;
    if (inBattle) bc.updateCardsOnExit(deck);
    for (int i=0;i<deck.size();++i) {
        CardInstance card(deck.cards[i]);
        if (inBattle) for (int idx:bc.watcher.lessonUpgrades) if (idx==i) card.upgrade();
        encodePolicyCard(f.row(DECK,i),card);
    }
    // Implant is visible immediately; BattleContext writes it to the deck only at exit.
    if (inBattle && bc.monsters.arr[0].id==MonsterId::WRITHING_MASS && bc.monsters.arr[0].miscInfo &&
        !bc.player.hasRelic<RelicId::OMAMORI>()) {
        encodePolicyCard(f.row(DECK,deck.size()),CardInstance(Card(CardId::PARASITE)));
        ++run[15];
    }
    for (int i=0;i<gc.relics.size();++i) {
        const auto &r=gc.relics.relics[i]; auto dst=f.row(RELICS,i);
        dst[0]=1; dst[1]=int(r.id); dst[2]=1; dst[3]=shownRelicCounter(r,inBattle,bc,gc);
    }
    for (int i=0;i<run[14];++i) {
        auto dst=f.row(POTIONS,i); const auto p=inBattle ? bc.potions[i] : gc.potions[i];
        dst[0]=1; dst[1]=int(p); dst[4]=potionRequiresTarget(p);
        if (p!=Potion::EMPTY_POTION_SLOT && p!=Potion::INVALID) {
            const auto base=p==Potion::ENTROPIC_BREW ? run[14] : potionFacts[int(p)][0];
            dst[5]=1; dst[6]=base*(gc.hasRelic(RelicId::SACRED_BARK) ? 2 : 1);
        }
    }
    int count=0;
    if (gc.map) for (int y=0;y<15;++y) for (int x=0;x<7;++x) {
        const auto &n=gc.map->getNode(x,y);
        if ((!n.edgeCount && !n.parentCount) || n.room==Room::BOSS) continue;
        auto dst=f.row(MAP,count++); dst[0]=1; dst[1]=x; dst[2]=y; dst[3]=int(n.room);
        if (y<14) for (int i=0;i<n.edgeCount;++i) dst[4]+=1<<n.edges[i];
        dst[5]=x==gc.curMapNodeX && y==gc.curMapNodeY;
    }
    std::vector<int> drawRows;
    if (inBattle) {
        auto cl=old.data()+OBS_CLASS, pl=old.data()+OBS_PLAYER;
        std::copy_n(pl+2,5,player+4); player[6]=bc.turn+1;
        player[9]=cl[1]; player[10]=cl[2]; player[11]=cl[CLASS_SILENT];
        std::copy_n(cl+CLASS_DEFECT,10,player+12);
        for (int i=0;i<bc.player.orbSlots;++i) {
            auto dst=f.row(ORBS,i); dst[0]=1; dst[1]=int(bc.player.orbs[i]);
            dst[2]=bc.player.orbPassive(i); dst[3]=bc.player.orbEvoke(i);
        }
        int powerCount=0;
        auto power=[&](Table owner,int row,int id,float amount) {
            auto dst=f.row(POWERS,powerCount++);
            dst[0]=1; dst[1]=owner; dst[2]=row; dst[3]=id; dst[4]=amount;
            return dst;
        };
        for (int i=1;i<N_PLAYER_STATUS;++i) if (bc.player.hasStatusRuntime(PlayerStatus(i))) {
            const auto status=PlayerStatus(i);
            float amount=pl[N_PLAYER_BASE+i];
            if (status==PlayerStatus::WRAITH_FORM) amount=-amount;
            if (status==PlayerStatus::MASTER_REALITY || status==PlayerStatus::ELECTRO ||
                status==PlayerStatus::CONFUSED || status==PlayerStatus::SURROUNDED) amount=-1;
            power(PLAYER,0,i,amount);
        }
        for (const auto &[card,n]:bc.nightmares) {
            auto dst=power(PLAYER,0,N_PLAYER_STATUS,n); dst[5]=int(card.id); dst[6]=card.upgraded;
        }
        for (int i=0;i<bc.monsters.gameCount;++i) {
            int slot=bc.monsters.gameSlot[i]; auto dst=f.row(MONSTERS,i);
            dst[0]=1;
            if (slot<0) {
                const auto &oldMonster=bc.monsters.retired[i];
                dst[1]=int(oldMonster.id); dst[2]=oldMonster.hp; dst[3]=oldMonster.maxHp;
                dst[5]=1; dst[8]=int(Intent::NONE); continue;
            }
            if (slot>=bc.monsters.monsterCount) throw std::logic_error("invalid displayed monster slot");
            auto src=old.data()+OBS_MONSTERS+slot*MONSTER_W;
            std::copy_n(src,10,dst+1); --dst[1]; dst[8]=src[7] ? src[7]-1 : int(Intent::NONE);
            if (done()) { dst[8]=int(Intent::NONE); dst[9]=dst[10]=0; }
            if (dst[5] && !dst[6]) { dst[4]=0; continue; }
            for (int k=int(MonsterStatus::ARTIFACT);k<N_MONSTER_STATUS;++k)
                if (auto value=bc.monsters.arr[slot].shownPower(MonsterStatus(k),bc)) power(MONSTERS,i,k,*value);
        }
        const auto &cards=bc.cards;
        for (int i=0;i<cards.cardsInHand;++i) {
            auto dst=f.row(HAND,i); encodePolicyCard(dst,cards.hand[i],&bc);
            dst[5]=old[OBS_HAND+i*HAND_W+3]; dst[8]=cl[CLASS_RETAIN+i];
            if (page==Page::HAND_SELECT) dst[7]=old[OBS_HAND+i*HAND_W+5];
        }
        for (int i=0;i<cards.discardPile.size();++i) encodePolicyCard(f.row(DISCARD,i),cards.discardPile[i]);
        for (int i=0;i<cards.exhaustPile.size();++i) encodePolicyCard(f.row(EXHAUST,i),cards.exhaustPile[i]);
        using CardRow=std::array<float,15>;
        std::vector<std::pair<CardRow,int>> draw;
        for (const auto &card:cards.drawPile) {
            CardRow row{}; encodePolicyCard(row.data(),card);
            draw.emplace_back(row,draw.size());
        }
        if (leakControl!=1) std::sort(draw.begin(),draw.end());
        drawRows.resize(draw.size());
        for (int i=0;i<draw.size();++i) {
            std::copy_n(draw[i].first.data(),15,f.row(DRAW,i)); drawRows[draw[i].second]=i;
        }
    }
    if (!done()) policyActions(*this,f,old.data(),drawRows);
}
}
