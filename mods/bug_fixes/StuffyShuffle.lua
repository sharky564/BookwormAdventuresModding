// Step 4 of the prologue teaches Scramble after Stuffy fills the rack with bad letters, but
// that attack starts one short of certain, so now and then he just hits Lex and the lesson
// complains about a perfectly good rack.
Stuffy.BugFixSetupHead = Stuffy.SetupHead;

function Stuffy:SetupHead(init_attacks) {
	// The game also calls this while Stuffy is being built and has no methods of his own yet.
	Stuffy@self:BugFixSetupHead(init_attacks);
	if (mHead == 4) {
		for (k, a in mAttacks) {
			if (k ~= "n" and a.mLore == "Tile Shuffle") {
				a.mRateCounter = a.mMax;
			}
		}
	}
}
