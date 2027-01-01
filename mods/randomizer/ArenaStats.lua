// The arena uses the same bosses as the chapters. Balancing a boss for the chapter it moved
// to shouldn't change it there, so in the arena it gets its own health and XP back.
$CLASS.mArenaHealth = $HEALTH;
$CLASS.mArenaXP = $XP;
$CLASS.RandomizerNew = $CLASS.new;

function $CLASS:new() {
	local lBoss = self:RandomizerNew();
	if (:gTimedMode) {
		lBoss:SetHealth(self.mArenaHealth, self.mArenaHealth);
		lBoss.mXP = self.mArenaXP;
	}
	return lBoss;
}
