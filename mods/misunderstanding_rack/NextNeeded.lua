// The letter tile t should get: the first one of MISUNDERSTANDING the rest of the rack
// lacks, or the game's own letter c outside campaign fights.
function TileEngine:NextNeeded(t, c) {
	if (:gMiniGame != nil or :gTimedMode or c == "?" or :gBookManager == nil) {
		return c;
	}
	local lBook = :gBookManager.mSelectedBook;
	if (lBook == nil or lBook.mSelectedChapter == nil or lBook.mBookNum == 0) {
		return c;
	}
	local lHave = {};
	for (k, lTile in :gTileTable) {
		if (k != "n" and k != t and lTile.mLetter != nil) {
			lHave[lTile.mLetter] = (lHave[lTile.mLetter] or 0) + 1;
		}
	}
	local lLetters = {"M", "I", "S", "U", "N", "D", "E", "R", "T", "A", "G"};
	local lCounts = {1, 2, 2, 1, 3, 2, 1, 1, 1, 1, 1};
	for (i < 11) {
		if ((lHave[lLetters[i]] or 0) < lCounts[i]) {
			return lLetters[i];
		}
	}
	return "N";
}
