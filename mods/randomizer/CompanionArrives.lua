// The scene a companion first appears in (Mother Goose climbs out of the pot, and so on)
// belongs to one chapter. Play it wherever the shuffle gives the companion, unless the
// chapter ends with a scene of its own. As in the game, it waits on its first frame while
// Lex walks up and the new companion is announced, then plays, then the chapter's dialog.
//
// The chapters those scenes belong to keep them as part of the story. If they give something
// else, that stands there while it is announced, and the scene fades in as it leaves.
def gCompanionScenes = {};
gCompanionScenes["Mother Goose"] = {mHome = "GooseStew", mFile = "MotherGooseStewpot", mX = 0, mY = -65, mFrames = {"ESCAPE"}, mIdle = "IDLE"};
gCompanionScenes["Cheshire Cat"] = {mHome = "Cat", mFile = "CheshireCatSmile", mX = 200, mY = 0, mFrames = {"ANIMLOOP1"}, mIdle = "IDLE"};
gCompanionScenes["Master Wong"] = {mHome = "SifuGang", mFile = "SifuGang", mX = 50, mY = 0, mFrames = {"KICK ATTACK"}, mIdle = false};
gCompanionScenes["Monkey King"] = {mHome = "Crowned", mFile = "EmperorandKing", mX = 0, mY = 0, mFrames = {"ENTER", "CROWNED"}, mIdle = false};
gCompanionScenes["Herbert"] = {mHome = "Wells", mFile = "WellsinChains", mX = 0, mY = -60, mFrames = {"ANIM1LOOP"}, mIdle = "IDLE"};
gCompanionScenes["Skeletrox"] = {mHome = "SkeleSkull", mFile = "SkeleskullRevives", mX = 0, mY = -60, mFrames = {"ANIMLOOP1"}, mIdle = "IDLE"};

Book.mCompanionScene = false;
Book.mAwardBeforeScene = false; // this chapter's story scene waits for its award to leave
Book.RandomizerFinishedOffAllEnemies = Book.FinishedOffAllEnemies;
Book.RandomizerHasVictoryCompleteDialog = Book.HasVictoryCompleteDialog;
Book.RandomizerChapterCompleted = Book.ChapterCompleted;

function Book:FinishedOffAllEnemies() {
	self:RandomizerFinishedOffAllEnemies();
	def self.mCompanionScene = false;
	def self.mAwardBeforeScene = false;
	if (:gReplayMode or :gTimedMode) {
		return;
	}
	local lScene = nil;
	if (:gBattleEngine.mAltarIsCompanion) {
		lScene = :gCompanionScenes[:gBattleEngine.mPlayerPtr.mLastTreasureName];
	}
	if (mCurrentCutScene ~= nil) {
		if (mCurrentCutScene.mChapNum == 3 or mCurrentCutScene.mChapNum == 7) {
			mAwardBeforeScene = lScene == nil or mCurrentCutScene ~= mCutScenes[lScene.mHome];
			mCurrentCutScene.mDrawFunc = :Book.DrawStoryScene;
		}
		return;
	}
	if (lScene == nil) {
		return;
	}
	local lPAM = :PAMAnimator:new("images/pam/" .. lScene.mFile .. ".pam", "Book.CutScenePAMListener");
	def self.mCompanionScene = {mPAM = lPAM, mXOff = :gAppWidth + lScene.mX, mYOff = lScene.mY,
		mUpdateFunc = :Book.UpdateCompanionScene, mDrawFunc = :Book.DefaultCutSceneDraw,
		mPAMListener = :Book.CompanionSceneStopped, mChapNum = self:GetSelectedChapter().mChapterNumber,
		mFrames = lScene.mFrames, mIdle = lScene.mIdle, mNext = 0, mWait = 0, mStage = 0, mPlayed = false};
	mCurrentCutScene = mCompanionScene;
	mPlayingCutScene = true;
	lPAM:Play(lScene.mFrames[0]);
	lPAM:Play(9999999); // hold the first frame, as the game does
}

function Book.DrawStoryScene(g, scene) {
	local lAlpha = 255;
	if (gBookManager.mSelectedBook.mAwardBeforeScene) {
		lAlpha = gBattleEngine:AwardLeaving();
	}
	if (lAlpha > 0) {
		sexy.SetPopAnimColor(scene.mPAM.mAnimId, {r = 255, g = 255, b = 255, a = lAlpha});
		Book.DefaultCutSceneDraw(g, scene);
	}
}

function Book:HasVictoryCompleteDialog(chapter, stage, ignore_if_seen) {
	if (mCompanionScene and not mCompanionScene.mPlayed) {
		return true;
	}
	return self:RandomizerHasVictoryCompleteDialog(chapter, stage, ignore_if_seen);
}

// True if there is a scene to play; the chapter goes on when it is over.
function Book:PlayCompanionScene(stage) {
	if (not mCompanionScene or mCompanionScene.mPlayed) {
		return false;
	}
	mCompanionScene.mPlayed = true;
	mCompanionScene.mStage = stage;
	mCompanionScene.mNext = 1;
	mCompanionScene.mPAM:Play(mCompanionScene.mFrames[0]);
	return true;
}

function Book.CompanionSceneStopped(id, command, parameter, anim) {
	local lScene = gBookManager.mSelectedBook.mCompanionScene;
	if (command ~= "STOPPED" or not lScene or not lScene.mPlayed) {
		return;
	}
	anim.mDone = true;
	if (lScene.mNext < *lScene.mFrames) {
		anim:Play(lScene.mFrames[lScene.mNext]);
		lScene.mNext = lScene.mNext + 1;
		return;
	}
	if (lScene.mWait == 0) {
		lScene.mWait = 1;
	}
	if (lScene.mIdle) {
		anim:Play(lScene.mIdle);
	}
}

function Book.UpdateCompanionScene(scene) {
	scene.mPAM:Update();
	if (scene.mWait == 0) {
		return;
	}
	scene.mWait = scene.mWait + 1;
	if (scene.mWait == 60) {
		local lBook = gBookManager.mSelectedBook;
		if (not lBook:HasVictoryCompleteDialog(nil, scene.mStage, true) or not lBook:OnVictoryComplete(scene.mStage)) {
			if (not convpanel.Active()) {
				BattleEngine.TreasureDialogDone();
			}
		}
	}
}

function Book:ChapterCompleted(chap_num, lex_won, from_options) {
	if (mCompanionScene) {
		sexy.DeletePopAnim(mCompanionScene.mPAM.mAnimId);
		def self.mCompanionScene = false;
	}
	self:RandomizerChapterCompleted(chap_num, lex_won, from_options);
}
