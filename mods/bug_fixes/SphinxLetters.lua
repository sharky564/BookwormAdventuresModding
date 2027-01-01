// Every riddle's answer should be on the board. The game writes the letters it lacks over new
// tiles without checking what it overwrites, so it could wipe out one letter of the answer to
// add another. These put back whatever is still missing, sparing the tiles the answer needs.

// `word` without its first `c`.
function SphinxPuzzle:BugFixWithout(word, c) {
	local lAt = string.find(word, c, 0, true);
	if (lAt == nil) {
		return word;
	}
	return string.sub(word, 0, lAt) .. string.sub(word, lAt + 1, string.len(word));
}

// The tiles to give letters to, as gTileTable entries; the rest of the board stays as it is.
function SphinxPuzzle:BugFixLetters(word, tiles, shuffle) {
	local lMissing = word;
	for (i < :gTilesHigh) {
		for (j < :gTilesWide) {
			local lPtr = :gBoard:GridGetTile(j, i);
			if (lPtr ~= nil) {
				local lTile = :gTileTable[lPtr];
				local lNew = false;
				for (n < *tiles) {
					lNew = lNew or tiles[n] == lTile;
				}
				if (not lNew) {
					lMissing = self:BugFixWithout(lMissing, lTile.mLetter);
				}
			}
		}
	}
	local lFree = {};
	for (n < *tiles) {
		local lRest = self:BugFixWithout(lMissing, tiles[n].mLetter);
		if (lRest == lMissing) {
			lFree[*lFree] = tiles[n];
		}
		lMissing = lRest;
	}
	for (i < string.len(lMissing)) {
		if (*lFree == 0) {
			return;
		}
		local lPick = 0;
		if (shuffle) {
			lPick = sexy.NextRand() % *lFree;
		}
		lFree[lPick]:SetLetter(string.sub(lMissing, i, 1));
		table.removeidx(lFree, lPick);
	}
}

SphinxPuzzle.BugFixOpening = SphinxPuzzle.HasBeenCreated;

function SphinxPuzzle:HasBeenCreated() {
	local lFirst = not :gTimedMode and (not profile.KeyExists("FirstTimeSphinx") or profile.Get("FirstTimeSphinx"));
	self:BugFixOpening();
	if (lFirst) {
		local lTiles = {};
		for (i < :gTilesHigh) {
			for (j < :gTilesWide) {
				local lPtr = :gBoard:GridGetTile(j, i);
				if (lPtr ~= nil) {
					lTiles[*lTiles] = :gTileTable[lPtr];
				}
			}
		}
		self:BugFixLetters(mPuzzleWords[0] .. "WH", lTiles, true);
		:gTileEngine:SaveGridState(false);
	}
}
