// The game calls this with the tiles a word has just brought in, once their letters are set.
BattleEngine.BugFixCreateBonusTiles = BattleEngine.CreateBonusTiles;

function BattleEngine:CreateBonusTiles(...) {
	if (mEnemyPtr ~= nil and mEnemyPtr.BugFixLetters ~= nil) {
		local lTiles = {};
		for (i < arg.n) {
			lTiles[i] = :gTileTable[arg[i]];
		}
		mEnemyPtr:BugFixLetters(mEnemyPtr:GetCreaturePuzzleWord(), lTiles, false);
	}
	self:BugFixCreateBonusTiles(unpack(arg));
}
