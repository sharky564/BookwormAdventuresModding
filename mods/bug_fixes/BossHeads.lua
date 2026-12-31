// Bosses with several heads. The game saves the next head the moment one dies, but the
// health, rack and turn only when Lex's next turn starts. Quit in between and the next head
// comes back with the old head's last bit of health, and Lex to move. Here the head is
// saved with the rest (SaveHead.lua), so quitting goes back to the turn that killed it.
// Adventure Replay gets a key of its own, so it can't move the head of an adventure fight.
$CLASS.BugFixDie = $CLASS.Die;
$CLASS.BugFixHasBeenCreated = $CLASS.HasBeenCreated;

function $CLASS:Die() {
	local lSaved = nil;
	if (profile.KeyExists("HeadNum")) {
		lSaved = profile.Get("HeadNum");
	}
	self:BugFixDie();

	local lReplay = $REPLAY;
	if (mHead <= mNumHeads or :gTimedMode or lReplay) {
		if (lSaved == nil) {
			profile.Delete("HeadNum");
		}
		else {
			profile.Set("HeadNum", lSaved);
		}
	}
	if (lReplay and mHead > mNumHeads) {
		profile.Delete("ReplayHeadNum");
	}
}

function $CLASS:HasBeenCreated() {
	if (:gTimedMode) {
		self:BugFixHasBeenCreated();
		return;
	}
	local lReplay = $REPLAY;
	local lPrepend = "";
	if (lReplay) {
		lPrepend = "Replay";
	}
	local lSaved = nil;
	if (profile.KeyExists("HeadNum")) {
		lSaved = profile.Get("HeadNum");
	}
	// Only a fight that was saved part-way has a head to go back to. Beating the last head
	// leaves a flag behind for good, so replaying the chapter began at that last head.
	local lHead = nil;
	if (profile.Get(lPrepend .. "InGame", false) and profile.KeyExists(lPrepend .. "EnemyHealth")) {
		if (profile.KeyExists(lPrepend .. "HeadNum")) {
			lHead = profile.Get(lPrepend .. "HeadNum");
		}
	}
	else {
		profile.Delete("$FLAG");
	}
	if (lHead == nil) {
		profile.Delete("HeadNum");
	}
	else {
		profile.Set("HeadNum", lHead);
	}
	self:BugFixHasBeenCreated();
	if (lReplay) {
		if (lSaved == nil) {
			profile.Delete("HeadNum");
		}
		else {
			profile.Set("HeadNum", lSaved);
		}
	}
}
