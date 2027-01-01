// The prologue's Scramble lesson leaves an arrow over the button until you scramble once,
// in every later chapter too. Take it down, including one left in an older save.
BattleEngine.ScrambleModUpdateArrow = BattleEngine.UpdateScrambleArrow;

function BattleEngine:UpdateScrambleArrow() {
	if (profile.Get("TutorialScrambleArrow", false)) {
		profile.Set("TutorialScrambleArrow", false);
	}
	self:ScrambleModUpdateArrow();
}
