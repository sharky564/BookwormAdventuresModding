// A story cutscene borrows its art from the boss that normally ends the chapter. When that
// boss fights elsewhere, load it here too so the scene can still play.
Book.RandomizerGetChapterScripts = Book.GetChapterScripts;

function Book:GetChapterScripts(chapter) {
	local lScripts = self:RandomizerGetChapterScripts(chapter);
	local lOwners = {$OWNERS};
	local lOwner = lOwners["b" .. mBookNum .. "c" .. chapter.mChapterNumber];
	if (lOwner ~= nil) {
		lScripts[*lScripts] = lOwner;
	}
	return lScripts;
}
