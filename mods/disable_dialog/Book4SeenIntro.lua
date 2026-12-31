function Book4:HasInitialTileDialog(chapter) {
	if (chapter == nil) {
		chapter = GetSelectedChapter().mChapterNumber;
	}
	if (chapter == 2 or chapter == 8) {
		return Book@self:HasInitialTileDialog(chapter);
	}
	if (not :gTimedMode and not :gReplayMode and Tutorial.NeedsStageTutorial(chapter, 0)) {
		profile.Set("SeenStageDialog", {{mChapter = chapter, mStage = 0, mBook = mBookNum}});
	}
	return false;
}
