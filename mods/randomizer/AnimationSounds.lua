// A few animations name a sound themselves. A moved enemy's sounds have new names (see
// _sound_transforms), so play the copy its new chapter loaded.
PAMAnimator.RandomizerListener = PAMAnimator.PAMListener;

function PAMAnimator.PAMListener(id, command, parameter) {
	local lNew = {$NAMES};
	if (not gTimedMode and string.upper(command) == "PLAYSOUND" and lNew[parameter] ~= nil and not table.contains(_G, parameter)) {
		parameter = lNew[parameter];
	}
	PAMAnimator.RandomizerListener(id, command, parameter);
}
