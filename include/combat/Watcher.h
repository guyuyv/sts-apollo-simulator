
#ifndef STS_WATCHER_H
#define STS_WATCHER_H

#include <cstdint>
#include <vector>

#include "constants/Cards.h"
#include "constants/PlayerStatusEffects.h"
#include "data_structure/fixed_list.h"

namespace sts {

    struct BattleContext;
    struct CardInstance;
    struct GameContext;
    struct Deck;

    // Watcher state that is not a PlayerStatus (adding PlayerStatus entries would move the observation's offsets).
    struct WatcherState {
        std::int16_t mantraGained = 0;
        std::int16_t mentalFortress = 0;  // MentalFortressPower amount
        std::int16_t rushdown = 0;        // RushdownPower (id Adaptation)
        std::int16_t nirvana = 0;         // NirvanaPower
        std::int16_t study = 0;           // StudyPower
        std::int8_t lastType = -1;
        std::int8_t prevType = -1;        // the one before it (Crush Joints, Follow-Up, Sash Whip, Sanctity)
        bool lessonLearnedInDeck = false;
        std::vector<std::uint8_t> deckUpgradable;   // master deck canUpgrade(), kept only with Lesson Learned in deck
        std::vector<std::int16_t> lessonUpgrades;   // master deck indices Lesson Learned upgraded, applied on exit
    };

    namespace watcher {
        // card use (BattleContext::use*Card default branches): false when the card is not handled here
        bool useCard(BattleContext &bc);
        bool canUse(const BattleContext &bc, const CardInstance &c, bool &result);   // card-specific canUse
        void recordCardPlayed(BattleContext &bc, CardType type);

        void changeStance(BattleContext &bc, Stance s);
        void applyMantra(BattleContext &bc, int amount);  // ApplyPowerAction(MantraPower).update (stackPower)
        void addMantra(BattleContext &bc, int amount);
        void scry(BattleContext &bc, int amount);
        void addScry(BattleContext &bc, int amount);
        void discardToHand(BattleContext &bc, std::int16_t uniqueId);   // DiscardToHandAction
        void masterReality(const BattleContext &bc, CardInstance &c);   // ShowCardAndAdd*Effect: upgrade with Master Reality

        // card select results (CardSelectTask SCRY, MEDITATE, OMNISCIENCE, WISH, STANCE_CHOICE, FOREIGN_INFLUENCE)
        void chooseScryCards(BattleContext &bc, const fixed_list<int, 10> &gridIdxs);   // grid 0 = draw pile top
        void chooseMeditateCards(BattleContext &bc, const fixed_list<int, 10> &discardIdxs);
        void chooseOmniscienceCard(BattleContext &bc, int gridIdx);   // grid order: BattleContext::seekGridOrder
        void chooseOption(BattleContext &bc, int idx);                // Wish options / Stance Potion
        void chooseForeignInfluenceCard(BattleContext &bc, int idx);  // 3 = skip

        // hooks
        void onRetained(BattleContext &bc, CardInstance &c);        // RestoreRetainedCardsAction: c.onRetained()
        void onCardDrawn(BattleContext &bc, const CardInstance &c);  // triggerWhenDrawn (Deus Ex Machina)
        void onGainedBlock(BattleContext &bc, int amount);          // powers onGainedBlock (Wave of the Hand)
        void foresight(BattleContext &bc, int amount);
        void atEndOfTurnPowers(BattleContext &bc);                  // Study (priority 5)
        void establishment(BattleContext &bc, int amount);
        void initBattle(BattleContext &bc, const GameContext &gc);  // Lesson Learned deck snapshot
        void exitBattle(const BattleContext &bc, Deck &deck);       // Lesson Learned master deck upgrades
    }

}

#endif //STS_WATCHER_H
