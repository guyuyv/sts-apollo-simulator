package stsfixedclock;

import com.badlogic.gdx.backends.lwjgl.LwjglGraphics;
import com.evacipated.cardcrawl.modthespire.lib.SpirePatch;
import com.evacipated.cardcrawl.modthespire.lib.SpirePrefixPatch;
import com.evacipated.cardcrawl.modthespire.lib.SpireReturn;

public final class FixedFrameClock {
    private static final float DELTA = 1.0f / 60.0f;
    private static final String GRAPHICS = "com.badlogic.gdx.backends.lwjgl.LwjglGraphics";

    @SpirePatch(cls = GRAPHICS, method = "getDeltaTime")
    public static final class DeltaTime {
        @SpirePrefixPatch
        public static SpireReturn<Float> Prefix(Object __instance) {
            return SpireReturn.Return(DELTA);
        }
    }

    @SpirePatch(cls = GRAPHICS, method = "getRawDeltaTime")
    public static final class RawDeltaTime {
        private static boolean announced;

        @SpirePrefixPatch
        public static SpireReturn<Float> Prefix(Object __instance) {
            if (!announced) {
                float delta = ((LwjglGraphics) __instance).getDeltaTime();
                System.out.println("[sts-fixed-60hz] active delta=" + Float.toHexString(delta)
                    + " raw=" + Float.toHexString(DELTA));
                announced = true;
            }
            return SpireReturn.Return(DELTA);
        }
    }
}
