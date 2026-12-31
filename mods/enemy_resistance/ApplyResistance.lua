// Damage Lex deals, cut by 4% for each enemy before this one in the campaign. Damage to Lex,
// healing and the first full book are left alone.
function CreatureBaseClass:ApplyResistance(amt) {
	if (amt <= 0 or :gBattleEngine == nil or self != :gBattleEngine.mEnemyPtr) {
		return amt;
	}
	if (:gBookManager == nil or :gBookManager.mSelectedBook == nil) {
		return amt;
	}
	local lBook = :gBookManager.mSelectedBook.mBookNum;
	if (lBook < 2 or lBook == 4) {
		return amt;
	}
	local lChapObj = :gBookManager.mSelectedBook.mSelectedChapter;
	local lChap = -1;
	if (lChapObj != nil and lChapObj.mChapterNumber != nil) {
		lChap = lChapObj.mChapterNumber;
	}
	local lStage = 1;
	if (:gBattleEngine.mStageNum != nil) {
		lStage = :gBattleEngine.mStageNum;
	}
	// enemies met before each chapter of the book
	local lOffset;
	if (lBook == 2) {
		lOffset = {0, 6, 12, 17, 18, 23, 28, 33, 38, 43};
	} else if (lBook == 3) {
		lOffset = {48, 53, 58, 63, 68, 73, 78, 82, 87, 92};
	} else if (lBook == 5) {
		lOffset = {0, 5, 10, 15, 20, 25, 30, 31, 36, 41};
	} else {
		lOffset = {46, 51, 56, 61, 66, 71, 76, 77, 82, 87};
	}
	local lBase = lOffset[lChap - 1];
	if (lBase == nil) {
		lBase = lOffset[9];
	}
	local lNum = lBase + lStage - 1;
	if (lNum > 0) {
		amt = :common.DecimalFloor(amt / (1.0 + 0.04 * lNum), 0.25);
		if (amt < 0.25) {
			amt = 0.25;
		}
	}
	return amt;
}
