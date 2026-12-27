package top.m7a.ui

import androidx.compose.ui.unit.dp
import top.m7a.R

internal val Christmas = HolidayDefinition(
    id = HOLIDAY_CHRISTMAS,
    label = R.string.holiday_christmas,
    priority = 20,
    active = { it.monthValue == 12 && it.dayOfMonth in 24..27 },
    ornamentLabel = R.string.home_christmas_ornament,
    artwork = HolidayArt(
        logo = R.drawable.christmas_brand_logo,
        evernightLogo = R.drawable.christmas_evernight_logo,
        hat = R.drawable.christmas_hat,
        folded = R.drawable.christmas_folded,
        wide = R.drawable.christmas_wide,
        light = HolidayBanner(R.drawable.christmas_light, R.drawable.christmas_light_ornament),
        dark = HolidayBanner(R.drawable.christmas_dark, R.drawable.christmas_dark_ornament),
        evernight = HolidayBanner(R.drawable.christmas_evernight, R.drawable.christmas_evernight_ornament, 29.768.dp),
    ),
)
