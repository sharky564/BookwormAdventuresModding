// Runs FreeAnimations.lua's clean-up as each fight starts, once its own animations are in use.
BattleEngine.BugFixInitChapterStart = BattleEngine.InitChapterStart;

function BattleEngine:InitChapterStart(booknum, continuing_from_checkpoint) {
	self:BugFixInitChapterStart(booknum, continuing_from_checkpoint);
	:PAMAnimator.BugFixSweep();
}
