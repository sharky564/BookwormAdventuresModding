// Saves which head a boss is on together with its health, the rack and the rest.
main.BugFixSaveUserData = main.SaveUserData;

function main.SaveUserData(end_battle, write_to_disk) {
	if (not end_battle and not gTimedMode and gBattleEngine ~= nil and gBattleEngine.mEnemyPtr ~= nil and profile.Get("CurrentBook", false) ~= 0) {
		local lBoss = gBattleEngine.mEnemyPtr;
		if (table.contains(lBoss, "mNumHeads") and lBoss.mHead <= lBoss.mNumHeads) {
			// Now and then the game saves after a head is beaten but before it is gone. That save would skip
			// the boss's turn as well; the next turn's own save covers everything in it.
			if (lBoss.mHeadDying or lBoss.mHealth <= 0) {
				return;
			}
			local lKey = "HeadNum";
			if ($REPLAY) {
				lKey = "ReplayHeadNum";
			}
			profile.Set(lKey, lBoss.mHead);
		}
	}
	main.BugFixSaveUserData(end_battle, write_to_disk);
}
