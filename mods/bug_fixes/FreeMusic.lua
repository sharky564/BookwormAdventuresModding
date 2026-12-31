// The game opens a chapter's two songs again on every visit and loses the ones it had open.
Book.BugFixLoadChapterResources = Book.LoadChapterResources;

function Book:LoadChapterResources(chapter, continuing_from_checkpoint) {
	if (not continuing_from_checkpoint and chapter.mSongId ~= nil) {
		:gCApp:UnloadMusic(int(chapter.mSongId .. 0));
		:gCApp:UnloadMusic(int(chapter.mSongId .. 1));
	}
	self:BugFixLoadChapterResources(chapter, continuing_from_checkpoint);
}
