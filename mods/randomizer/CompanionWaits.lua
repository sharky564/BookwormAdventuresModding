// A new companion's scene comes before the chapter's own closing dialog.
BookManager.RandomizerOnVictoryComplete = BookManager.OnVictoryComplete;

function BookManager:OnVictoryComplete(stage) {
	if (self.mSelectedBook:PlayCompanionScene(stage)) {
		return true;
	}
	return self:RandomizerOnVictoryComplete(stage);
}
