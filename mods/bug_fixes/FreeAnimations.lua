// Every animation the scripts load has a copy inside the game that stays until the scripts
// ask for it to be deleted, and most of the time they just forget it. Let the table of
// animations stop holding on to them, then delete the game's copy of each one that no
// script can reach any more.
PAMAnimator.BugFixIds = {};
setmetatable(PAMAnimator.mAnimMap, {__mode = "v"});
PAMAnimator.BugFixInit = PAMAnimator.Init;
PAMAnimator.BugFixLoadPAMFile = PAMAnimator.LoadPAMFile;

function PAMAnimator:Init(pamFile, listener) {
	local t = self:BugFixInit(pamFile, listener);
	def :PAMAnimator.BugFixIds[t.mAnimId] = true;
	return t;
}

function PAMAnimator:LoadPAMFile(pamFile) {
	// Loading a second file into the same animation (Lex's hats) lost the first one.
	if (mFilename ~= nil and table.contains(:PAMAnimator.mAnimMap, mAnimId)) {
		sexy.DeletePopAnim(mAnimId);
		def :PAMAnimator.mAnimMap[mAnimId] = self;
	}
	PAMAnimator@self:BugFixLoadPAMFile(pamFile);
}

function PAMAnimator.BugFixSweep() {
	collectgarbage();
	local lGone = {};
	for (id, v in PAMAnimator.BugFixIds) {
		if (not table.contains(PAMAnimator.mAnimMap, id)) {
			lGone[*lGone] = id;
		}
	}
	for (i < *lGone) {
		sexy.DeletePopAnim(lGone[i]);
		def PAMAnimator.BugFixIds[lGone[i]] = nil;
	}
}
