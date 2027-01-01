// Volume 2 only meets companions in chapters 3 and 7, where a story scene takes the altar's
// place on the right, so it draws no altar for a companion. Shuffled, a companion needs a place
// in other chapters: in its own scene (CompanionArrives.lua), or, where the chapter ends with
// another scene, standing. In chapters 3 and 7 the award stands there until it is announced,
// then makes way for the story scene.
BattleEngine.mRandomizerCompanion = false;
BattleEngine.RandomizerDrawAltar = BattleEngine.DrawAltar;
BattleEngine.RandomizerUpdateEndChapterState = BattleEngine.UpdateEndChapterState;
BattleEngine.RandomizerDestructor = BattleEngine.Destructor;

// 0 while the award is announced, up to 255 as the announcement fades away.
function BattleEngine:AwardLeaving() {
	if (mAltarFadeOutAmt >= 0) {
		return 0;
	}
	if (mAltarFadeOutLevel <= 0) {
		return 255;
	}
	return 255 - mAltarFadeOutLevel;
}

function BattleEngine:DrawAltar(g, awl) {
	local lChapter = :gBookManager:GetSelectedChapter().mChapterNumber;
	if (:gReplayMode or (lChapter ~= 3 and lChapter ~= 7)) {
		self:DrawAward(g, awl);
		return;
	}
	if (not :gBookManager.mSelectedBook.mAwardBeforeScene or self:AwardLeaving() == 255) {
		return;
	}
	// Make room for the story scene: slide out to the right.
	local lX = mAltarX;
	mAltarX = lX + self:AwardLeaving() * 1.3;
	self:DrawAward(g, awl);
	mAltarX = lX;
}

function BattleEngine:DrawAward(g, awl) {
	if (not mAltarIsCompanion) {
		self:RandomizerDrawAltar(g, awl);
		return;
	}
	if (:gBookManager.mSelectedBook.mCompanionScene) {
		return;
	}
	if (not mRandomizerCompanion) {
		local lFiles = {};
		lFiles["Mother Goose"] = "MotherGoose";
		lFiles["Cheshire Cat"] = "CheshireCat";
		lFiles["Master Wong"] = "MasterWong";
		lFiles["Monkey King"] = "MonkeyKing";
		lFiles["Herbert"] = "HGWells";
		lFiles["Skeletrox"] = "Skeleskull";
		def self.mRandomizerCompanion = :PAMAnimator:new("images/pam/" .. lFiles[mPlayerPtr.mLastTreasureName] .. ".pam");
		mRandomizerCompanion:Play("idle");
	}
	// The pictures are made for Lex's side of the arena, about 175 in from their left edge.
	g:PushState();
	g:ClearClipRect();
	g:SetClipRect(0, 27, :gAppWidth, 258);
	mRandomizerCompanion:Draw(g, mAltarX - 45, -60);
	g:PopState();
}

function BattleEngine:UpdateEndChapterState() {
	self:RandomizerUpdateEndChapterState();
	if (mRandomizerCompanion) {
		mRandomizerCompanion:Update();
	}
}

function BattleEngine:Destructor() {
	if (mRandomizerCompanion) {
		sexy.DeletePopAnim(mRandomizerCompanion.mAnimId);
		def self.mRandomizerCompanion = false;
	}
	self:RandomizerDestructor();
}
