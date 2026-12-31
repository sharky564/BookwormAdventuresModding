// The Gumdrop Necklace and the Iron Rod make poison last longer, and try to do the same for
// a garnet's power-down, but the garnet applies it before they get to see it.
GarnetTile.BugFixApplyEffects = GarnetTile.ApplyEffects;

function GarnetTile:ApplyEffects(creature) {
	local lExtra = 0;
	local lLex = :gBattleEngine.mPlayerPtr;
	if (creature == lLex and not lLex:HasStasis()) {
		for (k, t in lLex.mTreasures) {
			if (k ~= "n" and t.mEnabled) {
				if (t.mName == "Gumdrop Necklace") {
					lExtra += 1;
				}
				if (t.mName == "Collapsible Iron Rod") {
					lExtra += 2;
				}
			}
		}
	}
	if (lExtra == 0) {
		return self:BugFixApplyEffects(creature);
	}
	DamageMultiplierEffect:new(0.5, 2 + lExtra, true, true, false, true):Apply(creature);
	return nil;
}
