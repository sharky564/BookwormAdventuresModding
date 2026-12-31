// Super Sutra and the Book of the Dead raise "all healing effects", but the game looks for
// Lex in the wrong place, so only potions got the bonus.
HealEffect.BugFixApply = HealEffect.Apply;

function HealEffect:Apply(creature) {
	local lLex = :gBattleEngine.mPlayerPtr;
	local lHeal = mHealAmt;
	if (not mOffensive and creature == lLex) {
		local lBonus = 0;
		for (k, t in lLex.mTreasures) {
			if (k ~= "n" and t.mEnabled) {
				lBonus += lHeal * t:ModifyHealEffectPct();
			}
		}
		mHealAmt = lHeal + common.DecimalCeil(lBonus, 0.25);
	}
	self:BugFixApply(creature);
	mHealAmt = lHeal;
}
