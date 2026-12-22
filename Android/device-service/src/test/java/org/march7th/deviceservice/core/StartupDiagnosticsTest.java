package org.march7th.deviceservice.core;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import static org.junit.Assert.*;

public class StartupDiagnosticsTest {
    @Test
    public void globalSnapshotCacheCannotOverwriteTheLastGameWindow() throws Exception {
        JSONArray windows = StartupDiagnostics.gameWindows("WINDOW MANAGER WINDOWS (dumpsys window game.pkg)\n"
                + "  Window #0 Window{abc u0 game.pkg/.Main}:\n"
                + "    mDisplayId=111 taskId=397\n    mHasSurface=true\n\n"
                + "  mCurrentFocus=Window{def u0 other.pkg/.Main}\n"
                + "  TaskSnapshotCache\n    Entry taskId=316\n    mDisplayId=0 isVisible=false\n", "game.pkg");
        assertEquals(1, windows.length());
        JSONObject window = windows.getJSONObject(0);
        assertEquals("397", window.getString("taskId"));
        assertEquals("111", window.getString("mDisplayId"));
        assertFalse(window.has("isVisible"));
        assertEquals("true", window.getString("mHasSurface"));
    }

    @Test
    public void globalFieldsCannotSupplyAMissingWindowTaskId() throws Exception {
        JSONArray windows = StartupDiagnostics.gameWindows("  Window #0 Window{abc u0 game.pkg/.Main}:\n"
                + "    mDisplayId=111\n\n  TaskSnapshotCache\n    Entry taskId=316\n", "game.pkg");
        assertFalse(windows.getJSONObject(0).has("taskId"));
    }

    @Test
    public void focusMustBeExplicitAndBelongToTheTargetDisplay() {
        // Android 12 的 DisplayContent.dump 把 mCurrentFocus 固定缩进两个空格，和 Display 标题同级。
        String dump = "  Display: mDisplayId=0\n  mLayoutSeq=4\n  mCurrentFocus=Window{abc u0 game.pkg/.Main}\n"
                + "  Display: mDisplayId=111\n  mLayoutSeq=5\n  mCurrentFocus=null\n";
        assertEquals("game", StartupDiagnostics.windowFocus(dump, "game.pkg", 0));
        assertEquals("none", StartupDiagnostics.windowFocus(dump, "game.pkg", 111));
        assertEquals("unknown", StartupDiagnostics.windowFocus(dump, "game.pkg", 112));
        assertEquals("other", StartupDiagnostics.windowFocus(dump.replace("=null", "=Window{abc u0 other.pkg/.Main}"), "game.pkg", 111));
        assertEquals("unknown", StartupDiagnostics.windowFocus("Permission Denial", "game.pkg", 111));
        assertEquals("unknown", StartupDiagnostics.windowFocus("  Display: mDisplayId=111\n"
                + "WINDOW MANAGER GLOBAL\n    mCurrentFocus=null\n", "game.pkg", 111));
    }

    @Test
    public void windowVisibilityBelongsToTheReportedActivityAndDisplay() throws Exception {
        JSONArray windows = StartupDiagnostics.gameWindows("Window #0 Window{abc u0 game.pkg/.Main}:\n"
                + "    mDisplayId=103 taskId=355\n    mHasSurface=true\n    isVisible=false\n"
                + "Window #1 Window{def u0 other.pkg/.Login}:\n    isVisible=true\n"
                + "Window #2 Window{ghi u0 game.pkg/.SDK}:\n    mDisplayId=0\n", "game.pkg");
        assertEquals(2, windows.length());
        assertEquals("false", windows.getJSONObject(0).getString("isVisible"));
        assertEquals("103", windows.getJSONObject(0).getString("mDisplayId"));
        assertEquals("game.pkg/.SDK", windows.getJSONObject(1).getString("activity"));
    }

