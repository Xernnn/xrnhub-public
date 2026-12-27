package com.xern.xrnhub.ui

import android.content.Context
import android.graphics.Typeface
import android.graphics.fonts.Font as DeviceFont
import android.graphics.fonts.FontFamily as DeviceFamily
import android.graphics.fonts.FontStyle as DeviceStyle
import android.os.Build
import androidx.annotation.FontRes
import androidx.annotation.RequiresApi
import androidx.compose.ui.text.font.AndroidFont
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontLoadingStrategy
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.core.content.res.ResourcesCompat
import com.xern.xrnhub.R

/*
 * The xrn apps' numbers are handwritten and their words are MiSans. The numbers are a font of their own,
 * xrn_hand.ttf (figures and the marks that go with them), asked first; MiSans, as Xiaomi made it, stands
 * behind it for everything else. Its licence allows no changed copy, so never merge the two files.
 * Android keeps a comma, full stop or colon in the font of the character before it: handwritten after a
 * figure, MiSans after a word.
 */

/** [words] (a MiSans file) at [wght] on its weight axis, standing for [weight], with the numbers handwritten. */
fun xrnFont(@FontRes words: Int, weight: FontWeight, wght: Int): Font =
    if (Build.VERSION.SDK_INT >= 29) HandFont(words, weight, wght)
    else Font(words, weight, variationSettings = FontVariation.Settings(FontVariation.weight(wght)))

/** The same for text drawn without Compose. Before Android 10 the numbers are MiSans too. */
fun xrnTypeface(context: Context, @FontRes words: Int, wght: Int): Typeface? =
    if (Build.VERSION.SDK_INT >= 29) chain(context, words, 400, wght) else ResourcesCompat.getFont(context, words)

private class HandFont(val words: Int, override val weight: FontWeight, val wght: Int) :
    AndroidFont(FontLoadingStrategy.Blocking, Loader, FontVariation.Settings()) {
    override val style = FontStyle.Normal

    private object Loader : TypefaceLoader {
        override fun loadBlocking(context: Context, font: AndroidFont): Typeface? =
            (font as HandFont).let { if (Build.VERSION.SDK_INT >= 29) chain(context, it.words, it.weight.weight, it.wght) else null }

        override suspend fun awaitLoad(context: Context, font: AndroidFont): Typeface? = loadBlocking(context, font)
    }
}

@RequiresApi(29)
private fun chain(context: Context, words: Int, weight: Int, wght: Int): Typeface {
    fun family(id: Int) = DeviceFamily.Builder(
        DeviceFont.Builder(context.resources, id).setFontVariationSettings("'wght' $wght").setWeight(weight).build(),
    ).build()
    return Typeface.CustomFallbackBuilder(family(R.font.xrn_hand))
        .addCustomFallback(family(words))
        .setStyle(DeviceStyle(weight, DeviceStyle.FONT_SLANT_UPRIGHT))
        .setSystemFallback("sans-serif")
        .build()
}
