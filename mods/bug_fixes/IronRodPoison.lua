// The Iron Rod adds 2 turns to new poison but only 1 to poison on an enemy that already has it.
IronRod.BugFixProcessAttackEffects = IronRod.ProcessAttackEffects;

function IronRod:ProcessAttackEffects(creature, attackEffects) {
	self:BugFixProcessAttackEffects(creature, attackEffects);
	if (:gBattleEngine.mPlayerPtr:HasStasis()) {
		return nil;
	}
	local lPoison = PoisonAilment:new(1, 1, 1, 1, true);
	for (k, e in attackEffects) {
		if (k ~= "n" and e:IsCompatibleWith(lPoison)) {
			e.mDuration++;
		}
	}
	return nil;
}
