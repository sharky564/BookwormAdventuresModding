// "Extra half a heart of damage": the treasure builds that damage and lights up, but never
// hands the damage back to the attack.
$CLASS.BugFixProcessAttackEffects = $CLASS.ProcessAttackEffects;

function $CLASS:ProcessAttackEffects(creature, attackEffects) {
	self:BugFixProcessAttackEffects(creature, attackEffects);
	if (not ($WHEN)) {
		return nil;
	}
	for (k, e in attackEffects) {
		if (k ~= "n" and table.contains(e, "mWord") and e.mWord ~= "") {
			return {DamageEffect:new(0.5, "")};
		}
	}
	return nil;
}
