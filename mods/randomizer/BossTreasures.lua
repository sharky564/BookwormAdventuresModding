// The chapter gives its treasure, whoever fights last in it. A boss that moved into the
// middle of a chapter gives none, and whoever took the last place gives the chapter's own.
BattleEngine.RandomizerSetupEnemy = BattleEngine.SetupEnemy;

function BattleEngine:SetupEnemy(is_attacker, enemy_name, mid_boss, final_boss) {
	self:RandomizerSetupEnemy(is_attacker, enemy_name, mid_boss, final_boss);
	if (:gTimedMode) {
		return;
	}
	if (not final_boss) {
		mEnemyPtr.mTreasure = nil;
		return;
	}
	local lTreasures = {$TREASURES};
	local lChapter = "b" .. :gBookManager.mSelectedBook.mBookNum .. "c" .. :gBookManager:GetSelectedChapter().mChapterNumber;
	if (lTreasures[lChapter] ~= nil) {
		mEnemyPtr.mTreasure = lTreasures[lChapter]:new();
	}
}
