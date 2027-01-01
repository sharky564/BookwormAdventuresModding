// The arena looks a boss's sounds up by name in gTimedModeRemappedSounds. A boss that changed
// chapter uses new names (see _sound_transforms), which stand for the same sounds.
def gMovedSound = function(new, old) {
	if (table.contains(gTimedModeRemappedSounds, old)) {
		gTimedModeRemappedSounds[new] = gTimedModeRemappedSounds[old];
	}
};
$NAMES