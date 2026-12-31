function Book5:InitialTilesDone() {
	if (:gReplayMode and :gBattleEngine.mStageNum <= 1) {
		:gBattleEngine:IntroDialogComplete();
		return true;
	}
	return false;
}
