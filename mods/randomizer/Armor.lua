// $CLASS gets its armor through this. Armor takes a fixed amount off every hit, so it is
// scaled along with health; in the arena it stays as it was. Hits count in quarter hearts.
def $CLASSArmor = {};

function $CLASSArmor:new(amount) {
	if (not :gTimedMode) {
		amount = int(amount * $FACTOR * 4 + 0.5) * 0.25;
		if (amount < 0.25) {
			amount = 0.25;
		}
	}
	return :XPDefenseBonus:new(amount);
}