    @Test
    public void android17AppendedFrontendStateKeepsTheExistingOutputLayerFields() throws Exception {
        String layer = "- Output Layer 0x123(game.pkg/.Main)";
        String original = "  " + layer + "\n      buffer: slot=2\n";
        // Android 17 的 OutputLayer.dump 在原有字段后追加前端合成状态。
        String frontend = "      isSecure=false geomUsesSourceCrop=true\n"
                + "      composition type=DEVICE (2)\n      buffer: buffer=0x1234\n";
        for (boolean android17 : new boolean[]{false, true}) {
            JSONObject layers = StartupDiagnostics.gameLayers(original + (android17 ? frontend : "")
                    + "  - Output Layer 0x456(other.pkg/.Main)\n      buffer: buffer=0x9999\n", "game.pkg");
            assertEquals(1, layers.length());
            JSONArray fields = layers.getJSONArray(layer);
            assertEquals("slot=2", fields.getString(0));
            assertEquals(android17 ? 3 : 1, fields.length());
            if (android17) {
                assertEquals("composition type=DEVICE", fields.getString(1));
                assertEquals("buffer=0x1234", fields.getString(2));
            }
        }
    }

    @Test
    public void reportsAvailableBufferFieldsWithoutAssigningOtherLayersToTheGame() throws Exception {
        String old = "- Output Layer 0x123(game.pkg/.Main)";
        String blast = "Layer [100] SurfaceView[game.pkg/.Main](BLAST)#100";
        JSONObject layers = StartupDiagnostics.gameLayers("  " + old + "\n"
                + "      composition type=INVALID\n      buffer: slot=-1\n"
                + "  - Output Layer 0x456(another.pkg/.Main)\n      buffer: slot=2\n"
                + "    " + blast + "\n      visible reason= buffer=487 frame=12\n"
                + "    Some vendor section\n      slot=3\n", "game.pkg");
        assertEquals(2, layers.length());
        assertEquals("[\"composition type=INVALID\",\"slot=-1\"]", layers.getJSONArray(old).toString());
        assertEquals("[\"buffer=487\",\"frame=12\"]", layers.getJSONArray(blast).toString());
        assertEquals(0, StartupDiagnostics.gameLayers("Permission Denial", "game.pkg").length());
    }

    @Test
    public void parsesProcessStateAndCgroupFreezerFieldsSafely() throws Exception {
        assertEquals("D", StartupDiagnostics.parseProcStatState("21696 (com.miHoYo.hkrpg) D 1 2 3"));
        assertEquals("S", StartupDiagnostics.parseProcStatState("21696 (name (with) parens) S 1 2"));
        assertNull(StartupDiagnostics.parseProcStatState("malformed"));

        String cgroups = "2:cpu:/background\n1:freezer:/frozen\n0::/uid_10312/pid_21696\n";
        JSONArray parsed = StartupDiagnostics.parseCgroups(cgroups);
        assertEquals(3, parsed.length());
        assertEquals("0::/uid_10312/pid_21696", parsed.getString(2));
        assertEquals("/uid_10312/pid_21696", StartupDiagnostics.cgroupV2Path(cgroups));
        assertEquals("", StartupDiagnostics.cgroupV2Path("0::/\n"));
        assertNull(StartupDiagnostics.cgroupV2Path("0::/../etc/passwd\n"));
        assertNull(StartupDiagnostics.cgroupV2Path("0::/uid_10312/with space\n"));

        assertEquals(Integer.valueOf(1), StartupDiagnostics.parseCgroupFrozen("populated 1\nfrozen 1\n"));
        assertEquals(Integer.valueOf(0), StartupDiagnostics.parseCgroupFrozen("frozen 0\n"));
        assertNull(StartupDiagnostics.parseCgroupFrozen("populated 1\n"));
        assertEquals(Integer.valueOf(1), StartupDiagnostics.parseBinaryFlag("1\n"));
        assertEquals(Integer.valueOf(0), StartupDiagnostics.parseBinaryFlag("0"));
        assertNull(StartupDiagnostics.parseBinaryFlag("2"));
    }

