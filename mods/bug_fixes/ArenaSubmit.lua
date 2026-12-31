// In the arena Volume 2 says yes to every word unless the enemy or a companion is attacking,
// so one sent while Lex is still swinging waits and then goes off by itself, even at the
// next boss. A first answer of "false" has the game also check that the fight is idle, as
// it does everywhere else and in the first game's arena.
BattleEngine.BugFixCanSubmitTiles = BattleEngine.CanSubmitTiles;

function BattleEngine:CanSubmitTiles() {
	if (not :gTimedMode) {
		return self:BugFixCanSubmitTiles();
	}
	local lForce, lCan = self:BugFixCanSubmitTiles();
	return false, lCan;
}