    @Test
    public void capturesWindowScalingAndSurfaceBufferDimensionsWithoutPollutingOtherLayers() throws Exception {
        JSONArray windows = StartupDiagnostics.gameWindows(
                "  Window #0 Window{abc u0 game.pkg/.Main}:\n"
                        + "    mDisplayId=3 taskId=32 mRequestedWidth=960 mRequestedHeight=540\n"
                        + "    mGlobalScale=0.75 mInvGlobalScale=1.333 mSizeCompatScale=1.0\n"
                        + "    mFrame=[0,0][1280,720] mHasSurface=true\n",
                "game.pkg");
        assertEquals(1, windows.length());
        JSONObject window = windows.getJSONObject(0);
        assertEquals("960", window.getString("mRequestedWidth"));
        assertEquals("540", window.getString("mRequestedHeight"));
        assertEquals("0.75", window.getString("mGlobalScale"));
        assertEquals("[0,0][1280,720]", window.getString("mFrame"));

        String sf = "  SurfaceView[game.pkg/.Main](BLAST)#345\n"
                + "      activeBuffer=[960x540:960,RGBA_8888]\n"
                + "      sourceCrop=[0, 0, 960, 540] displayFrame=[0, 0, 1280, 720]\n"
                + "  SurfaceView[other.pkg/.Main](BLAST)#999\n"
                + "      activeBuffer=[640x360:640,RGBA_8888]\n";
        JSONObject layers = StartupDiagnostics.gameLayers(sf, "game.pkg");
        assertEquals(1, layers.length());
        assertEquals("[\"960x540\"]", StartupDiagnostics.gameBufferSizes(sf, "game.pkg").toString());
    }

    @Test
    public void parsesReadOnlyGameOverlayGameDumpAndDisplaySettingsConservatively() throws Exception {
        JSONObject gameMode = new JSONObject();
        StartupDiagnostics.parseGameOverlay(gameMode, "mode=2,downscaleFactor=0.75,fps=60");
        assertEquals(0.75, gameMode.getDouble("downscale_factor"), 0.001);
        assertTrue(gameMode.getString("game_overlay").contains("downscaleFactor=0.75"));

        JSONObject fromDump = new JSONObject();
        StartupDiagnostics.parseGameDump(fromDump,
                "Package: other.pkg\n  gameMode=STANDARD\n"
                        + "Package: com.miHoYo.hkrpg\n  gameMode=BATTERY\n  downscaleFactor=0.7\n",
                "com.miHoYo.hkrpg");
        assertEquals("BATTERY", fromDump.getString("mode"));
        assertEquals(0.7, fromDump.getDouble("downscale_factor"), 0.001);

        JSONObject denied = new JSONObject();
        StartupDiagnostics.parseGameOverlay(denied, "null\n");
        StartupDiagnostics.parseGameOverlay(denied, "Permission Denial: reading device_config");
        assertEquals(0, denied.length());

        JSONObject settings = StartupDiagnostics.parseDisplaySettings(
                "low_power=1\nlow_resolution_switch=null\ncoloros_eyeprotect=\noplus_eyeprotect=1\n"
                        + "broken=SecurityException: denied\nfont_scale=1.0\n");
        assertEquals("1", settings.getString("low_power"));
        assertEquals("1", settings.getString("oplus_eyeprotect"));
        assertEquals("1.0", settings.getString("font_scale"));
        assertFalse(settings.has("low_resolution_switch"));
        assertFalse(settings.has("coloros_eyeprotect"));
        assertFalse(settings.has("broken"));
    }

    @Test
    public void detectsSmallFreeformWindowBoundsOnTargetVirtualDisplay() throws Exception {
        String dump = ""
                + "  Window #0 Window{aaa u0 com.miHoYo.hkrpg/com.miHoYo.hkrpg.Main}:\n"
                + "    mDisplayId=0 mBounds=[0,0][400,300]\n"
                + "  Window #1 Window{bbb u0 com.miHoYo.hkrpg/com.miHoYo.hkrpg.Main}:\n"
                + "    mDisplayId=6 mBounds=[100,80][900,530]\n";
        org.json.JSONArray windows = StartupDiagnostics.gameWindows(dump, "com.miHoYo.hkrpg");
        assertEquals("800x450", StartupDiagnostics.detectSmallWindowBounds(windows, 6));

        String normalDump = ""
                + "  Window #0 Window{ccc u0 com.miHoYo.hkrpg/com.miHoYo.hkrpg.Main}:\n"
                + "    mDisplayId=6 mBounds=[0,0][1280,720]\n";
        assertEquals(null, StartupDiagnostics.detectSmallWindowBounds(
                StartupDiagnostics.gameWindows(normalDump, "com.miHoYo.hkrpg"), 6));
    }
}
